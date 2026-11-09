from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any

from learn.catalog import load_course
from learn.export import build_export, render_export
from learn.ingest import ingest_assignment, ingest_grades_inbox, ingest_stream, ingest_submission
from learn.render import render_assignment_pdf, render_feedback_pdf
from learn.store import Store, atomic_write_text
from learn.tablet import export_annotated, find_doc, put_pdf
from learn.reviews import refresh_reviews, render_review_pdf
from learn.timeutil import today_et
from learn.weekplan import build_assignment, current_iso_week
from learn.content import fetch_week_assets


def _cache_dir(store: Store) -> Path:
    cache = store.root / "cache" / "official"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def issue_week(store: Store, week: str | None = None, *, upload: bool = True) -> dict[str, Any]:
    store.ensure()
    week = week or current_iso_week()
    assignment = build_assignment(store.root, week)
    week_dir = store.root / "weeks" / week
    week_dir.mkdir(parents=True, exist_ok=True)
    assign_path = week_dir / "assignment.json"
    atomic_write_text(assign_path, json.dumps(assignment, indent=2, ensure_ascii=True) + "\n")
    fetch_week_assets(store, week)
    cache = _cache_dir(store)
    uploaded = []
    pdfs = []
    for course in assignment["courses"]:
        filename = f"{course['visible_name']}.pdf"
        dest = week_dir / filename
        render_assignment_pdf(course, week=week, cache=cache, dest=dest)
        data = dest.read_bytes()
        blob = store.put_blob(data)
        pdfs.append({"course_id": course["course_id"], "path": str(dest), "blob": blob, "bytes": len(data)})
        if upload:
            info = put_pdf(dest, course["rm_folder"])
            uploaded.append({**info, "course_id": course["course_id"]})
    events = ingest_assignment(assign_path)
    stats = store.append_events(events)
    return {
        "week": week,
        "assignment": str(assign_path),
        "pdfs": pdfs,
        "uploaded": uploaded,
        "events": stats,
    }


def collect_week(store: Store, week: str | None = None) -> dict[str, Any]:
    store.ensure()
    week = week or current_iso_week()
    assign_path = store.root / "weeks" / week / "assignment.json"
    if not assign_path.exists():
        raise FileNotFoundError(f"no assignment for {week}; run issue first")
    assignment = json.loads(assign_path.read_text(encoding="utf-8"))
    found = []
    for course in assignment["courses"]:
        folder = course["rm_folder"]
        name = course["visible_name"]
        present = find_doc(folder, name)
        rec = {"course_id": course["course_id"], "visible_name": name, "rm_folder": folder, "present": present}
        if present:
            dest = store.root / "submissions" / week / course["course_id"]
            dest.mkdir(parents=True, exist_ok=True)
            remote = f"{folder.rstrip('/')}/{name}"
            pdf = export_annotated(remote, dest / "download")
            if pdf:
                data = pdf.read_bytes()
                blob = store.put_blob(data)
                meta = {
                    "schema_version": 1,
                    "assignment_id": course["assignment_id"],
                    "course_id": course["course_id"],
                    "week": week,
                    "visible_name": name,
                    "exported_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                    "method": "rmapi_geta",
                    "blob": blob,
                    "sha256": blob.split(":", 1)[-1],
                    "bytes": len(data),
                    "ink_pages": None,
                    "problems": [{"problem_id": p["problem_id"], "pages": p.get("pages")} for p in course["problems"]],
                }
                meta_path = dest / "meta.json"
                atomic_write_text(meta_path, json.dumps(meta, indent=2) + "\n")
                stats = store.append_events(ingest_submission(meta_path))
                rec["submission"] = str(meta_path)
                rec["blob"] = blob
                rec["events"] = stats
        found.append(rec)
    inbox_events, inbox_files = ingest_grades_inbox(store.root / "grades" / "inbox")
    inbox_stats = store.append_events(inbox_events) if inbox_events else {"written": 0, "skipped": 0}
    accepted = store.root / "grades" / "accepted"
    accepted.mkdir(parents=True, exist_ok=True)
    for path in inbox_files:
        dest = accepted / path.name
        if dest.exists():
            dest = accepted / f"{path.stem}-dup{path.suffix}"
        shutil.move(str(path), str(dest))
    return {"week": week, "docs": found, "inbox": inbox_stats}


