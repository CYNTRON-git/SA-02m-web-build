"""Linux-only child launcher: tie this private broker's life to the bench process."""
import ctypes
import os
import signal
import sys

def main(args):
    parent, exe, config = int(args[0]), args[1], args[2]
    # PR_SET_PDEATHSIG. Popen has already dropped uid, gid and supplementary groups.
    if ctypes.CDLL(None,use_errno=True).prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
        return 2
    if os.getppid() != parent or not os.path.isabs(exe) or not os.path.isabs(config):
        return 2
    os.execv(exe, [exe,"-c",config])
    return 2

if __name__=="__main__":
    raise SystemExit(main(sys.argv[1:]))
