from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any

from learn import SCHEMA_VERSION
from learn.catalog import load_courses, load_enrollment, resolve_schedule
from learn.ids import event_id, slot_id
from learn.schema import order_key
from learn.store import Store
from learn.timeutil import ET, parse_date

CLASS_NIGHTS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
DUE_TIME = dt.time(23, 59)
NEXT_NIGHT_START = dt.time(21, 0)


@dataclass(frozen=True)
class Session:
    course_id: str
    date: dt.date
    week: str
    title: str

    @property
    def due_at(self) -> dt.datetime:
        return dt.datetime.combine(self.date, DUE_TIME, tzinfo=ET)

    @property
    def missed_at(self) -> dt.datetime:
        return dt.datetime.combine(
            self.date + dt.timedelta(days=7), NEXT_NIGHT_START, tzinfo=ET
        )


def _as_et(now: dt.datetime | None) -> dt.datetime:
    clock = now if now is not None else dt.datetime.now(ET)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=ET)
    return clock.astimezone(ET)


def date_for_week_day(week: str, day: str) -> dt.date:
    year_s, week_s = week.split("-W")
    monday = dt.date.fromisocalendar(int(year_s), int(week_s), 1)
    return monday + dt.timedelta(days=WEEKDAYS.index(day))


def session_work_title(course: dict[str, Any] | None) -> str:
    if not course:
        return ""
    refs: list[str] = []
    for problem in course.get("problems") or []:
        ref = (problem.get("source") or {}).get("ref") or problem.get("ref")
        if ref:
            refs.append(str(ref).replace("\u2014", " - ").replace("\u2013", "-"))
    if not refs:
        return ""
    if len(refs) == 1:
        detail = refs[0]
        if detail.startswith("Lecture "):
            detail = detail.split(" - ")[0].split(",")[0].strip()
        return detail
    if all("Homework 1, Problem" in ref for ref in refs):
        nums = [ref.rsplit(" ", 1)[-1] for ref in refs]
        return f"HW1 problems {'–'.join(nums)}"
    return refs[0]


def _weeks(store: Store) -> list[str]:
    found: set[str] = set()
    weeks_dir = store.root / "weeks"
    if weeks_dir.exists():
        for path in weeks_dir.iterdir():
            if path.is_dir() and (path / "assignment.json").exists():
                found.add(path.name)
    return sorted(found)


def _load_assignment(store: Store, week: str) -> dict[str, Any]:
    path = store.root / "weeks" / week / "assignment.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def list_sessions(store: Store) -> list[Session]:
    try:
        enrollment = load_enrollment(store.root)
    except Exception:
        return []
    try:
        courses = load_courses(store.root)
    except Exception:
        courses = {}
    sessions: list[Session] = []
    for week in _weeks(store):
        assignment = _load_assignment(store, week)
        by_id = {
            row["course_id"]: row
            for row in (assignment.get("courses") or [])
            if isinstance(row, dict) and row.get("course_id")
        }
        schedule = resolve_schedule(enrollment, week, courses)
        for row in schedule:
            day = row.get("day")
            course_id = row.get("course_id")
            if day not in CLASS_NIGHTS or not course_id:
                continue
            date = date_for_week_day(week, day)
            sessions.append(
                Session(
                    course_id=course_id,
                    date=date,
                    week=week,
                    title=session_work_title(by_id.get(course_id)),
                )
            )
    sessions.sort(key=lambda item: (item.date, item.course_id))
    return sessions


def _event_time(event: dict[str, Any]) -> dt.datetime:
    body = event.get("body") or {}
    provenance = body.get("provenance") or {}
    raw = (
        provenance.get("recorded_at")
        or body.get("recorded_at")
        or body.get("exported_at")
    )
    if raw:
        try:
            parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ET)
            return parsed.astimezone(ET)
        except ValueError:
            pass
    return dt.datetime.combine(parse_date(event["date"]), DUE_TIME, tzinfo=ET)


def _event_week(event: dict[str, Any]) -> str | None:
    body = event.get("body") or {}
    if body.get("week"):
        return str(body["week"])
    assignment_id = str(body.get("assignment_id") or "")
    parts = assignment_id.split(":")
    if len(parts) >= 2 and parts[1].startswith("20"):
        return parts[1]
    return None


