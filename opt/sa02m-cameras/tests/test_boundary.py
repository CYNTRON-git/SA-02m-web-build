"""Exercise the shipped route allowlist and the isolated camera reset function."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ETC = ROOT.parents[1] / "etc"


def directives(path):
    return "\n".join(line.strip() for line in path.read_text().splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))


class CameraBoundary(unittest.TestCase):
    """Static checks and the common Python/PCRE regex subset, without a network listener."""

    def setUp(self):
        self.gate = directives(ROOT / "gate.inc")
        self.routes = directives(ROOT / "routes.v1.conf")
        self.site = directives(ETC / "nginx/network_config.conf")

    def test_every_public_route_needs_lan_and_panel_cookie(self):
        self.assertIn("include /etc/sa02m-cameras/routes.*.conf;", self.site.splitlines())
        self.assertEqual([line for line in self.site.splitlines() if "/api/cameras" in line],
                         ["location ^~ /api/cameras/ { return 404; }"])
        self.assertNotIn("/sa02m-cameras/catalog", self.site)
        self.assertNotRegex(self.site + self.routes + self.gate, r"\bsatisfy\s+any\s*;")
        locations = re.findall(r"^location (.+?) \{\n(.*?)^\}", self.routes, re.M | re.S)
        endpoint, check = locations.pop()
        self.assertEqual(endpoint, "= /_camera_session")
        self.assertIn("internal;", check.splitlines())
        self.assertIn("proxy_pass http://unix:/run/sa02m-camera-settings/session.sock:/_camera_session;", check.splitlines())
        for line in ("proxy_set_header Cookie $http_cookie;", "proxy_method GET;", "proxy_pass_request_body off;",
                     'proxy_set_header Content-Length "";', "proxy_pass_request_headers off;"):
            self.assertIn(line, check.splitlines())
        self.assertEqual([name for name, _ in locations],
                         ["= /api/cameras/v1/catalog.json", "^~ /api/cameras/v1/", "= /api/cameras/v1/settings",
                          "= /api/cameras/v1/discover"])
        for _, body in locations:
            self.assertIn("include /etc/sa02m-cameras/gate.inc;", body.splitlines())
            self.assertNotRegex(body + self.gate, r"\bauth_request\s+off|\breturn\s+[23]|\brewrite\s")
        self.assertIn("alias /etc/sa02m-cameras/catalog.json;", locations[0][1].splitlines())
        for _, body in locations[:2]:
            self.assertIn("if (-f /etc/sa02m-cameras/.camera-transaction) { return 503; }", body.splitlines())
        for _, upstream in locations[2:]:
            editor = upstream.splitlines()
            self.assertIn("proxy_pass http://unix:/run/sa02m-camera-settings/api.sock;", editor)
            self.assertIn("proxy_pass_request_headers off;", editor)
            self.assertIn("proxy_set_header Cookie $http_cookie;", editor)
            self.assertIn("proxy_set_header X-SA02M-CSRF $http_x_sa02m_csrf;", editor)
            self.assertNotIn("include /etc/sa02m-cameras/nginx.inc;", editor)
        self.assertIn("client_max_body_size 1k;", locations[3][1].splitlines())
        self.assertIn("proxy_read_timeout 15s;", locations[3][1].splitlines())
        self.assertIn("limit_conn sa02m_camera_sess 6;", self.gate.splitlines())
        self.assertEqual(re.findall(r"^(?:allow|deny|auth_request) .*?;", self.gate, re.M),
                         ["allow 10.0.0.0/8;", "allow 172.16.0.0/12;", "allow 192.168.0.0/16;",
                          "deny all;", "auth_request /_camera_session;"])
        self.assertNotRegex(check, r"\breturn\s+2")

    def test_boundary_headers_and_methods(self):
        for header in ("forwarded", "x_forwarded_host", "x_forwarded_for", "x_forwarded_proto"):
            # A truthiness check on a header would admit the nonempty value "0".
            self.assertIn('if ($http_' + header + ' != "") { return 403; }', self.gate.splitlines())
        site = re.search(r'if \(\$http_sec_fetch_site !~\* "([^"]+)"\) \{ return 403; \}', self.gate)[1]
        for value in ("", "same-origin", "none"):
            self.assertTrue(re.search(site, value, re.I | re.ASCII))
        for value in ("0", "cross-site", "same-site", "CROSS-SITE", "same-origin,cross-site", "other"):
            self.assertFalse(re.search(site, value, re.I | re.ASCII))
        methods = re.findall(r'if \(\$request_method !~ (\S+)\) \{ return 405; \}', self.routes)
        self.assertEqual(len(methods), 4)
        for method, allowed in zip(methods, (("GET", "HEAD"), ("GET", "HEAD"), ("GET", "PUT"), ("POST",))):
            for value in ("GET", "HEAD", "POST", "PUT", "OPTIONS", "DELETE", "TARGET", "HEADX"):
                self.assertEqual(bool(re.search(method, value)), value in allowed)
        for clause in ('add_header Cache-Control "private, no-store" always;',
                       'add_header Cross-Origin-Resource-Policy "same-origin" always;', 'access_log off;'):
            self.assertIn(clause, self.gate.splitlines())

    def test_only_playlists_and_fmp4_for_named_sources(self):
        pattern = re.search(r'if \(\$uri !~ "([^"]+)"\) \{ return 404; \}', self.routes)[1]
        prefix = "/api/cameras/v1/"
        for camera in ("a", "front-1_a", "z" * 32):
            for asset in ("index.m3u8", "video1_stream.m3u8", "ab9_video1_init.mp4", "ab9_video1_seg21.mp4"):
                self.assertTrue(re.search(pattern, prefix + camera + "/" + asset))
        for tail in ("", "catalog.json", "mediamtx.yml", "nginx.inc", "gate.inc", "routes.v1.conf",
                     "v3/config/get", "../index.m3u8", "Upper/index.m3u8", "9/index.m3u8",
                     "a" * 33 + "/index.m3u8", "a//index.m3u8", "a/", "a/index.html", "a/indexXm3u8",
                     "a/index.m3u8.bak", "a/index.m3u8/extra", "a/%2e%2e/nginx.inc", "a/../catalog.json",
                     "a/whep", "a/whip", "a/video1.ts", "a/video1_stream.m3u8.json", "a/audio1_stream.m3u8",
                     "a/x_video1_seg.mp4", "a/x_video1_seg-1.mp4", "a/x_video1_init.mp4/x"):
            self.assertFalse(re.search(pattern, prefix + tail), tail)
        self.assertFalse(re.search(pattern, "/other" + prefix + "a/index.m3u8"))

    def test_shared_origin_discards_queries_without_redirecting_off_panel(self):
        checks = [line for line in self.routes.splitlines() if 'set $args' in line]
        self.assertEqual(checks, ['set $args "";'])
        self.assertIn("proxy_hide_header Location;", self.routes.splitlines())
        self.assertIn("proxy_hide_header Set-Cookie;", self.routes.splitlines())

    def test_only_the_private_fixed_upstream_gets_service_auth(self):
        upstream = re.findall(r"^proxy_pass http://(127[.]0[.]0[.]1:[0-9]+)/;", self.routes, re.M)
        self.assertEqual(len(upstream), 1)
        self.assertNotIn(upstream[0], self.site)
        self.assertIn(f"proxy_set_header Host {upstream[0]};", self.routes.splitlines())
        for directive in ("proxy_pass_request_headers off;", "proxy_pass_request_body off;",
                          'proxy_set_header Content-Length "";', "include /etc/sa02m-cameras/nginx.inc;",
                          "proxy_ignore_headers X-Accel-Redirect;"):
            self.assertIn(directive, self.routes.splitlines())
        self.assertNotRegex(self.routes.split("location = /api/cameras/v1/settings")[0], r"proxy_set_header\s+(?:Authorization|Cookie|Origin|X-Forwarded-)")
        for header in ("Set-Cookie", "Access-Control-Allow-Origin", "WWW-Authenticate", "Location"):
            self.assertIn(f"proxy_hide_header {header};", self.routes.splitlines())


class CameraReset(unittest.TestCase):
    # Extract the owner-state functions. Never source the runner or contact PID 1.
    STUBS = r"""
