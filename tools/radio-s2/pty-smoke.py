"""Disposable Linux tty owner test. Never accepts a device pathname."""
import grp
import os
import pty
import pwd
import subprocess
import sys

master, slave = pty.openpty()
tty = os.ttyname(slave)
assert tty.startswith("/dev/pts/")
gid = grp.getgrnam("dialout").gr_gid
run = pwd.getpwnam("builder")
os.fchown(slave, pwd.getpwnam("nobody").pw_uid, gid)
os.fchmod(slave, 0o660)
js = """
const api = require('@serialport/bindings-cpp').autoDetect();
(async () => {
    const port = await api.open({path:process.argv[1],baudRate:115200,lock:true});
    await port.write(Buffer.from('SA02M-PTY'));
    await port.close();
    console.log('open');
})().catch(e=>{console.error(e.message);process.exit(1);});
"""
try:
    def check(groups):
        return subprocess.run([*sys.argv[1:], "-e", js, tty], timeout=20, capture_output=True,
                              user=run.pw_uid, group=run.pw_gid, extra_groups=groups, text=True)

    denied = check([])
    assert denied.returncode and "permission denied" in denied.stderr.lower(), denied
    allowed = check([gid])
    assert not allowed.returncode and "open" in allowed.stdout, allowed
    assert os.read(master, 16) == b"SA02M-PTY"
    print("PASS Linux PTY 0660: service denied without dialout, opened 115200, data and close with dialout")
finally:
    os.close(master)
    os.close(slave)
