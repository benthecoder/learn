from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from typing import Any

from learn import (
    CERTIFIED_GRADER_KINDS,
    DEFAULT_STALE_AFTER_HOURS,
    SCHEMA_VERSION,
)
from learn.catalog import load_courses, load_enrollment, resolve_schedule
from learn.ids import canonical
from learn.schema import grade_conflict, latest_by_slot
from learn.timeutil import is_future, parse_date, today_et
from learn.store import Store
from learn.reviews import refresh_reviews
from learn.deadlines import course_accountability, list_sessions, overall_streak

PUBLIC_ROOT_KEYS = (
    "schema_version",
    "visibility",
    "as_of",
    "last_success_at",
    "stale_after_hours",
    "notes",
    "streaks",
    "streams",
    "schedule",
    "calendar",
    "activity",
    "current_week",
    "curriculum",
    "feedback",
    "review",
    "counts",
    "totals",
)

COUNT_KEYS = (
    "issued_sheet_days",
    "activity_present_sheet_days",
    "activity_none_sheet_days",
    "activity_unknown_sheet_days",
    "assessments",
    "demonstrated",
    "certified",
)

SENSITIVE_KEY_FRAGMENTS = (
    "item_id", "word", "gloss", "pinyin", "answer", "path", "email",
    "token", "secret", "password", "visibleName", "provenance",
    "solutions_url", "submission_blob", "blob",
)

VISIBILITY = "public"
NOTES = (
    "Percents are certified work only: an agent, script, or human graded the "
    "problem against official solutions. Self-grades are recorded separately "
    "and do not raise the headline number. Issued sheets and ink are not grades. "
    "Stream links are public recordings of work nights."
)


def _empty_counts() -> dict[str, int]:
    return {k: 0 for k in COUNT_KEYS}


def _iso_week(date: dt.date) -> str:
    iso = date.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"



def _mastery_level(*, assigned: int, certified: int, weak: bool = False, explicit: list[int] | None = None) -> int:
    """Map live work onto a 0-5 skill level. Level 5 is never inferred."""
    if explicit:
        level = min(max(0, min(5, int(value))) for value in explicit)
    elif certified <= 0:
        # Issued sheets are not progress. A grade is.
        level = 0
    elif assigned > 0 and certified >= assigned:
        level = 4
    else:
        level = 3
    if weak:
        level = max(0, level - 1)
    return level


