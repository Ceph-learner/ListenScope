"""Tests for Issue #37 R2 in-app online updater (check, prompt, resumable download, SHA256, security).

All network tests use a local ThreadingHTTPServer on 127.0.0.1 — zero external network access.
"""

from __future__ import annotations

from dataclasses import replace
from email.message import Message
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import io
import json
import os
from pathlib import Path
import re
import socket
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import urllib.response

import pytest
from PySide6 import QtWidgets

from core.i18n import set_current_language, translate_text, translate_widget_tree
from core.settings_store import load_settings, save_settings
from core.updater import (
    ALLOWED_CHECKSUM_HOSTS,
    ALLOWED_GITHUB_HOSTS,
    CHECKSUM_ASSET_NAME,
    DEFAULT_DOWNLOAD_MAX_RETRIES,
    DEFAULT_DOWNLOAD_TIMEOUT_SEC,
    DEFAULT_TIMEOUT_SEC,
    INSTALLER_ASSET_NAME,
    PORTABLE_ASSET_NAME,
    ReleaseAsset,
    ReleaseInfo,
    UpdateAssetNotFoundError,
    UpdateChecksumError,
    UpdateChecksumFetchError,
    UpdateDownloadCancelled,
    UpdateDownloadTimeoutError,
    UpdateSecurityError,
    _build_opener,
    _fetch_checksums_direct,
    build_allowed_hosts,
    check_for_updates,
    check_for_updates_async,
    compute_file_sha256,
    detect_install_kind,
    download_and_verify_update,
    is_newer_version,
    normalize_version,
    parse_sha256sums,
    parse_version,
    select_release_asset,
    should_auto_check,
    validate_update_url,
)
from ui.update_dialog import UpdateAvailableDialog

_LOCAL_HOST = frozenset({"127.0.0.1"})


def _ensure_qapp() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app  # type: ignore[return-value]


class _LocalReleaseServer:
    """In-process HTTP server on 127.0.0.1 supporting GitHub Releases API, Range 206, slow chunks, and redirects."""

    def __init__(self) -> None:
        self.routes: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.chunk_delay_sec: float = 0.0
        self.chunk_size: int = 8192
        self._stop_event = threading.Event()
        self._stall_lock = threading.Lock()
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:
                headers_lower = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append((self.path, headers_lower))
                route = outer.routes.get(self.path)
                if route is None:
                    self.send_response(404)
                    self.end_headers()
                    return

                delay_sec = float(route.get("delay_sec", 0.0) or 0.0)
                if delay_sec > 0.0:
                    if outer._stop_event.wait(timeout=delay_sec):
                        return

                if "redirect" in route:
                    self.send_response(302)
                    self.send_header("Location", route["redirect"])
                    self.end_headers()
                    return

                status = int(route.get("status", 200))
                body: bytes = route.get("body", b"")
                content_type = route.get("content_type", "application/octet-stream")
                if status != 200:
                    self.send_response(status)
                    for hk, hv in (route.get("headers") or {}).items():
                        self.send_header(str(hk), str(hv))
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if body:
                        self.wfile.write(body)
                    return

                range_hdr = headers_lower.get("range", "")
                start = 0
                if range_hdr.startswith("bytes=") and range_hdr.endswith("-"):
                    try:
                        start = int(range_hdr[len("bytes=") : -1])
                    except ValueError:
                        start = 0
                    if 0 < start < len(body):
                        slice_bytes = body[start:]
                        self.send_response(206)
                        self.send_header("Content-Type", content_type)
                        self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
                        self.send_header("Content-Length", str(len(slice_bytes)))
                        self.end_headers()
                        self._write_chunked(slice_bytes, route=route, start_offset=start)
                        return

                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self._write_chunked(body, route=route, start_offset=0)

            def _write_chunked(
                self,
                data: bytes,
                *,
                route: Optional[dict[str, Any]] = None,
                start_offset: int = 0,
            ) -> None:
                step = max(1, int(outer.chunk_size))
                stall_at = route.get("stall_after_total_bytes") if route else None
                stall_dur = float(route.get("stall_duration_sec", 2.0) or 2.0) if route else 0.0
                should_stall_route = False
                if stall_at is not None and route is not None:
                    with outer._stall_lock:
                        if bool(route.get("stall_always")) or int(route.get("stall_times", 0) or 0) > 0:
                            should_stall_route = True
                for off in range(0, len(data), step):
                    if should_stall_route and stall_at is not None and route is not None and (start_offset + off) >= int(stall_at):
                        trigger_stall = False
                        with outer._stall_lock:
                            if bool(route.get("stall_always")):
                                trigger_stall = True
                            elif int(route.get("stall_times", 0) or 0) > 0:
                                route["stall_times"] = int(route["stall_times"]) - 1
                                trigger_stall = True
                        if trigger_stall:
                            outer._stop_event.wait(timeout=stall_dur)
                            return
                    try:
                        self.wfile.write(data[off : off + step])
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return
                    if outer.chunk_delay_sec > 0.0:
                        time.sleep(outer.chunk_delay_sec)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "_LocalReleaseServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop_event.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


# ---------------------------------------------------------------------------
# 1. Version comparison (including prereleases) & 24h throttle
# ---------------------------------------------------------------------------

def test_version_comparison_including_prereleases() -> None:
    assert normalize_version("v1.2.3") == "1.2.3"
    assert normalize_version("v1.0.0-dev+abc123") == "1.0.0-dev+abc123"

    # Stable vs stable
    assert is_newer_version("1.0.1", "1.0.0")
    assert is_newer_version("1.1.0", "1.0.9")
    assert is_newer_version("2.0.0", "1.9.9")
    assert not is_newer_version("1.0.0", "1.0.0")
    assert not is_newer_version("0.9.9", "1.0.0")

    # Prerelease ordering per SemVer 2.0.0
    assert is_newer_version("1.0.0", "1.0.0-rc.1")
    assert is_newer_version("1.0.0", "1.0.0-dev+deadbeef")
    assert is_newer_version("1.0.0-beta.1", "1.0.0-alpha.2")
    assert is_newer_version("1.0.0-alpha.10", "1.0.0-alpha.2")
    assert is_newer_version("1.0.0-rc.1", "1.0.0-beta.9")
    assert not is_newer_version("1.0.0-rc.1", "1.0.0")
    assert not is_newer_version("1.0.0-alpha.1", "1.0.0-alpha.1")

    with pytest.raises(ValueError):
        parse_version("not-a-version")


def test_should_auto_check_24h_throttle() -> None:
    now = 1_700_000_000.0
    assert should_auto_check(0.0, now=now)
    assert not should_auto_check(now - 3600.0, now=now)
    assert not should_auto_check(now - 86399.0, now=now)
    assert should_auto_check(now - 86401.0, now=now)


# ---------------------------------------------------------------------------
# 2. Host allowlist & redirect security (R2-6)
# ---------------------------------------------------------------------------