def _grades_for_assignment(events: list[dict], assignment_id: str) -> list[dict]:
    out = []
    for ev in events:
        if ev["type"] != "assessment":
            continue
        body = ev.get("body") or {}
        if body.get("assignment_id") == assignment_id:
            row = dict(body)
            row["item_id"] = ev.get("item_id")
            out.append(row)
    return out


def grade_week(store: Store, week: str | None = None, *, grader: str = "beep-boop", upload: bool = True) -> dict[str, Any]:
    """Ingest any inbox grades and write a feedback PDF next to the work.

    This command does not invent answer keys or auto-grade handwriting.
    An agent writes grades/inbox/<timestamp>-<grader>.json following AGENTS.md,
    then runs this command.
    """
    store.ensure()
    week = week or current_iso_week()
    inbox_events, inbox_files = ingest_grades_inbox(store.root / "grades" / "inbox")
    inbox_stats = store.append_events(inbox_events) if inbox_events else {"written": 0, "skipped": 0}
    accepted = store.root / "grades" / "accepted"
    accepted.mkdir(parents=True, exist_ok=True)
    for path in inbox_files:
        dest = accepted / path.name
        shutil.move(str(path), str(dest))
    assign_path = store.root / "weeks" / week / "assignment.json"
    if not assign_path.exists():
        raise FileNotFoundError(f"no assignment for {week}")
    assignment = json.loads(assign_path.read_text(encoding="utf-8"))
    events = store.load_events()
    review = refresh_reviews(store, events)
    review_upload = None
    prompts_doc = store.root / "derived" / "review-today.json"
    if prompts_doc.exists():
        import datetime as _dt
        prompts = (__import__("json").loads(prompts_doc.read_text())).get("prompts") or []
        if prompts and upload:
            today = today_et()
            months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
            name = f"School review · {months[today.month - 1]} {today.day}"
            pdf_path = store.root / "weeks" / week / f"{name}.pdf"
            render_review_pdf(prompts, pdf_path, today)
            review_upload = put_pdf(pdf_path, "/✍️ Notebooks/School/Review")
    feedback = []
    for course in assignment["courses"]:
        grades = _grades_for_assignment(events, course["assignment_id"])
        if not grades:
            feedback.append({"course_id": course["course_id"], "status": "nothing to grade"})
            continue
        dest = store.root / "weeks" / week / f"{course['visible_name']} · feedback.pdf"
        render_feedback_pdf(course, grades, week=week, dest=dest)
        blob = store.put_blob(dest.read_bytes())
        uploaded = None
        if upload:
            uploaded = put_pdf(dest, course["rm_folder"])
        feedback.append({
            "course_id": course["course_id"],
            "path": str(dest),
            "blob": blob,
            "grades": len(grades),
            "uploaded": uploaded,
        })
    return {"week": week, "grader": grader, "inbox": inbox_stats, "feedback": feedback, "review": review, "review_upload": review_upload}


def ingest_streams(store: Store) -> dict[str, int]:
    events = []
    folder = store.root / "streams"
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            events.extend(ingest_stream(path))
    return store.append_events(events) if events else {"written": 0, "skipped": 0, "total": 0}


def export_public(store: Store, dest: Path, *, week: str | None = None) -> dict[str, Any]:
    store.ensure()
    events = store.load_events()
    success = store.read_success() or {}
    doc = build_export(events, store=store, last_success_at=success.get("at"), week=week)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    from learn.store import atomic_write_text
    atomic_write_text(dest, render_export(doc))
    derived = store.root / "derived" / "progress.json"
    atomic_write_text(derived, render_export(doc))
    return {"out": str(dest), "derived": str(derived), "week": doc.get("current_week", {}).get("week")}