def _standing_assessments(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_slot: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in events:
        if ev["type"] == "assessment":
            by_slot[ev["slot_id"]].append(ev)
    standing = []
    for siblings in by_slot.values():
        if grade_conflict(siblings):
            continue
        latest = max(siblings, key=lambda e: ((e.get("body") or {}).get("source_seq") or "", e["event_id"]))
        standing.append(latest)
    return standing



def _activity_days(today: dt.date, work_dates: set[str], weeks: int = 16) -> list[dict[str, Any]]:
    start = today - dt.timedelta(days=weeks * 7 - 1)
    start = start - dt.timedelta(days=(start.weekday() + 1) % 7)  # previous Sunday
    days = []
    cursor = start
    while cursor <= today:
        iso = cursor.isoformat()
        days.append({"date": iso, "level": 1 if iso in work_dates else 0})
        cursor += dt.timedelta(days=1)
    return days


def _load_calendar(store: Store | None) -> dict[str, Any]:
    if store is None:
        return {"events": []}
    path = store.root / "derived" / "calendar.json"
    if not path.exists():
        return {"events": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"events": []}
    events = []
    for ev in doc.get("events") or []:
        events.append({
            "id": ev.get("id"),
            "date": ev.get("date"),
            "start": ev.get("start"),
            "end": ev.get("end"),
            "title": ev.get("title"),
            "course_id": ev.get("course_id"),
            "source_url": ev.get("source_url"),
        })
    return {"timezone": doc.get("timezone") or "America/New_York", "events": events}


def build_export(
    events: list[dict[str, Any]],
    *,
    store: Store | None = None,
    last_success_at: str | None = None,
    now: dt.datetime | None = None,
    stale_after_hours: int = DEFAULT_STALE_AFTER_HOURS,
    week: str | None = None,
) -> dict[str, Any]:
    as_of = today_et(now).isoformat()
    latest = latest_by_slot(events)
    shown = {
        ev.get("item_id")
        for ev in latest.values()
        if ev["type"] == "item_shown" and ev.get("item_id")
        and not (ev.get("body") or {}).get("withdrawn")
    }
    assigned_by_course: dict[str, set[str]] = defaultdict(set)
    for ev in latest.values():
        if ev["type"] != "item_shown" or not ev.get("item_id"):
            continue
        if (ev.get("body") or {}).get("withdrawn"):
            continue
        if is_future(parse_date(ev["date"]), now):
            continue
        assigned_by_course[ev.get("sheet") or "unknown"].add(ev["item_id"])

    standing = []
    for ev in _standing_assessments(events):
        if is_future(parse_date(ev["date"]), now):
            continue
        standing.append(ev)

    counts = _empty_counts()
    course_stats: dict[str, dict[str, Any]] = {}

    def stats_for(cid: str) -> dict[str, Any]:
        rec = course_stats.get(cid)
        if rec is None:
            rec = {
                "assigned": 0,
                "assessed": 0,
                "demonstrated": 0,
                "certified": 0,
                "self_reported": 0,
            }
            course_stats[cid] = rec
        return rec

    for cid, items in assigned_by_course.items():
        stats_for(cid)["assigned"] = len(items)

    feedback: list[dict[str, Any]] = []
    for ev in standing:
        body = ev["body"]
        item_id = ev.get("item_id")
        cid = body.get("course_id") or ev.get("sheet") or ""
        rec = stats_for(cid)
        rec["assessed"] += 1
        counts["assessments"] += 1
        provenance = body.get("provenance") or {}
        has_prov = isinstance(provenance, dict) and bool(provenance.get("assessor") or provenance.get("method"))
        matched = item_id in shown
        correct = body.get("correct") is True
        grader_kind = provenance.get("grader_kind")
        method = provenance.get("method")
        demonstrated = correct and has_prov and matched
        certified = demonstrated and grader_kind in CERTIFIED_GRADER_KINDS and method == "official_solutions"
        self_rep = demonstrated and grader_kind == "self"
        if demonstrated:
            rec["demonstrated"] += 1
            counts["demonstrated"] += 1
        if certified:
            rec["certified"] += 1
            counts["certified"] += 1
        if self_rep:
            rec["self_reported"] += 1
        if matched:
            status = "pending"
            if certified:
                status = "certified"
            elif demonstrated and grader_kind == "self":
                status = "self-reported"
            elif body.get("correct") is False:
                status = "incorrect"
            elif body.get("correct") is True:
                status = "correct"
            note = provenance.get("note") if isinstance(provenance, dict) else None
            row = {
                "course_id": cid,
                "week": body.get("assignment_id", "").split(":")[-1] if body.get("assignment_id") else None,
                "problem_ref": body.get("problem_id"),
                "status": status,
                "summary": note,
            }
            if isinstance(body.get("level"), int):
                row["level"] = body["level"]
            feedback.append(row)

    # work nights
    work_dates: set[str] = set()
    streams_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in latest.values():
        if is_future(parse_date(ev["date"]), now):
            continue
        if ev["type"] == "sheet_activity" and (ev.get("body") or {}).get("status") == "present":
            work_dates.add(ev["date"])
        if ev["type"] == "submission_received":
            work_dates.add(ev["date"])
        if ev["type"] == "stream_linked":
            work_dates.add(ev["date"])
            body = ev.get("body") or {}
            if body.get("url"):
                streams_by_date[ev["date"]].append({
                    "date": ev["date"],
                    "url": body["url"],
                    "title": body.get("title"),
                    "platform": body.get("platform") or "youtube",
                })

    # streaks
    today = today_et(now)
    ordered = sorted(d for d in work_dates if parse_date(d) <= today)
    daily = 0
    if ordered:
        last = parse_date(ordered[-1])
        if (today - last).days <= 1:
            cursor = last
            have = {parse_date(d) for d in ordered}
            while cursor in have:
                daily += 1
                cursor = cursor - dt.timedelta(days=1)
    weekly = 0
    if ordered:
        weeks = sorted({_iso_week(parse_date(d)) for d in ordered})
        # consecutive ISO weeks ending at the latest work week
        last_w = weeks[-1]
        year, wnum = int(last_w[:4]), int(last_w.split("-W")[1])
        have_w = set(weeks)
        while f"{year}-W{wnum:02d}" in have_w:
            weekly += 1
            wnum -= 1
            if wnum == 0:
                year -= 1
                wnum = dt.date(year, 12, 28).isocalendar().week

    issued_for_week = [e for e in latest.values() if e["type"] == "assignment_issued"]
    current_week = week
    if not current_week and issued_for_week:
        current_week = max((e.get("body") or {}).get("week") or "" for e in issued_for_week) or None
    if not current_week:
        iso = today.isocalendar()
        current_week = f"{iso.year}-W{iso.week:02d}"

    enrollment = {}
    courses_meta: dict[str, dict[str, Any]] = {}
    schedule = []
    lane_of: dict[str, str] = {}
    if store is not None:
        try:
            enrollment = load_enrollment(store.root)
            courses_meta = load_courses(store.root)
            schedule = resolve_schedule(enrollment, current_week, courses_meta)
            for row in enrollment.get("courses") or []:
                lane_of[row["id"]] = row.get("lane") or "next"
        except Exception:
            enrollment = {}

    # current week lessons from assignment file if present
    lessons = []
    assign_path = store.root / "weeks" / current_week / "assignment.json" if store else None
    assignment = None
    if assign_path and assign_path.exists():
        assignment = json.loads(assign_path.read_text(encoding="utf-8"))
        fb_by = {(f.get("course_id"), f.get("problem_ref")): f for f in feedback}
        for course in assignment.get("courses") or []:
            items = []
            for problem in course.get("problems") or []:
                pref = problem.get("problem_id")
                fb = fb_by.get((course.get("course_id"), pref))
                items.append({
                    "ref": (problem.get("source") or {}).get("ref") or pref,
                    "status": (fb or {}).get("status") or course.get("status") or assignment.get("status") or "issued",
                    "feedback": (fb or {}).get("summary"),
                })
            lessons.append({
                "course_id": course.get("course_id"),
                "title": (courses_meta.get(course.get("course_id") or "") or {}).get("title") or course.get("title"),
                "short_title": (courses_meta.get(course.get("course_id") or "") or {}).get("short_title"),
                "source_url": (course.get("source") or {}).get("problems_url"),
                "problems": items,
            })

    review_doc = refresh_reviews(store, events, today_et(now)) if store is not None else {"as_of": as_of, "due": [], "weak": []}
    weak_courses = {item.get("course_id") for item in (review_doc.get("weak") or []) if item.get("course_id")}
    explicit_levels: dict[str, list[int]] = defaultdict(list)
    for ev in standing:
        body = ev["body"]
        cid = body.get("course_id") or ev.get("sheet") or ""
        if cid and isinstance(body.get("level"), int):
            explicit_levels[cid].append(body["level"])

    clock = now if now is not None else dt.datetime.now(dt.timezone.utc)
    sessions = list_sessions(store) if store is not None else []
    curriculum = []
    for cid, meta in sorted(courses_meta.items(), key=lambda kv: (lane_of.get(kv[0]) != "now", kv[1].get("area") or "", kv[1].get("title") or "")):
        st = course_stats.get(cid, {"assigned": 0, "assessed": 0, "demonstrated": 0, "certified": 0, "self_reported": 0})
        assigned = st["assigned"]
        no_percent = bool(meta.get("no_percent"))
        percent = None if no_percent or assigned == 0 and st["certified"] == 0 and meta.get("kind") == "reading-list" else (
            None if no_percent else round(100.0 * st["certified"] / assigned, 1) if assigned else 0.0
        )
        lane = lane_of.get(cid, "next")
        phase = meta.get("phase")
        area = meta.get("area")
        if phase in ("foundation", "core"):
            track = "core"
        elif phase == "ml" or area == "machine-learning" or (area == "computer-science" and phase != "core"):
            track = "major"
        else:
            track = "minor"
        curriculum.append({
            "id": cid,
            "title": meta.get("title"),
            "short_title": meta.get("short_title"),
            "institution": meta.get("institution"),
            "area": area,
            "phase": phase,
            "track": track,
            "kind": meta.get("kind"),
            "lane": lane,
            "enrolled": lane == "now",
            "url": meta.get("url"),
            "assigned": assigned,
            "certified": st["certified"],
            "level": _mastery_level(
                assigned=assigned,
                certified=st["certified"],
                weak=cid in weak_courses,
                explicit=explicit_levels.get(cid) or None,
            ),
            "percent_certified": percent,
            "percent_self": (
                None if no_percent else (
                    round(100.0 * (st["demonstrated"]) / assigned, 1) if assigned else 0.0
                )
            ),
            "units": [
                {"id": u.get("id"), "title": u.get("title")}
                for u in (meta.get("units") or [])
                if isinstance(u, dict)
            ],
        })
        acct = course_accountability(sessions, events, cid, clock)
        curriculum[-1].update({
            "on_time": acct["on_time"],
            "late": acct["late"],
            "missed": acct["missed"],
            "streak": acct["streak"],
            "next_due": acct["next_due"],
        })

    public_schedule = []
    for row in schedule:
        public_schedule.append({
            "day": row.get("day"),
            "title": row.get("title") or row.get("kind"),
            "detail": row.get("detail"),
            "course_id": row.get("course_id"),
            "stream": bool(row.get("stream")),
        })

    streams = []
    for date in sorted(streams_by_date):
        streams.extend(streams_by_date[date])

    doc = {
        "schema_version": SCHEMA_VERSION,
        "visibility": VISIBILITY,
        "as_of": as_of,
        "last_success_at": last_success_at,
        "stale_after_hours": stale_after_hours,
        "notes": NOTES,
        "streaks": {"daily": daily, "weekly": weekly, "work_nights": len(work_dates)},
        "streams": streams,
        "schedule": public_schedule,
        "current_week": {
            "week": current_week,
            "issued_on": (assignment or {}).get("issued_on"),
            "lessons": lessons,
        },
        "curriculum": curriculum,
        "review": review_doc,
        "feedback": [
            {k: v for k, v in row.items() if k in ("course_id", "week", "problem_ref", "status", "summary", "level")}
            for row in feedback
        ],
        "counts": counts,
        "activity": _activity_days(today, work_dates),
        "calendar": _load_calendar(store),
        "totals": {
            "hours": 0,
            "sessions": len(work_dates),
            "courses": sum(1 for c in curriculum if c.get("enrolled")),
            "late": sum(int(c.get("late") or 0) for c in curriculum),
            "missed": sum(int(c.get("missed") or 0) for c in curriculum),
            "streak": overall_streak(sessions, events, clock),
        },
    }
    # fail closed: drop any unexpected keys
    return {k: doc[k] for k in PUBLIC_ROOT_KEYS if k in doc}


def render_export(doc: dict[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=True, indent=2, sort_keys=True) + "\n"


def contains_sensitive_keys(obj: Any) -> list[str]:
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            low = str(k).lower()
            for frag in SENSITIVE_KEY_FRAGMENTS:
                if frag.lower() in low:
                    found.append(str(k))
            found.extend(contains_sensitive_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(contains_sensitive_keys(item))
    return found
