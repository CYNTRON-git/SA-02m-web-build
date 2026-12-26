#!/usr/bin/env python3
# comment-mutation-proof-exempt: runs the actual sealed receiver with private, file-backed eMMC and proves written boundaries, command exits, hashes and boot decisions.
"""Linux regression for the sealed BusyBox-compatible FEL receiver."""
import hashlib
import json
import runpy
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'tools/imaging/autorun-sealed.sh'
FULL_BYTES = 7_818_182_656


def digest(data):
    return hashlib.sha256(data).hexdigest()


class FullGolden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = runpy.run_path(str(ROOT/'tools/imaging/assemble-full-1eth.py'))

    def test_geometry_matches_expanded_1eth_and_all_sectors_are_written(self):
        m = self.mod
        self.assertEqual(m['OFFSET'], 65*1024**2)
        self.assertEqual(m['SIZE'], FULL_BYTES)
        self.assertEqual(m['SIZE']//512, 15269888)
        self.assertEqual(m['P2_LENGTH']*512, 7748977152)
        self.assertEqual(m['BLOCKS']*4096, 7748976640)
        self.assertEqual(m['SIZE']-m['P2_LENGTH']*512-m['OFFSET'], 2047*512)

    def test_preserves_prefix_except_p2_sector_count(self):
        m = self.mod
        original = bytearray(m['OFFSET'])
        original[510:512] = b'\x55\xaa'
        original[8196:8204] = b'eGON.BT0'
        original[446] = 128
        original[450] = 12
        original[466] = 131
        original[440:444] = b'abcd'
        original[1024*1024+1] = 87
        struct.pack_into('<II', original, 454, 2048, 131072)
        struct.pack_into('<II', original, 470, 133120, 7482841)
        result = m['full_prefix'](original)
        self.assertEqual(struct.unpack_from('<II', result, 470), (133120, 15134721))
        struct.pack_into('<I', result, 474, 7482841)
        self.assertEqual(result, original)
        for index in (510, 8196, 446, 450, 454, 462, 466, 470, 474, 478):
            with self.subTest(byte=index), self.assertRaises(ValueError):
                original[index] ^= 1
                try:
                    m['full_prefix'](original)
                finally:
                    original[index] ^= 1

    def test_never_overwrite_output_or_accept_foreign_source(self):
        m = self.mod
        with tempfile.TemporaryDirectory() as root:
            archive = Path(root)/'unrelated.xz'
            archive.write_bytes(b'foreign')
            occupied = Path(root)/'old'
            occupied.mkdir()
            (occupied/'unique').write_bytes(b'keep')
            with self.assertRaisesRegex(ValueError, 'output path'):
                m['build'](archive, occupied)
            self.assertEqual((occupied/'unique').read_bytes(), b'keep')
            for source in (archive, Path(root)/'alias'):
                if source != archive:
                    source.symlink_to(archive)
                with self.assertRaisesRegex(ValueError, 'wrong source'):
                    m['extract'](source, Path(root)/'p2')
                self.assertFalse((Path(root)/'p2').exists())

    def test_no_live_grow_link_or_faked_completion(self):
        m = self.mod
        check = m['check_system']
        unit = m['UNITS']
        wants = m['WANTS']
        services = {n+'.service' for n in ('net-watchdog', 'sa02m-userspace-watchdog',
                    'sa02m-failure-monitor', 'regen-ssh-host-keys', 'sa02m-iface-canonical')}
        def listing(_, name):
            return {unit: {'multi-user.target.wants'}, wants: services,
                    unit+'multi-user.target.wants': services, '/var/lib': {'sa02m-rootfs-expand.done'}}[name]
        def readfs(_, cmd):
            if 'armbian-resize' in cmd:
                return b'Fast link dest: "/dev/null"'
            if cmd == 'stat '+m['DISABLE']:
                return b'Type: regular'
            self.fail('unexpected read: '+cmd)
        with patch.dict(check.__globals__, listing=listing, readfs=readfs):
            with self.assertRaisesRegex(ValueError, 'old resize state'):
                check('stub')
            services.add(m['GROW'])
            with self.assertRaisesRegex(ValueError, 'resize still scheduled'):
                check('stub')


class AssemblerRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assembler = runpy.run_path(str(ROOT / 'tools/imaging/assemble-sealed-fel.py'))

    def test_receiver_binds_a_single_exact_receipt(self):
        render = self.assembler['render_receiver']
        source = SOURCE.read_bytes()
        pin = digest(b'sealed')
        self.assertIn(b'receipt_pin=' + pin.encode() + b'\n', render(source, pin))
        for template, value in ((source+source, pin), (b'', pin), (source, pin+'\n'), (source, 'x'*64)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(template, value)

    def test_full_receiver_uses_exact_whole_disk_block_counts(self):
        render = self.assembler['render_full_receiver']
        source = SOURCE.read_bytes()
        pin = digest(b'full')
        script = render(source, pin, FULL_BYTES)
        self.assertIn(b'receipt_pin=' + pin.encode() + b'\n', script)
        self.assertIn(b'chunks=1864\n', script)
        self.assertIn(b'bs=4M iflag=fullblock count="$chunks" conv=notrunc,fsync', script)
        self.assertIn(b'bs=4M iflag=direct,fullblock count="$chunks"', script)
        self.assertNotIn(b'count_bytes', script)
        self.assertIn(b'iflag=direct,count_bytes', self.assembler['render_receiver'](source, pin))

    def test_full_receiver_rejects_invalid_size_pin_and_changed_template(self):
        render = self.assembler['render_full_receiver']
        source = SOURCE.read_bytes()
        pin = digest(b'full')
        for size in (0, -4194304, FULL_BYTES + 512, float(FULL_BYTES), 2**40, True, None):
            with self.subTest(size=size), self.assertRaises(ValueError):
                render(source, pin, size)
        with self.assertRaises(ValueError):
            render(source, pin + '\n', FULL_BYTES)
        for anchor in (b'write_started=1', b'iflag=direct,count_bytes', b'iflag=count_bytes', b'-le "$sectors"'):
            with self.subTest(anchor=anchor), self.assertRaises(ValueError):
                render(source.replace(anchor, b''), pin, FULL_BYTES)
        # Duplicate the write section without duplicating the original pin.
        with self.assertRaises(ValueError):
            render(source + source[source.index(b'write_started=1'):], pin, FULL_BYTES)

    def test_single_pass_pins_geometry_without_disk_hash_or_verifier(self):
        render = self.assembler['render_single_pass_receiver']
        source = SOURCE.read_bytes()
        pin = digest(b'full')
        script = render(source, pin, FULL_BYTES)
        for check in (b'chunks=1864', b'= 15269888 ]', b'= 7818182656 ]',
                      b'receipt_pin=' + pin.encode(), b'iflag=fullblock count="$chunks" conv=notrunc,fsync'):
            self.assertIn(check, script)
        for extra in (b'digest "$image"', b'if="$target"', b'partprobe', b'READBACK:', b'VERIFIED:'):
            self.assertNotIn(extra, script)
        for marker in (b'stage "CHECK:', b'# The stock FEL BusyBox init', b'stage "WRITE:'):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                render(source.replace(marker, b''), pin, FULL_BYTES)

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
if [ "$1" = -o ]; then
    touch "$FIXTURE/unexpected-remount"
    exit 4
fi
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
        self.stub('sync', """
if [ -e "$FIXTURE/readback" ]; then
    test "$FAULT" != failed-final-sync
    touch "$FIXTURE/final-sync"
fi
""")
        self.stub('reboot', """
test "$#" -eq 0
test -d "$FIXTURE/lock"
test -e "$FIXTURE/final-sync"
test ! -e "$FIXTURE/unexpected-remount"
grep -q ' /mnt rw ' "$FIXTURE/mountinfo"
test "$FAULT" != denied-reboot
touch "$FIXTURE/reboot"
""")
        self.stub('sleep', r"""
if [ "$FAULT" = emmc-delayed ]; then
    test -e "$FIXTURE/media/SA02M-STATUS.TXT"
    mv "$FIXTURE/sys/size.delayed" "$FIXTURE/sys/size"
fi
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
if [ "$FAULT" = transient-ums ] && [ ! -f "$FIXTURE/attempted" ]; then
    touch "$FIXTURE/attempted"
    exit 1
fi
rmdir "$FIXTURE/gadget"
touch "$FIXTURE/removed"
""")
        self.stub('awk', r"""
if [ "$FAULT" = reexport ] && [ -f "$FIXTURE/removed" ]; then
    mkdir -p "$FIXTURE/gadget"
fi
exec /usr/bin/awk "$@"
""")
        self.stub('sha256sum', """
if [ "$FAULT" = startup ] && [ "$(readlink /proc/self/fd/0)" = "$FIXTURE/media/sdcard.img" ]; then
    test -e "$FIXTURE/removed"
fi
if [ "$FAULT" = swapped ] && [ "$(readlink /proc/self/fd/0)" = "$FIXTURE/media/sdcard.img" ]; then
    sed -i 's/^2 1 8:1/9 1 8:1/' "$FIXTURE/mountinfo"
fi
exec /usr/bin/sha256sum "$@"
""")
        self.stub('dd', """
case "$1" in
  of="$FIXTURE/media/SA02M-STATUS.TXT")
    if [ "$FAULT" = fast-startup ]; then
        rm "$FIXTURE/proc/2/cmdline"
    fi
    exec /usr/bin/dd "$@";;
  conv=fsync)
    if [ "$FAULT" = deny-status ]; then exit 1; fi
    if [ "$FAULT" = late-log-failure ] && [ -e "$FIXTURE/written" ]; then exit 1; fi
    exec /usr/bin/dd "$@";;
  if="$FIXTURE/media/sdcard.img")
    if [ "$FAULT" = append ]; then printf append >> "$FIXTURE/media/sdcard.img"; fi
    /usr/bin/dd "$@" || exit $?
    touch "$FIXTURE/written"
    if [ "$FAULT" = corrupt ]; then printf X | /usr/bin/dd of="$FIXTURE/target" bs=1 conv=notrunc status=none; fi;;
  if="$FIXTURE/target")
    touch "$FIXTURE/readback"
    exec /usr/bin/dd "$@";;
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
            if fault == 'denied-reboot':
                self.assertIn('FEL verified complete', result.stdout)
            else:
                self.assertNotIn('FEL verified complete', result.stdout)
        self.assertEqual(self.target.read_bytes()[len(self.data):],self.tail)

    def status(self):
        return (self.media/'SA02M-STATUS.TXT').read_text()

    def prepare_full_disk(self, size=8 * 1024**2, *, image_size=None, renderer='render_full_receiver'):
        # Sparse input for the production-size preflight. Only the small model
        # runs the checksum and write phases. A canary guards the next byte.
        if image_size is None:
            image_size = size
        if image_size == FULL_BYTES:
            with self.image.open('wb') as image:
                image.truncate(image_size)
        else:
            self.data = b'A' * (image_size // 2) + b'B' * (image_size // 2)
            self.target.write_bytes(b'.' * image_size + self.tail)
            self.image.write_bytes(self.data)
            self.fields[2] = digest(self.data)
        self.fields[1] = str(image_size)
        (self.sys/'size').write_text(str(size // 512) + '\n')
        (self.sys/'queue').mkdir()
        (self.sys/'queue/logical_block_size').write_text('512\n')
        render = runpy.run_path(str(ROOT/'tools/imaging/assemble-sealed-fel.py'))[renderer]
        pin = digest((' '.join(self.fields)+'\n').encode())
        self.program.write_bytes(render(self.program.read_bytes(), pin, size))

    def prepare_single_pass(self, size=8 * 1024**2):
        self.prepare_full_disk(size, renderer='render_single_pass_receiver')
        self.stub('dd', """
case "$1" in
  of="$FIXTURE/target")
    test "$(readlink /proc/self/fd/0)" = "$FIXTURE/media/sdcard.img"
    echo write >> "$FIXTURE/transfers"
    case "$FAULT" in
      short) truncate -s 4194816 "$FIXTURE/media/sdcard.img";;
      io-error) exit 1;;
    esac;;
  if=*) exit 2;;
