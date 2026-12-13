"""Unit tests: the cloud-unlink binding reset — and, above all, its inverse.

The dangerous direction here is NOT "the wipe did not happen"; it is "the wipe
happened when it must not have". The office link flaps roughly 33 times per
14 h, so the fleet meets refusals constantly and a wipe-on-refusal defect would
brick working boards. N1-N6 below are therefore assertions about ABSENCE of
change, and they outnumber the positive ones on purpose.

Since 1.0.6.32 the behaviour under test lives in the SHARED binding-reset core
(`sa02m_alice/common/binding_core.py`, byte-identical to the cloud agent's
authoritative copy) driven through THIS door's descriptor
(`sa02m_alice/common/binding_sources.py`). So the assertions below hold the
core to the Alice door's contract, and the cloud agent's own suite holds it to
the other door's — a fail-open edit inside the core fails on both at once.

Path idiom is test_cert_status.py's: the modules already hold `C`, so the temp
etc/var/status homes are patched onto the constants module. Unlike that file
this one restores the originals, so ordering between suites cannot leak.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error

NL = chr(10)


class _BudgetExhausted(BaseException):
    """The suite's escape hatch when the code under test will not terminate.

    Deliberately NOT an `Exception` subclass: `run()`'s outer loop carries a
    broad `except Exception`, which would swallow this and hand the hang
    straight back.

    Why raising and not `_stop.set()`: setting the stop flag asks the code
    under test to COOPERATE, and a mutation that breaks exactly that
    cooperation makes the whole suite hang with no named failure. Every budget
    in this file therefore ends in a raise.

    That is only HALF the problem. A budget must also be REACHABLE: a budget
    hanging off `_stop.wait` and the clock is stepped around by a mutation that
    produces a hot loop touching neither. `_BindingBase.cert_ceiling` is the
    reachability half — see it for which call every loop must make.

    A test that passes - or fails - by timing out is not a test.
    """


def _budget(limit, what):
    """(counter, tick) - a call counter whose EXHAUSTION RAISES.

    `tick()` returns the current count so a caller can also drive the
    legitimate termination path (a real stop signal arriving) on the way.
    """
    counter = {"n": 0}

    def tick():
        counter["n"] += 1
        if counter["n"] > limit:
            raise _BudgetExhausted(
                "%s did not terminate within %d iterations" % (what, limit)
            )
        return counter["n"]

    return counter, tick


from unittest import mock  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sa02m_alice.client import main as client_main  # noqa: E402
from sa02m_alice.client import sio_connection  # noqa: E402
from sa02m_alice.client.sio_handlers import SioHandlers  # noqa: E402
from sa02m_alice.common import binding_core  # noqa: E402
from sa02m_alice.common import binding_sources  # noqa: E402
from sa02m_alice.common import config_store  # noqa: E402
from sa02m_alice.common import constants as C  # noqa: E402
from sa02m_alice.config import api  # noqa: E402

PROBE_UP = {"ok": True, "available": True, "url": "https://alice.cyntron.ru/v1.0/ping", "http_status": 200}
PROBE_DOWN = {"ok": True, "available": False, "error": "gateway_unreachable", "message": "down"}

_PATCHED = (
    "ETC_DIR", "CLIENT_CONF", "DEVICES_CONF", "SERVER_CONF", "VAR_DIR",
    "CERT_FILE", "KEY_FILE", "CA_FILE", "PENDING_CLAIM_FILE", "STATUS_FILE",
)

CLIENT_CONF_SEED = (
    "[client]\n"
    "client_enabled = true\n"
    "log_level = DEBUG\n"
    "mqtt_host = 10.1.2.3\n"
    "mqtt_port = 1884\n"
)
DEVICES_CONF_SEED = (
    '{"rooms": [{"id": "r1", "name": "\\u0426\\u0435\\u0445"}],\n'
    ' "devices": [{"id": "d1", "name": "\\u041f\\u0438\\u0449\\u0430\\u043b\\u043a\\u0430"}]}\n'
)
SERVER_CONF_SEED = (
    "[gateway]\n"
    "http_url = https://alice.cyntron.ru\n"
    "wss_url = wss://alice.cyntron.ru/controller/socket.io\n"
)


class _BindingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        saved = {name: getattr(C, name) for name in _PATCHED}
        self.addCleanup(lambda: [setattr(C, k, v) for k, v in saved.items()])

        self.etc = os.path.join(self.tmp.name, "etc")
        self.var = os.path.join(self.tmp.name, "var")
        os.makedirs(self.etc)
        os.makedirs(self.var)
        C.ETC_DIR = self.etc
        C.CLIENT_CONF = os.path.join(self.etc, "sa02m-alice-client.conf")
        C.DEVICES_CONF = os.path.join(self.etc, "sa02m-alice-devices.conf")
        C.SERVER_CONF = os.path.join(self.etc, "sa02m-alice-server.conf")
        C.VAR_DIR = self.var
        C.CERT_FILE = os.path.join(self.var, "device.crt.pem")
        C.KEY_FILE = os.path.join(self.var, "device.key.pem")
        C.CA_FILE = os.path.join(self.var, "ca.crt.pem")
        C.PENDING_CLAIM_FILE = os.path.join(self.var, "pending_claim.json")
        self.status_path = os.path.join(self.tmp.name, "run", "status.json")
        C.STATUS_FILE = self.status_path

        self.write(C.CLIENT_CONF, CLIENT_CONF_SEED)
        self.write(C.DEVICES_CONF, DEVICES_CONF_SEED)
        self.write(C.SERVER_CONF, SERVER_CONF_SEED)

        # The unlinked flag, the counter and the pending-wipe record are
        # process-global by design (one client process per board); tests must
        # not inherit them from each other.
        self.reset_globals()
        self.addCleanup(self.reset_globals)

    @staticmethod
    def reset_globals():
        client_main._unlinked.clear()
        client_main._stop.clear()
        binding_core.PENDING_STAND_DOWN.update({"cls": "", "reason": ""})

    # -- harness ---------------------------------------------------------
    def cert_ceiling(self, limit=400):
        """A RAISING ceiling on the one call every loop here must make.

        `cert_paths_present()` is reached on every iteration of the outer
        reconnect loop (through `_reconcile_unlink_state` and the
        `_should_wait_for_cert` argument) and on every iteration of
        `_await_cert`. So a ceiling here cannot be stepped around by a mutation
        that produces a hot loop touching neither `_stop.wait` nor the clock.

        The inner watchdog loop is the one loop that never asks about
        certificates; the `_Clock` tick budget covers that one instead. Between
        them every loop in `client/main.py` has a reachable ceiling.
        """
        real = client_main.cert_paths_present
        _counter, tick = _budget(limit, "the outer loop / no-certificate wait")

        def probe():
            tick()
            return real()

        patcher = mock.patch.object(
            client_main, "cert_paths_present", side_effect=probe
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def nonblocking_stop_wait(self):
        """`_stop.wait` must never really sleep in a test.

        Without this a ceiling still terminates, but at 60 s of real wall per
        iteration - which is a hang by any measure the Operator cares about.
        """
        patcher = mock.patch.object(client_main._stop, "wait", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def write(path, text):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    @staticmethod
    def read(path):
        with io.open(path, "rb") as fh:
            return fh.read()

    @staticmethod
    def spec(write_status=None):
        return binding_sources.yandex_source(write_status)

    def reset(self, reason=None, write_status=None):
        """The whole routine, exactly as both doors run it."""
        return binding_core.stand_down(
            self.spec(write_status),
            C.REFUSAL_CLASS_UNLINKED,
            C.UNLINK_REFUSAL if reason is None else reason,
        )

    @staticmethod
    def wipe():
        """The wipe alone, for the assertions about WHAT it touches."""
        return binding_core.wipe_binding(binding_sources.binding_files)

    @staticmethod
    def marker():
        return config_store.unlink_marker()

    def use_ws_gateway(self):
        """A lab ws:// gateway: needs_cert is False on this transport."""
        self.write(
            C.SERVER_CONF,
            "[gateway]" + NL + "http_url = http://127.0.0.1:8899" + NL
            + "wss_url = ws://127.0.0.1:8899/controller/socket.io" + NL,
        )

    def seed_binding(self):
        """A fully bound board, including an atomic-write sidecar."""
        self.write(C.CERT_FILE, "-----BEGIN CERT-----\n")
        self.write(C.KEY_FILE, "-----BEGIN KEY-----\n")
        self.write(C.CA_FILE, "-----BEGIN CA-----\n")
        self.write(C.PENDING_CLAIM_FILE, '{"claim_token": "tok", "controller_sn": "SN1"}\n')
        # The private key one character off any literal list — a crash between
        # the write and the os.replace strands exactly this.
        self.write(C.KEY_FILE + ".tmp", "-----BEGIN STRANDED KEY-----\n")

    def binding_present(self):
        return sorted(
            os.path.basename(p)
            for p in [C.CERT_FILE, C.KEY_FILE, C.CA_FILE, C.PENDING_CLAIM_FILE,
                      C.KEY_FILE + ".tmp"]
            if os.path.exists(p)
        )

    def status(self):
        with io.open(self.status_path, encoding="utf-8") as fh:
            return json.load(fh)


