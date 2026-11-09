from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from learn.calendar_sync import plan_sessions, write_calendar_plan
from learn.content import audit_content, cache_url, fetch_week_assets, prefetch_manifest, sha256_bytes
from learn.export import build_export
from learn.store import Store


REPO = Path(__file__).resolve().parents[1]


COURSE_YAML = """schema_version: 1
id: demo-course
title: Demo Course
short_title: Demo
institution: Test
area: mathematics
phase: core
kind: problem-set
url: https://example.edu/demo/
license: CC BY-NC-SA 4.0
offering: Fall 2010
newer_offering_url: https://example.edu/demo/2024/
units:
- id: u1
  title: Unit one
  lectures:
  - https://example.edu/demo/lec1
  problem_sets:
  - id: hw1
    title: Homework 1
    problems_url: https://example.edu/demo/hw1
    pdf: https://example.edu/demo/hw1.pdf
"""


class FakeNet:
    def __init__(self) -> None:
        self.pages = {
            "https://example.edu/demo/": (200, b"syllabus-v1"),
            "https://example.edu/demo/lec1": (200, b"lecture-1"),
            "https://example.edu/demo/hw1": (200, b"pset-index"),
            "https://example.edu/demo/hw1.pdf": (200, b"%PDF-1.4 fake pset"),
            "https://example.edu/demo/2024/": (200, b"newer offering"),
        }
        self.hits: list[str] = []

    def __call__(self, url: str):
        self.hits.append(url)
        return self.pages.get(url, (404, b"missing"))


class ContentSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "catalog" / "courses").mkdir(parents=True)
        (self.tmp / "catalog" / "courses" / "demo-course.yaml").write_text(COURSE_YAML, encoding="utf-8")
        self.store = Store(self.tmp)
        self.store.ensure()
        self.net = FakeNet()

    def test_prefetch_pins_manifest_without_saving_pdfs(self):
        manifest = prefetch_manifest(self.store, "demo-course", fetch=self.net, now=dt.date(2026, 11, 8))
        self.assertEqual(manifest["course_id"], "demo-course")
        self.assertTrue(manifest["pinned"])
        self.assertEqual(manifest["retrieved_on"], "2026-11-08")
        self.assertIn("CC BY-NC-SA", manifest["license"])
        kinds = {e["kind"] for e in manifest["entries"]}
        self.assertIn("syllabus", kinds)
        self.assertIn("lecture", kinds)
        self.assertIn("problem_set", kinds)
        self.assertIn("problem_set_pdf", kinds)
        pdf = next(e for e in manifest["entries"] if e["kind"] == "problem_set_pdf")
        self.assertEqual(pdf["hash"], sha256_bytes(b"%PDF-1.4 fake pset"))
        self.assertEqual(pdf["license"], "See the original source")
        cached = list((self.tmp / "cache" / "official").glob("*"))
        self.assertEqual(cached, [])
        path = self.tmp / "content" / "manifests" / "demo-course.json"
        self.assertTrue(path.exists())

    def test_jit_cache_by_hash_and_reverify(self):
        rec = cache_url(self.store, "https://example.edu/demo/hw1.pdf", hint="demo-pdf", fetch=self.net, now=dt.date(2026, 11, 8))
        self.assertTrue(rec["ok"])
        self.assertTrue(Path(rec["path"]).exists())
        self.assertEqual(Path(rec["path"]).read_bytes(), b"%PDF-1.4 fake pset")
        again = cache_url(self.store, "https://example.edu/demo/hw1.pdf", hint="demo-pdf", fetch=self.net, now=dt.date(2026, 11, 8))
        self.assertTrue(again["reverified"])
        self.assertFalse(again["changed"])
        self.net.pages["https://example.edu/demo/hw1.pdf"] = (200, b"%PDF-1.4 changed")
        changed = cache_url(self.store, "https://example.edu/demo/hw1.pdf", hint="demo-pdf", fetch=self.net, now=dt.date(2026, 11, 8))
        self.assertTrue(changed["changed"])
        self.assertTrue(changed["ok"])
        self.assertEqual(changed["hash"], sha256_bytes(b"%PDF-1.4 changed"))

    def test_audit_reports_404_and_hash_change_without_switching(self):
        prefetch_manifest(self.store, "demo-course", fetch=self.net, now=dt.date(2026, 11, 8))
        self.net.pages["https://example.edu/demo/lec1"] = (404, b"gone")
        self.net.pages["https://example.edu/demo/hw1.pdf"] = (200, b"%PDF-1.4 changed")
        report = audit_content(self.store, fetch=self.net, now=dt.date(2026, 12, 8))
        self.assertFalse(report["auto_switched"])
        issues = {f["issue"] for f in report["findings"]}
        self.assertIn("404", issues)
        self.assertIn("hash_changed", issues)
        self.assertIn("newer_offering", issues)
        self.assertTrue((self.tmp / "content" / "audit" / "2026-12-08.json").exists())
        # pin itself is unchanged
        manifest = json.loads((self.tmp / "content" / "manifests" / "demo-course.json").read_text())
        pdf = next(e for e in manifest["entries"] if e["kind"] == "problem_set_pdf")
        self.assertEqual(pdf["hash"], sha256_bytes(b"%PDF-1.4 fake pset"))

    def test_fetch_week_downloads_only_needed_pdfs(self):
        week = self.tmp / "weeks" / "2026-W46"
        week.mkdir(parents=True)
        (week / "assignment.json").write_text(json.dumps({
            "courses": [{
                "course_id": "demo-course",
                "source": {"pdf": "https://example.edu/demo/hw1.pdf", "problems_url": "https://example.edu/demo/hw1"},
                "problems": [],
            }]
        }), encoding="utf-8")
        fetched = fetch_week_assets(self.store, "2026-W46", fetch=self.net)
        urls = {r["url"] for r in fetched}
        self.assertIn("https://example.edu/demo/hw1.pdf", urls)
        self.assertTrue(any(r["ok"] and r["path"] for r in fetched if r["url"].endswith(".pdf")))


