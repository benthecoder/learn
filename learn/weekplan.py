from __future__ import annotations

import datetime as dt
from typing import Any

from learn.catalog import load_course, load_courses, load_enrollment, pick_weekly_courses
from learn.timeutil import ET


# Lighter cuts of real sets. References only; problem text is pulled at render time.
WEEK1_CUTS: dict[str, dict[str, Any]] = {
    "stat110": {
        "pset": "hw1",
        "title": "Homework 1",
        "problems": [
            {"problem_id": "hw1-p1", "ref": "Homework 1, Problem 1", "max_score": 1,
             "concepts": [
                 {"id": "stat110:naive-definition", "title": "Naive definition of probability"},
                 {"id": "stat110:equally-likely", "title": "Equally likely outcomes"},
             ]},
            {"problem_id": "hw1-p2", "ref": "Homework 1, Problem 2", "max_score": 1,
             "concepts": [
                 {"id": "stat110:counting-partitions", "title": "Counting partitions into labeled team sizes"},
             ]},
        ],
    },
    "mit-1801sc": {
        "pset": "ex02",
        "title": "Session 2: The Derivative of |x|",
        "problems": [
            {"problem_id": "ex02-p1", "ref": "Session 2, The Derivative of |x|", "max_score": 1,
             "concepts": [
                 {"id": "mit-1801sc:abs-derivative", "title": "Differentiability of |x| at zero"},
             ]},
        ],
    },
    "mit-801sc": {
        "pset": "pset1",
        "title": "Problem Set 1, Problem 2",
        "problems": [
            {"problem_id": "pset1-p2", "ref": "Problem Set 1, Problem 2: Elevator Trip", "max_score": 1,
             "concepts": [
                 {"id": "mit-801sc:const-accel", "title": "Motion with piecewise constant acceleration"},
                 {"id": "mit-801sc:v-t-graph", "title": "Velocity as a function of time"},
             ]},
        ],
    },
    "yale-rlst145": {
        "pset": "lec1",
        "title": "Lecture 1 notes",
        "problems": [
            {
                "problem_id": "lec1-notes",
                "ref": "Lecture 1 — The Parts of the Whole, plus JSB Introduction to Genesis pp. 8–11 and Genesis 1–4",
                "max_score": 1,
                "kind": "notes",
                "concepts": [
                    {"id": "yale-rlst145:bible-as-library", "title": "The Hebrew Bible as a library of books"},
                    {"id": "yale-rlst145:genesis-1-4", "title": "Genesis 1 through 4, first reading"},
                ],
            },
        ],
    },
    "mit-6006": {
        "pset": "ps1",
        "title": "Problem Set 1, Problem 1-1(a)",
        "problems": [
            {"problem_id": "ps1-1a", "ref": "Problem Set 1, Problem 1-1(a)", "max_score": 1,
             "concepts": [
                 {"id": "mit-6006:big-o-order", "title": "Ordering functions by asymptotic growth"},
             ]},
        ],
    },
    "stanford-cs234": {
        "pset": "lec1",
        "title": "Lecture 1 plus Assignment 1",
        "problems": [
            {
                "problem_id": "lec1-a1",
                "ref": "Lecture 1 plus Assignment 1",
                "max_score": 1,
                "kind": "notes",
                "concepts": [
                    {"id": "stanford-cs234:rl-intro", "title": "Introduction to reinforcement learning"},
                    {"id": "stanford-cs234:mdp-foundations", "title": "MDPs and the assignment 1 setup"},
                ],
            },
        ],
    },
}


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


def build_assignment(root, week: str, issued_on: str | None = None) -> dict[str, Any]:
    enrollment = load_enrollment(root)
    courses_meta = load_courses(root)
    picked = pick_weekly_courses(enrollment, week)
    if issued_on is None:
        issued_on = sunday_before(week).isoformat()
    packed = []
    for course_id in picked:
        meta = courses_meta.get(course_id) or load_course(root, course_id)
        cut = WEEK1_CUTS.get(course_id)
        if not cut:
            # Later weeks: do not invent problems. Leave a pointer at the first listed pset.
            units = meta.get("units") or []
            psets = (units[0].get("problem_sets") if units else []) or []
            first = psets[0] if psets else {}
            cut = {
                "pset": first.get("id") or "unspecified",
                "title": first.get("title") or meta.get("short_title"),
                "problems": [{
                    "problem_id": "todo",
                    "ref": f"See the official materials for {meta.get('title')}. No problems were invented.",
                    "max_score": 1,
                    "kind": "pointer",
                }],
            }
        pset_meta = {}
        for unit in meta.get("units") or []:
            for ps in unit.get("problem_sets") or []:
                if ps.get("id") == cut["pset"]:
                    pset_meta = ps
        visible = f"{meta.get('short_title') or course_id} · {week}"
        problems = []
        for i, problem in enumerate(cut["problems"], 1):
            problems.append({
                "problem_id": problem["problem_id"],
                "item_id": f"{course_id}:{week}:{problem['problem_id']}",
                "source": {"pset": cut["pset"], "ref": problem["ref"]},
                "pages": [i],
                "max_score": problem.get("max_score", 1),
                "kind": problem.get("kind") or ("notes" if meta.get("kind") in ("humanities", "reading-list") else "written"),
                "concepts": problem.get("concepts") or [],
            })
        packed.append({
            "course_id": course_id,
            "assignment_id": f"{course_id}:{week}",
            "title": f"{meta.get('short_title') or course_id} · {week}",
            "visible_name": visible,
            "rm_folder": meta.get("rm_folder") or f"/✍️ Notebooks/School/{meta.get('short_title') or course_id}",
            "source": {
                "pset": cut["pset"],
                "title": cut["title"],
                "problems_url": pset_meta.get("problems_url") or meta.get("url"),
                "solutions_url": pset_meta.get("solutions_url"),
            },
            "problems": problems,
        })
    return {
        "schema_version": 1,
        "week": week,
        "issued_on": issued_on,
        "timezone": "America/New_York",
        "status": "issued",
        "courses": packed,
    }