# =====================================================================
# Positive: the wipe itself
# =====================================================================
class TestResetCloudBinding(_BindingBase):
    def test_removes_every_binding_file_and_its_sidecar(self):
        self.seed_binding()
        summary = self.wipe()
        self.assertEqual(self.binding_present(), [])
        self.assertEqual(
            sorted(summary["removed"]),
            ["ca.crt.pem", "device.crt.pem", "device.key.pem", "device.key.pem.tmp",
             "pending_claim.json"],
        )
        self.assertEqual(summary["absent"], [])

    def test_ca_is_deleted_here_although_the_image_reset_keeps_it(self):
        """The two clear-lists differ on purpose (contract §3).

        The client never LOADS ca.crt.pem — build_ssl_context takes a cafile
        and discards it — and both start_link and complete_link re-deliver it,
        so removing it here costs nothing and leaves no stale identity behind.
        """
        self.seed_binding()
        self.reset()
        self.assertFalse(os.path.exists(C.CA_FILE))

    def test_absent_files_are_reported_not_hidden(self):
        self.write(C.CERT_FILE, "c")
        summary = self.wipe()
        self.assertEqual(summary["removed"], ["device.crt.pem"])
        self.assertEqual(
            sorted(summary["absent"]),
            ["ca.crt.pem", "device.key.pem", "pending_claim.json"],
        )

    def test_writes_the_durable_marker_into_client_conf(self):
        self.seed_binding()
        self.assertEqual(self.reset(), "repair")
        stamp, cls, reason = self.marker()
        self.assertTrue(stamp.endswith("Z"), stamp)
        self.assertEqual(cls, C.REFUSAL_CLASS_UNLINKED)
        self.assertEqual(reason, C.UNLINK_REFUSAL)
        text = self.read(C.CLIENT_CONF).decode("utf-8")
        for key in C.UNLINK_MARKER_KEYS:
            self.assertIn(key, text)

    def test_the_marker_is_the_same_three_keys_the_cloud_door_writes(self):
        """One vocabulary, two INIs: the cloud agent writes `unlinked_at` /
        `unlinked_reason` / `unlinked_reason_text` into agent.conf and this door
        writes the same three into the client INI, so the restore-after-reboot
        rule is written once in the core rather than twice."""
        self.assertEqual(
            C.UNLINK_MARKER_KEYS,
            ("unlinked_at", "unlinked_reason", "unlinked_reason_text"),
        )

    def test_marker_never_lands_in_the_identity_dir(self):
        """A marker file under VAR_DIR would abort the factory-image build:
        patch-firstboot-image.sh accepts nothing there but ca.crt.pem."""
        self.seed_binding()
        self.reset()
        self.assertEqual(sorted(os.listdir(self.var)), [])

    def test_var_dir_itself_survives(self):
        """tmpfiles.d owns the directory — no recursive delete anywhere."""
        self.seed_binding()
        self.reset()
        self.assertTrue(os.path.isdir(self.var))

    def test_sidecar_glob_cannot_reach_the_gateway_ca(self):
        self.seed_binding()
        sidecars = binding_sources._sidecars()
        self.assertEqual([os.path.basename(p) for p in sidecars], ["device.key.pem.tmp"])
        self.assertNotIn(C.CA_FILE, sidecars)

    def test_the_stand_down_status_carries_the_shared_vocabulary(self):
        self.seed_binding()
        written = []
        self.reset(write_status=lambda state, **kw: written.append((state, kw)))
        state, kw = written[-1]
        self.assertEqual(state, C.STATE_UNLINKED)
        self.assertEqual(kw["reason_class"], C.REFUSAL_CLASS_UNLINKED)
        self.assertEqual(kw["reason"], C.UNLINK_REFUSAL)
        self.assertEqual(kw["unlinked_at"], self.marker()[0])


# =====================================================================
# The threshold: a VERDICT, not evidence — the parameter that is not shared
# =====================================================================
class TestVerdictThreshold(_BindingBase):
    """The number differs from the cloud door's THREE on purpose.

    This door receives one delivered verdict on a verified mTLS session and the
    gateway disconnects right after sending it, so a second event never arrives
    in the same session: waiting for three would mean waiting forever, which is
    the 1.0.6.27 bug back. Setting this descriptor's threshold to 3 must turn
    the first test below RED.
    """

    def test_the_alice_descriptor_counts_to_one(self):
        self.assertEqual(self.spec().threshold, 1)

    def test_a_single_unlink_event_reaches_the_verdict(self):
        tracker = binding_core.tracker_for(self.spec())
        self.assertEqual(
            binding_core.refusal_verdict(self.spec(), tracker, C.EVT_CONTROLLER_UNLINK),
            C.REFUSAL_CLASS_UNLINKED,
        )

    def test_a_single_unlink_event_erases_the_binding_end_to_end(self):
        self.seed_binding()
        handled = []
        registry = mock.MagicMock()
        handlers = SioHandlers(
            registry,
            publish_mqtt=mock.MagicMock(),
            emit_response=mock.MagicMock(),
            on_unlink=lambda: handled.append(self.reset()),
        )
        handlers.handle(C.EVT_CONTROLLER_UNLINK, {"reason": "unlinked"})
        self.assertEqual(handled, ["repair"])
        self.assertEqual(self.binding_present(), [])

    def test_nothing_but_the_unlink_event_classifies_as_a_refusal(self):
        for evidence in (None, "", {}, "disconnect", "connect", 403, 500,
                         "controller_unlin", "Controller_Unlink", []):
            self.assertEqual(
                binding_sources.classify_unlink(evidence), "",
                "%r classified as a refusal" % (evidence,),
            )

    def test_this_door_may_not_write_the_revoke_state(self):
        """`revoked` is N/A here: the gateway's event does not distinguish an
        owner revoke from a detach and the handler reads no payload field. The
        descriptor declares only the two states it may write, and the core
        refuses anything else rather than putting a state on a card that has no
        label for it."""
        self.assertEqual(self.spec().states, (C.STATE_UNLINKED, C.STATE_UNLINK_FAILED))
        bad = self.spec()._replace(state_for_class=lambda cls: "revoked")
        self.seed_binding()
        with self.assertRaises(ValueError):
            binding_core.stand_down(bad, C.REFUSAL_CLASS_UNLINKED, C.UNLINK_REFUSAL)


# =====================================================================
# B2 — a failed wipe must never read as a successful one
# =====================================================================
class TestFailedWipeIsNeverReportedAsDone(_BindingBase):
    """The worst lie this feature could tell: the binding is still on disk and
    the card says the board was unlinked in the cloud.

    Every guard here is one token away from being flipped — an `except OSError`
    in place of `except FileNotFoundError`, a `pass` where the `raise` is, a
    dropped `return` in the caller's handler — and each of those was invisible
    to the suite until this class existed.
    """

    def test_a_permission_error_propagates_and_is_not_reported_as_absent(self):
        self.seed_binding()
        real_unlink = os.unlink

        def deny_the_key(path, *a, **kw):
            if os.path.basename(path) == "device.key.pem":
                raise PermissionError(13, "Permission denied", path)
            return real_unlink(path, *a, **kw)

        with mock.patch("os.unlink", side_effect=deny_the_key):
            with self.assertRaises(PermissionError):
                self.wipe()
        # The undeletable key is STILL THERE — the binding was not erased.
        self.assertTrue(os.path.exists(C.KEY_FILE))
        # And nothing recorded the board as unlinked.
        self.assertEqual(self.marker()[0], "")

    def test_only_a_missing_file_counts_as_already_absent(self):
        """FileNotFoundError is idempotency; any other OSError is a failure.
        Widening the except clause collapses the two and buries a real error."""
        self.write(C.CERT_FILE, "c")
        with mock.patch("os.unlink", side_effect=OSError(5, "I/O error")):
            with self.assertRaises(OSError) as cm:
                self.wipe()
        self.assertNotIsInstance(cm.exception, FileNotFoundError)
        self.assertTrue(os.path.exists(C.CERT_FILE))

    def test_the_failure_is_logged_before_it_propagates(self):
        self.seed_binding()
        with mock.patch("os.unlink", side_effect=PermissionError(13, "denied")):
            with self.assertLogs("sa02m.binding", level="ERROR") as cm:
                with self.assertRaises(PermissionError):
                    self.wipe()
        self.assertTrue(any("could not remove" in line for line in cm.output))

    def test_a_failed_wipe_is_an_explicit_error_state_never_done(self):
        """The guarantee this door GAINED in 1.0.6.32.

        Before it, the handler caught the OSError, logged it and returned — so
        a wipe that failed on a read-only filesystem left the card saying
        «привязан» on a board the gateway had already unbound: the exact false-
        card class this feature exists to kill, one layer down.
        """
        self.seed_binding()
        written = []
        with mock.patch("os.unlink", side_effect=PermissionError(13, "denied")):
            rc = self.reset(write_status=lambda state, **kw: written.append((state, kw)))
        self.assertEqual(rc, C.STATE_UNLINK_FAILED)
        state, kw = written[-1]
        self.assertEqual(state, C.STATE_UNLINK_FAILED)
        self.assertEqual(kw["reason"], "wipe_failed")
        self.assertIn("denied", kw["detail"])
        self.assertEqual(kw["reason_class"], C.REFUSAL_CLASS_UNLINKED)
        # Still on disk, and NOT recorded as unlinked.
        self.assertNotEqual(self.binding_present(), [])
        self.assertEqual(self.marker()[0], "")
        self.assertEqual(binding_core.PENDING_STAND_DOWN["cls"], C.REFUSAL_CLASS_UNLINKED)

    def test_the_retry_ladder_finishes_the_stand_down_once_the_wipe_succeeds(self):
        self.seed_binding()
        written = []
        writer = lambda state, **kw: written.append((state, kw))  # noqa: E731
        with mock.patch("os.unlink", side_effect=PermissionError(13, "denied")):
            self.assertEqual(self.reset(write_status=writer), C.STATE_UNLINK_FAILED)
            # Still failing: the retry keeps the error state, never "done".
            self.assertEqual(binding_core.retry_wipe(self.spec(writer)), "")
            self.assertEqual(written[-1][0], C.STATE_UNLINK_FAILED)
        # The permission problem goes away.
        self.assertEqual(binding_core.retry_wipe(self.spec(writer)), "repair")
        self.assertEqual(self.binding_present(), [])
        self.assertEqual(written[-1][0], C.STATE_UNLINKED)
        self.assertTrue(self.marker()[0])
        self.assertEqual(binding_core.PENDING_STAND_DOWN, {"cls": "", "reason": ""})

    def test_a_pending_failed_wipe_outranks_every_other_status_write(self):
        """While the binding is still on disk the only honest card is «Ошибка
        отвязки» — an `offline` landing on top of it would read as an ordinary
        disconnect on a board that is in trouble."""
        binding_core.PENDING_STAND_DOWN.update({"cls": "unlinked", "reason": "x"})
        for state in (C.STATE_OFFLINE, C.STATE_ERROR, C.STATE_DISABLED,
                      C.STATE_CONNECTED, C.STATE_UNLINKED):
            self.assertTrue(client_main._suppress_status(state, False, True), state)
        self.assertFalse(
            client_main._suppress_status(C.STATE_UNLINK_FAILED, False, True))


