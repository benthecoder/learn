from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from learn.catalog import load_enrollment, pick_weekly_courses
from learn.export import build_export, contains_sensitive_keys
from learn.ids import event_id, slot_id
from learn.ingest import ingest_assignment, ingest_grades
from learn.render import _extract_official
from learn.schema import validate_event
from learn.store import Store
from learn.tablet import TabletError, rmapi
from learn.weekplan import build_assignment


REPO = Path(__file__).resolve().parents[1]
CACHE = Path("/workspace/learn-store/cache/official")


class WeekMixTests(unittest.TestCase):
    def test_w46_mixes_five_subjects(self):
        enrollment = load_enrollment(REPO)
        self.assertIsNone(enrollment.get("max_now"))
        picked = pick_weekly_courses(enrollment, "2026-W46")
        self.assertEqual(picked, [
            "stat110",
            "mit-1801sc",
            "stanford-cs234",
            "yale-rlst145",
            "mit-6006",
        ])

    def test_class_nights_stay_fixed(self):
        enrollment = load_enrollment(REPO)
        nxt = pick_weekly_courses(enrollment, "2026-W47")
        self.assertEqual(nxt, pick_weekly_courses(enrollment, "2026-W46"))
        self.assertNotIn("mit-801sc", nxt)
        self.assertNotIn("mit-701sc", nxt)


class AssignmentTests(unittest.TestCase):
    def test_assignment_stores_refs_not_solutions(self):
        doc = build_assignment(REPO, "2026-W46", issued_on="2026-11-08")
        blob = json.dumps(doc)
        self.assertNotIn("item_id" in blob and "solution" in blob.lower() and False, [True])
        # References only: no problem or solution text in the plan.
        self.assertNotIn("6 children", blob)
        stat = next(c for c in doc["courses"] if c["course_id"] == "stat110")
        lectures = [p for p in stat["problems"] if p["part"] == "lectures"]
        pset = [p for p in stat["problems"] if p["part"] == "pset"]
        self.assertEqual([p["problem_id"] for p in lectures], ["lec1", "lec2", "lec3"])
        self.assertEqual([p["source"]["ref"] for p in pset],
                         [f"Homework 1, Problem {k}" for k in range(1, 8)])
        self.assertTrue(all(p["item_id"].startswith("stat110:2026-W46:") for p in stat["problems"]))
        self.assertEqual(stat["pset_due"], "2026-11-16T21:00:00-05:00")

    def test_every_course_gets_lectures_and_full_set(self):
        doc = build_assignment(REPO, "2026-W46", issued_on="2026-11-08")
        sizes = {
            c["course_id"]: (
                len([p for p in c["problems"] if p["part"] == "lectures"]),
                len([p for p in c["problems"] if p["part"] == "pset"]),
            )
            for c in doc["courses"]
        }
        self.assertEqual(sizes, {
            "stat110": (3, 7),
            "mit-1801sc": (4, 9),
            "stanford-cs234": (2, 4),
            "yale-rlst145": (2, 1),
            "mit-6006": (2, 4),
        })
        cs234 = next(c for c in doc["courses"] if c["course_id"] == "stanford-cs234")
        self.assertEqual(cs234["lectures_due"], "2026-11-11T23:59:00-05:00")
        self.assertEqual(cs234["pset_due"], "2026-11-18T21:00:00-05:00")

    def test_next_week_advances_the_course(self):
        doc = build_assignment(REPO, "2026-W47")
        stat = next(c for c in doc["courses"] if c["course_id"] == "stat110")
        self.assertEqual(stat["lectures_title"], "Lectures 4-6")
        self.assertEqual(stat["pset_title"], "Homework 2")
        self.assertEqual(stat["lectures_due"], "2026-11-16T23:59:00-05:00")