class CalendarPlanTests(unittest.TestCase):
    def test_seven_nights_from_nov_9(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        shutil.copytree(REPO / "catalog", tmp / "catalog")
        store = Store(tmp)
        store.ensure()
        src = REPO.parent / "learn-store" / "weeks" / "2026-W46" / "assignment.json"
        if src.exists():
            dest = tmp / "weeks" / "2026-W46"
            dest.mkdir(parents=True)
            dest.joinpath("assignment.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        sessions = plan_sessions(store, start=dt.date(2026, 11, 9), days=7, week="2026-W46")
        self.assertEqual(len(sessions), 7)
        self.assertEqual([s["date"] for s in sessions], [
            "2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12",
            "2026-11-13", "2026-11-14", "2026-11-15",
        ])
        self.assertTrue(sessions[0]["title"].startswith("Stat 110"))
        self.assertIn("learn-session-id:", sessions[0]["description"])
        self.assertIn("Source:", sessions[0]["description"])
        self.assertEqual(sessions[0]["start"], "21:00")
        self.assertEqual(sessions[6]["title"], "Upload this week's sheets to the tablet")
        path = write_calendar_plan(store, sessions)
        self.assertTrue(path.exists())
        export = build_export([], store=store, now=dt.datetime(2026, 11, 8, 12, 0))
        self.assertEqual(len(export["calendar"]["events"]), 7)
        self.assertTrue(any(c.get("enrolled") for c in export["curriculum"]))
        self.assertIn("track", export["curriculum"][0])
        self.assertEqual(export["totals"]["hours"], 0)
        self.assertTrue(all(day["level"] == 0 for day in export["activity"]))


if __name__ == "__main__":
    unittest.main()