set -eo pipefail
RESTART_UNITS=()
RESUME_UNITS=()
QUIESCED_UNITS=()
JOURNAL_DIR=$PWD
HK_UNIT=homekit
HC_UNIT=connect
RULES_UNIT=rules
AU_UNIT=audio
HK_CONF=$PWD/absent-hk
HC_CONF=$PWD/absent-hc
log() { :; }
txn_write() { :; }
cleanup_imaging_lock() { :; }
homekit_installed() { return 0; }
homeconnect_installed() { return 0; }
audio_installed() { return 1; }
rules_installed() { return 1; }
wipe_homekit_pairings() { /bin/unlink pairings; }
wipe_homeconnect_signin() { /bin/unlink sign_in; }
wipe_agent_api_identity() {
  /bin/unlink tokens
  if [ "$RACE" = 1 ]; then
    /bin/unlink stopped-sa02m-cameras.service
    echo "new" > "$DEST/nginx.inc"
  fi
}
reset_control() { shift; "$@"; }
systemctl() {
  echo "$1 $2" >> trace
  case "$1" in
    stop) : > "stopped-$2" ;;
    is-active)
      if [ -f "stopped-$2" ]; then
        if [ "$2" = "$TARGET" ]; then echo "$AFTER"; else echo inactive; fi
      elif [ "$2" = "$TARGET" ]; then echo "$BEFORE"
      elif [ "$2" = homekit ]; then echo active
      else echo inactive; fi ;;
    start) return 0 ;;
    *) exit 89 ;;
  esac
}
fr_safe() {
  [ "$2" = "$DEST" ] && [ ! -L "$2" ] && [ -d "$2" ] || exit 90
  if [ "$1" = check-dir ]; then return 0; fi
  [ "$1" = remove-name ] || exit 91
  case "$3" in ''|.|..|*/*) exit 92 ;; esac
  echo "remove $3" >> trace
  [ "$3" != "$REFUSE" ] || return 0
  if [ -L "$2/$3" ] || [ -f "$2/$3" ]; then /bin/unlink "$2/$3"; fi
}
"""
    FILES = ("routes.v1.conf", "catalog.json", "mediamtx.yml", "nginx.inc", "gate.inc",
             "allowed-hosts", ".camera-next", ".camera-transaction")

    def execute(self, *, before="active", after="inactive", refuse="", invalid="", success=True,
                race=False, target="sa02m-cameras.service"):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            registry = root / "registry"
            sentinel = root / "unrelated"
            sentinel.write_bytes(b"keep")
            if invalid == "symlink":
                registry.symlink_to(root)
            elif invalid != "absent":
                registry.mkdir()
                for name in self.FILES:
                    if name == invalid:
                        (registry / name).mkdir()
                    elif name == "gate.inc":
                        (registry / name).symlink_to(sentinel)
                    else:
                        (registry / name).write_bytes(b"fixture")
                (registry / "other.conf").write_bytes(b"keep")
            owners = [root / key for key in ("pairings", "sign_in", "tokens")]
            for owner in owners:
                owner.write_bytes(b"owner")
            runner = (ETC / "sa02m-factory-reset-runner.sh").read_text()
            names = ["unit_stopped", "remember_if_active", "restart_stopped_units", "erasable_name",
                     "quiesce_homekit", "quiesce_homeconnect", "erase_camera_registry",
                     "resume_quiesced_units", "erase_owner_state", "fail", "rollback_from_journal"]
            names.append("quiesce_cameras")
            assignments = re.findall(r"^CAMERA_[A-Z_]+=.+$", runner, re.M)
            functions = [re.search(r"^" + name + r"\(\) \{.*?^\}", runner, re.M | re.S)[0] for name in names]
            body = "\n".join(assignments + functions)
            self.assertEqual(body.count("/etc/sa02m-cameras"), 1)
            code = self.STUBS + body.replace("/etc/sa02m-cameras", '"$DEST"') + "\nerase_owner_state\n"
            run = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-c", code], timeout=5,
                                 capture_output=True, cwd=root, env={"PATH": "/nonexistent",
                                 "DEST": str(registry), "BEFORE": before, "AFTER": after,
                                 "REFUSE": refuse, "RACE": str(int(race)), "TARGET": target})
            self.assertEqual(run.returncode, 0 if success else 1, run.stderr)
            self.assertEqual(sentinel.read_bytes(), b"keep")
            for owner in owners:
                if success:
                    self.assertFalse(owner.exists())
                else:
                    self.assertEqual(owner.read_bytes(), b"owner")
            if registry.is_dir() and not registry.is_symlink():
                self.assertEqual((registry / "other.conf").read_bytes(), b"keep")
                if success:
                    self.assertEqual(list(registry.iterdir()), [registry / "other.conf"])
                elif not refuse:
                    self.assertTrue(all((registry / name).exists() for name in self.FILES))
            return (root / "trace").read_text().splitlines()

    def test_no_camera_service_actions_if_absent_or_preflight_refuses(self):
        for invalid in ("absent", "symlink", *self.FILES):
            with self.subTest(invalid=invalid):
                trace = self.execute(invalid=invalid, success=invalid == "absent")
                self.assertNotIn("sa02m-cameras.service", " ".join(trace))
                self.assertNotIn("sa02m-camera-settings.service", " ".join(trace))
                self.assertNotIn("remove", " ".join(trace))

    def test_camera_refusal_keeps_all_owner_files_and_rolls_back_only_active_units(self):
        for before in ("active", "inactive"):
            for after in ("active", "deactivating", "", "unknown"):
                with self.subTest(before=before, after=after):
                    trace = self.execute(before=before, after=after, success=False)
                    self.assertNotIn("remove", " ".join(trace))
                    self.assertIn("stop sa02m-cameras.service", trace)
                    expected = ["start homekit"]
                    if before == "active":
                        expected.append("start sa02m-cameras.service")
                    self.assertEqual([x for x in trace if x.startswith("start ")], expected)

    def test_settings_refusal_preserves_camera_configuration_and_owner_state(self):
        trace = self.execute(target="sa02m-camera-settings.service", after="active", success=False)
        self.assertIn("stop sa02m-camera-settings.service", trace)
        self.assertNotIn("stop sa02m-cameras.service", trace)
        self.assertIn("start sa02m-camera-settings.service", trace)
        self.assertNotIn("remove", " ".join(trace))

    def test_camera_not_resumed_after_success_and_only_registered_files_erased(self):
        trace = self.execute()
        self.assertEqual([x for x in trace if "sa02m-camera-settings" in x], [
            "is-active sa02m-camera-settings.service", "stop sa02m-camera-settings.service",
            "is-active sa02m-camera-settings.service", "is-active sa02m-camera-settings.service"])
        self.assertEqual([x for x in trace if "sa02m-cameras" in x or x.startswith("remove ")], [
            "is-active sa02m-cameras.service", "stop sa02m-cameras.service",
            "is-active sa02m-cameras.service", *["remove " + name for name in self.FILES],
            "is-active sa02m-cameras.service",
        ])

    def test_restarted_relay_is_stopped_and_erased_again(self):
        trace = self.execute(race=True)
        self.assertEqual(trace.count("stop sa02m-cameras.service"), 2)
        self.assertEqual(trace.count("remove nginx.inc"), 2)
        self.assertNotIn("start sa02m-cameras.service", trace)

    def test_postcondition_refuses_retained_route_before_wiping_other_services(self):
        self.execute(refuse="routes.v1.conf", success=False)


if __name__ == "__main__":
    unittest.main()
