#!/usr/bin/env python3
"""Synthetic MPLC observations only. No license service, hardware or stock calls."""
from contextlib import redirect_stdout, redirect_stderr
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "usr/local/sbin/sa02m-mplc-identity.py"
SPEC = importlib.util.spec_from_file_location("identity", SRC)
identity = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(identity)
mac = "02:11:22:33:44:ff"
mac1 = "02:11:22:33:45:00"
number = 90713
key = b"synthetic-fixture-do-not-publish"
lic = dict(activated=True, lic_number=number, points=500, clients=2)
demo = dict(activated=False)
board = dict(sid="11223344"*4, cid="aa55bb33"*4, serial_number="test-sn",
             device_id="test-dt", profile="sa02m-1eth", eth0=mac, eth1=mac1, ifindex=8)


def card(payload=key):
    return dict(mac=mac, serial_number=board["serial_number"], device_id=board["device_id"],
                db_type="external", points=500, clients=2, service_license_number="00090713",
                license_number="00090333", key_size=len(payload),
                key_sha256=identity.sha(payload) if payload else None)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o600)


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.path = self.d/"snapshot"
        for field, fname in (("MAC_CONF","mac"), ("STATUS","license.json"), ("READY","ready")):
            self.stub(field, self.d/fname)
        self.stub("hardware", return_value=board)
        self.stub("runtime", return_value=(time.monotonic_ns()-2_000_000_000, 31))
        self.stub("read_key", return_value=key)
        self.stub("key_path", return_value=self.d/"configured.key")
        write(self.d/"configured.key", key)
        write(identity.STATUS, identity.encode(lic))
        write(identity.READY, f'8 {mac}\n'.encode())

    def stub(self, name, *args, **kwargs):
        p = patch.object(identity, name, *args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def capture(self, c=None):
        return identity.capture(self.path,identity.DEFAULT,c)

    def verify(self):
        return identity.verify(self.path,identity.DEFAULT)

    def test_capture_and_verify_active_no_request(self):
        data = self.capture()
        self.assertEqual(data["mode"], "active")
        self.assertEqual(data["serial_number"],"test-sn")
        self.assertEqual(self.verify(), data)
        self.assertNotIn(key, (self.path/"identity.json").read_bytes())
        self.assertNotIn(key, identity.encode(identity.public(data)))
        self.assertEqual((self.path/"mplc.key").read_bytes(), key)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o700)
        for p in self.path.iterdir():
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        with self.assertRaises(ValueError):
            self.capture()

    def test_untrusted_license_fields(self):
        for bad in (b'{"activated":true,"activated":false}', b'x'*4101, b"false", identity.encode(dict(lic, clients=False)),
                    identity.encode(dict(lic, points=-1)),identity.encode(dict(lic, lic_number=0)),
                    identity.encode(dict(lic, activated=False)),identity.encode(dict(lic, activated=1))):
            with self.subTest(bad=bad[:10]), self.assertRaises(ValueError):
                write(identity.STATUS,bad)
                self.capture()
            self.assertFalse(self.path.exists())

    def test_stale_status_future_and_service_change(self):
        for delta in (-100,90):
            when = time.time()+delta
            os.utime(identity.STATUS,(when,when))
            with self.assertRaisesRegex(ValueError,"stale"):
                self.capture()
        write(identity.STATUS, identity.encode(lic))
        identity.runtime.side_effect=[(1,40),(1,41)]
        with self.assertRaisesRegex(ValueError,"process"):
            self.capture()

    def test_missing_or_changed_key(self):
        identity.read_key.return_value=b""
        with self.assertRaises(ValueError):
            self.capture()
        identity.read_key.side_effect=[key,b"other data"]
        with self.assertRaises(ValueError):
            self.capture()

    def test_pending_with_and_without_local_file(self):
        write(identity.STATUS,identity.encode(demo))
        with self.assertRaises(ValueError):
            self.capture()
        data=self.capture(card())
        self.assertEqual(data["mode"],"pending")
        self.assertEqual(self.verify()["mode"],"pending")
        write(identity.STATUS,identity.encode(lic))
        self.assertEqual(self.verify()["mode"],"active")
        self.path=self.d/"waiting"
        identity.read_key.return_value=b""
        write(identity.STATUS,identity.encode(demo))
        self.assertEqual(self.capture(card(b""))["key_size"],0)
        self.assertFalse((self.path/"mplc.key").exists())
        self.assertEqual(self.verify()["mode"],"pending")
        identity.read_key.return_value=key
        write(identity.STATUS,identity.encode(lic))
        self.assertEqual(self.verify()["mode"],"active")

    def test_no_card_on_unbound_device(self):
        identity.read_key.return_value=b""
        write(identity.STATUS,identity.encode(demo))
        with self.assertRaisesRegex(ValueError,"registered MAC"):
            self.capture()
        primary=identity.sid_mac(board["sid"])
        identity.hardware.return_value=dict(board,eth0=primary,eth1=None)
        write(identity.READY, f"8 {primary}\n".encode())
        self.assertEqual(self.capture()["mode"],"new")
        self.assertEqual(self.verify()["mode"],"new")
        identity.hardware.return_value=dict(board,eth0=primary,eth1=identity.successor(primary))
        self.assertEqual(self.verify()["mode"],"new")
        self.path=self.d/"repeat"
        write(identity.MAC_CONF, f"SA02M_MAC_ETH0={primary}\n".encode())
        with self.assertRaisesRegex(ValueError,"existing MAC"):
            self.capture()

    def test_issued_for_sid_and_distinct_stock_number(self):
        primary=identity.sid_mac(board["sid"])
        identity.hardware.return_value=dict(board,eth0=primary,eth1=None)
        write(identity.READY, f"8 {primary}\n".encode())
        data=self.capture(dict(card(),mac=primary))
        self.assertEqual(data["license"]["lic_number"],number)
        self.assertEqual(identity.public(self.verify())["stock_number"],"00090333")

    def test_wrong_issuance_card(self):
        for field,val in dict(device_id="other",serial_number="other",service_license_number="00090333",
                              points=5,clients=9,key_sha256="b"*64,key_size=1,
                              db_type="unknown",key_value="never read").items():
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.capture(dict(card(),**{field:val}))
        with self.assertRaisesRegex(ValueError,mac+".*"+mac1):
            self.capture(dict(card(),mac=mac1))
        self.assertFalse(self.path.exists())

    def test_wrong_board_or_ports(self):
        self.capture()
        for name,bad in dict(cid="11"*16,sid="22"*16,device_id="other",serial_number="new",
                             profile="sa02m-2eth",eth0="02:10:00:01:00:01",eth1=None,ifindex=9).items():
            identity.hardware.return_value=dict(board,**{name:bad})
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.verify()

    def test_wrong_license_after_restart(self):
        self.capture()
        for field in identity.FIELDS:
            write(identity.STATUS,identity.encode(dict(lic,**{field:987})))
            with self.assertRaisesRegex(ValueError,field):
                self.verify()
        write(identity.STATUS,identity.encode(lic))
        identity.read_key.return_value=b"other"
        with self.assertRaisesRegex(ValueError,"file mismatch"):
            self.verify()
        self.assertEqual((self.path/"mplc.key").read_bytes(),key)

    def test_snapshot_tampering(self):
        self.capture()
        for name in ("identity.json","mplc.key","SHA256SUMS"):
            p=self.path/name
            contents=p.read_bytes()
            p.write_bytes(contents+b" ")
            with self.assertRaises(ValueError):
                identity.load_snapshot(self.path)
            p.write_bytes(contents)
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                identity.load_snapshot(self.path)
            p.chmod(0o600)
        (self.path/"mplc.key").unlink()
        (self.path/"mplc.key").symlink_to(self.d/"configured.key")
        with self.assertRaises(ValueError):
            identity.load_snapshot(self.path)

    def test_strict_schema_after_rehash(self):
        record=self.capture()
        for bad in (dict(record,schema=True),dict(record,mode="new"),dict(record,cid="00"*16),
                    dict(record,key_size=True),dict(record,profile="wrong"),dict(record,extra=1),
                    dict(record,serial_number=""),dict(record,device_id="\n"),dict(record,card=card(b""))):
            raw=identity.encode(bad)
            write(self.path/"identity.json",raw)
            write(self.path/"SHA256SUMS",identity.manifest(raw,key))
            with self.assertRaises(ValueError):
                identity.load_snapshot(self.path)

    def test_pin_prior_odd_mac_and_no_rewrite(self):
        write(identity.MAC_CONF,b'# provisioning\nSA02M_MAC_ETH0=""\nSA02M_MAC_ETH1=\n')
        self.assertTrue(identity.pin_active(identity.DEFAULT))
        self.assertEqual(identity.MAC_CONF.read_text(),f'SA02M_MAC_ETH0={mac}\n')
        inode=identity.MAC_CONF.stat().st_ino
        self.assertTrue(identity.pin_active(identity.DEFAULT))
        self.assertEqual(identity.MAC_CONF.stat().st_ino,inode)
        self.assertEqual((self.d/"configured.key").read_bytes(),key)

    def test_pin_fail_closed(self):
        for record in (b"SA02M_MAC_ETH0=$(touch /tmp/blocked)\n",b"#bad\x00\n",
                       f"SA02M_MAC_ETH0={mac1}\n".encode(),b"SA02M_MAC_ETH1=\nSA02M_MAC_ETH1=\n"):
            write(identity.MAC_CONF,record)
            with self.assertRaises(ValueError):
                identity.pin_active(identity.DEFAULT)
            self.assertEqual(identity.MAC_CONF.read_bytes(),record)
        identity.MAC_CONF.unlink()
        write(identity.STATUS,identity.encode(demo))
        with self.assertRaises(ValueError):
            identity.pin_active(identity.DEFAULT)
        self.assertFalse(identity.MAC_CONF.exists())
        identity.read_key.return_value=b""
        self.assertFalse(identity.pin_active(identity.DEFAULT))

    def test_terminal_redaction(self):
        self.capture(card())
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["tool","check","--snapshot",str(self.path)]),redirect_stdout(out),redirect_stderr(err):
            old=os.umask(0o077)
            try:self.assertEqual(identity.main(),0)
            finally:os.umask(old)
        self.assertNotIn(key.decode(),out.getvalue()+err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["db_type"],"external")
        self.assertNotIn("key_sha256",out.getvalue())