esac
exec /usr/bin/dd "$@"
""")
        self.stub('sha256sum', """
case "$(readlink /proc/self/fd/0)" in
  "$FIXTURE/media/SEALED-FEL"|"$FIXTURE/media/boot.scr") exec /usr/bin/sha256sum "$@";;
  *) exit 2;;
esac
""")
        self.stub('sync', """
test "$FAULT" != flush-error
if [ -f "$FIXTURE/synced" ]; then
    test "$FAULT" != final-error
    touch "$FIXTURE/final-sync"
else
    touch "$FIXTURE/synced"
fi
""")

    def test_single_pass_copies_once_and_requests_normal_reboot(self):
        self.prepare_single_pass()
        (self.root/'gadget').mkdir()
        self.run_receiver()
        self.assertTrue((self.root/'removed').exists())
        self.assertEqual((self.root/'transfers').read_text(), 'write\n')
        self.assertEqual(self.target.read_bytes(), self.data+self.tail)
        self.assertEqual([line.split(':')[0] for line in self.status().splitlines()[1:]],
                         ['START', 'RELEASE', 'WRITE', 'WRITTEN', 'REBOOT'])

    def test_single_pass_short_successful_dd_cannot_reboot(self):
        self.prepare_single_pass()
        self.run_receiver('short', 'incomplete image transfer')
        self.assertTrue((self.root/'lock').is_dir())
        self.assertIn('FAILED: incomplete image transfer', self.status())
        self.assertNotIn('WRITTEN:', self.status())
        self.assertEqual(self.target.read_bytes()[:4194816], self.data[:4194816])

    def test_single_pass_transfer_error_cannot_reboot(self):
        self.prepare_single_pass()
        self.run_receiver('io-error', 'write failed')
        self.assertIn('FAILED: write failed', self.status())

    def test_single_pass_failed_flush_cannot_reboot(self):
        self.prepare_single_pass()
        self.run_receiver('flush-error', 'sync failed')
        self.assertNotIn('WRITTEN:', self.status())

    def test_single_pass_failed_final_flush_cannot_reboot(self):
        self.prepare_single_pass()
        self.run_receiver('final-error', 'final sync failed')
        self.assertIn('FAILED: final sync failed', self.status())

    def test_single_pass_wrong_capacity_cannot_write(self):
        self.prepare_single_pass()
        (self.sys/'size').write_text('16383\n')
        before = self.target.read_bytes()
        self.run_receiver(reason='eMMC capacity mismatch')
        self.assertEqual(self.target.read_bytes(), before)
        self.assertNotIn('WRITE:', self.status())

    def test_single_pass_export_busy_cannot_write(self):
        self.prepare_single_pass()
        (self.root/'gadget').mkdir()
        self.run_receiver('busy', 'USB mass storage is still exporting eMMC')
        self.assertFalse((self.root/'transfers').exists())

    def test_full_production_geometry_reaches_boot_check_without_writing(self):
        self.prepare_full_disk(FULL_BYTES)
        self.assertEqual((self.sys/'size').read_text(), '15269888\n')
        before = self.target.read_bytes()
        (self.media/'boot.scr').write_bytes(b'wrong')
        self.run_receiver(reason='source boot script mismatch')
        self.assertEqual(self.target.read_bytes(), before)
        self.assertNotIn('WRITE:', self.status())

    def test_full_write_and_readback_end_exactly_at_disk_boundary(self):
        self.prepare_full_disk()
        self.run_receiver('append')
        self.assertEqual(self.target.read_bytes(), self.data + self.tail)
        self.assertIn('VERIFIED: %d %s' % (len(self.data), digest(self.data)), self.status())
        self.assertIn('REBOOT: requesting normal shutdown through FEL init', self.status())
        self.assertFalse((self.root/'unexpected-remount').exists())

    def test_full_receiver_rejects_both_smaller_and_larger_targets(self):
        self.prepare_full_disk()
        before = self.target.read_bytes()
        for delta in (-1, 1):
            with self.subTest(delta=delta):
                (self.sys/'size').write_text(str(len(self.data) // 512 + delta) + '\n')
                self.run_receiver(reason='eMMC capacity mismatch')
                self.assertNotIn('WRITE:', self.status())
                self.assertEqual(self.target.read_bytes(), before)

    def test_full_receipt_size_must_match_rendered_size(self):
        self.prepare_full_disk(image_size=4 * 1024**2)
        before = self.target.read_bytes()
        self.run_receiver(reason='full image size mismatch')
        self.assertEqual(self.target.read_bytes(), before)

    def test_full_sector_size_must_be_present_and_512(self):
        self.prepare_full_disk()
        before = self.target.read_bytes()
        sector = self.sys/'queue/logical_block_size'
        sector.write_text('4096\n')
        self.run_receiver(reason='eMMC logical sector mismatch')
        sector.unlink()
        self.run_receiver(reason='eMMC logical sector mismatch')
        self.assertNotIn('WRITE:', self.status())
        self.assertEqual(self.target.read_bytes(), before)

    def test_full_geometry_is_rechecked_after_source_hash(self):
        self.prepare_full_disk()
        before = self.target.read_bytes()
        self.stub('sha256sum', """
