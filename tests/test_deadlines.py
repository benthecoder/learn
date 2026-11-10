from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from learn.deadlines import (
    Session,
    classify_session,
    course_accountability,
    date_for_week_day,
    list_sessions,
    mark_late,
    overall_streak,
    session_work_title,
)
from learn.export import build_export
from learn.schema import ValidationError, validate_event
from learn.store import Store
from learn.timeutil import ET


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_WEEK = "2026-W46"


def _event(kind: str, date: str, course_id: str, week: str = FIXTURE_WEEK, **body):
    payload = {"course_id": course_id, "week": week, **body}
    return {
        "schema_version": 1,
        "event_id": f"{kind}:{course_id}:{date}:{body.get('item_id', kind)}",
        "slot_id": f"{kind}:{course_id}:{date}",
        "type": kind,
        "date": date,
        "sheet": course_id,
        "item_id": body.get("item_id"),
        "source": "test",
        "body": payload,
    }


class DeadlinesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(ROOT / "catalog", self.tmp / "catalog")
        src = ROOT / "weeks" / FIXTURE_WEEK / "assignment.json"
        dest = self.tmp / "weeks" / FIXTURE_WEEK
        dest.mkdir(parents=True)
        shutil.copy(src, dest / "assignment.json")
        self.store = Store(self.tmp)
        self.store.ensure()

    def test_session_due_and_missed_times(self) -> None:
        session = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        self.assertEqual(session.due_at.isoformat(), "2026-11-09T23:59:00-05:00")
        self.assertEqual(session.missed_at.isoformat(), "2026-11-16T21:00:00-05:00")
        self.assertEqual(date_for_week_day(FIXTURE_WEEK, "Monday"), dt.date(2026, 11, 9))

    def test_work_title_from_assignment(self) -> None:
        assignment = json.loads(
            (ROOT / "weeks" / FIXTURE_WEEK / "assignment.json").read_text()
        )
        by_id = {row["course_id"]: row for row in assignment["courses"]}
        self.assertEqual(session_work_title(by_id["stat110"], "lectures"), "Lectures 1-3")
        self.assertEqual(session_work_title(by_id["stat110"], "pset"), "Homework 1 due")
        self.assertEqual(session_work_title(by_id["stanford-cs234"], "lectures"), "Lectures 1-2")
        self.assertEqual(session_work_title(by_id["stanford-cs234"], "pset"), "Assignment 1 due")

    def test_list_sessions_uses_class_nights_only(self) -> None:
        sessions = list_sessions(self.store)
        by_day = {session.date.isoweekday(): session.course_id for session in sessions}
        self.assertEqual(
            by_day,
            {
                1: "stat110",
                2: "mit-1801sc",
                3: "stanford-cs234",
                4: "yale-rlst145",
                5: "mit-6006",
            },
        )
        self.assertTrue(all(session.date.isoweekday() <= 5 for session in sessions))

    def test_on_time_before_due(self) -> None:
        session = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        events = [_event("submission_received", "2026-11-09", "stat110")]
        now = dt.datetime(2026, 11, 10, 8, 0, tzinfo=ET)
        self.assertEqual(classify_session(session, events, now), "on_time")

    def test_late_after_due_before_next_class(self) -> None:
        session = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        now = dt.datetime(2026, 11, 10, 8, 0, tzinfo=ET)
        self.assertEqual(classify_session(session, [], now), "late")

    def test_missed_after_next_class_start_and_stays_missed(self) -> None:
        session = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        now = dt.datetime(2026, 11, 16, 21, 0, tzinfo=ET)
        self.assertEqual(classify_session(session, [], now), "missed")
        later = [_event("submission_received", "2026-11-17", "stat110")]
        self.assertEqual(classify_session(session, later, now + dt.timedelta(days=1)), "missed")

    def test_finished_late_is_not_missed(self) -> None:
        session = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        events = [_event("submission_received", "2026-11-12", "stat110")]
        now = dt.datetime(2026, 11, 17, 10, 0, tzinfo=ET)
        self.assertEqual(classify_session(session, events, now), "late")

    def test_mark_late_is_idempotent(self) -> None:
        now = dt.datetime(2026, 11, 10, 8, 0, tzinfo=ET)
        first = mark_late(self.store, now=now)
        self.assertGreaterEqual(first["written"], 1)
        second = mark_late(self.store, now=now)
        self.assertEqual(second["written"], 0)
        kinds = [row["type"] for row in self.store.load_events()]
        self.assertEqual(kinds.count("session_deadline"), first["written"])
        validate_event(self.store.load_events()[0])

    def test_mark_late_writes_missed_once_cutoff_passes(self) -> None:
        now = dt.datetime(2026, 11, 16, 21, 5, tzinfo=ET)
        first = mark_late(self.store, now=now)
        statuses = sorted(
            event["body"]["status"]
            for event in self.store.load_events()
            if event["type"] == "session_deadline" and event["sheet"] == "stat110"
        )
        # Lectures from Nov 9 are missed; Homework 1 just became late.
        self.assertEqual(statuses, ["late", "late", "missed"])
        second = mark_late(self.store, now=now)
        self.assertEqual(second["written"], 0)
        self.assertGreater(first["written"], 0)

    def test_mark_late_noop_before_due(self) -> None:
        at_due = dt.datetime(2026, 11, 9, 23, 59, tzinfo=ET)
        first = mark_late(self.store, now=at_due)
        self.assertEqual(first["written"], 0)
        kinds = [row["type"] for row in self.store.load_events()]
        self.assertEqual(kinds.count("session_deadline"), 0)
        during_class = dt.datetime(2026, 11, 9, 22, 17, tzinfo=ET)
        second = mark_late(self.store, now=during_class)
        self.assertEqual(second["written"], 0)

    def test_mark_late_retracts_premature_late_then_records_after_due(self) -> None:
        premature = dt.datetime(2026, 11, 10, 8, 0, tzinfo=ET)
        seeded = mark_late(self.store, now=premature)
        self.assertGreaterEqual(seeded["written"], 1)
        session = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        during_class = dt.datetime(2026, 11, 9, 22, 17, tzinfo=ET)
        retracted = mark_late(self.store, now=during_class)
        self.assertGreaterEqual(retracted["written"], 1)
        stat110 = [
            event
            for event in self.store.load_events()
            if event["type"] == "session_deadline"
            and event["sheet"] == "stat110"
            and event["item_id"] == "late"
        ]
        self.assertEqual(stat110[-1]["body"]["status"], "retracted")
        self.assertEqual(classify_session(session, [], during_class), "upcoming")
        payload = build_export([], store=self.store, week=FIXTURE_WEEK, now=during_class)
        stat = next(row for row in payload["curriculum"] if row["id"] == "stat110")
        self.assertEqual(stat["late"], 0)

        after_due = dt.datetime(2026, 11, 10, 0, 0, tzinfo=ET)
        late = mark_late(self.store, now=after_due)
        self.assertGreaterEqual(late["written"], 1)
        stat110 = [
            event
            for event in self.store.load_events()
            if event["type"] == "session_deadline"
            and event["sheet"] == "stat110"
            and event["item_id"] == "late"
        ]
        self.assertEqual(stat110[-1]["body"]["status"], "late")
        self.assertNotEqual(stat110[-1]["event_id"], stat110[0]["event_id"])
        again = mark_late(self.store, now=after_due)
        self.assertEqual(again["written"], 0)

    def test_invalid_deadline_status_rejected(self) -> None:
        event = {
            "schema_version": 1,
            "event_id": "x",
            "slot_id": "x",
            "type": "session_deadline",
            "date": "2026-11-09",
            "sheet": "stat110",
            "item_id": "oops",
            "source": "mark-late",
            "body": {"course_id": "stat110", "status": "oops"},
        }
        with self.assertRaises(ValidationError):
            validate_event(event)

    def test_export_fields_and_next_due(self) -> None:
        now = dt.datetime(2026, 11, 10, 8, 0, tzinfo=ET)
        payload = build_export([], store=self.store, week=FIXTURE_WEEK, now=now)
        stat = next(row for row in payload["curriculum"] if row["id"] == "stat110")
        self.assertEqual(stat["on_time"], 0)
        self.assertEqual(stat["late"], 1)
        self.assertEqual(stat["missed"], 0)
        self.assertEqual(stat["streak"], 0)
        self.assertEqual(
            stat["next_due"],
            {"date": "2026-11-09", "title": "Lectures 1-3", "due_at": "2026-11-09T23:59:00-05:00"},
        )
        self.assertGreaterEqual(payload["totals"]["late"], 1)
        self.assertEqual(payload["totals"]["missed"], 0)
        self.assertEqual(payload["totals"]["streak"], 0)

        monday = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "HW1 problems 1–2")
        tuesday = Session("mit-1801sc", dt.date(2026, 11, 10), FIXTURE_WEEK, "Session 1")
        events = [_event("submission_received", "2026-11-09", "stat110")]
        acct = course_accountability([monday], events, "stat110", now)
        self.assertEqual(acct["on_time"], 1)
        self.assertEqual(acct["streak"], 1)
        self.assertIsNone(acct["next_due"])
        self.assertEqual(overall_streak([monday, tuesday], events, now), 1)


class PsetDeadlineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(ROOT / "catalog", self.tmp / "catalog")
        dest = self.tmp / "weeks" / FIXTURE_WEEK
        dest.mkdir(parents=True)
        shutil.copy(ROOT / "weeks" / FIXTURE_WEEK / "assignment.json", dest / "assignment.json")
        self.store = Store(self.tmp)
        self.store.ensure()

    def test_pset_due_next_class_night(self) -> None:
        pset = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "Homework 1 due", "pset")
        self.assertEqual(pset.due_at.isoformat(), "2026-11-16T21:00:00-05:00")
        self.assertEqual(pset.missed_at.isoformat(), "2026-11-23T21:00:00-05:00")

    def test_each_class_night_has_lectures_and_pset(self) -> None:
        parts = {(s.course_id, s.part) for s in list_sessions(self.store)}
        for course_id in ("stat110", "mit-1801sc", "stanford-cs234", "yale-rlst145", "mit-6006"):
            self.assertIn((course_id, "lectures"), parts)
            self.assertIn((course_id, "pset"), parts)

    def test_superseded_session_is_never_late(self) -> None:
        from learn.deadlines import supersede_session

        late_night = dt.datetime(2026, 11, 10, 0, 20, tzinfo=ET)
        supersede_session(self.store, "stat110", dt.date(2026, 11, 9), "class model changed")
        mark_late(self.store, now=late_night)
        stat = [
            e["body"]["status"]
            for e in self.store.load_events()
            if e["type"] == "session_deadline" and e["sheet"] == "stat110"
        ]
        self.assertEqual(stat, ["superseded"])
        self.assertIsNone(supersede_session(self.store, "stat110", dt.date(2026, 11, 9), "again"))

    def test_superseded_retracts_an_existing_late_mark(self) -> None:
        from learn.deadlines import supersede_session

        mark_late(self.store, now=dt.datetime(2026, 11, 10, 8, 0, tzinfo=ET))
        supersede_session(self.store, "stat110", dt.date(2026, 11, 9), "class model changed")
        mark_late(self.store, now=dt.datetime(2026, 11, 10, 9, 0, tzinfo=ET))
        payload = build_export(self.store.load_events(), store=self.store, week=FIXTURE_WEEK,
                               now=dt.datetime(2026, 11, 10, 9, 0, tzinfo=ET))
        stat = next(row for row in payload["curriculum"] if row["id"] == "stat110")
        self.assertEqual(stat["late"], 0)
        self.assertEqual(stat["next_due"]["title"], "Homework 1 due")
        self.assertEqual(stat["next_due"]["due_at"], "2026-11-16T21:00:00-05:00")

    def test_pset_done_by_submission(self) -> None:
        pset = Session("stat110", dt.date(2026, 11, 9), FIXTURE_WEEK, "Homework 1 due", "pset")
        events = [_event("submission_received", "2026-11-15", "stat110")]
        self.assertEqual(
            classify_session(pset, events, dt.datetime(2026, 11, 17, 8, 0, tzinfo=ET)),
            "on_time",
        )
        self.assertEqual(
            classify_session(pset, [], dt.datetime(2026, 11, 17, 8, 0, tzinfo=ET)),
            "late",
        )
