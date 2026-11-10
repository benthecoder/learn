from __future__ import annotations

import datetime as dt
from typing import Any

from learn.catalog import load_course, load_courses, load_enrollment, pick_weekly_courses, resolve_schedule
from learn.timeutil import ET

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
LECTURES_DUE = dt.time(23, 59)
PSET_DUE = dt.time(21, 0)


def monday_of_week(week: str) -> dt.date:
    year_s, w_s = week.split("-W")
    return dt.date.fromisocalendar(int(year_s), int(w_s), 1)


def sunday_before(week: str) -> dt.date:
    return monday_of_week(week) - dt.timedelta(days=1)


def current_iso_week(now: dt.datetime | None = None) -> str:
    clock = now if now is not None else dt.datetime.now(ET)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=dt.timezone.utc)
    d = clock.astimezone(ET).date()
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def week_offset(start_week: str, week: str) -> int:
    """0 for the course's first week, 1 for the next, and so on."""
    return (monday_of_week(week) - monday_of_week(start_week)).days // 7


def _course_row(enrollment: dict[str, Any], course_id: str) -> dict[str, Any]:
    for row in enrollment.get("courses") or []:
        if isinstance(row, dict) and row.get("id") == course_id:
            return row
    return {}


def course_unit(meta: dict[str, Any], start_week: str, week: str) -> dict[str, Any] | None:
    """The catalog unit this ISO week covers, or None before the start or after the last week."""
    units = [u for u in (meta.get("units") or []) if isinstance(u, dict)]
    idx = week_offset(start_week, week)
    if idx < 0 or idx >= len(units):
        return None
    return units[idx]


def _pset_problems(pset: dict[str, Any]) -> list[dict[str, Any]]:
    """Every problem of the official set. Never a cut."""
    psid = pset["id"]
    title = pset.get("title") or psid
    if pset.get("kind") == "reading":
        return [
            {"problem_id": f"{psid}-r{i}", "ref": text, "kind": "notes"}
            for i, text in enumerate(pset.get("readings") or [], 1)
        ]
    listed = pset.get("problems") or []
    if listed:
        out = []
        for p in listed:
            pid = str(p["id"])
            out.append({
                "problem_id": pid if pid.startswith(psid) else f"{psid}-{pid}",
                "ref": p.get("ref") or f"{title}, {pid}",
                "kind": p.get("kind") or "written",
                "concepts": p.get("concepts") or [],
            })
        return out
    count = pset.get("problem_count")
    if count:
        return [
            {"problem_id": f"{psid}-p{k}", "ref": f"{title}, Problem {k}", "kind": "written"}
            for k in range(1, int(count) + 1)
        ]
    return [{
        "problem_id": f"{psid}-all",
        "ref": f"{title}, every problem on the official page",
        "kind": "written",
        "needs_problem_list": True,
    }]