# =====================================================================
# The cross-PROCESS hand-off: a failed wipe on the CGI path
# =====================================================================
class TestFailedWipeIsHandedToTheClient(_BindingBase):
    """The local button runs in a CGI that answers and exits.

    Its in-memory pending record dies with it, and `/run/sa02m-alice` is
    0755 root:root (etc/tmpfiles.d/sa02m-alice.conf) so it cannot even write the
    status file. Without a durable hand-off the certificates stay on disk, the
    client keeps dialling a gateway that has already unlinked us, and the card
    keeps reading the board as bound - the 1.0.6.27 loop one layer down, on the
    very control this change makes visible.

    Every test here asserts the hand-off is REAL, not announced.
    """

    def fail_the_wipe(self):
        return mock.patch("os.unlink", side_effect=OSError(30, "Read-only file system"))

    def cgi_unlink(self):
        """The local button, exactly as sa02m_alice_api.cgi runs it."""
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP),                 mock.patch.object(api.urllib.request, "urlopen", return_value=_Resp()):
            return api.unlink_controller()

    def test_a_failed_cgi_wipe_leaves_a_durable_record_for_another_process(self):
        self.seed_binding()
        with self.fail_the_wipe():
            result = self.cgi_unlink()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "wipe_failed")
        # The record is on DISK, in the one file both processes can write.
        self.assertEqual(
            binding_sources.read_pending(),
            (C.REFUSAL_CLASS_UNLINKED, binding_sources.SOURCE_LOCAL))
        self.assertIn("unlinked_reason", self.read(C.CLIENT_CONF).decode("utf-8"))

    def test_the_pending_record_never_claims_the_erase_happened(self):
        """`unlinked_at` stays EMPTY while the files are still there - that empty
        stamp is what keeps the terminal flag off a still-bound board."""
        self.seed_binding()
        with self.fail_the_wipe():
            self.cgi_unlink()
        self.assertEqual(self.marker()[0], "")
        self.assertNotEqual(self.binding_present(), [])
        client_main._reconcile_unlink_state()
        self.assertFalse(client_main._unlinked.is_set())

    def test_the_client_adopts_the_record_and_finishes_the_job(self):
        """The finding, closed end to end: a client process with nothing in
        memory (exactly like a restart) picks the stand-down up and erases."""
        self.seed_binding()
        with self.fail_the_wipe():
            self.cgi_unlink()
        self.reset_globals()
        self.assertFalse(client_main._wipe_pending())

        written = []
        spec = self.spec(lambda state, **kw: written.append((state, kw)))
        self.assertTrue(client_main._retry_pending_wipe(spec))

        self.assertEqual(self.binding_present(), [])
        self.assertTrue(client_main._unlinked.is_set())
        self.assertTrue(self.marker()[0])
        self.assertEqual(written[-1][0], C.STATE_UNLINKED)
        # And the record is spent - a later tick must not re-adopt it.
        self.assertEqual(binding_sources.read_pending(), ("", ""))
        self.assertFalse(client_main._retry_pending_wipe(spec))

    def test_while_the_wipe_keeps_failing_the_client_says_so_on_the_card(self):
        """The status half of the promise: the CGI cannot write the status file,
        so the CLIENT is what puts the error state on the card."""
        self.seed_binding()
        with self.fail_the_wipe():
            self.cgi_unlink()
            self.reset_globals()
            written = []
            spec = self.spec(lambda state, **kw: written.append((state, kw)))
            self.assertFalse(client_main._retry_pending_wipe(spec))
        self.assertEqual(written[-1][0], C.STATE_UNLINK_FAILED)
        self.assertEqual(written[-1][1]["reason"], "wipe_failed")
        self.assertTrue(client_main._wipe_pending())

    def test_a_record_that_could_not_be_written_is_reported_not_claimed(self):
        """The honest second outcome: when the hand-off ALSO fails, the answer
        says nothing is retrying rather than promising a mechanism."""
        self.seed_binding()
        with self.fail_the_wipe(),                 mock.patch.object(binding_sources, "set_unlink_marker",
                                  side_effect=OSError(30, "Read-only file system")):
            result = self.cgi_unlink()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "wipe_failed_not_recorded")
        self.assertEqual(binding_sources.read_pending(), ("", ""))

    def test_the_hand_off_failing_does_not_turn_an_error_into_a_crash(self):
        """Best effort by design: this path runs where a disk write has already
        failed once, so a second failure must not escape as an exception."""
        self.seed_binding()
        with self.fail_the_wipe(),                 mock.patch.object(binding_sources, "set_unlink_marker",
                                  side_effect=OSError(30, "Read-only file system")):
            rc = self.reset()
        self.assertEqual(rc, C.STATE_UNLINK_FAILED)
        # The in-process record still stands - only the hand-off was lost.
        self.assertTrue(client_main._wipe_pending())

    def test_adopting_never_overrides_a_stand_down_this_process_owns(self):
        binding_core.PENDING_STAND_DOWN.update({"cls": "mine", "reason": "in flight"})
        config_store.set_unlink_marker("", "unlinked", "someone else")
        self.assertFalse(binding_core.adopt_pending(self.spec()))
        self.assertEqual(binding_core.PENDING_STAND_DOWN["cls"], "mine")

    def test_nothing_is_adopted_on_a_healthy_board(self):
        self.seed_binding()
        self.assertFalse(binding_core.adopt_pending(self.spec()))
        self.assertFalse(client_main._retry_pending_wipe(self.spec()))

    def test_a_completed_marker_is_not_a_pending_one(self):
        """The completed marker overwrites the pending record in one write -
        there is no separate key to leave behind and no clear to forget."""
        self.seed_binding()
        self.assertEqual(self.reset(), "repair")
        self.assertTrue(self.marker()[0])
        self.assertEqual(binding_sources.read_pending(), ("", ""))

    def test_the_journal_does_not_claim_an_erase_that_failed(self):
        """The line that opens a stand-down is printed BEFORE the wipe, so it
        must be imperative; the past tense belongs to the success path."""
        self.seed_binding()
        with self.assertLogs("sa02m.binding", level="ERROR") as cm:
            with self.fail_the_wipe():
                self.reset()
        joined = NL.join(cm.output)
        self.assertNotIn("binding erased", joined)
        self.assertIn("erasing the binding", joined)


# =====================================================================
# N4 — idempotency
# =====================================================================
class TestN4Idempotent(_BindingBase):
    def test_second_wipe_on_a_clean_dir_is_a_no_op(self):
        self.seed_binding()
        first = self.wipe()
        unrelated = os.path.join(self.var, "keep-me.txt")
        self.write(unrelated, "not ours\n")
        before = self.read(unrelated)
        second = self.wipe()
        self.assertEqual(sorted(first.keys()), sorted(second.keys()))
        self.assertEqual(second["removed"], [])
        self.assertEqual(len(second["absent"]), 4)
        self.assertEqual(self.read(unrelated), before)
        self.assertTrue(os.path.isdir(self.var))

    def test_a_second_unlink_event_re_runs_an_idempotent_reset(self):
        """The journal cursor is N/A on this door — an event that arrives again
        on a later reconnect is made harmless by idempotence instead: every file
        reports `absent` and the marker write is a set, not an append."""
        self.seed_binding()
        self.assertEqual(self.reset(), "repair")
        first = self.marker()
        self.assertEqual(self.reset(), "repair")
        second = self.marker()
        self.assertEqual(first[1:], second[1:])
        text = self.read(C.CLIENT_CONF).decode("utf-8")
        self.assertEqual(text.count("unlinked_at"), 1)


# =====================================================================
# N5 — the hard boundary, as a byte-identical assertion
# =====================================================================
class TestN5Boundary(_BindingBase):
    def test_wipe_touches_the_cloud_binding_and_nothing_else(self):
        """The plan's blast-radius paragraph turned into a test.

        devices.conf and server.conf must come out BYTE-IDENTICAL. client.conf
        cannot be byte-identical — the durable marker is three keys inside it —
        so the assertion there is per key: every pre-existing key keeps its
        value, the three marker keys are the ONLY addition, and client_enabled
        stays ON (switching it off would hide the link button the next owner
        needs).
        """
        self.seed_binding()
        unrelated_etc = os.path.join(self.etc, "sa02m-alice-unrelated.conf")
        self.write(unrelated_etc, "[other]\nkeep = yes\n")
        cloud_agent = os.path.join(self.etc, "cloud-agent.conf")
        self.write(cloud_agent, "serial = SN1\n")
        before = {p: self.read(p) for p in (C.DEVICES_CONF, C.SERVER_CONF, unrelated_etc, cloud_agent)}

        self.reset()

        for path, blob in before.items():
            self.assertEqual(self.read(path), blob, "%s was modified" % path)

        cfg = config_store.default_client_cfg()
        self.assertEqual(cfg.get("client", "client_enabled"), "true")
        self.assertEqual(cfg.get("client", "mqtt_host"), "10.1.2.3")
        self.assertEqual(cfg.get("client", "mqtt_port"), "1884")
        self.assertEqual(cfg.get("client", "log_level"), "DEBUG")
        # `cloud_control_enabled` is not an addition of the wipe: save_ini
        # writes the section it parsed, and default_client_cfg supplies that
        # key's documented default — the same thing every existing writer
        # (set_client_enabled, set_cloud_control) already materialises.
        self.assertEqual(
            sorted(k for k, _ in cfg.items("client")),
            sorted(["client_enabled", "cloud_control_enabled", "log_level",
                    "mqtt_host", "mqtt_port"] + list(C.UNLINK_MARKER_KEYS)),
        )
        self.assertEqual(cfg.get("client", "cloud_control_enabled"), "false")

    def test_the_clear_list_is_exactly_the_four_binding_files(self):
        self.assertEqual(
            sorted(os.path.basename(p) for p in binding_sources.binding_files()),
            ["ca.crt.pem", "device.crt.pem", "device.key.pem", "pending_claim.json"],
        )
        for path in binding_sources.binding_files():
            self.assertTrue(
                os.path.abspath(path).startswith(os.path.abspath(C.VAR_DIR)),
                "%s escapes the identity dir" % path,
            )

    def test_the_device_document_is_not_in_the_clear_list(self):
        """A re-bound board must find the same devices. Adding DEVICES_CONF to
        the erase-list is the obvious wrong widening; it turns this RED and the
        byte-identity assertion above with it."""
        for path in binding_sources.binding_files():
            self.assertNotEqual(os.path.abspath(path), os.path.abspath(C.DEVICES_CONF))
            self.assertNotEqual(os.path.abspath(path), os.path.abspath(C.SERVER_CONF))
            self.assertNotEqual(os.path.abspath(path), os.path.abspath(C.CLIENT_CONF))


