"""Changelog text and self-updates from the GitHub repository.

Nothing here touches widgets: the functions block, so callers run them on a
worker thread (see ``update_ui``).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .config import APP_VERSION, resource_path

log = logging.getLogger(__name__)

REPO = "Ecl4ts/Chess-Analyzer"
REPO_URL = f"https://github.com/{REPO}"
RELEASES_URL = f"{REPO_URL}/releases"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
CHANGELOG_URL = f"https://raw.githubusercontent.com/{REPO}/main/ChangeLog.md"
CHANGELOG_PAGE = f"{REPO_URL}/blob/main/ChangeLog.md"
USER_AGENT = f"ChessHelper/{APP_VERSION}"
WINDOWS_ASSET_SUFFIX = "-windows-x64.exe"
CHECKSUMS_NAME = "SHA256SUMS.txt"
_MIN_EXE_SIZE = 5_000_000  # the real exe is ~60 MB; anything tiny is an error page


class UpdateCancelled(Exception):
    pass


# ---------------------------------------------------------------- versions

def parse_version(text: str) -> tuple[int, ...]:
    """"v26.2.0" -> (26, 2, 0); () when there is no version number."""
    match = re.search(r"\d+(?:\.\d+)*", text or "")
    if not match:
        return ()
    return tuple(int(part) for part in match.group(0).split("."))


def is_newer(candidate: str, current: str = APP_VERSION) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return bool(new) and new > old


# --------------------------------------------------------------- changelog

_HEADING = re.compile(r"^##\s+(.+?)\s*$")


def changelog_sections(text: str) -> list[tuple[tuple[int, ...], str]]:
    """Split ChangeLog.md into ``(version, markdown)`` pairs, file order.

    A ``## …`` heading without a version (such as "Earlier versions") gets
    version ``()``, which sorts below every real version.
    """
    sections: list[tuple[tuple[int, ...], str]] = []
    current: Optional[list[str]] = None
    version: tuple[int, ...] = ()
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        heading = _HEADING.match(line)
        if heading:
            if current is not None:
                sections.append((version, "\n".join(current).strip()))
            title = heading.group(1)
            first = title.split()[0] if title.split() else ""
            version = parse_version(first) if re.match(r"^v?\d", first) else ()
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        sections.append((version, "\n".join(current).strip()))
    return sections


def notes_between(text: str, newer_than: str, up_to: str = APP_VERSION) -> str:
    """Markdown of every section with ``newer_than < version <= up_to``.

    With no ``newer_than`` (a fresh install) only the ``up_to`` section is
    returned. Returns "" when the changelog has no matching section.
    """
    top = parse_version(up_to)
    low = parse_version(newer_than)
    picked = []
    for version, body in changelog_sections(text):
        if not version or (top and version > top):
            continue
        if low:
            if version > low:
                picked.append(body)
        elif version == top:
            picked.append(body)
    return "\n\n".join(picked)


def bundled_changelog() -> str:
    try:
        return resource_path("ChangeLog.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def fetch_changelog(timeout: float = 6.0, ref: str = "main") -> str:
    """ChangeLog.md from GitHub, or the copy inside the app when offline."""
    import requests

    url = CHANGELOG_URL if ref == "main" else f"https://raw.githubusercontent.com/{REPO}/{ref}/ChangeLog.md"
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        response.raise_for_status()
        text = response.text
        if "## " in text:
            return text
    except Exception as exc:
        log.info("Could not fetch the changelog from GitHub: %s", exc)
    return bundled_changelog()


# ------------------------------------------------------------------ release

@dataclass
class Release:
    version: str
    tag: str
    page_url: str
    body: str
    exe_url: str = ""
    exe_name: str = ""
    exe_size: int = 0
    exe_digest: str = ""  # "sha256:…" from GitHub, when it provides one
    sums_url: str = ""


def fetch_latest_release(timeout: float = 10.0) -> Release:
    import requests

    response = requests.get(
        LATEST_API,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    tag = str(data.get("tag_name") or "")
    if not tag.startswith("v"):
        # Another product's release (the Chrome extension is tagged
        # "extension-v…") must never stand in for the desktop app's.
        listing = requests.get(
            f"{LATEST_API.rsplit('/', 1)[0]}?per_page=30",
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
            timeout=timeout,
        )
        listing.raise_for_status()
        data = next(
            (
                item
                for item in listing.json()
                if str(item.get("tag_name") or "").startswith("v")
                and not item.get("draft")
                and not item.get("prerelease")
            ),
            {},
        )
        tag = str(data.get("tag_name") or "")
    release = Release(
        version=".".join(str(n) for n in parse_version(tag)) or tag,
        tag=tag,
        page_url=str(data.get("html_url") or RELEASES_URL),
        body=str(data.get("body") or ""),
    )
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower().endswith(WINDOWS_ASSET_SUFFIX):
            release.exe_name = name
            release.exe_url = url
            release.exe_size = int(asset.get("size") or 0)
            release.exe_digest = str(asset.get("digest") or "")
        elif name == CHECKSUMS_NAME:
            release.sums_url = url
    return release


def can_self_update() -> bool:
    """True for the portable Windows exe, which can replace itself."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def current_exe() -> Path:
    return Path(sys.executable).resolve()


