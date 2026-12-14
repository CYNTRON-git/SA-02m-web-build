"""SA-02m stable feed, version check and pinned download for the signed-file runner."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import PackageError, semver
from . import transaction as tx
from .upload_receive import DEFAULT_MAX_FILE
from .validate_package import read_package_sha256, validate_package

SITE = "https://cyntron.ru/upload/medialibrary/cyntron/firmware/sa02m/"
REPOSITORY = "CYNTRON-git/SA-02m-web-build"
CHECK_FILE = Path("/var/lib/sa02m-web-build/check.json")
VERSION_FILE = Path("/var/www/network_config/VERSION")
VERSION = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){2,3}")
COMMIT = re.compile("[0-9a-f]{40}")
IDENTITY = {"product": "SA-02m", "model": "A40i", "arch": "armv7l"}
MANIFEST_KEYS = (*IDENTITY, "version", "min_version", "min_updater", "repo_commit")


def validate_release(data: dict) -> dict:
    """The index selects bytes at one fixed origin. It cannot provide a URL."""
    keys = set(MANIFEST_KEYS) | {"schema", "channel", "file", "size", "sha256"}
    if (not isinstance(data, dict) or set(data) != keys
            or type(data["schema"]) is not int or data["schema"] != 1
            or data["channel"] != "stable"
            or any(data[k] != v for k, v in IDENTITY.items())):
        raise ValueError("unexpected release schema, target or channel")
    for field in ("version", "min_updater", "min_version"):
        if not isinstance(data[field], str) or not VERSION.fullmatch(data[field]):
            raise ValueError("invalid " + field)
    if (not semver.gt(data["version"], data["min_version"])
            or not semver.ge(data["version"], data["min_updater"])
            or data["file"] not in ("SA-02m-update-" + data["version"] + ".sa02m",
                                     "SA-02m-update-" + data["version"] + ".fit")
            or type(data["size"]) is not int or not 0 < data["size"] <= DEFAULT_MAX_FILE
            or not isinstance(data["repo_commit"], str) or not COMMIT.fullmatch(data["repo_commit"])
            or not isinstance(data["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", data["sha256"])):
        raise ValueError("invalid release metadata")
    return data


def version_at(path: Path) -> str:
    try:
        return next((line.strip() for line in path.read_text().splitlines()
                     if VERSION.fullmatch(line.strip())), "")
    except (OSError, UnicodeError):
        return ""


def _fetch(url, dest, limit, seconds):
    # curl supplies an overall deadline (including slow responses and DNS).
    # Disable user curlrc and redirects. Never accept HTML error pages as files.
    try:
        p = subprocess.run(
            ["curl", "-q", "-sS", "--proto", "=https", "--max-time", str(seconds),
             "--connect-timeout", "4", "--max-filesize", str(limit), "-A", "sa02m-update/2",
             "-o", str(dest), "-w", "%{http_code}", url],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=seconds + 1)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConnectionError("transport unavailable") from exc
    if p.stdout in (b"404", b"410", b"408", b"429") or p.stdout.startswith(b"5"):
        raise ConnectionError("channel unavailable")
    if p.returncode in (5, 6, 7, 28, 52, 55, 56):
        raise ConnectionError("network unavailable")
    if p.returncode or p.stdout != b"200" or dest.stat().st_size > limit:
        raise ValueError("invalid HTTPS response")


def _read(url, seconds=4):
    with tempfile.TemporaryDirectory(prefix="sa02m-check-") as tmp:
        target = Path(tmp) / "response"
        _fetch(url, target, 65536, seconds)
        return target.read_text(encoding="utf-8")


def _github(branch, repo):
    ref = "refs/heads/" + branch
    try:
        proc = subprocess.run(["git", "ls-remote", repo, ref],
                              capture_output=True, text=True, check=True, timeout=4,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        commit, _, name = proc.stdout.rstrip("\n").partition("\t")
        if name != ref:
            commit = ""
    except (OSError, subprocess.SubprocessError):
        commit = ""
    if not COMMIT.fullmatch(commit):
        # A full commit can include a diff far larger than the 64 KiB check limit.
        api = "https://api.github.com/repos/" + REPOSITORY + "/git/ref/heads/"
        answer = json.loads(_read(api + quote(branch, safe="")))
        obj = answer.get("object") if isinstance(answer, dict) and answer.get("ref") == ref else None
        commit = obj.get("sha") if isinstance(obj, dict) and obj.get("type") == "commit" else None
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError("invalid GitHub commit")
    raw = "https://raw.githubusercontent.com/" + REPOSITORY + "/" + commit
    body = _read(raw + "/www/network_config/VERSION")
    version = next((line.strip() for line in body.splitlines() if VERSION.fullmatch(line.strip())), "")
    if not version:
        raise ValueError("invalid GitHub version")
    return commit, version


def _selection(result):
    # Stable across hourly checks for the same artifact, independent of time.
    fields = ("source", "branch", "deployed_version", "remote_version", "remote_commit", "release")
    raw = json.dumps([result.get(k) for k in fields], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def check(installed, updater, branch, repo):
    result = dict(branch=branch, source=None, remote_commit=None, remote_version=None,
                  deployed_version=installed or None, update_available=None, error="")
    if not VERSION.fullmatch(installed):
        return dict(result, error="invalid_local_version")
    if branch == "main":
        try:
            release = validate_release(json.loads(_read(SITE + "index.json")))
        except ConnectionError:
            pass
        except (ValueError, OSError, RecursionError):
            return dict(result, source="site", error="invalid_catalog")
        else:
            if semver.gt(release["version"], installed) and (
                    not semver.ge(updater, release["min_updater"])
                    or not semver.ge(installed, release["min_version"])):
                return dict(result, source="site", error="incompatible_update")
            result.update(source="site", release=release, remote_version=release["version"],
                          remote_commit=release["repo_commit"])
    if not result["source"]:
        try:
            commit, version = _github(branch, repo)
        except (OSError, ValueError, RecursionError):
            return dict(result, error="network_or_git_failed")
        result.update(source="github", remote_version=version, remote_commit=commit)
    result["update_available"] = semver.gt(result["remote_version"], installed)
    result["selection"] = _selection(result)
    return result


def write_check(directory, state, installed, branch, repo):
    try:
        label = (directory / "deployed_commit").read_text().strip()[:128]
    except (OSError, UnicodeError):
        label = ""
    deployed = label if re.fullmatch("[a-f0-9]{7,40}", label) else None
    result = check(installed, version_at(state / "runner.version") or installed, branch, repo)
    result.update(checked_at=tx.utc_now_iso(), deployed_commit=deployed,
                  deployed_label=None if deployed else label or None)
    tx.atomic_write_json(directory / "check.json", result)
    if result["error"]:
        print(result["error"])


def reserve(path, installed, selection=""):
    """Recheck the root-owned result under the controller lock, then freeze it."""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(obj, dict):
            raise ValueError
        stamp = datetime.strptime(obj["checked_at"], "%Y-%m-%dT%H:%M:%SZ")
        age = time.time() - stamp.replace(tzinfo=timezone.utc).timestamp()
        version, commit = obj["remote_version"], obj["remote_commit"]
        if (not -3600 <= age <= 86400 or obj.get("error") or obj["update_available"] is not True
                or not VERSION.fullmatch(installed) or installed != obj["deployed_version"]
                or not VERSION.fullmatch(version) or not semver.gt(version, installed)
                or not COMMIT.fullmatch(commit) or obj["source"] not in ("site", "github")
                or obj["selection"] != _selection(obj) or (selection and obj["selection"] != selection)):
            raise ValueError
        site = obj["source"] == "site"
        if site:
            release = validate_release(obj["release"])
            if obj["branch"] != "main" or (release["version"], release["repo_commit"]) != (version, commit):
                raise ValueError
    except (ValueError, OSError, TypeError, KeyError, RecursionError) as exc:
        raise PackageError("E_CHECK_STALE", "check again before applying") from exc
    # Retain the file journal vocabulary for older recovery runners.
    txn = tx.default_transaction(source="file" if site else "github", stage="validating",
                                 package_path="", target_version=version, target_commit=commit,
                                 previous_version=installed)
    txn.update(download_source=obj["source"], selection=obj["selection"], download_pending=True)
    if site:
        txn["release"] = release
    return txn


def download(state, version_file=VERSION_FILE, **validator_options):
    """Called only with the launcher's update lock held, before runner exec."""
    txn = tx.load_transaction(state)
    if (not txn or txn["stage"] != "validating" or txn["source"] != "file"
            or txn.get("download_source") != "site" or txn.get("download_pending") is not True):
        raise PackageError("E_LOCK", "no pending site download")
    release = validate_release(txn["release"])
    incoming = state / "incoming"
    incoming.mkdir(mode=0o700, exist_ok=True)
    installed = version_at(version_file)
    updater = version_at(state / "runner.version") or installed
    if installed != txn["previous_version"]:
        raise PackageError("E_COMPAT", "installed version changed")
    with tempfile.TemporaryDirectory(dir=incoming, prefix="download-") as tmp:
        path = Path(tmp) / "release.sa02m"
        _fetch(SITE + release["file"], path, release["size"], 180)
        if path.stat().st_size != release["size"] or read_package_sha256(path) != release["sha256"]:
            raise PackageError("E_HASH", "site package size or digest mismatch")
        options = dict(installed_version=installed, runner_version=updater,
                       check_compat=True, **validator_options)
        if release["file"].endswith(".fit"):
            from .fit import validate_fit
            inner = Path(tmp) / "signed.sa02m"
            info = validate_fit(path, package_out=inner, **options)
            path = inner
        else:
            info = validate_package(path, **options)
        if not info["signature_ok"] or any(info["manifest"][k] != release[k] for k in MANIFEST_KEYS):
            raise PackageError("E_COMPAT", "signed manifest differs from checked release")
        dest = incoming / "package.sa02m"
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(path, dest)
        txn.update(package_path=str(dest), signature_ok=True, download_pending=False)
        tx.save_transaction(txn, state)