# =====================================================================
# The handler: N2 and N6
# =====================================================================
class _Recorder:
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


class TestHandlerUnlinkBranch(_BindingBase):
    def test_socketio_dispatch_accepts_an_event_without_payload(self):
        events = []
        client = sio_connection.AliceSocketIO(
            on_event=lambda event, body: events.append((event, body)))
        client._sio = mock.Mock()
        client._register(C.EVT_CONTROLLER_UNLINK)
        name, callback = client._sio.on.call_args.args
        self.assertEqual(name, C.EVT_CONTROLLER_UNLINK)
        callback()
        self.assertEqual(events, [(C.EVT_CONTROLLER_UNLINK, None)])

    def make(self, on_unlink=None, profile=C.PROFILE_YANDEX):
        registry = mock.MagicMock()
        registry.discovery_devices.return_value = []
        registry.query_devices.return_value = []
        registry.apply_actions.return_value = ([], [])
        # The action handler calls the tracked form since 1.0.7.36 (A7-05).
        registry.apply_actions_tracked.return_value = ([], [])
        return SioHandlers(
            registry,
            publish_mqtt=mock.MagicMock(),
            emit_response=mock.MagicMock(),
            profile=profile,
            on_unlink=on_unlink,
        )

    def test_unlink_event_calls_the_callback(self):
        rec = _Recorder()
        self.make(rec).handle(C.EVT_CONTROLLER_UNLINK, {"reason": "unlinked"})
        self.assertEqual(rec.calls, 1)

    def test_n6_non_dict_payload_still_triggers_the_unlink(self):
        """Any receipt is authoritative — the payload is not the authority,
        the verified mTLS session is. A pre-0.6.0 gateway sends {}, and the
        delivery contract makes every field optional; the dict guard used to
        sit ABOVE this branch and would have dropped a null payload."""
        for payload in (None, "unlinked", 42, [], b"x"):
            rec = _Recorder()
            self.make(rec).handle(C.EVT_CONTROLLER_UNLINK, payload)
            self.assertEqual(rec.calls, 1, "payload %r was dropped" % (payload,))

    def test_empty_dict_payload_triggers_the_unlink(self):
        rec = _Recorder()
        self.make(rec).handle(C.EVT_CONTROLLER_UNLINK, {})
        self.assertEqual(rec.calls, 1)

    def test_n2_no_other_event_can_reach_the_unlink(self):
        rec = _Recorder()
        h = self.make(rec)
        events = [
            C.EVT_DEVICES_LIST,
            C.EVT_DEVICES_QUERY,
            C.EVT_DEVICES_ACTION,
            C.EVT_DEVICES_RENAME,
            C.EVT_DEVICE_STATE,
            "alice_devices_response",
            "connect",
            "disconnect",
            "controller_unlin",
            "Controller_Unlink",
            "controller_unlink ",
            "",
        ]
        for event in events:
            for payload in ({"request_id": "r"}, {}, None, "x"):
                h.handle(event, payload)
        self.assertEqual(rec.calls, 0)

    def test_missing_callback_is_reported_not_a_crash(self):
        h = self.make(None)
        with self.assertLogs("sa02m_alice.handlers", level="WARNING") as cm:
            h.handle(C.EVT_CONTROLLER_UNLINK, {})
        self.assertTrue(any("no reset callback" in line for line in cm.output))

    def test_the_cloud_profile_never_stands_down(self):
        """The named non-goal: sa02m-cloud-control holds no identity of its own
        — it authenticates with the cloud agent's device_id + device_secret, and
        the agent's own stand-down erases those. Two writers to one binding is
        the over-count class reborn."""
        rec = _Recorder()
        h = self.make(rec, profile=C.PROFILE_CLOUD)
        for payload in ({"reason": "unlinked"}, {}, None):
            h.handle(C.EVT_CONTROLLER_UNLINK, payload)
        self.assertEqual(rec.calls, 0)


# =====================================================================
# The status-overwrite race — the plan's biggest correctness risk
# =====================================================================
class TestStatusSuppression(_BindingBase):
    def test_cloud_status_does_not_depend_on_alice_reset_state(self):
        with mock.patch.object(C, "STATUS_FILE_CLOUD", self.status_path), \
                mock.patch.object(client_main, "cloud_identity_present", return_value=True), \
                mock.patch.object(client_main, "_wipe_pending", side_effect=AssertionError("wrong profile")):
            client_main._unlinked.set()
            client_main._write_status(C.STATE_CONNECTED, profile=C.PROFILE_CLOUD)
            self.assertFalse(client_main._retry_pending_wipe(None))
        self.assertEqual(self.status()["state"], C.STATE_CONNECTED)

    def test_suppression_rule_truth_table(self):
        for state in (
            C.STATE_OFFLINE, C.STATE_ERROR, C.STATE_DISABLED, C.STATE_CONNECTED,
            C.STATE_CONNECTING, C.STATE_MISSING_CERT, C.STATE_MISSING_DEPS,
        ):
            self.assertFalse(client_main._suppress_status(state, False, False), state)
            self.assertTrue(client_main._suppress_status(state, True, False), state)
        self.assertFalse(client_main._suppress_status(C.STATE_UNLINKED, True, False))
        self.assertFalse(client_main._suppress_status(C.STATE_UNLINKED, False, False))

    def test_the_four_racing_writers_cannot_overwrite_unlinked(self):
        """main.py writes STATE_OFFLINE on the disconnect the gateway performs
        right after the event, STATE_ERROR on the namespace-connect exception
        the Operator's journal shows, and STATE_DISABLED at both loop entries.
        Each of them raced the unlinked write before this change."""
        for state in (C.STATE_OFFLINE, C.STATE_ERROR, C.STATE_DISABLED):
            client_main._write_status(C.STATE_UNLINKED, message=C.UNLINKED_MESSAGE)
            client_main._write_status(state, message="racing write")
            self.assertEqual(self.status()["state"], state)
        client_main._unlinked.set()
        client_main._write_status(C.STATE_UNLINKED, message=C.UNLINKED_MESSAGE)
        for state in (C.STATE_OFFLINE, C.STATE_ERROR, C.STATE_DISABLED,
                      C.STATE_CONNECTING, C.STATE_MISSING_CERT):
            client_main._write_status(state, message="racing write")
            self.assertEqual(self.status()["state"], C.STATE_UNLINKED)
            self.assertEqual(self.status()["message"], C.UNLINKED_MESSAGE)

    def test_a_rebind_lifts_the_suppression(self):
        client_main._unlinked.set()
        client_main._write_status(C.STATE_UNLINKED, message=C.UNLINKED_MESSAGE)
        client_main._unlinked.clear()
        client_main._write_status(C.STATE_CONNECTED, message="Connected to Alice gateway")
        self.assertEqual(self.status()["state"], C.STATE_CONNECTED)

    def test_unlinked_status_still_carries_the_reload_handshake_flag(self):
        """config_watch is a static property of the BINARY and is written in
        every state; the new states must not be the exception, or the web
        trigger loses its skip-the-restart evidence."""
        for state in (C.STATE_UNLINKED, C.STATE_UNLINK_FAILED):
            self.reset_globals()
            if state == C.STATE_UNLINK_FAILED:
                binding_core.PENDING_STAND_DOWN.update({"cls": "unlinked", "reason": "x"})
            client_main._write_status(state, message=C.UNLINKED_MESSAGE)
            data = self.status()
            self.assertIs(data["config_watch"], True, state)
            self.assertIs(data["cert_present"], False, state)


