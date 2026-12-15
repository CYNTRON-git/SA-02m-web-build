#!/usr/bin/env python3
# comment-mutation-proof-exempt: runs the actual sealed receiver with private, file-backed eMMC and proves written boundaries, command exits, hashes and boot decisions.
"""Linux regression for the sealed BusyBox-compatible FEL receiver."""
import hashlib
import json
import runpy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'tools/imaging/autorun-sealed.sh'


def digest(data):
    return hashlib.sha256(data).hexdigest()


class AssemblerRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assembler = runpy.run_path(str(ROOT / 'tools/imaging/assemble-sealed-fel.py'))

    def test_versioned_boot_reference_and_media_identity(self):
        load = self.assembler['release_media']
        for version, label in [('1.0.8.3', 'SA02M1083'), ('1.0.8.13', 'SA02M10813')]:
            reference = ROOT / f'tools/imaging/sa02m-1eth-{version}-boot.json'
            disk, volume, expected = load('sa02m-1eth', version, reference)
            self.assertEqual(disk, f'SA-02m-1eth-{version}-USB.img')
            self.assertEqual(volume, label)
            self.assertEqual(expected, json.loads(reference.read_bytes()))
        with self.assertRaises(ValueError):
            load('sa02m-1eth', '1.0.8.5', reference)
        with self.assertRaises(ValueError):
            load('sa02m-2eth', '1.0.8.13', reference)

    def test_wrong_or_incomplete_boot_reference_is_rejected(self):
        load = self.assembler['release_media']
        original = json.loads((ROOT / 'tools/imaging/sa02m-1eth-1.0.8.13-boot.json').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / 'reference.json'
            for bad in ({**original, 'zImage.rt': '0'*64},
                        {k: v for k, v in original.items() if k != 'zImage.smp'},
                        {**original, 'arbitrary': '0'*64}):
                with self.subTest(keys=sorted(bad)):
                    ref.write_text(json.dumps(bad))
                    with self.assertRaises(ValueError):
                        load('sa02m-1eth', '1.0.8.13', ref)

    def test_packaged_version_comes_from_ext4(self):
        verify = self.assembler['verify_payload_version']
        with patch.dict(verify.__globals__, run=lambda _: b'# release version\n1.0.8.13\n'):
            verify(Path('candidate.raw'), 123, '1.0.8.13')
            with self.assertRaises(ValueError):
                verify(Path('candidate.raw'), 123, '1.0.8.3')
        with patch.dict(verify.__globals__, run=lambda _: b''):
            with self.assertRaises(ValueError):
                verify(Path('candidate.raw'), 123, '1.0.8.13')


    def test_both_device_profiles_must_match(self):
        verify = self.assembler['verify_profile']
        good = [b'SA02M_HW_VARIANT=sa02m-1eth\n', b'SA02M_SERIAL_PROFILE=sa02m-1eth\n']
        with patch.dict(verify.__globals__, run=lambda cmd: good[0 if "hw_variant" in cmd[2] else 1]):
            verify(Path("candidate.img"), 123)
        for response in ([b'',good[1]], [good[0].replace(b'1eth', b'2eth'),good[1]],
                         [good[0],good[1].replace(b'1eth', b'2eth')], [good[0],good[1]*2]):
            with self.subTest(response=response), patch.dict(verify.__globals__, run=lambda cmd: response[0 if "hw_variant" in cmd[2] else 1]):
                with self.assertRaises(ValueError):
                    verify(Path("candidate.img"), 123)


class SealedReceiver(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.media = self.root / 'media'
        self.media.mkdir()
        self.sys = self.root / 'sys'
        (self.sys / 'device').mkdir(parents=True)
        (self.sys / 'device/type').write_text('MMC\n')
        (self.sys / 'removable').write_text('0\n')
        (self.sys / 'size').write_text('100\n')
        self.data = b'p' * (17 * 512)
        self.tail = b'keep-tail'
        self.target = self.root / 'target'
        self.target.write_bytes(b'.' * len(self.data) + self.tail)
        for suffix in ('p1', 'p2'):
            Path(str(self.target) + suffix).touch()
        self.image = self.media / 'sdcard.img'
        self.image.write_bytes(self.data)
        (self.media / 'boot.scr').write_bytes(b'boot')
        self.fields = ['SA02M-SEALED-FEL-1', str(len(self.data)), digest(self.data),
                       digest(b'boot'), digest(b'seal'), digest(b'active')]
        self.table = self.root / 'mountinfo'
        self.table.write_text('1 1 0:2 / / rw - rootfs rootfs rw\n2 1 8:1 / /mnt rw - exfat /dev/sda1 rw\n')
        self.init = self.root / 'init.d'
        self.init.mkdir()
        self.proc = self.root / 'proc'
        self.task(1, b'/init\0')
        self.program = self.root / 'receiver.sh'
        code = SOURCE.read_text()
        for old,new in [('media=/mnt','media='+str(self.media)),
                        ('target=/dev/mmcblk2','target='+str(self.target)),
                        ('sys=/sys/class/block/mmcblk2','sys='+str(self.sys)),
                        ('lock=/tmp/sa02m-sealed-flash','lock='+str(self.root/'lock')),
                        ('/proc/self/mountinfo',str(self.table)),('/proc/swaps',str(self.root/'swaps')),
                        ('/sys/module/g_mass_storage',str(self.root/'gadget')),
                        ('/proc/[0-9]*/cmdline',str(self.proc)+'/[0-9]*/cmdline'),
                        ('-e /etc/init.d/', '-e '+str(self.init)+'/'),
                        ('-L /etc/init.d/', '-L '+str(self.init)+'/'),
                        ('[ -b "$target" ]','[ -f "$target" ]'),
                        ('-b "${target}$suffix"','-f "${target}$suffix"')]:
            self.assertIn(old,code)
            code = code.replace(old,new)
        self.program.write_text(code)
        self.stub('mount', """
case "$2:$4:$FAULT" in
vfat:ro:deny-fat|ext4:ro,noload:deny-ext4) exit 4;;
vfat:ro:*) printf boot > "$6/boot.scr";;
ext4:ro,noload:*)
  mkdir -p "$6/var/lib/sa02m-runtime-transition" "$6/var/lib/sa02m-python-activation"
  printf seal > "$6/var/lib/sa02m-runtime-transition/image-epoch.json"
  printf active > "$6/var/lib/sa02m-python-activation/current.json";;
*) exit 5;;
esac
""")
        self.stub('umount','rm -rf "$1/boot.scr" "$1/var"')
        self.stub('partprobe','[ "$FAULT" != reload ]')
        self.stub('reboot','test -d "$FIXTURE/lock"; touch "$FIXTURE/reboot"')
        self.stub('sleep', r"""
if [ "$FAULT" = startup ]; then
    if [ -f "$FIXTURE/proc/2/cmdline" ]; then
        rm "$FIXTURE/proc/2/cmdline"
        mkdir "$FIXTURE/proc/3"
        printf '/bin/sh\0/etc/init.d/S50ums\0start\0' > "$FIXTURE/proc/3/cmdline"
        mkdir "$FIXTURE/gadget"
    else
        rm "$FIXTURE/proc/3/cmdline"
        touch "$FIXTURE/finished"
    fi
fi
""")
        self.stub('rmmod', """
[ "$1" = g_mass_storage ] && [ "$FAULT" != busy ] || exit 1
if [ "$FAULT" = startup ]; then test -f "$FIXTURE/finished"; fi
rmdir "$FIXTURE/gadget"
touch "$FIXTURE/removed"
""")
        self.stub('awk', r"""
if [ "$FAULT" = reexport ] && [ -f "$FIXTURE/removed" ]; then
    mkdir -p "$FIXTURE/gadget"
fi
exec /usr/bin/awk "$@"
""")
        self.stub('dd', """
case "$1" in
  if="$FIXTURE/media/sdcard.img")
    if [ "$FAULT" = append ]; then printf append >> "$FIXTURE/media/sdcard.img"; fi
    /usr/bin/dd "$@" || exit $?
    if [ "$FAULT" = corrupt ]; then printf X | /usr/bin/dd of="$FIXTURE/target" bs=1 conv=notrunc status=none; fi;;
  *) exec /usr/bin/dd "$@";;
esac
""")

    def task(self,pid,cmd,parent=None):
        task = self.proc / str(pid)
        task.mkdir(parents=True)
        (task/'cmdline').write_bytes(cmd)
        if parent is not None:
            (task/'status').write_text(f'PPid:\t{parent}\n')
            (task/'fd').mkdir()
            (task/'fd/0').symlink_to('/dev/ttyS0')

    def stub(self,name,body):
        path = self.bin / name
        path.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
        path.chmod(0o755)

    def run_receiver(self,fault='',reason=''):
        (self.media/'SEALED-FEL').write_text(' '.join(self.fields)+'\n')
        result = subprocess.run(['bash',self.program], capture_output=True,text=True,timeout=8,
            env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],FIXTURE=str(self.root),FAULT=fault))
        self.assertEqual(result.returncode==0,not reason,result.stdout+result.stderr)
        self.assertEqual((self.root/'reboot').exists(),not reason)
        if reason:
            self.assertIn(reason,result.stderr)
            self.assertNotIn('FEL verified complete',result.stdout)
        self.assertEqual(self.target.read_bytes()[len(self.data):],self.tail)

    def test_exact_write_with_append_after_hash(self):
        self.run_receiver('append')
        self.assertEqual(self.target.read_bytes(),self.data+self.tail)

    def test_presupplied_usb_waits_for_late_export(self):
        (self.init/'rcS').touch()
        (self.init/'S50ums').touch()
        self.task(2, b'/bin/sh\0/etc/init.d/rcS\0')
        self.run_receiver('startup')
        self.assertTrue((self.root/'finished').is_file())
        self.assertTrue((self.root/'removed').is_file())
        self.assertEqual(self.target.read_bytes(), self.data+self.tail)

    def test_hotplug_after_startup(self):
        (self.init/'S50ums').touch()
        self.task(2,b'/sbin/getty\0-L\0ttyS0\0',1)
        (self.root/'gadget').mkdir()
        self.run_receiver()
        self.assertTrue((self.root/'removed').is_file())

    def test_unconfirmed_startup_blocks_write(self):
        (self.init/'S50ums').touch()
        self.task(2,b'getty\0',7)
        before = self.target.read_bytes()
        self.run_receiver(reason='recovery startup timeout')
        self.assertEqual(self.target.read_bytes(),before)

    def test_active_script_without_init_files_blocks_write(self):
        self.task(2,b'/bin/sh\0/etc/init.d/S50ums\0')
        before = self.target.read_bytes()
        self.run_receiver(reason='recovery startup timeout')
        self.assertEqual(self.target.read_bytes(),before)

    def test_gadget_refusal_and_late_return_block_write(self):
        (self.root/'gadget').mkdir()
        before = self.target.read_bytes()
        self.run_receiver('busy','still exporting')
        self.assertEqual(self.target.read_bytes(),before)
        self.run_receiver('reexport','export returned')
        self.assertEqual(self.target.read_bytes(),before)

    def test_repeated_mdev_event_cannot_write_before_reset(self):
        self.run_receiver()
        self.assertTrue((self.root/'lock').is_dir())
        (self.root/'reboot').unlink()
        self.target.write_bytes(b'z'*len(self.data)+self.tail)
        self.run_receiver(reason='flash already running')
        self.assertEqual(self.target.read_bytes(),b'z'*len(self.data)+self.tail)

    def test_repeated_event_after_readback_failure_keeps_target_untouched(self):
        self.run_receiver('corrupt', 'readback checksum mismatch')
        self.assertTrue((self.root/'lock').is_dir())
        failed = self.target.read_bytes()
        self.run_receiver(reason='flash already running')
        self.assertEqual(self.target.read_bytes(), failed)

    def test_source_corruption_blocks_write(self):
        before=self.target.read_bytes()
        self.image.write_bytes(b'x'*len(self.data))
        self.run_receiver(reason='source checksum mismatch')
        self.assertEqual(self.target.read_bytes(),before)

    def test_small_target_blocks_write(self):
        before=self.target.read_bytes()
        (self.sys/'size').write_text('5\n')
        self.run_receiver(reason='does not fit')
        self.assertEqual(self.target.read_bytes(),before)

    def test_disk_readback_mismatch(self):
        self.run_receiver('corrupt','readback checksum mismatch')

    def test_partition_reload_failure(self):
        self.run_receiver('reload','partition-table reload failed')

    def test_fat_mount_failure(self):
        self.run_receiver('deny-fat','failed to mount FAT')

    def test_ext4_mount_failure(self):
        self.run_receiver('deny-ext4','failed to mount sealed ext4')

    def test_wrong_seal(self):
        self.fields[4]=digest(b'wrong')
        self.run_receiver(reason='runtime seal or selector mismatch')

    def test_stacked_usb_mount_refused(self):
        with self.table.open('a') as f:
            f.write('3 1 0:4 / /mnt rw - tmpfs tmpfs rw\n')
        before=self.target.read_bytes()
        self.run_receiver(reason='unexpected recovery root')
        self.assertEqual(self.target.read_bytes(),before)


if __name__=='__main__':
    unittest.main()
