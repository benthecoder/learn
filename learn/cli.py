from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from learn import DEFAULT_STORE, SCHEMA_VERSION
from learn.adapters import open_store
from learn.backup import backup, restore
from learn.export import build_export, render_export
from learn.pipeline import collect_week, export_public, grade_week, ingest_streams, issue_week
from learn.schema import ValidationError
from learn.store import Store, StoreError, atomic_write_text
from learn.weekplan import current_iso_week


def _store(ns: argparse.Namespace) -> Store:
    raw = ns.store or os.environ.get("LEARN_STORE") or os.environ.get("LEARN_STORE_URI") or DEFAULT_STORE
    if raw.startswith("file://") or "://" in str(raw):
        return open_store(str(raw), DEFAULT_STORE)
    return Store(Path(raw))


def cmd_issue(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            result = issue_week(store, ns.week, upload=not ns.no_upload)
    except Exception as exc:
        print(f"issue failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **{k: result[k] for k in result if k != "assignment"}, "assignment": result["assignment"]}, indent=2, default=str))
    return 0


def cmd_collect(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            result = collect_week(store, ns.week)
    except Exception as exc:
        print(f"collect failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, indent=2, default=str))
    return 0


def cmd_grade(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            result = grade_week(store, ns.week, grader=ns.grader, upload=not ns.no_upload)
    except Exception as exc:
        print(f"grade failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, indent=2, default=str))
    return 0


def cmd_export(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            result = export_public(store, Path(ns.out), week=ns.week)
    except Exception as exc:
        print(f"export failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, sort_keys=True))
    return 0


def cmd_status(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            events, bad = store.try_load_events()
            print(json.dumps({
                "store": str(store.root),
                "schema_version": SCHEMA_VERSION,
                "events": len(events),
                "corrupt_lines": len(bad),
                "last_success": store.read_success(),
                "week": current_iso_week(),
            }, sort_keys=True, default=str))
    except (StoreError, OSError) as exc:
        print(f"status failed: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_repair(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            store.ensure()
            result = store.repair()
    except (StoreError, OSError) as exc:
        print(f"repair failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, sort_keys=True))
    return 0


def cmd_backup(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            result = backup(store, Path(ns.out))
    except (StoreError, OSError) as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, sort_keys=True))
    return 0


def cmd_restore(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            result = restore(Path(ns.archive), store, verify=not ns.no_verify)
    except (StoreError, OSError) as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, sort_keys=True))
    return 0


def cmd_ingest_streams(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            store.ensure()
            stats = ingest_streams(store)
    except Exception as exc:
        print(f"ingest-streams failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **stats}, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    store_p = argparse.ArgumentParser(add_help=False)
    store_p.add_argument("--store", help=f"private store directory (default $LEARN_STORE or {DEFAULT_STORE})")
    p = argparse.ArgumentParser(prog="python3 -m learn", description="Curriculum store, weekly sheets, grading inbox, and public export.")
    sub = p.add_subparsers(dest="cmd", required=True)

    iss = sub.add_parser("issue", parents=[store_p], help="write this week's assignment, render PDFs, upload to the tablet")
    iss.add_argument("--week", help="ISO week, default current week in America/New_York")
    iss.add_argument("--no-upload", action="store_true", help="render locally without calling rmapi")
    iss.set_defaults(func=cmd_issue)

    col = sub.add_parser("collect", parents=[store_p], help="look for handwritten submissions and ingest inbox grades")
    col.add_argument("--week", help="ISO week")
    col.set_defaults(func=cmd_collect)

    gr = sub.add_parser("grade", parents=[store_p], help="ingest inbox grades and upload a feedback PDF next to the work")
    gr.add_argument("--week", help="ISO week")
    gr.add_argument("--grader", default="beep-boop")
    gr.add_argument("--no-upload", action="store_true")
    gr.set_defaults(func=cmd_grade)

    exp = sub.add_parser("export", parents=[store_p], help="write allowlisted learn.json")
    exp.add_argument("--out", required=True)
    exp.add_argument("--week", help="ISO week to treat as current")
    exp.set_defaults(func=cmd_export)

    st = sub.add_parser("status", parents=[store_p], help="show store health")
    st.set_defaults(func=cmd_status)

    rp = sub.add_parser("repair", parents=[store_p], help="quarantine corrupt log lines")
    rp.set_defaults(func=cmd_repair)

    bk = sub.add_parser("backup", parents=[store_p], help="checksummed tar of the private store")
    bk.add_argument("--out", required=True)
    bk.set_defaults(func=cmd_backup)

    rs = sub.add_parser("restore", parents=[store_p], help="restore a backup tar")
    rs.add_argument("--archive", required=True)
    rs.add_argument("--no-verify", action="store_true")
    rs.set_defaults(func=cmd_restore)

    sm = sub.add_parser("ingest-streams", parents=[store_p], help="fold streams/*.json into events.jsonl")
    sm.set_defaults(func=cmd_ingest_streams)
    return p


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    ns = p.parse_args(argv)
    return ns.func(ns)