# =====================================================================
# The no-certificate route: this is what stops the reconnect loop
# =====================================================================
class TestCertWaitRouting(_BindingBase):
    def test_state_choice_distinguishes_never_bound_from_unlinked(self):
        state, message, extra = client_main._cert_wait_state("nope", "https://gw")
        self.assertEqual(state, C.STATE_MISSING_CERT)
        self.assertEqual(message, "nope")
        self.assertEqual(extra, {"error": "missing_cert", "gateway_http": "https://gw"})
        client_main._unlinked.set()
        state, message, extra = client_main._cert_wait_state("nope", "https://gw")
        self.assertEqual(state, C.STATE_UNLINKED)
        self.assertEqual(message, C.UNLINKED_MESSAGE)
        self.assertEqual(extra, {})

    def test_should_wait_for_cert_truth_table(self):
        """The unlink stop must NOT hang off needs_cert.

        Key order: (needs_cert, unlinked, cert_present) -> wait instead of dial?
        """
        cases = {
            # A certificate is present: dial, whatever else holds.
            (True, True, True): False,
            (True, False, True): False,
            (False, True, True): False,
            (False, False, True): False,
            # wss:// with no certificate: the pre-existing rule, unchanged.
            (True, False, False): True,
            (True, True, False): True,
            # ws:// and never bound: still dials the lab gateway (unchanged).
            (False, False, False): False,
            # ws:// AFTER a cloud unlink: must go quiet. THIS is the case the
            # needs_cert coupling got wrong - the board kept dialling and
            # _unlinked stayed terminal because _await_cert was unreachable.
            (False, True, False): True,
        }
        for (needs, unlinked, present), expected in cases.items():
            self.assertIs(
                client_main._should_wait_for_cert(needs, unlinked, present),
                expected,
                "needs_cert=%s unlinked=%s cert_present=%s" % (needs, unlinked, present),
            )

    def test_marker_written_by_the_cgi_is_adopted_by_the_client_loop(self):
        config_store.set_unlink_marker("2026-09-02T10:00:00Z", "unlinked", "controller_unlink")
        client_main._reconcile_unlink_state()
        self.assertTrue(client_main._unlinked.is_set())

    def test_a_certificate_reappearing_lifts_the_flag_here_too(self):
        """The lift may not live only inside _await_cert.

        A re-bind can land while the loop is elsewhere - during the
        post-disconnect backoff, say - and then the soft wait is never entered.
        Without this the flag stays terminal and the card is frozen at
        «unlinked» on a board that is connected and working.
        """
        client_main._unlinked.set()
        self.write(C.CERT_FILE, "c")
        self.write(C.KEY_FILE, "k")
        client_main._reconcile_unlink_state()
        self.assertFalse(client_main._unlinked.is_set())

    def test_a_stale_marker_beside_a_real_certificate_is_inert(self):
        config_store.set_unlink_marker("2026-09-02T10:00:00Z", "unlinked", "controller_unlink")
        self.write(C.CERT_FILE, "c")
        self.write(C.KEY_FILE, "k")
        client_main._reconcile_unlink_state()
        self.assertFalse(client_main._unlinked.is_set())

    def test_no_marker_no_adoption(self):
        client_main._reconcile_unlink_state()
        self.assertFalse(client_main._unlinked.is_set())

    def test_await_cert_returns_on_rebind_and_clears_the_terminal_flag(self):
        self.nonblocking_stop_wait()
        self.cert_ceiling()
        client_main._unlinked.set()
        self.write(C.CERT_FILE, "c")
        self.write(C.KEY_FILE, "k")
        self.assertTrue(
            client_main._await_cert(C.PROFILE_YANDEX, "m", "https://gw", None))
        self.assertFalse(client_main._unlinked.is_set())

    def test_await_cert_publishes_the_unlinked_card_then_waits(self):
        self.cert_ceiling()
        client_main._unlinked.set()
        ticks, tick = _budget(20, "the no-certificate soft wait")

        def fake_wait(_timeout):
            if tick() >= 2:
                self.write(C.CERT_FILE, "c")
                self.write(C.KEY_FILE, "k")
            return False

        with mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            self.assertTrue(
                client_main._await_cert(C.PROFILE_YANDEX, "m", "https://gw", None))
        self.assertEqual(ticks["n"], 2)
        self.assertEqual(self.status()["state"], C.STATE_UNLINKED)

    def test_await_cert_exits_when_the_client_is_switched_off(self):
        self.cert_ceiling()
        # Budgeted, non-blocking: a build that lost the client_enabled exit
        # would otherwise sit on the real 60 s wait and this test would pass
        # by TIMING OUT. A test that hangs under mutation is not a test.
        self.write(C.CLIENT_CONF, "[client]\nclient_enabled = false\n")
        waits, tick = _budget(20, "the no-certificate soft wait")

        def budget_wait(_timeout=None):
            tick()
            return False

        with mock.patch.object(client_main._stop, "wait", side_effect=budget_wait):
            self.assertFalse(
                client_main._await_cert(C.PROFILE_YANDEX, "m", "https://gw", None))
        # It must exit on the FLAG, not on the budget running out.
        self.assertEqual(waits["n"], 0)
        self.assertFalse(client_main._stop.is_set())

    def test_await_cert_retries_a_pending_failed_wipe(self):
        """A partial wipe failure (the key gone, the certificate not) lands in
        the soft wait with the retry still pending; the card must follow what
        the retry does rather than freeze."""
        self.cert_ceiling()
        self.write(C.CA_FILE, "a")
        binding_core.PENDING_STAND_DOWN.update(
            {"cls": C.REFUSAL_CLASS_UNLINKED, "reason": C.UNLINK_REFUSAL})
        _waits, tick = _budget(20, "the no-certificate soft wait")

        def fake_wait(_timeout=None):
            if tick() >= 2:
                client_main._stop.set()
                return True
            return False

        with mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            self.assertFalse(
                client_main._await_cert(C.PROFILE_YANDEX, "m", "https://gw", self.spec()))
        self.assertEqual(binding_core.PENDING_STAND_DOWN, {"cls": "", "reason": ""})
        self.assertTrue(client_main._unlinked.is_set())
        self.assertTrue(self.marker()[0])


# =====================================================================
# N1 — the outer-loop error path erases NOTHING
# =====================================================================
class _ExplodingSio:
    """Stands in for AliceSocketIO: connect() raises the exact exception the
    Operator's journal shows. The board is bound the whole time."""

    instances = 0

    def __init__(self, **_kw):
        _ExplodingSio.instances += 1
        self.connected = False

    def connect(self):
        raise RuntimeError("One or more namespaces failed to connect")

    def disconnect(self):
        pass


class TestN1ErrorPathWipesNothing(_BindingBase):
    def test_connect_failures_never_erase_the_binding(self):
        self.cert_ceiling()
        self.seed_binding()
        before = {
            p: self.read(p)
            for p in binding_sources.binding_files()
        }
        conf_before = self.read(C.CLIENT_CONF)
        devices_before = self.read(C.DEVICES_CONF)
        _ExplodingSio.instances = 0
        attempts = {"n": 0}
        delays = []

        def fake_delay(attempt, **_kw):
            attempts["n"] += 1
            delays.append(attempt)
            if attempts["n"] >= 3:
                client_main._stop.set()
            return 0.0

        # Non-blocking, budgeted. A build that erased the binding here would
        # fall into the no-certificate soft wait, and a real 60 s wait would
        # HANG the test instead of naming the file it erased.
        _waits, wtick = _budget(50, "the reconnect loop")

        def budget_wait(_timeout=None):
            wtick()
            return client_main._stop.is_set()

        with mock.patch.object(client_main, "AliceSocketIO", _ExplodingSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", side_effect=fake_delay), \
                mock.patch.object(client_main._stop, "wait", side_effect=budget_wait), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None):
            rc = client_main.run()

        self.assertEqual(rc, 0)
        self.assertGreaterEqual(_ExplodingSio.instances, 3)
        # The backoff ladder still climbs — the loop retried, it did not wipe.
        self.assertEqual(delays, [1, 2, 3])
        for path, blob in before.items():
            self.assertEqual(self.read(path), blob, "%s was erased on an error" % path)
        self.assertEqual(self.read(C.CLIENT_CONF), conf_before)
        self.assertEqual(self.read(C.DEVICES_CONF), devices_before)
        self.assertEqual(self.marker()[0], "")
        self.assertFalse(client_main._unlinked.is_set())
        # Three wait_timeouts stay inside SIO_CONNECT_SOFT_FAILS — connecting,
        # not gateway_unreachable. The binding is still on disk either way.
        self.assertEqual(self.status()["state"], C.STATE_CONNECTING)
        self.assertNotEqual(self.status().get("error"), "gateway_unreachable")


# =====================================================================
# The loop wiring: after the event the board stops dialling
# =====================================================================
class _UnlinkingSio:
    """Stands in for AliceSocketIO on a bound board that the cloud unlinks.

    connect() succeeds and then delivers a real `controller_unlink` through the
    SAME on_event seam the library uses, so the whole chain under test is the
    shipped one: sio_connection's registered handler -> SioHandlers.handle ->
    on_unlink -> the shared core -> the status write and the loop exit.
    """

    instances = 0
    events = []

    def __init__(self, *, on_event=None, **_kw):
        _UnlinkingSio.instances += 1
        self._on_event = on_event
        self.connected = False

    def connect(self):
        self.connected = True
        _UnlinkingSio.events.append("connect")
        if self._on_event:
            self._on_event(C.EVT_CONTROLLER_UNLINK, {"reason": "unlinked"})
        # The gateway closes the socket right after the event (cloud contract,
        # quarantine-notify): the board never keeps a live session past it.
        self.connected = False

    def emit(self, *_a, **_kw):
        pass

    def emit_response(self, *_a, **_kw):
        pass

    def session_summary(self):
        return "session summary"

    def session_duration_s(self):
        return 5.0

    def disconnect(self):
        self.connected = False


class _Clock:
    """A time shim installed on client.main only.

    The tick budget below must count the WATCHDOG loop, not the StateSender
    thread that also sleeps — patching the real time.sleep counted both and
    stopped the run before it had reconnected.
    """

    def __init__(self, on_tick):
        self._on_tick = on_tick

    def sleep(self, _s=None):
        self._on_tick()

    @staticmethod
    def monotonic():
        return time.monotonic()

    @staticmethod
    def time():
        return time.time()


class TestUnlinkStopsTheReconnectLoop(_BindingBase):
    def test_late_socket_unlink_cannot_erase_a_reissued_certificate(self):
        self.cert_ceiling()
        self.seed_binding()

        class OldSession(_UnlinkingSio):
            def connect(inner):
                self.write(C.CERT_FILE + ".tmp", "fresh")
                os.replace(C.CERT_FILE + ".tmp", C.CERT_FILE)
                inner._on_event(C.EVT_CONTROLLER_UNLINK, {})
                client_main._stop.set()

        with mock.patch.object(client_main, "AliceSocketIO", OldSession), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "time", _Clock(lambda: None)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None):
            self.assertEqual(client_main.run(), 0)
        self.assertTrue(config_store.cert_paths_present())
        self.assertEqual(self.read(C.CERT_FILE), b"fresh")
        self.assertFalse(self.marker()[0])

    def test_one_dial_then_the_board_goes_quiet_and_claim_ready(self):
        """The Operator's headline symptom was a reconnect storm: event ->
        gateway closes the socket -> reconnect -> same event, until the rate
        limit silenced it. After the wipe there is no certificate, so the
        outer loop must route into the soft wait instead of dialling again."""
        self.cert_ceiling()
        self.seed_binding()
        _UnlinkingSio.instances = 0
        _UnlinkingSio.events = []
        waits = {"n": 0}
        ticks = {"n": 0}

        def fake_wait(_timeout=None):
            waits["n"] += 1
            if waits["n"] > 40:
                raise _BudgetExhausted(
                    "the reconnect loop ran 40 waits without exiting"
                )
            if waits["n"] >= 2:
                client_main._stop.set()
                return True
            return False

        def budget(_s=None):
            ticks["n"] += 1
            if ticks["n"] > 200:
                raise _BudgetExhausted(
                    "the watchdog loop ran 200 ticks without exiting"
                )

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkingSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", return_value=0.0), \
                mock.patch.object(client_main, "time", _Clock(budget)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            rc = client_main.run()

        self.assertEqual(rc, 0)
        # ONE dial. A second instance means the board went back to the gateway
        # with no certificate -- the storm this change removes.
        self.assertEqual(_UnlinkingSio.instances, 1)
        self.assertEqual(self.binding_present(), [])
        self.assertTrue(client_main._unlinked.is_set())
        self.assertEqual(self.status()["state"], C.STATE_UNLINKED)
        self.assertEqual(self.status()["message"], C.UNLINKED_MESSAGE)
        self.assertIs(self.status()["cert_present"], False)
        # Claim-ready: the client is still switched on, so alice.js keeps the
        # link row (and its button) on the card.
        self.assertTrue(config_store.client_enabled())
        self.assertTrue(self.marker()[0])

    def test_a_rebind_reconnects_without_a_service_restart(self):
        """complete_link writes fresh certificates into VAR_DIR; the running
        process must pick them up from the soft wait and dial again."""
        self.cert_ceiling()
        self.seed_binding()
        _UnlinkingSio.instances = 0
        waits = {"n": 0}
        ticks = {"n": 0}

        def fake_wait(_timeout=None):
            waits["n"] += 1
            if waits["n"] > 40:
                raise _BudgetExhausted(
                    "the reconnect loop ran 40 waits without exiting"
                )
            if waits["n"] == 2:
                # The next owner finishes binding while we sit in the wait.
                self.write(C.CERT_FILE, "-----BEGIN NEW CERT-----\n")
                self.write(C.KEY_FILE, "-----BEGIN NEW KEY-----\n")
            if waits["n"] >= 4:
                client_main._stop.set()
                return True
            return False

        def budget(_s=None):
            ticks["n"] += 1
            if ticks["n"] > 200:
                raise _BudgetExhausted(
                    "the watchdog loop ran 200 ticks without exiting"
                )

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkingSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", return_value=0.0), \
                mock.patch.object(client_main, "time", _Clock(budget)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            client_main.run()

        # Dialled again once the certificate reappeared -- no restart involved.
        self.assertGreaterEqual(_UnlinkingSio.instances, 2)