def session_done_at(
    session: Session, events: list[dict[str, Any]]
) -> dt.datetime | None:
    times: list[dt.datetime] = []
    session_day = session.date.isoformat()
    for event in events:
        body = event.get("body") or {}
        course_id = body.get("course_id") or event.get("sheet") or ""
        if course_id != session.course_id:
            continue
        kind = event["type"]
        week = _event_week(event)
        relevant = False
        if kind == "submission_received":
            relevant = week in (session.week, None)
        elif kind == "assessment":
            relevant = week == session.week
        elif kind == "sheet_activity" and body.get("status") == "present":
            relevant = event["date"] == session_day
        elif kind == "stream_linked":
            relevant = event["date"] == session_day
        if relevant:
            times.append(_event_time(event))
    if not times:
        return None
    return min(times)


def is_superseded(session: Session, events: list[dict[str, Any]]) -> bool:
    return _current_mark(events, session, "superseded") == "superseded"


def classify_session(
    session: Session,
    events: list[dict[str, Any]],
    now: dt.datetime | None = None,
) -> str:
    clock = _as_et(now)
    if is_superseded(session, events):
        return "superseded"
    done = session_done_at(session, events)
    if done is not None and done <= session.due_at:
        return "on_time"
    finished_before_missed = done is not None and done < session.missed_at
    if not finished_before_missed and (
        clock >= session.missed_at or (done is not None and done >= session.missed_at)
    ):
        return "missed"
    if clock > session.due_at or (done is not None and done > session.due_at):
        return "late"
    return "upcoming"


def course_accountability(
    sessions: list[Session],
    events: list[dict[str, Any]],
    course_id: str,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    mine = [session for session in sessions if session.course_id == course_id]
    on_time = late = missed = 0
    classified: list[tuple[Session, str]] = []
    for session in mine:
        status = classify_session(session, events, now)
        classified.append((session, status))
        if status == "on_time":
            on_time += 1
        elif status == "late":
            late += 1
        elif status == "missed":
            missed += 1
    concluded = [
        (session, status)
        for session, status in classified
        if status not in ("upcoming", "superseded")
    ]
    concluded.sort(key=lambda item: item[0].date, reverse=True)
    streak = 0
    for _session, status in concluded:
        if status != "on_time":
            break
        streak += 1
    unfinished = [
        session
        for session in mine
        if session_done_at(session, events) is None
        and not is_superseded(session, events)
    ]
    unfinished.sort(key=lambda session: session.date)
    next_due = None
    if unfinished:
        nxt = unfinished[0]
        next_due = {"date": nxt.date.isoformat(), "title": nxt.title}
    return {
        "on_time": on_time,
        "late": late,
        "missed": missed,
        "streak": streak,
        "next_due": next_due,
    }


def overall_streak(
    sessions: list[Session],
    events: list[dict[str, Any]],
    now: dt.datetime | None = None,
) -> int:
    concluded = []
    for session in sessions:
        status = classify_session(session, events, now)
        if status != "upcoming":
            concluded.append((session.date, status))
    concluded.sort(reverse=True)
    streak = 0
    for _date, status in concluded:
        if status != "on_time":
            break
        streak += 1
    return streak


def _deadline_slot(session: Session, status: str) -> str:
    return slot_id(
        event_type="session_deadline",
        date=session.date.isoformat(),
        sheet=session.course_id,
        item_id=status,
        source="mark-late",
    )


def _source_seq(session: Session, status: str, seq: int) -> str:
    base = f"deadline:{status}:{session.course_id}:{session.date.isoformat()}"
    if seq <= 1:
        return base
    return f"{base}:{seq}"


def _seq_of(event: dict[str, Any], session: Session, status: str) -> int:
    raw = str((event.get("body") or {}).get("source_seq") or "")
    base = f"deadline:{status}:{session.course_id}:{session.date.isoformat()}"
    if raw == base:
        return 1
    prefix = base + ":"
    if raw.startswith(prefix) and raw[len(prefix) :].isdigit():
        return int(raw[len(prefix) :])
    return 1


def _events_for_slot(
    events: list[dict[str, Any]], session: Session, status: str
) -> list[dict[str, Any]]:
    sid = _deadline_slot(session, status)
    return [
        event
        for event in events
        if event.get("type") == "session_deadline" and event.get("slot_id") == sid
    ]


def _latest_deadline(
    events: list[dict[str, Any]], session: Session, status: str
) -> dict[str, Any] | None:
    found = _events_for_slot(events, session, status)
    if not found:
        return None
    return max(found, key=order_key)


def _current_mark(
    events: list[dict[str, Any]], session: Session, status: str
) -> str | None:
    latest = _latest_deadline(events, session, status)
    if not latest:
        return None
    standing = (latest.get("body") or {}).get("status")
    if standing == "retracted":
        return None
    return standing if isinstance(standing, str) else None


def _next_seq(events: list[dict[str, Any]], session: Session, status: str) -> int:
    found = _events_for_slot(events, session, status)
    if not found:
        return 1
    return max(_seq_of(event, session, status) for event in found) + 1


def _deadline_event(
    session: Session, status: str, events: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    body = {
        "course_id": session.course_id,
        "week": session.week,
        "status": status,
        "due_at": session.due_at.isoformat(),
        "title": session.title,
        "source_seq": _source_seq(session, status, _next_seq(events or [], session, status)),
    }
    sid = _deadline_slot(session, status)
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id(slot=sid, body=body),
        "slot_id": sid,
        "type": "session_deadline",
        "date": session.date.isoformat(),
        "sheet": session.course_id,
        "item_id": status,
        "source": "mark-late",
        "body": body,
    }


def _retract_event(
    session: Session, status: str, events: list[dict[str, Any]]
) -> dict[str, Any]:
    prior = _latest_deadline(events, session, status)
    body = {
        "course_id": session.course_id,
        "week": session.week,
        "status": "retracted",
        "due_at": session.due_at.isoformat(),
        "title": session.title,
        "source_seq": _source_seq(session, status, _next_seq(events, session, status)),
        "supersedes": (prior or {}).get("event_id") or "",
        "reason": "recorded before due time",
    }
    sid = _deadline_slot(session, status)
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id(slot=sid, body=body),
        "slot_id": sid,
        "type": "session_deadline",
        "date": session.date.isoformat(),
        "sheet": session.course_id,
        "item_id": status,
        "source": "mark-late",
        "body": body,
    }


