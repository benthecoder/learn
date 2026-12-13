"""Tests for the deterministic Registrar (registrar/build.py)."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from registrar.build import build_transcript

TZ = ZoneInfo("America/New_York")


def _write_course(root: Path, cid: str, weeks: int = 2, solutions_policy: str = "required") -> None:
    cdir = root / "catalog" / "courses"
    cdir.mkdir(parents=True, exist_ok=True)
    units = [
        {
            "id": f"w{i}",
            "week": i,
            "title": f"Unit {i}",
            "lectures": [{"n": i, "title": f"Lecture {i}", "url": f"https://example.edu/l{i}"}],
            "problem_sets": [{"id": f"hw{i}", "title": f"HW {i}", "problems_url": f"https://example.edu/hw{i}"}],
        }
        for i in range(1, weeks + 1)
    ]
    doc = {
        "id": cid,
        "title": f"Course {cid}",
        "short_title": cid.upper(),
        "institution": "Test U",
        "area": "math",
        "url": f"https://example.edu/{cid}",
        "solutions_policy": solutions_policy,
        "units": units,
    }
    (cdir / f"{cid}.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")


def _write_semester(root: Path, term: str, courses: list[dict], weeks: int = 2) -> None:
    sdir = root / "semesters"
    sdir.mkdir(parents=True, exist_ok=True)
    doc = {
        "term": term,
        "label": term,
        "starts": "2027-01-11",
        "weeks": weeks,
        "add_drop_ends": "2027-01-18",
        "withdraw_ends": "2027-01-20",
        "late_days_budget": 2,
        "courses": courses,
    }
    (sdir / f"{term}.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")


def _write_slip(root: Path, name: str, payload: dict) -> None:
    gdir = root / "grades" / "inbox"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / name).write_text(json.dumps(payload), encoding="utf-8")


def test_add_drop_omits_course_and_withdraw_stamps_W(tmp_path: Path):
    _write_course(tmp_path, "stat110")
    _write_course(tmp_path, "mit-6006")
    _write_semester(
        tmp_path,
        "2027-spring",
        [
            {"id": "stat110", "credits": 4, "status": "dropped"},
            {"id": "mit-6006", "credits": 4, "status": "withdrawn", "status_date": "2027-01-19"},
        ],
    )
    doc = build_transcript(tmp_path, as_of=dt.datetime(2027, 2, 1, 12, 0, tzinfo=TZ))
    courses = doc["terms"][0]["courses"]
    assert len(courses) == 1
    assert courses[0]["id"] == "mit-6006"
    assert courses[0]["letter"] == "W"
    assert courses[0]["gpa_points"] is None
    assert doc["terms"][0]["dropped_in_add_drop"] == 1
    assert doc["standing"]["label"] == "Provisional Standing"


def test_missed_work_stamps_big_fat_F_and_probation(tmp_path: Path):
    _write_course(tmp_path, "stat110", weeks=2)
    _write_semester(tmp_path, "2027-spring", [{"id": "stat110", "credits": 4, "status": "enrolled"}], weeks=2)
    # After term ends (starts Jan 11 + 14 days = Jan 25) with zero submissions
    doc = build_transcript(tmp_path, as_of=dt.datetime(2027, 1, 26, 12, 0, tzinfo=TZ))
    c = doc["terms"][0]["courses"][0]
    assert c["status"] == "failed"
    assert c["letter"] == "F"
    assert c["gpa_points"] == 0.0
    assert c["missed_count"] == 2
    assert c["credits_earned"] == 0
    assert c["next_unlocked_unit"] is None  # never overflows past end!
    assert doc["standing"]["label"] == "Academic Probation"
    assert doc["standing"]["max_courses"] == 2
    assert doc["standing"]["cumulative_gpa"] == 0.0


def test_stream_bonus_late_days_pull_unlock_and_deans_list(tmp_path: Path):
    _write_course(tmp_path, "stat110", weeks=2)
    _write_semester(tmp_path, "2027-spring", [{"id": "stat110", "credits": 4, "status": "enrolled"}], weeks=2)
    # Submit w1 on time with 90% + stream_url (+3% -> 93% A)
    _write_slip(
        tmp_path,
        "2027-spring-stat110-w1.json",
        {
            "term": "2027-spring",
            "course": "stat110",
            "unit": "w1",
            "submitted_at": "2027-01-17T23:00:00-05:00",
            "score": 0.90,
            "grader": "claude-chat",
            "official_solution_ref": "hw1-sol.pdf",
            "stream_url": "https://youtube.com/watch?v=abc",
            "post_url": "https://bneo.xyz/posts/stat110-w1",
            "weak_concepts": ["story-proofs"],
        },
    )
    mid = build_transcript(tmp_path, as_of=dt.datetime(2027, 1, 18, 12, 0, tzinfo=TZ))
    mc = mid["terms"][0]["courses"][0]
    assert mc["next_unlocked_unit"] == "w2"
    assert mc["units"][0]["score"] == 0.93
    assert mc["units"][0]["letter"] == "A"

    # Submit w2 1 day late (within 2-day late budget) with 92%
    _write_slip(
        tmp_path,
        "2027-spring-stat110-w2.json",
        {
            "term": "2027-spring",
            "course": "stat110",
            "unit": "w2",
            "submitted_at": "2027-01-25T15:00:00-05:00",
            "score": 0.92,
            "grader": "chatgpt",
            "official_solution_ref": "hw2-sol.pdf",
        },
    )
    end = build_transcript(tmp_path, as_of=dt.datetime(2027, 1, 26, 12, 0, tzinfo=TZ))
    ec = end["terms"][0]["courses"][0]
    assert end["terms"][0]["late_days_used"] == 1
    assert ec["units"][1]["status"] == "graded_late"
    assert ec["status"] == "passed"
    assert ec["letter"] == "A-"  # avg (0.93 + 0.92) / 2 = 0.925 -> A- (3.7)
    assert ec["next_unlocked_unit"] is None
    assert end["standing"]["label"] == "Dean's List"
    assert end["standing"]["max_courses"] == 4
    assert end["standing"]["credits_earned"] == 4


def test_official_solution_required_enforced(tmp_path: Path):
    _write_course(tmp_path, "stat110", weeks=1, solutions_policy="required")
    _write_semester(tmp_path, "2027-spring", [{"id": "stat110", "credits": 4, "status": "enrolled"}], weeks=1)
    _write_slip(
        tmp_path,
        "bad.json",
        {
            "term": "2027-spring",
            "course": "stat110",
            "unit": "w1",
            "submitted_at": "2027-01-17T20:00:00-05:00",
            "score": 0.95,
            "grader": "claude-chat",
        },
    )
    with pytest.raises(ValueError, match="official_solution_ref"):
        build_transcript(tmp_path, as_of=dt.datetime(2027, 1, 18, 12, 0, tzinfo=TZ))


def test_real_repo_builds_cleanly():
    repo_root = Path(__file__).resolve().parent.parent
    doc = build_transcript(repo_root, as_of=dt.datetime(2026, 12, 13, 12, 0, tzinfo=TZ))
    assert doc["current_term"] == "2027-spring"
    assert doc["standing"]["label"] == "Provisional Standing"
    assert len(doc["terms"]) >= 2
    spring = next(t for t in doc["terms"] if t["term"] == "2027-spring")
    assert [c["id"] for c in spring["courses"]] == ["stat110", "yale-rlst145"]
    assert spring["courses"][0]["next_unlocked_unit"] == "w1"