class _UnlinkOnceSio:
    """Unlinks on the FIRST connect only.

    That is the gateway's real behaviour once the owner has re-claimed the
    board: the next session is a normal one. It lets a test observe the
    `connected` status write after a re-bind - which can only land if
    `_unlinked` was actually lifted, since the suppression drops every other
    state while it is set.
    """

    instances = 0

    def __init__(self, *, on_event=None, **_kw):
        _UnlinkOnceSio.instances += 1
        self._first = _UnlinkOnceSio.instances == 1
        self._on_event = on_event
        self.connected = False

    def connect(self):
        self.connected = True
        if self._first and self._on_event:
            self._on_event(C.EVT_CONTROLLER_UNLINK, {"reason": "unlinked"})
            self.connected = False

    def emit(self, *_a, **_kw):
        pass

    def emit_response(self, *_a, **_kw):
        pass

    def session_summary(self):
        return "session summary"

    def session_duration_s(self):
        return 5.0

    def disconnect(self):
        self.connected = False


class TestFailedWipeNeverMarksTheBoardUnlinked(_BindingBase):
    """The caller half of B2.

    on_unlink must not mark the board unlinked on a failed erase: no terminal
    flag, no «отвязано» card. What it MUST do — and this is what 1.0.6.27's
    handler did not — is say so: `unlink_failed` on the card and a retry ladder,
    never a swallowed OSError that leaves «привязан» on an unbound board.
    """

    def test_a_failed_erase_says_so_and_never_claims_the_board_is_unlinked(self):
        self.cert_ceiling()
        self.seed_binding()
        _UnlinkingSio.instances = 0
        waits = {"n": 0}
        ticks = {"n": 0}

        def fake_wait(_timeout=None):
            waits["n"] += 1
            if waits["n"] > 40:
                raise _BudgetExhausted(
                    "the reconnect loop ran 40 waits without exiting"
                )
            if waits["n"] >= 4:
                client_main._stop.set()
                return True
            return False

        def budget(_s=None):
            ticks["n"] += 1
            if ticks["n"] > 200:
                raise _BudgetExhausted(
                    "the watchdog loop ran 200 ticks without exiting"
                )

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkingSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", return_value=0.0), \
                mock.patch.object(client_main, "time", _Clock(budget)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(binding_core, "wipe_binding",
                                  side_effect=PermissionError(13, "denied")), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            client_main.run()

        # The binding is still there, so nothing may claim it was erased.
        self.assertNotEqual(self.binding_present(), [])
        self.assertFalse(client_main._unlinked.is_set())
        self.assertEqual(self.marker()[0], "")
        # …and the card says the honest thing rather than «привязан».
        self.assertEqual(self.status()["state"], C.STATE_UNLINK_FAILED)
        self.assertEqual(self.status()["reason"], "wipe_failed")

    def test_intact_old_files_cannot_redial_while_cleanup_retries(self):
        self.cert_ceiling()
        self.seed_binding()
        _UnlinkingSio.instances = 0
        _, tick = _budget(10, "failed unlink recovery")
        _, clock = _budget(12, "watchdog")
        wipe = binding_core.wipe_binding
        observed = []

        def fake_wait(_timeout):
            observed.append((self.status()["state"], _UnlinkingSio.instances))
            if tick() == 4:
                client_main._stop.set()
                return True
            return False

        def retry(paths):
            if len(observed) < 2:
                raise PermissionError(13, "read only")
            return wipe(paths)

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkingSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "time", _Clock(clock)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(binding_core, "wipe_binding", side_effect=retry), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            self.assertEqual(client_main.run(), 0)
        self.assertEqual(observed, [(C.STATE_UNLINK_FAILED, 1)] * 2 + [(C.STATE_UNLINKED, 1)] * 2)
        self.assertEqual(self.binding_present(), [])
        self.assertEqual(self.status()["unlinked_at"], self.marker()[0])
        self.assertEqual(self.status()["reason"], C.UNLINK_REFUSAL)


class TestUnlinkStopsTheLoopOnWsToo(_BindingBase):
    """The stop and the flag-lift must not hang off needs_cert.

    On a lab ws:// gateway needs_cert is False. Gated behind it, the board keeps
    dialling after the wipe (12 dials measured where the wss:// test asserts 1),
    and `_unlinked` stays terminal for the life of the process because
    `_await_cert` is one of only two `_unlinked.clear()` sites.
    """

    def _budgets(self, on_second_wait=None, on_wait=2, stop_after_ticks=None):
        """(counter, wait-stub, clock-tick) for driving run() to a decision.

        Two different things live here and they must not be confused. The
        SCRIPT - a stop signal arriving, a re-bind landing - is part of the
        scenario and legitimately uses `_stop`. The BUDGET is the escape hatch
        and always RAISES, never `_stop.set()`: asking the code under test to
        honour `_stop` is exactly what a mutation breaks, and that is how a
        suite ends up hanging with no named failure.
        """
        waits, wtick = _budget(40, "the reconnect loop")
        _ticks, ctick = _budget(200, "the watchdog loop")

        def fake_wait(_timeout=None):
            n = wtick()
            if on_second_wait is not None and n == on_wait:
                on_second_wait()
            if n >= 6:
                client_main._stop.set()  # scripted: the stop signal arrives
                return True
            return False

        def budget(_s=None):
            n = ctick()
            # Scripted end of a HEALTHY session: _UnlinkOnceSio stays connected
            # after a re-bind, so without this the watchdog loop would
            # legitimately never exit.
            if stop_after_ticks is not None and n >= stop_after_ticks:
                client_main._stop.set()

        return waits, fake_wait, budget

    def test_one_dial_on_a_ws_gateway_too(self):
        self.cert_ceiling()
        self.use_ws_gateway()
        self.seed_binding()
        _UnlinkingSio.instances = 0
        _waits, fake_wait, budget = self._budgets()

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkingSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", return_value=0.0), \
                mock.patch.object(client_main, "time", _Clock(budget)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            self.assertEqual(client_main.run(), 0)

        self.assertEqual(_UnlinkingSio.instances, 1)
        self.assertEqual(self.binding_present(), [])
        self.assertEqual(self.status()["state"], C.STATE_UNLINKED)

    def test_a_rebind_during_the_backoff_still_unfreezes_the_card(self):
        """Through the real loop: the certificate comes back on the FIRST wait
        — the post-disconnect backoff — so the outer loop never enters the soft
        wait at all. Without the lift there, 13 dials were measured with the
        status frozen at «unlinked» on a bound board; the card must reach
        `connected`."""
        self.cert_ceiling()
        self.use_ws_gateway()
        self.seed_binding()
        _UnlinkOnceSio.instances = 0

        def rebind():
            self.write(C.CERT_FILE, "-----BEGIN NEW CERT-----")
            self.write(C.KEY_FILE, "-----BEGIN NEW KEY-----")

        _waits, fake_wait, budget = self._budgets(
            on_second_wait=rebind, on_wait=1, stop_after_ticks=3
        )

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkOnceSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", return_value=0.0), \
                mock.patch.object(client_main, "time", _Clock(budget)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            client_main.run()

        self.assertFalse(client_main._unlinked.is_set())
        self.assertEqual(self.status()["state"], C.STATE_CONNECTED)
        self.assertEqual(_UnlinkOnceSio.instances, 2)

    def test_the_flag_is_lifted_on_a_ws_rebind(self):
        self.cert_ceiling()
        self.use_ws_gateway()
        self.seed_binding()
        _UnlinkOnceSio.instances = 0

        def rebind():
            self.write(C.CERT_FILE, "-----BEGIN NEW CERT-----")
            self.write(C.KEY_FILE, "-----BEGIN NEW KEY-----")

        _waits, fake_wait, budget = self._budgets(
            on_second_wait=rebind, stop_after_ticks=3
        )

        with mock.patch.object(client_main, "AliceSocketIO", _UnlinkOnceSio), \
                mock.patch.object(client_main, "_mqtt_client", return_value=mock.MagicMock()), \
                mock.patch.object(client_main, "reconnect_delay", return_value=0.0), \
                mock.patch.object(client_main, "time", _Clock(budget)), \
                mock.patch.object(sio_connection, "import_socketio", return_value=None), \
                mock.patch.object(client_main._stop, "wait", side_effect=fake_wait):
            client_main.run()

        # Exactly two dials: the unlink session, then the re-bound one. More
        # than two means the board never stopped; the `connected` status is
        # only writable once the terminal flag was lifted.
        self.assertEqual(_UnlinkOnceSio.instances, 2)
        self.assertFalse(client_main._unlinked.is_set())
        self.assertEqual(self.status()["state"], C.STATE_CONNECTED)