def _expected_sha256(release: Release, timeout: float) -> str:
    import requests

    if release.sums_url:
        try:
            response = requests.get(release.sums_url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
            response.raise_for_status()
            for line in response.text.splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and parts[-1].lstrip("*") == release.exe_name:
                    return parts[0].lower()
        except Exception as exc:
            log.info("Could not read %s: %s", CHECKSUMS_NAME, exc)
    if release.exe_digest.lower().startswith("sha256:"):
        return release.exe_digest.split(":", 1)[1].strip().lower()
    return ""


def download_update(
    release: Release,
    progress: Callable[[int, str], None],
    cancelled: Callable[[], bool],
    target_dir: Optional[Path] = None,
) -> Path:
    """Download and verify the new exe next to the running one.

    Returns the path of the verified file (``<exe>.update``). Raises on any
    problem; a partial file is removed.
    """
    import requests

    if not release.exe_url:
        raise RuntimeError("This release has no Windows download.")
    exe = current_exe()
    folder = target_dir or exe.parent
    part = folder / (exe.name + ".update")
    progress(1, "Getting the checksum…")
    expected = _expected_sha256(release, timeout=20)
    if not re.fullmatch(r"[0-9a-f]{64}", expected or ""):
        raise RuntimeError("The release has no checksum, so the download cannot be verified.")
    sha = hashlib.sha256()
    received = 0
    try:
        with requests.get(release.exe_url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=60) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or release.exe_size or 0)
            with open(part, "wb") as fh:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if cancelled():
                        raise UpdateCancelled()
                    if not chunk:
                        continue
                    fh.write(chunk)
                    sha.update(chunk)
                    received += len(chunk)
                    mb, total_mb = received / 1048576, total / 1048576
                    pct = 2 + int(received / max(1, total) * 93) if total else 50
                    text = f"Downloading… {mb:.1f} / {total_mb:.1f} MB" if total else f"Downloading… {mb:.1f} MB"
                    progress(min(95, pct), text)
        if total and received != total:
            raise RuntimeError("The download was incomplete. Please try again.")
        progress(97, "Verifying…")
        if received < _MIN_EXE_SIZE:
            raise RuntimeError("The downloaded file is too small to be Chess Helper.")
        if sha.hexdigest().lower() != expected:
            raise RuntimeError("The download is damaged (checksum mismatch). Nothing was changed.")
        with open(part, "rb") as fh:
            if fh.read(2) != b"MZ":
                raise RuntimeError("The downloaded file is not a Windows program.")
    except BaseException:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    progress(100, "Download verified")
    return part


def install_update(new_file: Path, exe: Optional[Path] = None) -> Path:
    """Put ``new_file`` in place of the exe; the running exe becomes ``.old``.

    Windows lets a running exe be renamed (not deleted), so: rename the
    running one aside, move the new one in, and roll back if that fails.
    """
    exe = exe or current_exe()
    old = exe.with_name(exe.name + ".old")
    try:
        old.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        # A still-running copy from the previous update; use another name.
        old = exe.with_name(f"{exe.name}.{os.getpid()}.old")
    os.replace(exe, old)
    try:
        os.replace(new_file, exe)
    except BaseException:
        os.replace(old, exe)
        raise
    return exe


def relaunch(exe: Path) -> None:
    """Start ``exe`` as a fresh process that does not reuse our files."""
    env = {k: v for k, v in os.environ.items() if not (k.startswith("_PYI") or k == "_MEIPASS2")}
    # Make the PyInstaller bootloader unpack its own copy instead of trying to
    # reuse this process's temporary folder, which is deleted when we exit.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        env=env,
        close_fds=True,
        creationflags=flags,
    )


def remove_leftovers(exe: Optional[Path] = None) -> bool:
    """Delete ``*.old`` / ``*.update`` files from an earlier update.

    Returns True when nothing is left (a just-closed copy may still hold the
    old exe for a moment, so callers retry).
    """
    if not can_self_update() and exe is None:
        return True
    exe = exe or current_exe()
    clean = True
    try:
        candidates = list(exe.parent.glob(exe.name + ".*old")) + [exe.with_name(exe.name + ".update")]
    except OSError:
        return True
    for path in candidates:
        if not path.exists():
            continue
        try:
            path.unlink()
            log.info("Removed %s left by an update", path.name)
        except OSError:
            clean = False
    return clean