def mark_late(store: Store, now: dt.datetime | None = None) -> dict[str, int]:
    store.ensure()
    clock = _as_et(now)
    events = store.load_events() if store.events_path.exists() else []
    sessions = list_sessions(store)
    fresh: list[dict[str, Any]] = []
    pending = list(events)
    for session in sessions:
        status = classify_session(session, events, clock)
        if status == "superseded":
            for kind in ("late", "missed"):
                if _current_mark(pending, session, kind):
                    event = _retract_event(session, kind, pending)
                    fresh.append(event)
                    pending.append(event)
            continue
        # A session is late only after 11:59pm ET on its class night.
        if status in ("upcoming", "on_time"):
            for kind in ("late", "missed"):
                if _current_mark(pending, session, kind):
                    event = _retract_event(session, kind, pending)
                    fresh.append(event)
                    pending.append(event)
            continue
        if status == "late":
            if clock <= session.due_at:
                continue
            if not _current_mark(pending, session, "late"):
                event = _deadline_event(session, "late", pending)
                fresh.append(event)
                pending.append(event)
            if _current_mark(pending, session, "missed"):
                event = _retract_event(session, "missed", pending)
                fresh.append(event)
                pending.append(event)
        elif status == "missed":
            if not _current_mark(pending, session, "late"):
                event = _deadline_event(session, "late", pending)
                fresh.append(event)
                pending.append(event)
            if not _current_mark(pending, session, "missed"):
                event = _deadline_event(session, "missed", pending)
                fresh.append(event)
                pending.append(event)
    stats = (
        store.append_events(fresh)
        if fresh
        else {"written": 0, "skipped": 0, "total": len(events)}
    )
    return {**stats, "considered": len(sessions)}


def supersede_session(
    store: Store,
    course_id: str,
    date: dt.date,
    reason: str,
    replaced_by: str = "",
) -> dict[str, Any] | None:
    """Append-only: record that one class-night session was replaced by later work."""
    store.ensure()
    events = store.load_events() if store.events_path.exists() else []
    iso = date.isocalendar()
    session = Session(
        course_id=course_id,
        date=date,
        week=f"{iso[0]}-W{iso[1]:02d}",
        title="",
    )
    if is_superseded(session, events):
        return None
    event = _deadline_event(session, "superseded", events)
    event["body"]["reason"] = reason
    event["body"]["replaced_by"] = replaced_by
    event["source"] = "correction"
    event["event_id"] = event_id(slot=event["slot_id"], body=event["body"])
    store.append_events([event])
    return event