class Pure(unittest.TestCase):
    def test_invalid_addresses_and_carry(self):
        self.assertEqual(identity.successor(mac),mac1)
        for invalid in (None,"ff:ff:ff:ff:ff:ff","00:00:00:00:00:00","01:00:00:00:00:00",
                        "02:ff:ff:ff:ff:ff","02:04:05:07:08:0g"):
            with self.assertRaises(ValueError):identity.successor(invalid)

    def test_key_path(self):
        for name in ("../mplc.key","/tmp/path.key","/etc/mplc/passwd","/opt/mplc/../other.key","/opt/mplc/foo.key\n"):
            with self.assertRaises(ValueError):identity.key_path(name)
        self.assertEqual(identity.key_path("/var/lib/mplc/vendor.key"),Path("/var/lib/mplc/vendor.key"))

    def test_real_key_read_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp).resolve()
            real=Path
            def map_path(name):return d/str(name).lstrip("/")
            with patch.object(identity,"Path",new=map_path):
                name="/var/lib/mplc/vendor.key"
                f=map_path(name)
                write(f,key)
                self.assertEqual(identity.read_key(name),key)
                write(map_path(identity.DEFAULT),b"conflict")
                with self.assertRaisesRegex(ValueError,"conflicting"):identity.read_key(name)
                map_path(identity.DEFAULT).unlink()
                f.unlink()
                f.symlink_to(real(tmp)/"missing")
                with self.assertRaisesRegex(ValueError,"linked"):identity.read_key(name)

    def test_profile_after_reset_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp).resolve()
            hw=d/"etc/sa02m_hw_variant.conf"
            serial=d/"etc/sa02m_serial_profile.conf"
            with patch.object(identity,"Path",side_effect=lambda name:d/name.lstrip("/")):
                with self.assertRaises(FileNotFoundError):identity.board_profile()
                write(hw,b"SA02M_HW_VARIANT=sa02m-1eth\n")
                self.assertEqual(identity.board_profile(),"sa02m-1eth")
                write(serial,b"SA02M_SERIAL_PROFILE=sa02m-1eth\n")
                self.assertEqual(identity.board_profile(),"sa02m-1eth")
                for bad in (b"", b"SA02M_SERIAL_PROFILE=sa02m-2eth",b"SA02M_SERIAL_PROFILE=other"):
                    write(serial,bad)
                    with self.assertRaises(ValueError):identity.board_profile()
                serial.unlink()
                serial.symlink_to(d/"missing")
                with self.assertRaises(ValueError):identity.board_profile()
                serial.unlink()
                write(hw,b"SA02M_HW_VARIANT=unknown")
                with self.assertRaises(ValueError):identity.board_profile()

    def test_hardware_serial_and_sid(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp).resolve()
            files={"etc/sa02m_hw_variant.conf":b"SA02M_HW_VARIANT=sa02m-1eth\n",
                   "proc/cpuinfo":b"Serial : test1234\n",
                   "proc/device-tree/serial-number":b"dt-serial\0",
                   "sys/bus/nvmem/devices/sunxi-sid0/nvmem":bytes.fromhex(board["sid"])+bytes(16),
                   "sys/block/mmcblk2/device/cid":board["cid"].encode(),
                   "sys/class/net/eth0/address":mac.encode(),
                   "sys/class/net/eth0/ifindex":b"8"}
            for name,data in files.items(): write(d/name,data)
            with patch.object(identity,"Path",side_effect=lambda name:d/name.lstrip("/")):
                observed=identity.hardware()
                self.assertEqual(observed,dict(board,serial_number="test1234",device_id="dt-serial",eth1=None))
                write(d/"proc/cpuinfo",b"processor : 0\n")
                self.assertEqual(identity.hardware()["serial_number"],"dt-serial")
                write(d/"run/sa02m-cloud-status.json",b'{"serial":"different"}')
                with self.assertRaisesRegex(ValueError,"serial"):identity.hardware()

    def test_service_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp).resolve()
            (d/"proc/84").mkdir(parents=True)
            props="ActiveState=active\nMainPID=84\nExecMainStartTimestampMonotonic=42000\nType=forking\n"
            with patch.object(identity,"Path",side_effect=lambda name:d/name.lstrip("/")),patch.object(identity.subprocess,"check_output",return_value=props) as sc:
                self.assertEqual(identity.runtime(),(42000000,84))
                sc.return_value=props.replace("84","0")
                with self.assertRaises(ValueError):identity.runtime()
                sc.return_value=props.replace("active","inactive")
                with self.assertRaises(ValueError):identity.runtime()


if __name__=="__main__":
    unittest.main()
