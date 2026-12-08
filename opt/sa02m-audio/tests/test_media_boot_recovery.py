"""Seasoned startup recovery with a read-only volume that later becomes writable.

Mount listings and EROFS are simulated; the production Store and daemon's
media path mutate only fixture files in the sandbox. No actual mount calls.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from sa02m_audio import constants as C, service, store
from . import POSIX, POSIX_REASON
from .fakes import Sandbox


@unittest.skipUnless(POSIX, POSIX_REASON)
class MediaBootRecovery(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.mount(self.sb.usb, options="ro,relatime")
        sb = self.sb
        self.d = service.Daemon(
            conf_path=sb.conf, media=sb.media, asound_dir=sb.asound,
            mounts_file=sb.mounts, root=sb.root, dev_of=sb.dev_of, mic_lock=sb.mic_lock,
            status_file=sb.status, events_file=sb.events, daemon_lock=sb.lock,
            check_dependencies=lambda: [],
        )
        self.d.events = service.EventLog(sb.events, self.d.clock)
        self.d.conf.storage = C.MEDIUM_USB
        real_unlink = store.unlink_quietly
        self.simulated_readonly = True

        def unlink(fd, name):
            if self.simulated_readonly and name.endswith(C.PART_SUFFIX):
                return False  # actual Store already maps failed EROFS unlink to False
            return real_unlink(fd, name)

        p = mock.patch.object(store, "unlink_quietly", side_effect=unlink)
        p.start()
        self.addCleanup(p.stop)

    def put_part(self, when):
        part = self.d.store.open_part(C.MEDIUM_USB, store.new_id(when))
        os.write(part.fd, b"recording fragment")
        os.close(part.fd)
        part.close()
        return Path(self.sb.tmp(C.MEDIUM_USB)) / part.name

    def remount_readwrite(self):
        self.simulated_readonly = False
        self.sb.mount(self.sb.usb, options="rw,relatime")

    def test_startup_readonly_to_rw_without_unmount_retries_interrupted_cleanup(self):
        orphan = self.put_part(1710000000)
        self.d.check_media(startup=True)
        self.assertEqual(self.d.verdicts[C.MEDIUM_USB].state, C.MEDIUM_READONLY)
        self.assertTrue(orphan.exists())
        self.remount_readwrite()
        self.d.check_media()
        self.assertEqual(self.d.verdicts[C.MEDIUM_USB].state, C.MEDIUM_OK)
        self.assertFalse(orphan.exists())
        self.assertEqual(self.d.last.get("last_status"), C.ST_INTERRUPTED)
        self.d.check_media()
        self.assertEqual([e["event"] for e in self.d.events.events].count("interrupted"), 1)

    def test_recovery_defers_if_a_capture_owns_this_medium(self):
        orphan = self.put_part(1710000000)
        self.d.check_media(startup=True)
        self.remount_readwrite()
        active = self.put_part(1710000010)
        self.d.capture = mock.Mock()
        self.d.capture_medium = C.MEDIUM_USB
        self.d.capture_dev = self.sb.FAKE_DEV
        self.d.check_media()
        self.assertTrue(orphan.exists())
        self.assertTrue(active.exists())
        active.unlink()  # fixture finalize, not production cleanup
        self.d.capture = None
        self.d.check_media()
        self.assertFalse(orphan.exists())
        self.assertEqual(self.d.last.get("last_status"), C.ST_INTERRUPTED)