# =====================================================================
# N3 — the local button refuses on an outage or a rejection, and wipes nothing
# =====================================================================
class _Resp:
    def __init__(self, body=b"{}", status=200):
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class TestN3LocalUnlinkRefusals(_BindingBase):
    def test_uncertain_gateway_answers_leave_enrollment_in_place(self):
        self.seed_binding()
        before = self.read(C.CLIENT_CONF)
        for code, body in (
            (200, b'{"ok":false}'), (200, b'<html>Maintenance</html>'),
            (200, b'{"ok":true,"controller_sn":"SN2"}'), (200, b'{"ok":'),
            (200, b'{"detail":"unavailable"}'), (202, b'{"ok":true}'),
            (404, b'{"detail":"provider not linked to account"}'),
        ):
            with self.subTest(code=code, body=body), \
                    mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                    mock.patch.object(api.urllib.request, "urlopen", return_value=_Resp(body, code)):
                result = api.unlink_controller()
                self.assertFalse(result["ok"])
                self.assert_nothing_erased(before)

    def assert_nothing_erased(self, conf_before):
        self.assertEqual(
            self.binding_present(),
            ["ca.crt.pem", "device.crt.pem", "device.key.pem", "device.key.pem.tmp",
             "pending_claim.json"],
        )
        self.assertEqual(self.read(C.CLIENT_CONF), conf_before)
        self.assertEqual(self.marker()[0], "")
        self.assertTrue(config_store.client_enabled())

    def test_gateway_unreachable_refuses_and_wipes_nothing(self):
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_DOWN):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "gateway_unavailable")
        self.assert_nothing_erased(conf_before)

    def test_http_error_status_refuses_and_wipes_nothing(self):
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        for code in (400, 403, 500):
            with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                    mock.patch.object(api.urllib.request, "urlopen",
                                      return_value=_Resp(b"{}", code)):
                result = api.unlink_controller()
            self.assertFalse(result["ok"], "HTTP %s must not claim success" % code)
            self.assertEqual(result["http_status"], code)
            self.assert_nothing_erased(conf_before)

    def test_http_error_raise_refuses_and_wipes_nothing(self):
        """Real urllib raises HTTPError for 4xx/5xx — it never returns a 400 body."""
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        err = urllib.error.HTTPError(
            "https://alice.cyntron.ru/controller/unlink",
            403, "Forbidden", None, io.BytesIO(b'{"detail":"forbidden"}'),
        )
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=err):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unlink_failed")
        self.assertEqual(result["http_status"], 403)
        self.assertEqual(result["message"], "forbidden")
        self.assert_nothing_erased(conf_before)

    def test_404_controller_not_linked_erases_the_orphaned_binding(self):
        """Live gateway: 404 `controller not linked` = already unlinked there.
        The board still holds certs; treating urllib's 'HTTP Error 404: Not
        Found' as a refusal left the false «привязан» card (1.136, 1.0.6.24)."""
        self.seed_binding()
        err = urllib.error.HTTPError(
            "https://alice.cyntron.ru/controller/unlink",
            404, "Not Found", None, io.BytesIO(b'{"detail":"controller not linked"}'),
        )
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=err):
            result = api.unlink_controller()
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.binding_present(), [])
        self.assertTrue(self.marker()[0])

    def test_bare_404_without_not_linked_detail_wipes_nothing(self):
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        err = urllib.error.HTTPError(
            "https://alice.cyntron.ru/controller/unlink",
            404, "Not Found", None, io.BytesIO(b'{"detail":"Not Found"}'),
        )
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=err):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["http_status"], 404)
        self.assert_nothing_erased(conf_before)

    def test_404_not_linked_over_plain_http_wipes_nothing(self):
        """`[gateway] http_url` is operator-settable: a plain-http value removes
        the TLS half, and a LAN peer answering the unlink POST with
        404 `controller not linked` would wipe the enrollment. 404-as-unlink
        is honoured over https only (weekly audit 2026-09-08, B14)."""
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        err = urllib.error.HTTPError(
            "http://alice.lan/controller/unlink",
            404, "Not Found", None, io.BytesIO(b'{"detail":"controller not linked"}'),
        )
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api, "gateway_urls",
                                  return_value=("ws://alice.lan/controller/socket.io",
                                                "http://alice.lan", "/socket.io")), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=err):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unlink_failed")
        self.assertEqual(result["http_status"], 404)
        self.assert_nothing_erased(conf_before)

    def test_404_not_linked_in_a_non_json_body_wipes_nothing(self):
        """Only the parsed JSON `detail` may confirm an unlink — a raw body
        (an HTML 404 page, a proxy error) that happens to contain the words
        is not the gateway speaking."""
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        err = urllib.error.HTTPError(
            "https://alice.cyntron.ru/controller/unlink",
            404, "Not Found", None,
            io.BytesIO(b"<html><body>controller not linked here</body></html>"),
        )
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=err):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["http_status"], 404)
        self.assert_nothing_erased(conf_before)

    def test_transport_exception_refuses_and_wipes_nothing(self):
        self.seed_binding()
        conf_before = self.read(C.CLIENT_CONF)
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen",
                                  side_effect=OSError("connection reset")):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unlink_failed")
        self.assert_nothing_erased(conf_before)


class TestLocalUnlinkSuccess(_BindingBase):
    def test_confirmed_unlink_erases_the_binding_and_keeps_the_client_on(self):
        """One home for the wipe: leaving certificates behind after a CONFIRMED
        cloud unlink is exactly what produced the false «привязан» card."""
        self.seed_binding()
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", return_value=_Resp()):
            result = api.unlink_controller()
        self.assertTrue(result["ok"])
        self.assertEqual(self.binding_present(), [])
        self.assertIs(result["client_enabled"], True)
        self.assertTrue(config_store.client_enabled())
        self.assertEqual(self.read(C.DEVICES_CONF), DEVICES_CONF_SEED.encode("utf-8"))
        self.assertTrue(self.marker()[0])

    def test_the_local_button_no_longer_switches_the_client_off(self):
        """The Operator-visible change: `client_enabled` stays ON, so the link
        row (and its «Привязать» button) stays on the card and «отвязать →
        привязать заново» works without SSH. Clearing the flag hides the row
        (app/alice.js gates it on the client being enabled)."""
        self.seed_binding()
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", return_value=_Resp()):
            api.unlink_controller()
        cfg = config_store.default_client_cfg()
        self.assertEqual(cfg.get("client", "client_enabled"), "true")

    def test_a_failed_wipe_on_the_local_path_is_reported_not_claimed_done(self):
        self.seed_binding()
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", return_value=_Resp()), \
                mock.patch("os.unlink", side_effect=PermissionError(13, "denied")):
            result = api.unlink_controller()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "wipe_failed")
        self.assertNotEqual(self.binding_present(), [])
        self.assertEqual(self.marker()[0], "")

    def test_the_claim_token_is_used_before_the_file_is_deleted(self):
        """Ordering the wipe ahead of the HTTP call would authenticate the
        unlink with an empty token — the file it reads is the one it erases."""
        self.seed_binding()
        seen = {}

        def capture(req, **_kw):
            seen["body"] = json.loads(req.data.decode("utf-8"))
            return _Resp()

        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=capture):
            api.unlink_controller()
        self.assertEqual(seen["body"]["claim_token"], "tok")
        self.assertEqual(seen["body"]["controller_sn"], "SN1")


