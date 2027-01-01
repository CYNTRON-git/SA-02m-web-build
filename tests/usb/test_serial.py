"""Local USB protocol tests. No real USB port or sshd needed."""
from pathlib import Path
import os
import pty
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'opt/sa02m-usb'))
import sa02m_usb as usb


class Framing(unittest.TestCase):
    def test_every_boundary(self):
        name = b'abcdef0123456789'
        binary = bytes(range(256))*12
        msg = b'bad\n' + usb.frame(name,b'S') + usb.frame(name,b'D',binary) + usb.frame(name,b'F')
        for step in (1,2,13,32,257,8192):
            stream = usb.Frames()
            actions = [item for i in range(0,len(msg),step) for item in stream.feed(msg[i:i+step])]
            self.assertEqual(actions, [(name,b'S',b''),(name,b'D',binary),(name,b'F',b'')])

    def test_resync(self):
        parser = usb.Frames()
        name = b'0123456789abcdef'
        for block in [b'x'*10000, b'\n',usb.HEADER+name+b'D!!\n',usb.HEADER+name+b'Sxxx\n',
                      usb.frame(b'Z'*16,b'S'),usb.frame(name,b'D',b'x'*4000)]:
            self.assertEqual(list(parser.feed(block)),[])
            self.assertLessEqual(len(parser.pending),usb.LIMIT)
        self.assertEqual(list(parser.feed(usb.frame(name,b'A'))),[(name,b'A',b'')])

    def test_raw_port(self):
        m,s = pty.openpty()
        try:
            with usb.serial_port(os.ttyname(s)) as fd:
                data = bytes(range(256))
                usb.write_all(fd, data)
                self.assertEqual(os.read(m,1024),data)
        finally:
            os.close(m)
            os.close(s)

    def test_preserve_policy(self):
        self.assertEqual(usb.SSH[:2],['/usr/sbin/sshd','-i'])
        for key in ['PasswordAuthentication=no','KbdInteractiveAuthentication=no',
                    'HostbasedAuthentication=no','GSSAPIAuthentication=no','DisableForwarding=yes']:
            self.assertIn(key,usb.SSH)
        for arg in usb.SSH:
            self.assertNotIn(arg.split('=')[0],('PermitRootLogin','PubkeyAuthentication','AuthenticationMethods','AuthorizedKeysFile'))

    def test_no_port_guess(self):
        with patch.object(usb.glob, 'glob', side_effect=[[],['/dev/ttyACM0']]), patch.object(sys,'argv',['usb']), \
                patch.object(usb.os,'execvp') as launch, patch('sys.stderr'):
            with self.assertRaises(SystemExit):
                usb.main()
            launch.assert_not_called()

    def test_open_ssh(self):
        with patch.object(sys,'argv',['usb','--port','/dev/ttyACM0','--alias','192.168.1.135','web']), \
                patch.object(usb.os,'execvp') as launch:
            usb.main()
            exe,args = launch.call_args.args
            self.assertEqual(exe,'ssh')
            self.assertIn('StrictHostKeyChecking=ask',args)
            self.assertIn('ControlPath=none',args)
            self.assertEqual(args[-3:],['192.168.1.135','/usr/local/sbin/sa02m-recovery','web'])
            self.assertIn('-t',args)
