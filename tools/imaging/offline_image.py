"""Descriptor and mount guards for Linux factory image sanitation."""
import contextlib
import os
from pathlib import Path
import re
import stat

PATH_FLAGS = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC


@contextlib.contextmanager
def opened(name, flags, parent=None):
    fd = os.open(name, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def mount_id(fd):
    for line in Path('/proc/self/fdinfo', str(fd)).read_text().splitlines():
        if line.startswith('mnt_id:'):
            return int(line.split()[1])
    raise ValueError('missing Linux mount identity')


def check_image(root_fd, image, device):
    fs = os.fstat(root_fd)
    block = device.lstat()
    if (not stat.S_ISREG(image.lstat().st_mode) or not stat.S_ISBLK(block.st_mode)
            or block.st_rdev != fs.st_dev or fs.st_dev == os.stat('/').st_dev):
        raise ValueError('offline root and image device do not match')
    kernel = Path('/sys/dev/block', f'{os.major(fs.st_dev)}:{os.minor(fs.st_dev)}').resolve(strict=True)
    loop = kernel.parent if (kernel / 'partition').is_file() else kernel
    if not re.fullmatch(r'loop[0-9]+', loop.name):
        raise ValueError('offline image requires a loop device')
    backing = (loop / 'loop/backing_file').read_text().rstrip('\n')
    if not os.path.samefile(backing, image):
        raise ValueError('loop backing file differs from the selected image')
    mid = mount_id(root_fd)
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields, detail = line.split(' - ', 1)
        ids = fields.split()
        if int(ids[0]) == mid:
            mountpoint = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), ids[4])
            if (ids[3] == '/' and detail.split()[0] == 'ext4'
                    and os.readlink(f'/proc/self/fd/{root_fd}') == mountpoint):
                return mid
            break
    raise ValueError('selected root must be the ext4 mountpoint')


def require_mount(fd, expected):
    if mount_id(fd) != expected:
        raise ValueError('mount boundary inside offline sanitation scope')


@contextlib.contextmanager
def image_root(root, device, image):
    if not root.is_absolute() or '..' in root.parts:
        raise ValueError('absolute offline root required')
    with contextlib.ExitStack() as stack:
        fd = stack.enter_context(opened('/', PATH_FLAGS | os.O_DIRECTORY))
        for part in root.parts[1:]:
            fd = stack.enter_context(opened(part, PATH_FLAGS | os.O_DIRECTORY, fd))
        yield fd, check_image(fd, image, device)