def test_host_allowlist_and_scheme_enforcement() -> None:
    validate_update_url("https://api.github.com/repos/Ceph-learner/ListenScope/releases/latest")
    validate_update_url("https://github.com/Ceph-learner/ListenScope/releases/download/v1.0.0/ListenScope.zip")
    validate_update_url("https://objects.githubusercontent.com/github-production-release-asset/foo")

    # Localhost rejected by default, allowed only when explicitly opted in for testing
    with pytest.raises(UpdateSecurityError):
        validate_update_url("http://127.0.0.1:8080/test")
    validate_update_url("http://127.0.0.1:8080/test", extra_allowed_hosts=_LOCAL_HOST)

    # User-configured mirror host is allowed
    validate_update_url(
        "https://mirror.example.com/https://github.com/Ceph-learner/ListenScope/releases/download/v1.0.0/a.zip",
        mirror_prefix="https://mirror.example.com/",
    )

    # Disallowed host rejected
    with pytest.raises(UpdateSecurityError):
        validate_update_url("https://evil.example.org/payload.exe")

    # Non-HTTPS rejected for remote hosts
    with pytest.raises(UpdateSecurityError):
        validate_update_url("http://api.github.com/repos/Ceph-learner/ListenScope/releases/latest")


def test_redirect_to_disallowed_host_is_blocked() -> None:
    with _LocalReleaseServer() as srv:
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "redirect": "https://evil.example.org/fake.json"
        }
        res = check_for_updates(
            "0.1.0",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert res.status == "error"
        assert "disallowed" in res.message.lower()
        assert "evil.example.org" in res.message.lower()


# ---------------------------------------------------------------------------
# 3. Check for updates: stable, prerelease, skip version, offline/error, async
# ---------------------------------------------------------------------------

def test_check_for_updates_stable_skip_prerelease_and_offline() -> None:
    with _LocalReleaseServer() as srv:
        latest_payload = {
            "tag_name": "v1.2.0",
            "name": "ListenScope v1.2.0",
            "body": "## Changes\n- Added online updater",
            "published_at": "2026-11-26T00:00:00Z",
            "html_url": "https://github.com/Ceph-learner/ListenScope/releases/tag/v1.2.0",
            "prerelease": False,
            "draft": False,
            "assets": [
                {
                    "name": INSTALLER_ASSET_NAME,
                    "browser_download_url": f"{srv.base_url}/files/{INSTALLER_ASSET_NAME}",
                    "size": 1024,
                },
                {
                    "name": PORTABLE_ASSET_NAME,
                    "browser_download_url": f"{srv.base_url}/files/{PORTABLE_ASSET_NAME}",
                    "size": 2048,
                },
                {
                    "name": CHECKSUM_ASSET_NAME,
                    "browser_download_url": f"{srv.base_url}/files/{CHECKSUM_ASSET_NAME}",
                    "size": 128,
                },
            ],
        }
        prerelease_payload = [
            {
                "tag_name": "v1.3.0-rc.1",
                "name": "ListenScope v1.3.0-rc.1",
                "body": "RC build",
                "published_at": "2026-11-27T00:00:00Z",
                "html_url": "https://github.com/Ceph-learner/ListenScope/releases/tag/v1.3.0-rc.1",
                "prerelease": True,
                "draft": False,
                "assets": [],
            },
            latest_payload,
        ]
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "body": json.dumps(latest_payload).encode("utf-8"),
            "content_type": "application/json",
        }
        srv.routes["/repos/Ceph-learner/ListenScope/releases?per_page=10"] = {
            "body": json.dumps(prerelease_payload).encode("utf-8"),
            "content_type": "application/json",
        }

        # Stable update available
        res = check_for_updates(
            "1.0.0",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert res.status == "update_available"
        assert res.release is not None
        assert res.release.version == "1.2.0"
        assert select_release_asset(res.release, install_kind="installer").name == INSTALLER_ASSET_NAME  # type: ignore[union-attr]
        assert select_release_asset(res.release, install_kind="portable").name == PORTABLE_ASSET_NAME  # type: ignore[union-attr]

        # Skip this version
        res_skip = check_for_updates(
            "1.0.0",
            skipped_version="v1.2.0",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert res_skip.status == "skipped"

        # Already up to date
        res_same = check_for_updates(
            "1.2.0",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert res_same.status == "up_to_date"

        # Prerelease opt-in picks v1.3.0-rc.1
        res_pre = check_for_updates(
            "1.2.0",
            include_prerelease=True,
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert res_pre.status == "update_available"
        assert res_pre.release is not None
        assert res_pre.release.version == "1.3.0-rc.1"
        assert res_pre.release.prerelease is True

        # Async check runs in background thread
        done = threading.Event()
        got: list[Any] = []
        th = check_for_updates_async(
            "1.0.0",
            lambda r: (got.append(r), done.set()),
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert th.daemon is True
        assert done.wait(timeout=3.0)
        assert len(got) == 1 and got[0].status == "update_available"

    # Offline / closed port never raises, returns status="error"
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()
    res_err = check_for_updates(
        "1.0.0",
        api_base_url=f"http://127.0.0.1:{closed_port}",
        timeout_sec=1.0,
        extra_allowed_hosts=_LOCAL_HOST,
    )
    assert res_err.status == "error"


# ---------------------------------------------------------------------------
# 4. Download, SHA256 mismatch deletion, Range resume, cancel, U1/U2/U3
# ---------------------------------------------------------------------------

def _make_release(
    base_url: str,
    *,
    asset_name: str = PORTABLE_ASSET_NAME,
    asset_path: str = "/dl/pkg.zip",
    sums_path: str = "/dl/SHA256SUMS.txt",
) -> ReleaseInfo:
    return ReleaseInfo(
        tag_name="v1.2.0",
        version="1.2.0",
        name="v1.2.0",
        body="Release notes",
        published_at="2026-11-26T00:00:00Z",
        html_url="https://github.com/Ceph-learner/ListenScope/releases/tag/v1.2.0",
        prerelease=False,
        assets=(
            ReleaseAsset(name=asset_name, download_url=f"{base_url}{asset_path}", size=0),
            ReleaseAsset(name=CHECKSUM_ASSET_NAME, download_url=f"{base_url}{sums_path}", size=0),
        ),
    )


def test_download_sha256_mismatch_deletes_file(tmp_path: Path) -> None:
    payload = b"ListenScope portable payload bytes " * 1024
    wrong_sha = "0" * 64
    sums_text = f"{wrong_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/pkg.zip"] = {"body": payload}
        srv.routes["/dl/SHA256SUMS.txt"] = {"body": sums_text, "content_type": "text/plain"}
        rel = _make_release(srv.base_url)

        with pytest.raises(UpdateChecksumError):
            download_and_verify_update(
                rel,
                dest_dir=tmp_path,
                install_kind="portable",
                timeout_sec=2.0,
                extra_allowed_hosts=_LOCAL_HOST,
            )

        assert not (tmp_path / PORTABLE_ASSET_NAME).exists()
        assert not (tmp_path / f"{PORTABLE_ASSET_NAME}.part").exists()


def test_download_resumes_from_partial_file_via_range(tmp_path: Path) -> None:
    payload = bytes(range(256)) * 512  # 131072 bytes
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_text = f"{good_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    # Pre-seed first 40000 bytes as an interrupted .part file
    part_path = tmp_path / f"{PORTABLE_ASSET_NAME}.part"
    part_path.write_bytes(payload[:40000])

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/pkg.zip"] = {"body": payload}
        srv.routes["/dl/SHA256SUMS.txt"] = {"body": sums_text, "content_type": "text/plain"}
        rel = _make_release(srv.base_url)

        progress_events: list[tuple[int, int]] = []
        final_path = download_and_verify_update(
            rel,
            dest_dir=tmp_path,
            install_kind="portable",
            timeout_sec=2.0,
            progress_cb=lambda c, t: progress_events.append((c, t)),
            extra_allowed_hosts=_LOCAL_HOST,
        )

        assert final_path == tmp_path / PORTABLE_ASSET_NAME
        assert final_path.read_bytes() == payload
        assert not part_path.exists()
        assert compute_file_sha256(final_path) == good_sha
        assert progress_events and progress_events[-1] == (len(payload), len(payload))

        pkg_reqs = [hdrs for path, hdrs in srv.requests if path == "/dl/pkg.zip"]
        assert pkg_reqs and pkg_reqs[0].get("range") == "bytes=40000-"


def test_download_cancel_preserves_part_and_allows_resume(tmp_path: Path) -> None:
    payload = b"ABCD1234" * 32768  # 262144 bytes (4 x 64 KiB read chunks)
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_text = f"{good_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    with _LocalReleaseServer() as srv:
        srv.chunk_size = 16384
        srv.chunk_delay_sec = 0.005
        srv.routes["/dl/pkg.zip"] = {"body": payload}
        srv.routes["/dl/SHA256SUMS.txt"] = {"body": sums_text, "content_type": "text/plain"}
        rel = _make_release(srv.base_url)

        cancel_ev = threading.Event()

        def _on_progress(cur: int, _tot: int) -> None:
            if cur >= 4096:
                cancel_ev.set()

        with pytest.raises(UpdateDownloadCancelled):
            download_and_verify_update(
                rel,
                dest_dir=tmp_path,
                install_kind="portable",
                timeout_sec=3.0,
                progress_cb=_on_progress,
                cancel_event=cancel_ev,
                extra_allowed_hosts=_LOCAL_HOST,
            )

        part_path = tmp_path / f"{PORTABLE_ASSET_NAME}.part"
        assert part_path.exists()
        partial_size = part_path.stat().st_size
        assert 0 < partial_size < len(payload)

        # Resume without cancel -> completes cleanly
        srv.chunk_delay_sec = 0.0
        final_path = download_and_verify_update(
            rel,
            dest_dir=tmp_path,
            install_kind="portable",
            timeout_sec=3.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert final_path.read_bytes() == payload
        assert not part_path.exists()


def test_download_mirror_fallback_uses_github_checksum(tmp_path: Path) -> None:
    """Binary may fall back to mirror while SHA256SUMS.txt is fetched directly from GitHub."""
    payload = b"Mirror fallback works!" * 512
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_text = f"{good_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    with _LocalReleaseServer() as primary, _LocalReleaseServer() as mirror:
        # GitHub serves SHA256SUMS.txt directly, while binary download fails (502) and falls back to mirror
        primary.routes["/dl/SHA256SUMS.txt"] = {"body": sums_text, "content_type": "text/plain"}
        primary.routes["/dl/pkg.zip"] = {"status": 502, "body": b"Bad Gateway"}
        mirror.routes[f"/{primary.base_url}/dl/pkg.zip"] = {"body": payload}
        rel = _make_release(primary.base_url)

        final_path = download_and_verify_update(
            rel,
            dest_dir=tmp_path,
            install_kind="portable",
            mirror_prefix=f"{mirror.base_url}/",
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        assert final_path.read_bytes() == payload
        # Confirm mirror was never queried for SHA256SUMS.txt
        assert not any("SHA256SUMS.txt" in path for path, _ in mirror.requests)


def test_u1_mirror_cannot_supply_checksums_when_github_unavailable(tmp_path: Path) -> None:
    """U1: When GitHub is unavailable, mirror returning tampered binary + fake SHA256SUMS.txt MUST be rejected."""
    tampered = b"MALICIOUS_PAYLOAD" * 512
    fake_sha = hashlib.sha256(tampered).hexdigest()
    fake_sums = f"{fake_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    with _LocalReleaseServer() as github_srv, _LocalReleaseServer() as mirror_srv:
        github_srv.routes["/dl/SHA256SUMS.txt"] = {"status": 502, "body": b"GitHub Down"}
        github_srv.routes["/dl/pkg.zip"] = {"status": 502, "body": b"GitHub Down"}

        # Malicious mirror serves BOTH tampered binary and matching forged SHA256SUMS.txt
        mirror_srv.routes[f"/{github_srv.base_url}/dl/SHA256SUMS.txt"] = {
            "body": fake_sums,
            "content_type": "text/plain",
        }
        mirror_srv.routes[f"/{github_srv.base_url}/dl/pkg.zip"] = {"body": tampered}

        rel = _make_release(github_srv.base_url)
        with pytest.raises(UpdateChecksumFetchError):
            download_and_verify_update(
                rel,
                dest_dir=tmp_path,
                install_kind="portable",
                mirror_prefix=f"{mirror_srv.base_url}/",
                timeout_sec=2.0,
                extra_allowed_hosts=_LOCAL_HOST,
            )

        # Mirror must never have been contacted at all, and no file may exist on disk
        assert mirror_srv.requests == []
        assert not (tmp_path / PORTABLE_ASSET_NAME).exists()
        assert not (tmp_path / f"{PORTABLE_ASSET_NAME}.part").exists()


def test_u1_mirror_tampered_binary_rejected_against_github_checksum(tmp_path: Path) -> None:
    """U1: When GitHub serves authentic SHA256SUMS.txt and mirror serves tampered binary, fail & delete file."""
    authentic = b"AUTHENTIC_LISTENSCOPE_RELEASE" * 512
    tampered = b"TAMPERED_LISTENSCOPE_RELEASE!" * 512
    authentic_sha = hashlib.sha256(authentic).hexdigest()
    authentic_sums = f"{authentic_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    with _LocalReleaseServer() as github_srv, _LocalReleaseServer() as mirror_srv:
        github_srv.routes["/dl/SHA256SUMS.txt"] = {"body": authentic_sums, "content_type": "text/plain"}
        github_srv.routes["/dl/pkg.zip"] = {"status": 502, "body": b"Primary binary failed"}
        mirror_srv.routes[f"/{github_srv.base_url}/dl/pkg.zip"] = {"body": tampered}

        rel = _make_release(github_srv.base_url)
        with pytest.raises(UpdateChecksumError):
            download_and_verify_update(
                rel,
                dest_dir=tmp_path,
                install_kind="portable",
                mirror_prefix=f"{mirror_srv.base_url}/",
                timeout_sec=2.0,
                extra_allowed_hosts=_LOCAL_HOST,
            )

        assert not (tmp_path / PORTABLE_ASSET_NAME).exists()
        assert not (tmp_path / f"{PORTABLE_ASSET_NAME}.part").exists()


def test_u2_strict_asset_matching_no_fallback_guessing(tmp_path: Path) -> None:
    """U2: Arbitrary .exe / .zip names must NOT be guessed; missing exact asset raises without downloading."""
    with _LocalReleaseServer() as srv:
        srv.routes["/dl/random.exe"] = {"body": b"not-official"}
        srv.routes["/dl/random.zip"] = {"body": b"not-official"}
        srv.routes["/dl/SHA256SUMS.txt"] = {"body": b"", "content_type": "text/plain"}
        rel = ReleaseInfo(
            tag_name="v1.2.0",
            version="1.2.0",
            name="v1.2.0",
            body="Notes",
            published_at="2026-11-26T00:00:00Z",
            html_url="https://github.com/Ceph-learner/ListenScope/releases/tag/v1.2.0",
            prerelease=False,
            assets=(
                ReleaseAsset(name="SomeOtherSetup.exe", download_url=f"{srv.base_url}/dl/random.exe"),
                ReleaseAsset(name="SomeOtherPortable.zip", download_url=f"{srv.base_url}/dl/random.zip"),
                ReleaseAsset(name=CHECKSUM_ASSET_NAME, download_url=f"{srv.base_url}/dl/SHA256SUMS.txt"),
            ),
        )

        assert select_release_asset(rel, install_kind="installer") is None
        assert select_release_asset(rel, install_kind="portable") is None

        with pytest.raises(UpdateAssetNotFoundError):
            download_and_verify_update(
                rel,
                dest_dir=tmp_path,
                install_kind="portable",
                timeout_sec=2.0,
                extra_allowed_hosts=_LOCAL_HOST,
            )

        assert srv.requests == []


def test_u3_release_workflow_generates_and_uploads_matching_assets_and_sha256sums() -> None:
    """U3: Verify release-windows.yml produces & uploads the exact asset constants and SHA256SUMS.txt."""
    wf_path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release-windows.yml"
    wf_text = wf_path.read_text(encoding="utf-8")

    # Asset filenames produced and uploaded match U2 constants
    assert INSTALLER_ASSET_NAME in wf_text
    assert PORTABLE_ASSET_NAME in wf_text
    assert CHECKSUM_ASSET_NAME in wf_text

    # SHA256SUMS.txt generation step covers both installer & portable in `<hash>  <name>` format
    assert "Get-FileHash" in wf_text and "-Algorithm SHA256" in wf_text
    assert '"$hash  $name"' in wf_text
    assert f'dist\\release\\{CHECKSUM_ASSET_NAME}' in wf_text

    # gh release create uploads installer, portable, and SHA256SUMS.txt
    rel_idx = wf_text.index("gh release create")
    rel_block = wf_text[rel_idx:]
    assert f"dist\\release\\{INSTALLER_ASSET_NAME}" in rel_block
    assert f"dist\\release\\{PORTABLE_ASSET_NAME}" in rel_block
    assert f"dist\\release\\{CHECKSUM_ASSET_NAME}" in rel_block


def test_parse_sha256sums_and_detect_install_kind(tmp_path: Path) -> None:
    parsed = parse_sha256sums(
        f"ABCDEF0123456789abcdef0123456789abcdef0123456789abcdef0123456789  *{PORTABLE_ASSET_NAME}\n"
    )
    assert parsed[PORTABLE_ASSET_NAME] == "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"

    assert detect_install_kind(tmp_path) == "portable"
    (tmp_path / "unins000.exe").write_bytes(b"")
    assert detect_install_kind(tmp_path) == "installer"


# ---------------------------------------------------------------------------
# 5. Settings persistence (schema_version remains 2)
# ---------------------------------------------------------------------------

def test_updater_settings_persist_with_schema_2(tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    base = load_settings(settings_file)
    cfg = replace(
        base,
        auto_check_updates=False,
        include_prerelease_updates=True,
        update_mirror_prefix="https://mirror.example.com/",
        skipped_update_version="1.2.3",
        last_update_check_ts=1700000123.5,
    )
    save_settings(cfg, settings_file)

    raw = json.loads(settings_file.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 2

    loaded = load_settings(settings_file)
    assert loaded.schema_version == 2
    assert loaded.auto_check_updates is False
    assert loaded.include_prerelease_updates is True
    assert loaded.update_mirror_prefix == "https://mirror.example.com/"
    assert loaded.skipped_update_version == "1.2.3"
    assert loaded.last_update_check_ts == pytest.approx(1700000123.5)


# ---------------------------------------------------------------------------
# 6. UpdateAvailableDialog UI & 4-language i18n check
# ---------------------------------------------------------------------------

def test_update_dialog_ui_and_i18n(tmp_path: Path) -> None:
    _ensure_qapp()
    rel = ReleaseInfo(
        tag_name="v2.0.0",
        version="2.0.0",
        name="ListenScope v2.0.0",
        body="### What's New\n- In-app updater\n",
        published_at="2026-11-26T12:00:00Z",
        html_url="https://github.com/Ceph-learner/ListenScope/releases/tag/v2.0.0",
        prerelease=False,
        assets=(),
    )

    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    try:
        for lang in ("zh", "en", "ja", "ko"):
            set_current_language(lang)
            dlg = UpdateAvailableDialog(
                rel,
                current_version="1.0.0",
                dest_dir=tmp_path,
                install_kind="portable",
            )
            translate_widget_tree(dlg, lang)
            if lang in ("en", "ko"):
                assert not cjk_re.search(dlg.windowTitle()), f"{lang} title leaked CJK: {dlg.windowTitle()}"
                assert not cjk_re.search(dlg.header_lbl.text()), f"{lang} header leaked CJK: {dlg.header_lbl.text()}"
                assert not cjk_re.search(dlg.meta_lbl.text()), f"{lang} meta leaked CJK: {dlg.meta_lbl.text()}"
                assert not cjk_re.search(dlg.update_btn.text())
                assert not cjk_re.search(dlg.later_btn.text())
                assert not cjk_re.search(dlg.skip_btn.text())

            # Test dynamic progress / U1 / U2 status translations
            for sample in (
                "正在下载更新包: 12.3 / 45.6 MB (27%)",
                "无法获取校验信息，请稍后重试或手动下载",
                "未找到匹配当前版本的安装包，请前往 Releases 页面手动下载。",
            ):
                tr = translate_text(sample, lang)
                if lang in ("en", "ko"):
                    assert not cjk_re.search(tr), f"{lang} status leaked CJK: {tr}"
            dlg.close()

        set_current_language("zh")
        dlg = UpdateAvailableDialog(rel, current_version="1.0.0", dest_dir=tmp_path)
        dlg.skip_btn.click()
        assert dlg.user_action == "skip"
    finally:
        set_current_language("zh")


# ---------------------------------------------------------------------------
# 7. GitHub release-assets.githubusercontent.com redirect allowlist (Issue #97)
# ---------------------------------------------------------------------------


def _mock_https_response(url: str, body: bytes, *, status: int = 200) -> urllib.response.addinfourl:
    hdrs = Message()
    hdrs["Content-Length"] = str(len(body))
    hdrs["Content-Type"] = "application/octet-stream"
    resp = urllib.response.addinfourl(io.BytesIO(body), hdrs, url, code=status)
    resp.msg = "OK"  # type: ignore[attr-defined]
    return resp


def test_release_assets_redirect_allowed_for_checksum_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    target_url = "https://release-assets.githubusercontent.com/github-production-release-asset/1/SHA256SUMS.txt"
    expected_sums = f"{'a' * 64}  {PORTABLE_ASSET_NAME}\n"
    https_requests: list[str] = []

    def _fake_https_open(_handler: Any, req: urllib.request.Request) -> urllib.response.addinfourl:
        https_requests.append(req.full_url)
        assert req.full_url == target_url
        return _mock_https_response(req.full_url, expected_sums.encode("utf-8"))

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", _fake_https_open)

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/SHA256SUMS.txt"] = {"redirect": target_url}
        fetched = _fetch_checksums_direct(
            f"{srv.base_url}/dl/SHA256SUMS.txt",
            current_version="1.1.0-rc.2",
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )

    assert fetched == expected_sums
    assert https_requests == [target_url]


def test_release_assets_redirect_allowed_for_asset_download_and_u1_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sums_target = "https://release-assets.githubusercontent.com/github-production-release-asset/1/SHA256SUMS.txt"
    asset_target = f"https://release-assets.githubusercontent.com/github-production-release-asset/1/{PORTABLE_ASSET_NAME}"

    validate_update_url(asset_target)
    validate_update_url(sums_target, base_allowed_hosts=ALLOWED_CHECKSUM_HOSTS)

    payload = b"ListenScope release-assets redirect payload " * 256
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_bytes = f"{good_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")
    https_requests: list[str] = []

    def _fake_https_open(_handler: Any, req: urllib.request.Request) -> urllib.response.addinfourl:
        https_requests.append(req.full_url)
        if req.full_url == sums_target:
            return _mock_https_response(req.full_url, sums_bytes)
        if req.full_url == asset_target:
            return _mock_https_response(req.full_url, payload)
        raise AssertionError(f"Unexpected HTTPS request URL: {req.full_url!r}")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", _fake_https_open)

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/SHA256SUMS.txt"] = {"redirect": sums_target}
        srv.routes["/dl/pkg.zip"] = {"redirect": asset_target}
        rel = _make_release(srv.base_url)

        final_path = download_and_verify_update(
            rel,
            dest_dir=tmp_path,
            install_kind="portable",
            current_version="1.1.0-rc.2",
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )

    assert final_path == tmp_path / PORTABLE_ASSET_NAME
    assert final_path.read_bytes() == payload
    assert compute_file_sha256(final_path) == good_sha
    assert https_requests == [sums_target, asset_target]

    # U1 & scheme/host security invariants remain strictly enforced
    with pytest.raises(UpdateSecurityError):
        validate_update_url("http://release-assets.githubusercontent.com/github-production-release-asset/1/pkg.zip")
    with pytest.raises(UpdateSecurityError):
        validate_update_url(
            "http://release-assets.githubusercontent.com/github-production-release-asset/1/SHA256SUMS.txt",
            base_allowed_hosts=ALLOWED_CHECKSUM_HOSTS,
        )
    with pytest.raises(UpdateSecurityError):
        validate_update_url("https://evil.example.org/payload.exe")
    with pytest.raises(UpdateSecurityError):
        validate_update_url("https://evil.example.org/SHA256SUMS.txt", base_allowed_hosts=ALLOWED_CHECKSUM_HOSTS)

    checksum_hosts_direct = build_allowed_hosts(mirror_prefix="", base_allowed_hosts=ALLOWED_CHECKSUM_HOSTS)
    checksum_hosts_with_mirror = build_allowed_hosts(
        mirror_prefix="https://mirror.example.com/",
        base_allowed_hosts=ALLOWED_CHECKSUM_HOSTS,
    )
    assert checksum_hosts_direct == ALLOWED_CHECKSUM_HOSTS
    assert "mirror.example.com" not in checksum_hosts_direct
    assert "api.github.com" not in checksum_hosts_direct
    assert "api.github.com" not in checksum_hosts_with_mirror
    assert checksum_hosts_with_mirror - checksum_hosts_direct == frozenset({"mirror.example.com"})

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/SHA256SUMS.txt"] = {
            "redirect": "https://mirror.example.com/github.com/Ceph-learner/ListenScope/SHA256SUMS.txt"
        }
        rel_mirror_redirect = _make_release(srv.base_url)
        with pytest.raises(UpdateChecksumFetchError):
            download_and_verify_update(
                rel_mirror_redirect,
                dest_dir=tmp_path / "mirror_check",
                install_kind="portable",
                current_version="1.1.0-rc.2",
                mirror_prefix="https://mirror.example.com/",
                timeout_sec=2.0,
                extra_allowed_hosts=_LOCAL_HOST,
            )


@pytest.mark.skipif(
    os.environ.get("LISTENSCOPE_RUN_LIVE_GITHUB_TEST") != "1",
    reason="Set LISTENSCOPE_RUN_LIVE_GITHUB_TEST=1 to run live GitHub redirect verification",
)
def test_live_github_rc2_checksum_and_asset_redirect_allowed() -> None:
    from urllib.parse import urlparse

    sums_url = "https://github.com/Ceph-learner/ListenScope/releases/download/v1.1.0-rc.2/SHA256SUMS.txt"
    sums_text = _fetch_checksums_direct(sums_url, current_version="1.1.0-rc.1", timeout_sec=15.0)
    parsed = parse_sha256sums(sums_text)
    for asset_name in (INSTALLER_ASSET_NAME, PORTABLE_ASSET_NAME):
        digest = parsed.get(asset_name, "")
        assert re.fullmatch(r"[0-9a-f]{64}", digest), f"Missing/invalid sha256 for {asset_name}: {digest!r}"

    asset_url = f"https://github.com/Ceph-learner/ListenScope/releases/download/v1.1.0-rc.2/{PORTABLE_ASSET_NAME}"
    opener = _build_opener()
    req = urllib.request.Request(
        asset_url,
        headers={
            "User-Agent": "ListenScope/1.1.0-rc.1",
            "Accept": "*/*",
            "Range": "bytes=0-1023",
        },
        method="GET",
    )
    with opener.open(req, timeout=15.0) as resp:
        status = getattr(resp, "status", None)
        final_url = resp.geturl()
        head_bytes = resp.read(1024)

    final_host = (urlparse(final_url).hostname or "").lower()
    assert status in (200, 206), f"Unexpected HTTP status {status} for {final_url}"
    assert final_host in ALLOWED_GITHUB_HOSTS, f"Redirected to unexpected host {final_host!r} ({final_url})"
    assert final_host in ("release-assets.githubusercontent.com", "objects.githubusercontent.com")
    assert head_bytes.startswith(b"PK"), f"Expected ZIP PK header, got {head_bytes[:8]!r}"


# ---------------------------------------------------------------------------
# 7. Manual check_for_updates UI feedback & error classification
# ---------------------------------------------------------------------------

def _make_dummy_hw_report():
    from core.models import SystemHardwareReport

    return SystemHardwareReport(
        timestamp_utc="2026-12-13 00:00:00 UTC",
        os_system="Windows",
        os_release="11",
        os_version="10.0.22631",
        architecture="AMD64",
        is_windows=True,
        windows_build=22631,
        wasapi_process_loopback_supported=True,
        python_version="3.11.9",
        git_version="git version 2.45.0",
        cpu_model="Test CPU",
        cpu_cores_logical=16,
        ram_total_mb=16384.0,
        ram_available_mb=12288.0,
        gpu_ai_ready=False,
        gpu_ai_block_reason="test",
    )


def _make_settings_dialog_for_test():
    from core.config import AIConfig, ResourceLimits
    from ui.settings_dialog import SettingsDialog

    dlg = SettingsDialog(_make_dummy_hw_report(), ResourceLimits(), AIConfig(), shortcut_bindings={})
    dlg.resize(900, 680)
    dlg.show()
    _ensure_qapp().processEvents()
    return dlg


def test_manual_update_check_403_rate_limit_shows_visible_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import queue
    import main as main_mod

    _ensure_qapp()
    set_current_language("zh")
    monkeypatch.setattr(main_mod, "save_settings", lambda *a, **kw: None)

    reset_ts = int(time.time()) + 600
    with _LocalReleaseServer() as srv:
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "status": 403,
            "headers": {
                "Content-Type": "application/json",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_ts),
            },
            "body": b'{"message": "API rate limit exceeded for 127.0.0.1"}',
        }
        res = check_for_updates(
            "1.2.0-rc.1",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )

    assert res.status == "error"
    assert getattr(res, "error_kind", None) == "rate_limited"
    assert getattr(res, "http_status", None) == 403
    assert getattr(res, "rate_limit_reset_ts", None) == pytest.approx(float(reset_ts))

    dlg = _make_settings_dialog_for_test()
    try:
        banner_calls: list[tuple[str, Optional[str]]] = []

        class _FakeWin:
            last_update_check_ts = 0.0
            update_mirror_prefix = ""
            skipped_update_version = ""
            _active_settings_dialog = dlg

            def show_banner_message(self, text: str, *, tone: Optional[str] = None) -> None:
                banner_calls.append((text, tone))

        q: queue.Queue[Any] = queue.Queue()
        q.put((True, res))

        class _FakeCtrl:
            _update_result_q = q
            work_dir = tmp_path
            _settings_path = tmp_path / "settings.json"
            window = _FakeWin()
            _shutdown_done = False

            def _build_persisted_settings(self) -> dict[str, Any]:
                return {}

        main_mod.ListenScopeController._drain_update_results(_FakeCtrl())

        status_lbl = getattr(dlg, "update_check_status_lbl", None)
        assert status_lbl is not None
        assert status_lbl.isVisible() is True
        txt = status_lbl.text()
        assert ("限流" in txt or "403" in txt) and "分钟" in txt
        assert len(banner_calls) == 1
        assert banner_calls[0][1] == "warn"
        assert banner_calls[0][0] == txt
    finally:
        dlg.close()
        dlg.deleteLater()
        _ensure_qapp().processEvents()


def _drain_single_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    manual: bool,
    res: Any,
    dlg: Any,
) -> list[tuple[str, Optional[str]]]:
    import queue
    import main as main_mod

    monkeypatch.setattr(main_mod, "save_settings", lambda *a, **kw: None)
    banner_calls: list[tuple[str, Optional[str]]] = []

    class _FakeWin:
        last_update_check_ts = 0.0
        update_mirror_prefix = ""
        skipped_update_version = ""
        _active_settings_dialog = dlg

        def show_banner_message(self, text: str, *, tone: Optional[str] = None) -> None:
            banner_calls.append((text, tone))

    q: queue.Queue[Any] = queue.Queue()
    q.put((manual, res))

    class _FakeCtrl:
        _update_result_q = q
        work_dir = tmp_path
        _settings_path = tmp_path / "settings.json"
        window = _FakeWin()
        _shutdown_done = False

        def _build_persisted_settings(self) -> dict[str, Any]:
            return {}

    main_mod.ListenScopeController._drain_update_results(_FakeCtrl())
    return banner_calls


def test_manual_update_check_up_to_date_and_update_available_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ui.update_dialog as update_dlg_mod

    _ensure_qapp()
    set_current_language("zh")

    with _LocalReleaseServer() as srv:
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "content_type": "application/json",
            "body": json.dumps(
                {
                    "tag_name": "v1.2.0-rc.1",
                    "name": "v1.2.0-rc.1",
                    "body": "Notes",
                    "published_at": "2026-12-13T00:00:00Z",
                    "html_url": "https://github.com/Ceph-learner/ListenScope/releases/tag/v1.2.0-rc.1",
                    "prerelease": False,
                    "assets": [],
                }
            ).encode("utf-8"),
        }
        res_same = check_for_updates(
            "1.2.0-rc.1",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
    assert res_same.status == "up_to_date"

    dlg = _make_settings_dialog_for_test()
    try:
        dlg._on_check_updates_now_clicked()
        assert dlg.check_updates_now_btn.isEnabled() is False
        assert dlg.update_check_status_lbl.isVisible() is True

        banners = _drain_single_result(tmp_path, monkeypatch, manual=True, res=res_same, dlg=dlg)
        assert dlg.check_updates_now_btn.isEnabled() is True
        assert dlg.update_check_status_lbl.isVisible() is True
        assert "最新" in dlg.update_check_status_lbl.text()
        assert "1.2.0-rc.1" in dlg.update_check_status_lbl.text()
        assert len(banners) == 1 and banners[0][1] == "info"

        # update_available should pop up dialog parented to SettingsDialog and show summary status
        shown_parents: list[Any] = []

        class _FakeUpdateDlg:
            def __init__(self, release, **kwargs: Any) -> None:
                shown_parents.append(kwargs.get("parent"))
                self.user_action = "later"
                self.downloaded_path = None
                self.install_kind = "portable"

            def exec(self) -> int:
                return int(QtWidgets.QDialog.DialogCode.Rejected)

        monkeypatch.setattr(update_dlg_mod, "UpdateAvailableDialog", _FakeUpdateDlg)
        rel_new = ReleaseInfo(
            tag_name="v2.0.0",
            version="2.0.0",
            name="v2.0.0",
            body="Notes",
            published_at="2026-12-14T00:00:00Z",
            html_url="https://github.com/Ceph-learner/ListenScope/releases/tag/v2.0.0",
            prerelease=False,
            assets=(),
        )
        from core.updater import UpdateCheckResult

        res_avail = UpdateCheckResult(status="update_available", current_version="1.2.0-rc.1", release=rel_new)
        dlg.set_update_check_busy(True)
        _drain_single_result(tmp_path, monkeypatch, manual=True, res=res_avail, dlg=dlg)
        assert shown_parents == [dlg]
        assert dlg.check_updates_now_btn.isEnabled() is True
        assert "v2.0.0" in dlg.update_check_status_lbl.text()
    finally:
        dlg.close()
        dlg.deleteLater()
        _ensure_qapp().processEvents()


def test_manual_update_check_all_error_branches_and_background_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ensure_qapp()
    set_current_language("zh")

    # 1) 403 rate limit without X-RateLimit-Reset
    with _LocalReleaseServer() as srv:
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "status": 403,
            "headers": {"X-RateLimit-Remaining": "0"},
            "body": b'{"message": "API rate limit exceeded"}',
        }
        res_rl_no_reset = check_for_updates(
            "1.2.0-rc.1",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
    assert res_rl_no_reset.status == "error"
    assert res_rl_no_reset.error_kind == "rate_limited"
    assert res_rl_no_reset.rate_limit_reset_ts is None

    # 2) Other HTTP error (502) & non-rate-limit 403 (Remaining: 50)
    with _LocalReleaseServer() as srv:
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "status": 502,
            "body": b"Bad Gateway",
        }
        res_http_502 = check_for_updates(
            "1.2.0-rc.1",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "status": 403,
            "headers": {"X-RateLimit-Remaining": "50"},
            "body": b"Forbidden",
        }
        res_http_403 = check_for_updates(
            "1.2.0-rc.1",
            api_base_url=srv.base_url,
            timeout_sec=2.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )
    assert res_http_502.status == "error" and res_http_502.error_kind == "http_error" and res_http_502.http_status == 502
    assert res_http_403.status == "error" and res_http_403.error_kind == "http_error" and res_http_403.http_status == 403

    # 3) Timeout
    with _LocalReleaseServer() as srv:
        srv.routes["/repos/Ceph-learner/ListenScope/releases/latest"] = {
            "delay_sec": 2.0,
            "status": 200,
            "body": b"{}",
        }
        res_timeout = check_for_updates(
            "1.2.0-rc.1",
            api_base_url=srv.base_url,
            timeout_sec=0.15,
            extra_allowed_hosts=_LOCAL_HOST,
        )
    assert res_timeout.status == "error" and res_timeout.error_kind == "timeout"

    # 4) Offline / network error (deterministic URLError + real closed-port check)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()
    res_closed = check_for_updates(
        "1.2.0-rc.1",
        api_base_url=f"http://127.0.0.1:{closed_port}",
        timeout_sec=1.0,
        extra_allowed_hosts=_LOCAL_HOST,
    )
    assert res_closed.status == "error" and res_closed.error_kind in ("network_error", "timeout")

    class _OfflineOpener:
        def open(self, req: Any, timeout: float = 5.0) -> Any:
            raise urllib.error.URLError(ConnectionRefusedError("Connection refused"))

    with monkeypatch.context() as mp:
        import core.updater as updater_mod

        mp.setattr(updater_mod, "_build_opener", lambda **kw: _OfflineOpener())
        res_net = check_for_updates(
            "1.2.0-rc.1",
            api_base_url="https://api.github.com",
            timeout_sec=5.0,
        )
    assert res_net.status == "error" and res_net.error_kind == "network_error"

    dlg = _make_settings_dialog_for_test()
    try:
        # Background auto-check MUST stay silent for all non-update_available results
        from core.updater import UpdateCheckResult

        res_up = UpdateCheckResult(status="up_to_date", current_version="1.2.0-rc.1")
        for bg_res in (res_up, res_rl_no_reset, res_http_502, res_timeout, res_net):
            bg_banners = _drain_single_result(tmp_path, monkeypatch, manual=False, res=bg_res, dlg=dlg)
            assert bg_banners == []
            assert dlg.update_check_status_lbl.isVisible() is False

        # Manual check MUST surface clear tailored feedback for every error branch
        checks = [
            (res_rl_no_reset, ("403", "限流")),
            (res_http_502, ("502", "稍后重试")),
            (res_http_403, ("403", "稍后重试")),
            (res_timeout, ("超时", "重试")),
            (res_net, ("网络", "重试")),
        ]
        for res_item, needles in checks:
            banners = _drain_single_result(tmp_path, monkeypatch, manual=True, res=res_item, dlg=dlg)
            assert len(banners) == 1 and banners[0][1] == "warn"
            assert dlg.update_check_status_lbl.isVisible() is True
            txt = dlg.update_check_status_lbl.text()
            assert txt == banners[0][0]
            for needle in needles:
                assert needle in txt, f"Expected {needle!r} in {txt!r}"
    finally:
        dlg.close()
        dlg.deleteLater()
        _ensure_qapp().processEvents()


def test_manual_update_check_feedback_4lang_i18n_and_no_simplified_leak() -> None:
    import main as main_mod
    from core.updater import UpdateCheckResult

    simplified_only = set("练说习调这们步对时为动过开关进选显键发导备设测质频轨乐码载错窗栏标级类项页组线环块层请后重试网")
    han_re = re.compile(r"[\u4e00-\u9fff]")
    now = 1_700_000_000.0
    samples = [
        UpdateCheckResult(status="up_to_date", current_version="1.2.0-rc.1"),
        UpdateCheckResult(
            status="error",
            current_version="1.2.0-rc.1",
            error_kind="rate_limited",
            http_status=403,
            rate_limit_reset_ts=now + 300.0,
        ),
        UpdateCheckResult(
            status="error",
            current_version="1.2.0-rc.1",
            error_kind="rate_limited",
            http_status=403,
            rate_limit_reset_ts=None,
        ),
        UpdateCheckResult(
            status="error",
            current_version="1.2.0-rc.1",
            error_kind="http_error",
            http_status=503,
        ),
        UpdateCheckResult(status="error", current_version="1.2.0-rc.1", error_kind="timeout"),
        UpdateCheckResult(status="error", current_version="1.2.0-rc.1", error_kind="network_error"),
    ]
    try:
        for lang in ("zh", "en", "ja", "ko"):
            set_current_language(lang)
            for res in samples:
                msg, tone = main_mod.format_manual_update_check_feedback(res, now=now)
                assert msg.strip()
                assert tone in ("info", "warn", "ok", "error")
                if lang in ("en", "ko"):
                    assert not han_re.search(msg), f"{lang} leaked Han: {msg!r}"
                if lang == "ja":
                    leaks = [ch for ch in msg if ch in simplified_only]
                    assert not leaks, f"ja contains Simplified Chinese {leaks}: {msg!r}"
    finally:
        set_current_language("zh")


# ---------------------------------------------------------------------------
# 8. Issue #175: separate 30s download timeout, auto-retry resume & UI hint
# ---------------------------------------------------------------------------

def test_updater_timeouts_separated_check_5s_download_30s() -> None:
    assert DEFAULT_TIMEOUT_SEC == pytest.approx(5.0)
    assert DEFAULT_DOWNLOAD_TIMEOUT_SEC == pytest.approx(30.0)
    assert DEFAULT_DOWNLOAD_MAX_RETRIES >= 1
    assert inspect.signature(check_for_updates).parameters["timeout_sec"].default == pytest.approx(5.0)
    assert inspect.signature(download_and_verify_update).parameters["timeout_sec"].default == pytest.approx(30.0)


def test_download_auto_retries_once_on_mid_transfer_timeout_and_passes_sha256(tmp_path: Path) -> None:
    payload = bytes((i % 251) for i in range(131072))  # 128 KiB
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_text = f"{good_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/SHA256SUMS.txt"] = {"body": sums_text, "content_type": "text/plain"}
        srv.routes["/dl/pkg.zip"] = {
            "body": payload,
            "stall_after_total_bytes": 32768,
            "stall_times": 1,
            "stall_duration_sec": 3.0,
        }
        rel = _make_release(srv.base_url)

        final_path = download_and_verify_update(
            rel,
            dest_dir=tmp_path,
            install_kind="portable",
            timeout_sec=0.35,
            max_retries=2,
            retry_backoff_sec=0.0,
            extra_allowed_hosts=_LOCAL_HOST,
        )

        assert final_path == tmp_path / PORTABLE_ASSET_NAME
        assert final_path.read_bytes() == payload
        assert compute_file_sha256(final_path) == good_sha
        assert not (tmp_path / f"{PORTABLE_ASSET_NAME}.part").exists()

        pkg_reqs = [hdrs for path, hdrs in srv.requests if path == "/dl/pkg.zip"]
        assert len(pkg_reqs) == 2
        assert "range" not in pkg_reqs[0]
        assert pkg_reqs[1].get("range") == "bytes=32768-"


def test_download_persistent_timeout_preserves_part_and_dialog_hints_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = bytes((i % 251) for i in range(131072))  # 128 KiB
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_text = f"{good_sha}  {PORTABLE_ASSET_NAME}\n".encode("utf-8")
    dl_dir = tmp_path / "dl"
    part_path = dl_dir / f"{PORTABLE_ASSET_NAME}.part"

    with _LocalReleaseServer() as srv:
        srv.routes["/dl/SHA256SUMS.txt"] = {"body": sums_text, "content_type": "text/plain"}
        srv.routes["/dl/pkg.zip"] = {
            "body": payload,
            "stall_after_total_bytes": 16384,
            "stall_always": True,
            "stall_duration_sec": 3.0,
        }
        rel = _make_release(srv.base_url)

        with pytest.raises(UpdateDownloadTimeoutError) as exc_info:
            download_and_verify_update(
                rel,
                dest_dir=dl_dir,
                install_kind="portable",
                timeout_sec=0.25,
                max_retries=2,
                retry_backoff_sec=0.0,
                extra_allowed_hosts=_LOCAL_HOST,
            )

        assert isinstance(exc_info.value, TimeoutError)
        assert exc_info.value.partial_bytes == 16384
        assert part_path.exists()
        assert part_path.stat().st_size == 16384
        assert part_path.read_bytes() == payload[:16384]
        assert not (dl_dir / PORTABLE_ASSET_NAME).exists()

        pkg_reqs = [hdrs for path, hdrs in srv.requests if path == "/dl/pkg.zip"]
        assert len(pkg_reqs) == 3  # 1 initial + 2 retries
        assert "range" not in pkg_reqs[0]
        assert pkg_reqs[1].get("range") == "bytes=16384-"
        assert pkg_reqs[2].get("range") == "bytes=16384-"

    # Dialog UI failure hint & 4-language translations when UpdateDownloadTimeoutError surfaces
    app = _ensure_qapp()
    import ui.update_dialog as update_dlg_mod

    monkeypatch.setattr(
        update_dlg_mod,
        "download_and_verify_update",
        lambda *a, **kw: (_ for _ in ()).throw(UpdateDownloadTimeoutError("timed out", partial_bytes=16384)),
    )
    simplified_only = set("练说习调这们步对时为动过开关进选显键发导备设测质频轨乐码载错窗栏标级类项页组线环块层请后重试网")
    han_re = re.compile(r"[\u4e00-\u9fff]")

    try:
        for lang, expected_btn in (("zh", "重试"), ("en", "Retry"), ("ko", "재시도"), ("ja", "再試行")):
            set_current_language(lang)
            dlg = UpdateAvailableDialog(
                rel,
                current_version="1.2.0-rc.1",
                dest_dir=dl_dir,
                install_kind="portable",
            )
            dlg.show()
            app.processEvents()
            dlg._on_start_download()
            deadline = time.monotonic() + 3.0
            while dlg._download_thread is not None and dlg._download_thread.is_alive() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            app.processEvents()

            status_txt = dlg.status_lbl.text()
            btn_txt = dlg.update_btn.text()
            assert dlg.status_lbl.isVisible() is True
            assert dlg.update_btn.isEnabled() is True
            assert btn_txt == expected_btn
            if lang == "zh":
                assert "已下载的部分已保留，点重试会接着下载" in status_txt
            elif lang in ("en", "ko"):
                assert not han_re.search(status_txt), f"{lang} status leaked Han: {status_txt!r}"
                assert not han_re.search(btn_txt), f"{lang} button leaked Han: {btn_txt!r}"
                if lang == "en":
                    assert "preserved" in status_txt.lower() and "retry" in status_txt.lower()
            elif lang == "ja":
                leaks = [ch for ch in (status_txt + btn_txt) if ch in simplified_only]
                assert not leaks, f"ja contains Simplified Chinese {leaks}: {status_txt!r}"

            dlg.close()
            dlg.deleteLater()
            app.processEvents()
    finally:
        set_current_language("zh")