if [ "$(readlink /proc/self/fd/0)" = "$FIXTURE/media/sdcard.img" ]; then
    echo 4096 > "$FIXTURE/sys/queue/logical_block_size"
fi
exec /usr/bin/sha256sum "$@"
""")
        self.run_receiver(reason='eMMC logical sector mismatch')
        self.assertIn('CHECK:', self.status())
        self.assertNotIn('WRITE:', self.status())
        self.assertEqual(self.target.read_bytes(), before)

    def test_full_readback_failure_prevents_reboot(self):
        self.prepare_full_disk()
        self.run_receiver('corrupt', 'readback checksum mismatch')
        self.assertIn('FAILED: eMMC readback checksum mismatch', self.status())
        self.assertNotIn('VERIFIED:', self.status())

    def test_stage_log_and_normal_reboot_after_sync(self):
        self.run_receiver()
        labels = [line.split(':')[0] for line in self.status().splitlines()[1:]]
        self.assertEqual(labels,['START','RELEASE','CHECK','WRITE','READBACK',
                                 'PARTITIONS','VERIFIED','REBOOT'])
        self.assertIn('VERIFIED: %d %s' % (len(self.data),digest(self.data)),self.status())
        self.assertIn(' /mnt rw ',self.table.read_text())

    def test_old_status_is_preserved_across_preflight_attempts(self):
        self.fields[2] = digest(b'bad')
        self.run_receiver(reason='source checksum mismatch')
        prior = self.status()
        self.assertIn('STOP: source checksum mismatch',prior)
        self.assertNotIn('WRITE:',prior)
        self.fields[2] = digest(self.data)
        self.run_receiver()
        self.assertTrue(self.status().startswith(prior))
        self.assertEqual(self.status().count('START:'),2)

    def test_missing_emmc_is_not_written_or_mistaken_for_readback(self):
        (self.sys/'size').unlink()
        before = self.target.read_bytes()
        self.run_receiver(reason='eMMC detection timeout')
        self.assertIn('STOP: eMMC detection timeout',self.status())
        self.assertEqual(self.target.read_bytes(),before)

    def test_delayed_emmc(self):
        (self.sys/'size').rename(self.sys/'size.delayed')
        self.run_receiver('emmc-delayed')
        self.assertEqual(self.target.read_bytes(), self.data+self.tail)

    def test_unrelated_status_file_never_overwritten(self):
        p = self.media/'SA02M-STATUS.TXT'
        p.write_bytes(b'do not overwrite')
        before = self.target.read_bytes()
        self.run_receiver(reason='unexpected or oversized status file')
        self.assertEqual(p.read_bytes(),b'do not overwrite')
        self.assertEqual(self.target.read_bytes(),before)

    def test_unwritable_log_fails_before_writing_emmc(self):
        before = self.target.read_bytes()
        self.run_receiver('deny-status','cannot persist USB status')
        self.assertEqual(self.target.read_bytes(),before)

    def test_readonly_usb_rejected(self):
        self.table.write_text(self.table.read_text().replace(' /mnt rw ',' /mnt ro '))
        before = self.target.read_bytes()
        self.run_receiver(reason='unexpected recovery root')
        self.assertEqual(self.target.read_bytes(),before)
        self.assertFalse((self.media/'SA02M-STATUS.TXT').exists())

    def test_delayed_ums_release(self):
        (self.root/'gadget').mkdir()
        self.run_receiver('transient-ums')
        self.assertTrue((self.root/'attempted').exists())
        self.assertTrue((self.root/'removed').exists())

    def test_init_owns_usb_shutdown(self):
        self.run_receiver()
        self.assertFalse((self.root/'unexpected-remount').exists())
        self.assertTrue((self.root/'final-sync').is_file())
        self.assertIn('REBOOT: requesting normal shutdown through FEL init', self.status())

    def test_rejected_reboot_is_logged_and_never_rewrites(self):
        self.run_receiver('denied-reboot', 'verified image but reboot request failed')
        self.assertIn('FAILED: verified image but reboot request failed', self.status())
        self.assertTrue((self.root/'lock').is_dir())

    def test_failed_readback_has_no_success_record(self):
        self.run_receiver('corrupt','readback checksum mismatch')
        self.assertIn('FAILED: eMMC readback checksum mismatch',self.status())
        self.assertNotIn('VERIFIED:',self.status())

    def test_exact_write_with_append_after_hash(self):
        self.run_receiver('append')
        self.assertEqual(self.target.read_bytes(),self.data+self.tail)

    def test_short_startup_finishes_during_first_log_fsync(self):
        (self.init/'rcS').touch()
        self.task(2, b'/bin/sh\0/etc/init.d/rcS\0')
        self.run_receiver('fast-startup')
        self.assertFalse((self.proc/'2/cmdline').exists())
        self.assertEqual(self.target.read_bytes(), self.data+self.tail)

    def test_failed_final_sync_does_not_claim_a_reset(self):
        self.run_receiver('failed-final-sync', 'final sync failed')
        self.assertIn('FAILED: final sync failed', self.status())
        self.assertTrue((self.root/'lock').is_dir())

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

    def test_replaced_mount_with_same_device_name(self):
        before = self.target.read_bytes()
        self.run_receiver('swapped', 'target became busy')
        self.assertEqual(self.target.read_bytes(), before)

    def test_receipt_is_bound_before_write(self):
        render = runpy.run_path(str(ROOT/'tools/imaging/assemble-sealed-fel.py'))['render_receiver']
        pin = digest((' '.join(self.fields)+'\n').encode())
        self.program.write_bytes(render(self.program.read_bytes(), pin))
        self.fields[4] = digest(b'other')
        before = self.target.read_bytes()
        self.run_receiver(reason='sealed receipt checksum mismatch')
        self.assertEqual(self.target.read_bytes(), before)

    def test_symlink_boot_script_blocked(self):
        before = self.target.read_bytes()
        boot = self.media/'boot.scr'
        boot.rename(self.root/'outside')
        boot.symlink_to(self.root/'outside')
        self.run_receiver(reason='source boot script mismatch')
        self.assertEqual(self.target.read_bytes(), before)

    def test_log_loss_during_readback_keeps_checks_and_lock(self):
        self.run_receiver('late-log-failure')
        self.assertTrue((self.root/'reboot').is_file())
        self.assertTrue((self.root/'readback').is_file())
        self.assertTrue((self.root/'lock').is_dir())
        self.assertEqual(self.target.read_bytes(), self.data+self.tail)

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