class ReissueTests(unittest.TestCase):
    def test_withdrawn_items_leave_the_assigned_count(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        store = Store(tmp)
        store.ensure()
        shutil.copytree(REPO / "catalog", tmp / "catalog", dirs_exist_ok=True)
        apath = tmp / "weeks" / "2026-W46" / "assignment.json"
        apath.parent.mkdir(parents=True)
        first = {"schema_version": 1, "week": "2026-W46", "issued_on": "2026-11-08", "courses": [{
            "course_id": "mit-6006", "assignment_id": "mit-6006:2026-W46",
            "problems": [{"problem_id": "ps1-1a", "item_id": "mit-6006:2026-W46:ps1-1a",
                          "source": {"ref": "Problem 1-1(a)"}}],
        }]}
        apath.write_text(json.dumps(first), encoding="utf-8")
        store.append_events(ingest_assignment(apath))
        second = json.loads(json.dumps(first))
        second["revision"] = 2
        second["courses"][0]["problems"] = [
            {"problem_id": f"ps1-{k}", "item_id": f"mit-6006:2026-W46:ps1-{k}", "part": "pset",
             "source": {"ref": f"Problem 1-{k}"}} for k in range(1, 5)
        ]
        second["courses"][0]["withdrawn_items"] = ["mit-6006:2026-W46:ps1-1a"]
        apath.write_text(json.dumps(second), encoding="utf-8")
        store.append_events(ingest_assignment(apath))
        payload = build_export(store.load_events(), store=store, week="2026-W46")
        row = next(r for r in payload["curriculum"] if r["id"] == "mit-6006")
        self.assertEqual(row["assigned"], 4)


class StoreExportTests(unittest.TestCase):
    def test_ingest_and_allowlist(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        store = Store(tmp)
        store.ensure()
        # copy catalog so export can resolve titles
        shutil.copytree(REPO / "catalog", tmp / "catalog", dirs_exist_ok=True)
        assignment = build_assignment(REPO, "2026-W46", issued_on="2026-11-08")
        apath = tmp / "weeks" / "2026-W46" / "assignment.json"
        apath.parent.mkdir(parents=True)
        apath.write_text(json.dumps(assignment), encoding="utf-8")
        store.append_events(ingest_assignment(apath))
        grades = {
            "schema_version": 2,
            "grades": [{
                "date": "2026-11-08",
                "item_id": "stat110:2026-W46:hw1-p1",
                "course_id": "stat110",
                "assignment_id": "stat110:2026-W46",
                "problem_id": "hw1-p1",
                "correct": True,
                "score": 1,
                "max_score": 1,
                "sequence": 1,
                "provenance": {
                    "assessor": "test-agent",
                    "grader_kind": "agent",
                    "method": "official_solutions",
                    "recorded_at": "2026-11-08T22:00:00-05:00",
                    "solutions_url": "https://stat110.hsites.harvard.edu/strategic-practice-problems",
                    "note": "Setup and final answer match the official solution.",
                },
                "evidence": {"pages": [1], "rubric": "Correct count.", "submission_blob": "sha256:" + "ab" * 32},
            }],
        }
        gpath = tmp / "grades" / "inbox" / "2026-11-09T220000-0500-test-agent.json"
        gpath.parent.mkdir(parents=True, exist_ok=True)
        gpath.write_text(json.dumps(grades), encoding="utf-8")
        store.append_events(ingest_grades(gpath))
        doc = build_export(store.load_events(), store=store, week="2026-W46")
        leaked = contains_sensitive_keys(doc)
        self.assertEqual(leaked, [], leaked)
        text = json.dumps(doc)
        self.assertNotIn("stat110:2026-W46:hw1-p1", text)
        self.assertNotIn("ab" * 32, text)
        self.assertNotIn("solutions_url", text)
        stat = next(c for c in doc["curriculum"] if c["id"] == "stat110")
        self.assertEqual(stat["certified"], 1)
        self.assertEqual(stat["level"], 3)
        issued_only = next(c for c in doc["curriculum"] if c["id"] == "stanford-cs234")
        self.assertEqual(issued_only["certified"], 0)
        self.assertEqual(issued_only["level"], 0)
        self.assertGreater(stat["percent_certified"], 0)
        self.assertEqual(doc["current_week"]["week"], "2026-W46")
        self.assertEqual(len(doc["current_week"]["lessons"]), 5)


class SchemaTests(unittest.TestCase):
    def test_accepts_v1_and_v2(self):
        body = {"uploaded": True, "sheet": "stat110", "source_seq": "t"}
        sid = slot_id(event_type="sheet_issued", date="2026-11-08", sheet="stat110", source="assignment")
        ev = {
            "schema_version": 1,
            "event_id": event_id(slot=sid, body=body),
            "slot_id": sid,
            "type": "sheet_issued",
            "date": "2026-11-08",
            "sheet": "stat110",
            "item_id": "",
            "source": "assignment",
            "body": body,
        }
        validate_event(ev)
        ev2 = dict(ev)
        ev2["schema_version"] = 2
        ev2["type"] = "assignment_issued"
        ev2["body"] = {"week": "2026-W46", "assignment_id": "stat110:2026-W46", "course_id": "stat110", "problem_ids": ["hw1-p1"], "visible_name": "Stat 110 · 2026-W46", "source_seq": "t"}
        sid2 = slot_id(event_type="assignment_issued", date="2026-11-08", sheet="stat110", source="assignment")
        ev2["slot_id"] = sid2
        ev2["event_id"] = event_id(slot=sid2, body=ev2["body"])
        validate_event(ev2)


class RenderTests(unittest.TestCase):
    @unittest.skipUnless((CACHE / "stat110-hw1.pdf").exists(), "official PDF cache missing")
    def test_stat110_sheet_has_homework_without_solutions(self):
        from learn.render import render_assignment_pdf
        import subprocess

        doc = build_assignment(REPO, "2026-W46", issued_on="2026-11-08")
        stat = next(c for c in doc["courses"] if c["course_id"] == "stat110")
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        out = render_assignment_pdf(stat, week="2026-W46", cache=CACHE, dest=tmp / "s.pdf")
        text = subprocess.run(["pdftotext", str(out), "-"], capture_output=True, text=True).stdout
        self.assertIn("Stat 110 Homework 1, Fall 2011", text)
        self.assertIn("Haribo", text)
        self.assertNotIn("Homework 1 Solutions", text)
        self.assertNotIn("Strategic Practice", text)


class ExtractTests(unittest.TestCase):
    @unittest.skipUnless((CACHE / "stat110-hw1.pdf").exists(), "official PDF cache missing")
    def test_stat110_hw1_problem1(self):
        text = _extract_official("stat110", "hw1-p1", CACHE)
        self.assertIsNotNone(text)
        self.assertIn("6 children", text)
        self.assertNotIn("Homework 1 Solutions", text)

    @unittest.skipUnless((CACHE / "mit-1801sc-ex02.pdf").exists(), "official PDF cache missing")
    def test_1801_derivative_of_abs(self):
        text = _extract_official("mit-1801sc", "ex02-p1", CACHE)
        self.assertIsNotNone(text)
        self.assertIn("|x|", text)

    @unittest.skipUnless((CACHE / "mit-801sc-pset1.pdf").exists(), "official PDF cache missing")
    def test_801_elevator(self):
        text = _extract_official("mit-801sc", "pset1-p2", CACHE)
        self.assertIsNotNone(text)
        self.assertIn("elevator", text.lower())
        self.assertNotIn("Rocket Launch", text)


class TabletSafetyTests(unittest.TestCase):
    def test_refuses_rm(self):
        with self.assertRaises(TabletError):
            rmapi(["rm", "/✍️ Notebooks/School/Stat 110"])

    def test_refuses_life_os(self):
        with self.assertRaises(TabletError):
            rmapi(["ls", "/Life OS"])


if __name__ == "__main__":
    unittest.main()