class TestRebindClearsTheMarker(_BindingBase):
    def test_issue_reply_after_unlink_does_not_resurrect_the_removed_binding(self):
        self.seed_binding()

        def unlink_before_reply(*args, **kwargs):
            self.reset()
            return _Resp(b'{"ok":true,"device.crt.pem":"C","device.key.pem":"K","ca.crt.pem":"A"}')

        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=unlink_before_reply):
            result = api.complete_link()
        self.assertEqual(result["error"], "enrollment_changed")
        self.assertEqual(self.binding_present(), [])
        self.assertTrue(self.marker()[0])

    def test_http_confirmation_after_live_unlink_retains_the_first_receipt(self):
        self.seed_binding()

        def event_before_reply(*args, **kwargs):
            self.reset()
            return _Resp(b'{"ok":true,"controller_sn":"SN1"}')

        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=event_before_reply):
            self.assertTrue(api.unlink_controller()["ok"])
        self.assertEqual(self.binding_present(), [])
        self.assertEqual(self.marker()[2], C.UNLINK_REFUSAL)

    def test_first_and_repeated_enrollment_roll_back_every_failed_publication(self):
        issue = {"ok": True, "device.crt.pem": "new-cert", "device.key.pem": "new-key",
                 "ca.crt.pem": "new-ca", "controller_sn": "SN1"}
        for existing in (False, True):
            if existing:
                self.seed_binding()
            else:
                api._save_pending_claim({"claim_token": "tok", "controller_sn": "SN1"})
            self.seed_marker()
            before = {f: self.read(os.path.join(self.var, f)) for f in os.listdir(self.var)}
            marker = self.marker()
            generation = binding_sources.binding_generation()
            for verb, count in (("fsync", 4), ("replace", 5)):
                original = getattr(os, verb)
                for fail_at in range(1, count + 1):
                    calls = []

                    def fail_step(*args, **kw):
                        calls.append(1)
                        if len(calls) == fail_at:
                            raise OSError(28, "No space left on device")
                        return original(*args, **kw)

                    with self.subTest(existing=existing, verb=verb, fail_at=fail_at), \
                            mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                            mock.patch.object(api.urllib.request, "urlopen",
                                              return_value=_Resp(json.dumps(issue).encode())), \
                            mock.patch.object(os, verb, side_effect=fail_step):
                        result = api.complete_link()
                        self.assertFalse(result["ok"])
                        self.assertEqual(result["error"], "issue_failed")
                        self.assertGreaterEqual(len(calls), fail_at)
                        self.assertEqual(self.marker(), marker)
                        self.assertEqual(config_store.cert_paths_present(), existing)
                        self.assertEqual({f: self.read(os.path.join(self.var, f))
                                          for f in os.listdir(self.var)}, before)
                        self.assertEqual(binding_sources.binding_generation(), generation)

    def test_a_refresh_during_the_probe_must_not_submit_the_new_owners_claim(self):
        for operation in (api.complete_link, api.unlink_controller):
            self.seed_binding()
            def replace_during_probe():
                api._save_pending_claim({"claim_token": "new", "controller_sn": "SN1"})
                return PROBE_UP

            with self.subTest(operation=operation.__name__), \
                    mock.patch.object(api, "probe_gateway", side_effect=replace_during_probe), \
                    mock.patch.object(api.urllib.request, "urlopen", return_value=_Resp()) as send:
                self.assertFalse(operation()["ok"])
                send.assert_not_called()

    def test_late_gateway_reply_cannot_replace_or_erase_a_new_claim(self):
        claim = {"claim_token": "new", "controller_sn": "SN1"}
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP):
            for operation, reply in (
                (api.start_link, {"ok": True, "claim_token": "late", "registration_url": "https://u"}),
                (api.complete_link, {"ok": True, "device.crt.pem": "C", "device.key.pem": "K", "ca.crt.pem": "A"}),
                (api.unlink_controller, {"ok": True, "controller_sn": "SN1"}),
            ):
                def replace_while_waiting(*args, **kwargs):
                    api._save_pending_claim(claim)
                    return _Resp(json.dumps(reply).encode())

                self.seed_binding()
                with self.subTest(operation=operation.__name__), \
                        mock.patch.object(api.urllib.request, "urlopen", side_effect=replace_while_waiting):
                    self.assertFalse(operation()["ok"])
                    self.assertEqual(api._load_pending_claim(), claim)
                    self.assertEqual(self.read(C.CERT_FILE), b"-----BEGIN CERT-----\n")

    def test_invalid_deadline_cannot_break_the_panel_or_show_a_stale_link(self):
        for deadline in ("forever", "inf", None):
            api._save_pending_claim({"registration_url": "https://u", "claim_token": "new", "expires_at": deadline})
            with self.subTest(deadline=deadline), mock.patch.object(api, "probe_gateway", return_value=PROBE_UP):
                self.assertFalse(api.full_config()["link"]["pending"])

    def test_missing_or_wrong_claim_fields_leave_marker_and_previous_claim_alone(self):
        self.seed_marker()
        api._save_pending_claim({"claim_token": "old"})
        for claim in (
            {"ok": True, "claim_token": "x"},
            {"ok": True, "registration_url": "https://u"},
            {"ok": False, "registration_url": "https://u", "claim_token": "x"},
            {"ok": True, "registration_url": "https://u", "claim_token": "x", "expires_in": -1},
        ):
            with self.subTest(claim=claim), \
                    mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                    mock.patch.object(api.urllib.request, "urlopen",
                                      return_value=_Resp(json.dumps(claim).encode())):
                self.assertFalse(api.start_link()["ok"])
                self.assertEqual(api._load_pending_claim(), {"claim_token": "old"})
                self.assertTrue(self.marker()[0])

    def test_incomplete_issue_cannot_partially_replace_a_binding(self):
        self.seed_binding()
        paths = binding_sources.binding_files()
        before = [self.read(path) for path in paths]
        for extra in ({}, {"ca.crt.pem": "A", "controller_sn": "SN2"}, {"ca.crt.pem": 1}):
            issue = {"ok": True, "device.crt.pem": "C", "device.key.pem": "K", **extra}
            with self.subTest(extra=extra), \
                    mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                    mock.patch.object(api.urllib.request, "urlopen",
                                      return_value=_Resp(json.dumps(issue).encode())):
                self.assertFalse(api.complete_link()["ok"])
                self.assertEqual([self.read(path) for path in paths], before)

    def test_new_enrollment_waits_for_a_pending_reset(self):
        self.seed_binding()
        binding_sources.write_pending(C.REFUSAL_CLASS_UNLINKED, C.UNLINK_REFUSAL)
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP) as probe:
            for operation in (api.start_link, api.complete_link):
                self.assertEqual(operation()["error"], "wipe_failed")
            probe.assert_not_called()
        self.assertTrue(binding_sources.read_pending()[0])

    def seed_marker(self):
        config_store.set_unlink_marker("2026-09-02T10:00:00Z", "unlinked", "controller_unlink")

    def test_complete_link_clears_the_marker(self):
        self.seed_marker()
        api._save_pending_claim({"claim_token": "tok", "controller_sn": "SN1"})
        issue = {"ok": True, "device.crt.pem": "C", "device.key.pem": "K", "ca.crt.pem": "A"}
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen",
                                  return_value=_Resp(json.dumps(issue).encode("utf-8"))):
            result = api.complete_link()
        self.assertTrue(result["ok"])
        self.assertEqual(self.marker(), ("", "", ""))

    def test_start_link_clears_the_marker(self):
        self.seed_marker()
        enroll = {"ok": True, "claim_token": "t2", "registration_url": "https://u", "expires_in": 600}
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP), \
                mock.patch.object(api.urllib.request, "urlopen",
                                  return_value=_Resp(json.dumps(enroll).encode("utf-8"))):
            result = api.start_link()
        self.assertTrue(result["ok"])
        self.assertEqual(self.marker(), ("", "", ""))

    def test_a_failed_rebind_does_not_clear_the_marker(self):
        self.seed_marker()
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_DOWN):
            self.assertFalse(api.start_link()["ok"])
            self.assertFalse(api.complete_link()["ok"])
        self.assertEqual(self.marker()[0], "2026-09-02T10:00:00Z")


class TestMarkerStore(_BindingBase):
    def test_set_and_clear_round_trip(self):
        self.assertEqual(self.marker(), ("", "", ""))
        config_store.set_unlink_marker("2026-09-02T10:00:00Z", "unlinked", "controller_unlink")
        self.assertEqual(
            self.marker(), ("2026-09-02T10:00:00Z", "unlinked", "controller_unlink"))
        config_store.clear_unlink_marker()
        self.assertEqual(self.marker(), ("", "", ""))
        text = self.read(C.CLIENT_CONF).decode("utf-8")
        for key in C.UNLINK_MARKER_KEYS:
            self.assertNotIn(key, text)

    def test_clearing_an_absent_marker_does_not_rewrite_the_file(self):
        before = self.read(C.CLIENT_CONF)
        config_store.clear_unlink_marker()
        self.assertEqual(self.read(C.CLIENT_CONF), before)


class TestUnlinkedStatusEndToEnd(_BindingBase):
    def test_the_card_reads_unlinked_and_not_linked(self):
        """The reported symptom was «Статус: привязан» beside «Шлюз
        недоступен»: alice.js treats a certificate on disk as proof of
        binding. After the wipe the API must report neither."""
        self.seed_binding()
        self.reset()
        client_main._unlinked.set()
        client_main._write_status(C.STATE_UNLINKED, message=C.UNLINKED_MESSAGE,
                                  client_enabled=True)
        with mock.patch.object(api, "probe_gateway", return_value=PROBE_UP):
            cfg = api.full_config()
        self.assertEqual(cfg["link"]["state"], C.STATE_UNLINKED)
        self.assertFalse(cfg["link"]["linked"])
        self.assertIs(cfg["mtls"]["cert_present"], False)
        self.assertIsNone(cfg["link"]["registration_url"])
        # client_enabled stays ON: alice.js hides the whole link row when it is
        # off, and that row carries the «Привязать» button the next owner needs.
        self.assertTrue(cfg["client_enabled"])


if __name__ == "__main__":
    unittest.main()
