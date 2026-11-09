from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

FORBIDDEN_COMMANDS = {"rm", "nuke"}
FORBIDDEN_FRAGMENTS = ("Life OS",)


class TabletError(RuntimeError):
    pass


def _assert_safe_remote(path: str) -> str:
    if not path.startswith("/"):
        raise TabletError(f"remote path must be absolute, got {path!r}")
    for frag in FORBIDDEN_FRAGMENTS:
        if frag in path:
            raise TabletError(f"refusing to touch {frag!r}: {path}")
    # BMO Library files and the daily packet stay untouched.
    parts = [p for p in path.split("/") if p]
    if any(p == "Library" for p in parts):
        raise TabletError(f"refusing to touch Library files: {path}")
    if parts and parts[0] == "Today":
        raise TabletError(f"refusing to write the daily Today packet: {path}")
    if path.rstrip("/") == "/Today":
        raise TabletError("refusing to write the daily Today packet")
    return path


def rmapi(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    if args and args[0] in FORBIDDEN_COMMANDS:
        raise TabletError(f"rmapi {args[0]} is forbidden")
    for token in args[1:]:
        if token.startswith("/"):
            _assert_safe_remote(token)
    exe = shutil.which("rmapi") or os.path.expanduser("~/.local/bin/rmapi")
    if not exe or not Path(exe).exists():
        raise TabletError("rmapi is not installed")
    return subprocess.run([exe, *args], check=False, capture_output=True, text=True, cwd=cwd)


def mkdir_p(remote_dir: str) -> None:
    remote_dir = _assert_safe_remote(remote_dir.rstrip("/"))
    # create each path segment under /✍️ Notebooks/School/...
    parts = [p for p in remote_dir.split("/") if p]
    built = ""
    for part in parts:
        built += "/" + part
        proc = rmapi(["stat", built])
        if proc.returncode == 0:
            continue
        proc = rmapi(["mkdir", built])
        if proc.returncode != 0 and "already" not in (proc.stderr or "").lower():
            # listing after mkdir to confirm
            check = rmapi(["stat", built])
            if check.returncode != 0:
                raise TabletError(f"rmapi mkdir {built} failed: {proc.stderr or proc.stdout}")


def put_pdf(local: Path, remote_dir: str) -> dict:
    remote_dir = _assert_safe_remote(remote_dir.rstrip("/"))
    mkdir_p(remote_dir)
    proc = rmapi(["put", str(local), remote_dir])
    if proc.returncode != 0:
        raise TabletError(f"rmapi put failed: {proc.stderr or proc.stdout}")
    name = local.stem
    return {"remote_dir": remote_dir, "visible_name": name, "stdout": proc.stdout, "stderr": proc.stderr}


def ls(remote_dir: str) -> str:
    remote_dir = _assert_safe_remote(remote_dir)
    proc = rmapi(["ls", remote_dir])
    if proc.returncode != 0:
        raise TabletError(f"rmapi ls failed: {proc.stderr or proc.stdout}")
    return proc.stdout


def list_root() -> str:
    proc = rmapi(["ls", "/"])
    if proc.returncode != 0:
        raise TabletError(f"rmapi ls / failed: {proc.stderr or proc.stdout}")
    return proc.stdout


def find_doc(remote_dir: str, visible_name: str) -> bool:
    try:
        listing = ls(remote_dir)
    except TabletError:
        return False
    return visible_name in listing


def export_annotated(remote_path: str, dest_dir: Path) -> Path | None:
    """Download an annotated PDF with geta --a. Never deletes anything."""
    _assert_safe_remote(remote_path)
    dest_dir.mkdir(parents=True, exist_ok=True)
    proc = rmapi(["geta", "--a", remote_path], cwd=dest_dir)
    if proc.returncode != 0:
        return None
    pdfs = sorted(dest_dir.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    return pdfs[0] if pdfs else None
