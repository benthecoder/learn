from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from learn.catalog import load_course, load_courses, load_enrollment, resolve_schedule
from learn.store import Store, atomic_write_text
from learn.weekplan import build_assignment, current_iso_week

SESSION_START = dt.time(21, 0)
SESSION_END = dt.time(22, 0)
TIMEZONE = "America/New_York"
# Mornings 8-9am ET are an optional bonus and are never scheduled here.


def session_id(date: dt.date, course_id: str | None) -> str:
    slug = course_id or "sheets"
    return f"learn-{date.isoformat()}-{slug}"


def _fmt_due(raw: str | None) -> str:
    if not raw:
        return ""
    when = dt.datetime.fromisoformat(raw)
    hour = when.strftime("%I:%M%p").lstrip("0").lower()
    return f"{when.strftime('%a %b')} {when.day}, {hour} ET"


def _short_pset(title: str) -> str:
    for long, abbr in (("Homework ", "HW"), ("Problem Set ", "PS"), ("Assignment ", "A")):
        if title.startswith(long) and title[len(long):].isdigit():
            return abbr + title[len(long):]
    if title.startswith("Readings"):
        return "readings"
    return title


def _title_for(course: dict[str, Any] | None, fallback: str) -> str:
    if not course:
        return fallback
    short = course.get("short_title") or course.get("title") or fallback
    if course.get("lectures_title"):
        # e.g. "Stat 110 · Lectures 1-3, HW1 due Mon"
        detail = course["lectures_title"]
        if course.get("pset_title") and course.get("pset_due"):
            due = dt.datetime.fromisoformat(course["pset_due"]).strftime("%a")
            detail += f", {_short_pset(course['pset_title'])} due {due}"
        return f"{short} · {detail}"
    problems = course.get("problems") or []
    refs = []
    for problem in problems:
        ref = (problem.get("source") or {}).get("ref") or problem.get("ref")
        if ref:
            refs.append(ref)
    if not refs:
        return short
    # Keep titles short: first ref if one, otherwise a compact join.
    if len(refs) == 1:
        detail = refs[0]
        if detail.startswith("Lecture "):
            detail = detail.replace("\u2014", " - ").split(" - ")[0].split(",")[0].strip()
        return f"{short} · {detail}"
    if all("Homework 1, Problem" in r for r in refs):
        nums = [r.rsplit(" ", 1)[-1] for r in refs]
        return f"{short} · HW1 problems {'-'.join(nums)}"
    return f"{short} · {refs[0]}"


def plan_sessions(
    store: Store,
    *,
    start: dt.date,
    days: int = 7,
    week: str | None = None,
) -> list[dict[str, Any]]:
    week = week or current_iso_week()
    enrollment = load_enrollment(store.root)
    try:
        assignment = json.loads((store.root / "weeks" / week / "assignment.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        assignment = build_assignment(store.root, week, issued_on=start.isoformat())
    by_id = {c["course_id"]: c for c in assignment.get("courses") or []}
    # Resolve the weekly rhythm against this ISO week.
    schedule = resolve_schedule(enrollment, week, load_courses(store.root))
    # Map weekday name -> schedule row
    row_by_day = {row.get("day"): row for row in schedule}

    sessions = []
    for offset in range(days):
        date = start + dt.timedelta(days=offset)
        day_name = date.strftime("%A")
        row = row_by_day.get(day_name) or {}
        course_id = row.get("course_id")
        course = dict(by_id[course_id]) if course_id and course_id in by_id else None
        meta = None
        if course_id:
            try:
                meta = load_course(store.root, course_id)
            except Exception:
                meta = None
        if meta:
            if course is None:
                course = {
                    "course_id": course_id,
                    "problems": [],
                    "source": {"problems_url": meta.get("url")},
                    "rm_folder": meta.get("rm_folder"),
                }
            course.setdefault("short_title", meta.get("short_title"))
            course.setdefault("title", meta.get("title"))
            course.setdefault("rm_folder", meta.get("rm_folder"))
            src = course.setdefault("source", {})
            src.setdefault("problems_url", meta.get("url"))
        title = _title_for(course, row.get("title") or "Class")
        source_url = None
        if course:
            source_url = (course.get("source") or {}).get("problems_url") or (course.get("source") or {}).get("url")
        if not source_url and meta:
            source_url = meta.get("url")
        rm_folder = (course or {}).get("rm_folder") or (meta or {}).get("rm_folder") or "/✍️ Notebooks/School"
        sid = session_id(date, course_id)
        lines = []
        if course and course.get("lectures_title"):
            lines.append(f"Class night: {course['lectures_title']}, notes due {_fmt_due(course.get('lectures_due'))}")
            for problem in course.get("problems") or []:
                if problem.get("part") == "lectures":
                    src = problem.get("source") or {}
                    lines.append(f"  {src.get('ref')}: {src.get('url') or src.get('video') or ''}")
            if course.get("pset_title"):
                lines.append(f"{course['pset_title']} due {_fmt_due(course.get('pset_due'))}")
                for ps in course.get("psets") or []:
                    lines.append(f"  {ps.get('problems_url')}")
                    if ps.get("starter_url"):
                        lines.append(f"  starter code: {ps['starter_url']}")
        description = (
            "".join(line + "\n" for line in lines) +
            f"Source: {source_url or '(no public URL)'}\n"
            f"The sheet is on the reMarkable under Notebooks/School"
            f"{(' / ' + (meta or {}).get('short_title')) if meta and meta.get('short_title') else ''}.\n"
            f"Folder: {rm_folder}\n"
            f"learn-session-id: {sid}\n"
        )
        sessions.append({
            "id": sid,
            "date": date.isoformat(),
            "weekday": day_name,
            "start": "21:00",
            "end": "22:00",
            "timezone": TIMEZONE,
            "start_rfc3339": f"{date.isoformat()}T21:00:00-05:00",
            "end_rfc3339": f"{date.isoformat()}T22:00:00-05:00",
            "title": title,
            "course_id": course_id,
            "source_url": source_url,
            "rm_folder": rm_folder,
            "description": description,
        })
    return sessions


def write_calendar_plan(store: Store, sessions: list[dict[str, Any]]) -> Path:
    doc = {
        "timezone": TIMEZONE,
        "night": "21:00-22:00",
        "morning_bonus": "08:00-09:00 optional, not scheduled",
        "events": sessions,
    }
    dest = store.root / "derived" / "calendar.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, json.dumps(doc, indent=2, ensure_ascii=True) + "\n")
    return dest
