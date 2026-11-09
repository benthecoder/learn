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
from learn.content import audit_content, fetch_week_assets, prefetch_enrolled, prefetch_manifest
from learn.calendar_sync import plan_sessions, write_calendar_plan
from learn.deadlines import mark_late
import datetime as dt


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



def cmd_content(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            if ns.content_cmd == "prefetch":
                if ns.enrolled:
                    result = prefetch_enrolled(store)
                elif ns.course:
                    result = [prefetch_manifest(store, ns.course)]
                else:
                    print("content prefetch needs --course or --enrolled", file=sys.stderr)
                    return 2
            elif ns.content_cmd == "fetch":
                result = fetch_week_assets(store, ns.week or current_iso_week())
            else:
                print("unknown content command", file=sys.stderr)
                return 2
    except Exception as exc:
        print(f"content failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "result": result}, indent=2, default=str))
    return 0


def cmd_audit(ns: argparse.Namespace) -> int:
    store = _store(ns)
    try:
        with store.lock():
            report = audit_content(store)
    except Exception as exc:
        print(f"audit failed: {exc}", file=sys.stderr)
        return 1
    if ns.out:
        Path(ns.out).write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    return 0


def cmd_calendar_sync(ns: argparse.Namespace) -> int:
    store = _store(ns)
    start = dt.date.fromisoformat(ns.start) if ns.start else dt.date(2026, 11, 9)
    try:
        with store.lock():
            sessions = plan_sessions(store, start=start, days=ns.days, week=ns.week)
            path = write_calendar_plan(store, sessions)
    except Exception as exc:
        print(f"calendar-sync failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "ok": True,
        "path": str(path),
        "events": sessions,
        "note": "Agents apply these to Google Calendar by learn-session-id (update if present, otherwise create). No attendees.",
    }, indent=2, default=str))
    return 0



def cmd_mark_late(ns: argparse.Namespace) -> int:
    store = _store(ns)
    now = dt.datetime.fromisoformat(ns.now) if ns.now else None
    if now is not None and now.tzinfo is None:
        from learn.timeutil import ET
        now = now.replace(tzinfo=ET)
    try:
        with store.lock():
            result = mark_late(store, now=now)
    except Exception as exc:
        print(f"mark-late failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, sort_keys=True))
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

    content = sub.add_parser("content", parents=[store_p], help="prefetch course manifests or fetch session PDFs")
    content_sub = content.add_subparsers(dest="content_cmd", required=True)
    pref = content_sub.add_parser("prefetch", help="pin syllabus/lecture/pset URLs, hashes, licenses, retrieved dates")
    pref.add_argument("--course", help="course id")
    pref.add_argument("--enrolled", action="store_true", help="prefetch every course in the Now lane")
    fet = content_sub.add_parser("fetch", help="download just the PDFs needed for a week, cache by hash")
    fet.add_argument("--week", help="ISO week")
    content.set_defaults(func=cmd_content)

    au = sub.add_parser("audit", parents=[store_p], help="recheck pinned URLs; write a report; never auto-switch")
    au.add_argument("--out", help="optional copy of the report")
    au.set_defaults(func=cmd_audit)

    cal = sub.add_parser("calendar-sync", parents=[store_p], help="plan nightly 9-10pm ET class events for Google Calendar")
    cal.add_argument("--start", help="first night YYYY-MM-DD (default 2026-11-09)")
    cal.add_argument("--days", type=int, default=7)
    cal.add_argument("--week", help="ISO week whose assignment titles to use")
    cal.set_defaults(func=cmd_calendar_sync)

    late = sub.add_parser("mark-late", parents=[store_p], help="mark unfinished class nights late, then missed")
    late.add_argument("--now", help="ISO datetime to evaluate, default now in America/New_York")
    late.set_defaults(func=cmd_mark_late)
    return p


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    ns = p.parse_args(argv)
    return ns.func(ns)