def _lecture_items(unit: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for i, lec in enumerate(unit.get("lectures") or [], 1):
        if isinstance(lec, str):
            lec = {"title": unit.get("title") or "Lecture", "url": lec}
        n = lec.get("n")
        pid = f"lec{n}" if n is not None else f"{unit.get('id', 'w')}-watch{i}"
        items.append({
            "problem_id": pid,
            "ref": lec.get("title") or f"Lecture {n}",
            "kind": "notes",
            "url": lec.get("url"),
            "video": lec.get("video"),
            "slides": lec.get("slides"),
        })
    return items


def lecture_span(unit: dict[str, Any]) -> str:
    nums = [lec.get("n") for lec in unit.get("lectures") or [] if isinstance(lec, dict) and lec.get("n") is not None]
    if not nums:
        return unit.get("title") or "Lectures"
    if len(nums) == 1:
        return f"Lecture {nums[0]}"
    return f"Lectures {nums[0]}-{nums[-1]}"


def build_assignment(root, week: str, issued_on: str | None = None) -> dict[str, Any]:
    enrollment = load_enrollment(root)
    courses_meta = load_courses(root)
    picked = pick_weekly_courses(enrollment, week)
    if issued_on is None:
        issued_on = sunday_before(week).isoformat()
    schedule = resolve_schedule(enrollment, week, courses_meta)
    day_of = {row.get("course_id"): row.get("day") for row in schedule if row.get("course_id")}
    packed = []
    for course_id in picked:
        meta = courses_meta.get(course_id) or load_course(root, course_id)
        row = _course_row(enrollment, course_id)
        start_week = row.get("start_week") or week
        unit = course_unit(meta, start_week, week)
        short = meta.get("short_title") or course_id
        visible = f"{short} · {week}"
        day = day_of.get(course_id) or "Monday"
        night = monday_of_week(week) + dt.timedelta(days=WEEKDAYS.index(day))
        lectures_due = dt.datetime.combine(night, LECTURES_DUE, tzinfo=ET)
        pset_due = dt.datetime.combine(night + dt.timedelta(days=7), PSET_DUE, tzinfo=ET)
        override = ((row.get("due_overrides") or {}).get(week) or {})
        if unit is None:
            packed.append({
                "course_id": course_id,
                "assignment_id": f"{course_id}:{week}",
                "title": visible,
                "visible_name": visible,
                "rm_folder": meta.get("rm_folder") or f"/✍️ Notebooks/School/{short}",
                "status": "not_started" if week_offset(start_week, week) < 0 else "course_complete",
                "problems": [],
            })
            continue
        psets = [p for p in unit.get("problem_sets") or [] if isinstance(p, dict)]
        problems = []
        for item in _lecture_items(unit):
            problems.append({**item, "part": "lectures", "pset": "lectures"})
        for pset in psets:
            for item in _pset_problems(pset):
                problems.append({**item, "part": "pset", "pset": pset["id"]})
        packed_problems = []
        for i, problem in enumerate(problems, 1):
            source = {"pset": problem["pset"], "ref": problem["ref"]}
            for key in ("url", "video", "slides"):
                if problem.get(key):
                    source[key] = problem[key]
            entry = {
                "problem_id": problem["problem_id"],
                "item_id": f"{course_id}:{week}:{problem['problem_id']}",
                "part": problem["part"],
                "source": source,
                "pages": [i],
                "max_score": 1,
                "kind": problem.get("kind") or "written",
                "concepts": problem.get("concepts") or [],
            }
            if problem.get("needs_problem_list"):
                entry["needs_problem_list"] = True
            packed_problems.append(entry)
        main = psets[0] if psets else {}
        packed.append({
            "course_id": course_id,
            "assignment_id": f"{course_id}:{week}",
            "title": visible,
            "visible_name": visible,
            "rm_folder": meta.get("rm_folder") or f"/✍️ Notebooks/School/{short}",
            "course_week": week_offset(start_week, week) + 1,
            "course_weeks": len(meta.get("units") or []),
            "unit_id": unit.get("id"),
            "class_night": night.isoformat(),
            "lectures_title": lecture_span(unit),
            "lectures_due": override.get("lectures_due") or lectures_due.isoformat(),
            "pset_title": " + ".join(p.get("title") or p["id"] for p in psets) or None,
            "pset_due": pset_due.isoformat() if psets else None,
            "due_note": override.get("note"),
            "unit_note": unit.get("note"),
            "unit_page": unit.get("page"),
            "unit_page_title": unit.get("page_title"),
            "source": {
                "pset": main.get("id") or "lectures",
                "title": main.get("title") or lecture_span(unit),
                "problems_url": main.get("problems_url") or meta.get("url"),
                "solutions_url": main.get("solutions_url"),
                "pdf": main.get("pdf"),
                "starter_url": main.get("starter_url"),
            },
            "psets": [
                {
                    "id": p["id"],
                    "title": p.get("title"),
                    "problems_url": p.get("problems_url"),
                    "pdf": p.get("pdf"),
                    "cache": p.get("cache"),
                    "problem_pages": p.get("problem_pages"),
                    "starter_url": p.get("starter_url"),
                    "note": p.get("note"),
                    "readings": p.get("readings"),
                }
                for p in psets
            ],
            "problems": packed_problems,
        })
    return {
        "schema_version": 1,
        "week": week,
        "issued_on": issued_on,
        "timezone": "America/New_York",
        "status": "issued",
        "courses": packed,
    }
