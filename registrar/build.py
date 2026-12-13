"""Build derived/transcript.json from semesters/, catalog/, and grades/inbox/.

Pure deterministic state transition — zero AI calls, zero network calls.
Run manually (`python -m registrar.build`) or weekly via GitHub Actions.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

TZ = ZoneInfo("America/New_York")
STREAM_BONUS = 0.03
GRADE_SCALE: list[tuple[float, str, float]] = [
    (0.93, "A", 4.0),
    (0.90, "A-", 3.7),
    (0.87, "B+", 3.3),
    (0.83, "B", 3.0),
    (0.80, "B-", 2.7),
    (0.77, "C+", 2.3),
    (0.73, "C", 2.0),
    (0.70, "C-", 1.7),
    (0.60, "D", 1.0),
    (0.00, "F", 0.0),
]


def score_to_letter(score: float) -> tuple[str, float]:
    clamped = max(0.0, min(1.0, score))
    for cutoff, letter, points in GRADE_SCALE:
        if clamped >= cutoff - 1e-9:
            return letter, points
    return "F", 0.0


def parse_date(val: Any) -> dt.date:
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    return dt.date.fromisoformat(str(val))


def parse_dt(val: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(val)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=TZ)
    return parsed.astimezone(TZ)


@dataclass(frozen=True)
class GradeSlip:
    term: str
    course: str
    unit: str
    submitted_at: dt.datetime
    score: float
    grader: str
    official_solution_ref: str | None
    weak_concepts: list[str]
    notes: str | None
    stream_url: str | None
    post_url: str | None
    artifact_url: str | None


def load_catalog(root: Path) -> dict[str, dict[str, Any]]:
    courses: dict[str, dict[str, Any]] = {}
    catalog_dir = root / "catalog" / "courses"
    if not catalog_dir.exists():
        return courses
    for path in sorted(catalog_dir.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        cid = str(raw.get("id") or path.stem)
        courses[cid] = raw
    return courses


def load_grade_slips(root: Path, catalog: dict[str, dict[str, Any]]) -> dict[tuple[str, str, str], GradeSlip]:
    """Load validated grade slips from grades/inbox/*.json. Later submissions overwrite earlier ones."""
    slips: dict[tuple[str, str, str], GradeSlip] = {}
    inbox = root / "grades" / "inbox"
    if not inbox.exists():
        return slips
    for path in sorted(inbox.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        # Skip legacy non-registrar grade files if any lack `term` and `unit`
        if "term" not in raw or "unit" not in raw or "course" not in raw:
            continue
        score = float(raw["score"])
        if not (0.0 <= score <= 1.0):
            raise ValueError(f"{path.name}: score {score} must be in [0.0, 1.0]")
        course_id = str(raw["course"])
        course_meta = catalog.get(course_id, {})
        sol_ref = raw.get("official_solution_ref")
        if course_meta.get("solutions_policy") == "required" and not sol_ref:
            raise ValueError(
                f"{path.name}: course '{course_id}' requires official_solution_ref for certification"
            )
        slip = GradeSlip(
            term=str(raw["term"]),
            course=course_id,
            unit=str(raw["unit"]),
            submitted_at=parse_dt(str(raw["submitted_at"])),
            score=score,
            grader=str(raw.get("grader") or "unknown"),
            official_solution_ref=str(sol_ref) if sol_ref else None,
            weak_concepts=[str(c) for c in (raw.get("weak_concepts") or [])],
            notes=str(raw["notes"]) if raw.get("notes") else None,
            stream_url=str(raw["stream_url"]) if raw.get("stream_url") else None,
            post_url=str(raw["post_url"]) if raw.get("post_url") else None,
            artifact_url=str(raw["artifact_url"]) if raw.get("artifact_url") else None,
        )
        key = (slip.term, slip.course, slip.unit)
        prev = slips.get(key)
        if prev is None or slip.submitted_at >= prev.submitted_at:
            slips[key] = slip
    return slips


def unit_deadline(term_start: dt.date, week_num: int) -> dt.datetime:
    """Weekly deadline is Monday 4:00am ET following that week."""
    due_date = term_start + dt.timedelta(days=week_num * 7)
    return dt.datetime(due_date.year, due_date.month, due_date.day, 4, 0, 0, tzinfo=TZ)


def build_units_for_course(
    course_meta: dict[str, Any],
    term_weeks: int,
) -> list[dict[str, Any]]:
    raw_units = list(course_meta.get("units") or [])
    if raw_units:
        return raw_units[:term_weeks]
    return [
        {"id": f"w{i}", "week": i, "title": f"Week {i}", "lectures": [], "problem_sets": []}
        for i in range(1, term_weeks + 1)
    ]


def evaluate_term(
    sem: dict[str, Any],
    catalog: dict[str, dict[str, Any]],
    slips: dict[tuple[str, str, str], GradeSlip],
    as_of_dt: dt.datetime,
) -> dict[str, Any]:
    term_id = str(sem["term"])
    label = str(sem.get("label") or term_id)
    starts = parse_date(sem["starts"])
    weeks = int(sem["weeks"])
    ends = starts + dt.timedelta(days=weeks * 7)
    add_drop_ends = parse_date(sem["add_drop_ends"])
    withdraw_ends = parse_date(sem["withdraw_ends"])
    late_budget = int(sem.get("late_days_budget", 2))
    as_of_date = as_of_dt.date()

    if as_of_date < starts:
        term_phase = "upcoming"
    elif as_of_date <= add_drop_ends:
        term_phase = "add_drop"
    elif as_of_date <= withdraw_ends:
        term_phase = "withdraw_window"
    elif as_of_date < ends:
        term_phase = "locked"
    else:
        term_phase = "completed"

    late_days_used = 0
    evaluated_courses: list[dict[str, Any]] = []
    dropped_count = 0

    for entry in sem.get("courses") or []:
        cid = str(entry["id"])
        status_decl = str(entry.get("status") or "enrolled")
        if status_decl == "dropped":
            # Dropped during Add/Drop leaves no trace on the official transcript.
            dropped_count += 1
            continue

        meta = catalog.get(cid, {})
        credits = int(entry.get("credits", 3))
        raw_units = build_units_for_course(meta, weeks)

        if status_decl == "withdrawn":
            evaluated_courses.append(
                {
                    "id": cid,
                    "title": meta.get("title") or cid,
                    "short_title": meta.get("short_title") or cid,
                    "institution": meta.get("institution") or "",
                    "instructor": meta.get("instructor") or "",
                    "area": meta.get("area") or "",
                    "url": meta.get("url") or "",
                    "credits": credits,
                    "credits_earned": 0,
                    "status": "withdrawn",
                    "status_date": str(entry.get("status_date") or ""),
                    "deliverable": entry.get("deliverable") or "",
                    "note": entry.get("note") or "",
                    "letter": "W",
                    "gpa_points": None,
                    "average_score": None,
                    "graded_count": 0,
                    "missed_count": 0,
                    "total_units": len(raw_units),
                    "stream_count": 0,
                    "post_count": 0,
                    "next_unlocked_unit": None,
                    "units": [],
                }
            )
            continue

        unit_records: list[dict[str, Any]] = []
        graded_scores: list[float] = []
        graded_count = 0
        missed_count = 0
        stream_count = 0
        post_count = 0
        weak_concepts: list[str] = []

        for idx, u in enumerate(raw_units, start=1):
            uid = str(u.get("id") or f"w{idx}")
            week_num = int(u.get("week") or idx)
            due_dt = unit_deadline(starts, week_num)
            slip = slips.get((term_id, cid, uid))

            lectures = [
                {
                    "n": lec.get("n"),
                    "title": lec.get("title") or "",
                    "url": lec.get("url") or lec.get("video") or "",
                }
                for lec in (u.get("lectures") or [])
            ]
            psets = [
                {
                    "id": ps.get("id") or "",
                    "title": ps.get("title") or "",
                    "problems_url": ps.get("problems_url") or ps.get("pdf") or "",
                    "solutions_url": ps.get("solutions_url"),
                }
                for ps in (u.get("problem_sets") or [])
            ]

            if slip is not None:
                late_days = 0
                if slip.submitted_at > due_dt:
                    delta_hours = (slip.submitted_at - due_dt).total_seconds() / 3600.0
                    late_days = math.ceil(delta_hours / 24.0)
                if late_days > 0 and late_days_used + late_days <= late_budget:
                    late_days_used += late_days
                    u_status = "graded_late"
                    raw_score = slip.score
                elif late_days > 0:
                    # Past late-day budget -> counted as missed (0%)
                    u_status = "missed"
                    raw_score = 0.0
                    missed_count += 1
                else:
                    u_status = "graded"
                    raw_score = slip.score

                effective_score = raw_score
                if u_status in ("graded", "graded_late"):
                    graded_count += 1
                    if slip.stream_url:
                        effective_score = min(1.0, raw_score + STREAM_BONUS)
                        stream_count += 1
                    if slip.post_url:
                        post_count += 1
                    weak_concepts.extend(slip.weak_concepts)
                graded_scores.append(effective_score)
                u_letter, _ = score_to_letter(effective_score)
                unit_records.append(
                    {
                        "id": uid,
                        "week": week_num,
                        "title": u.get("title") or f"Week {week_num}",
                        "due_at": due_dt.isoformat(),
                        "status": u_status,
                        "raw_score": round(raw_score, 4),
                        "score": round(effective_score, 4),
                        "letter": u_letter,
                        "late_days": late_days,
                        "submitted_at": slip.submitted_at.isoformat(),
                        "grader": slip.grader,
                        "stream_url": slip.stream_url,
                        "post_url": slip.post_url,
                        "artifact_url": slip.artifact_url,
                        "notes": slip.notes,
                        "lectures": lectures,
                        "problem_sets": psets,
                    }
                )
            elif as_of_dt > due_dt:
                missed_count += 1
                graded_scores.append(0.0)
                unit_records.append(
                    {
                        "id": uid,
                        "week": week_num,
                        "title": u.get("title") or f"Week {week_num}",
                        "due_at": due_dt.isoformat(),
                        "status": "missed",
                        "raw_score": 0.0,
                        "score": 0.0,
                        "letter": "F",
                        "late_days": 0,
                        "submitted_at": None,
                        "grader": None,
                        "stream_url": None,
                        "post_url": None,
                        "artifact_url": None,
                        "notes": None,
                        "lectures": lectures,
                        "problem_sets": psets,
                    }
                )
            else:
                unit_records.append(
                    {
                        "id": uid,
                        "week": week_num,
                        "title": u.get("title") or f"Week {week_num}",
                        "due_at": due_dt.isoformat(),
                        "status": "upcoming",
                        "raw_score": None,
                        "score": None,
                        "letter": None,
                        "late_days": 0,
                        "submitted_at": None,
                        "grader": None,
                        "stream_url": None,
                        "post_url": None,
                        "artifact_url": None,
                        "notes": None,
                        "lectures": lectures,
                        "problem_sets": psets,
                    }
                )

        # Pull-based progression: first unresolved unit, or None when finished.
        next_unlocked = next(
            (u["id"] for u in unit_records if u["status"] == "upcoming"),
            None,
        )

        all_resolved = all(u["status"] != "upcoming" for u in unit_records) and len(unit_records) > 0
        is_finalized = term_phase == "completed" or all_resolved

        if is_finalized and unit_records:
            avg_score = sum(u["score"] or 0.0 for u in unit_records) / len(unit_records)
            letter, gpa_pts = score_to_letter(avg_score)
            course_status = "failed" if letter == "F" else "passed"
            credits_earned = 0 if letter == "F" else credits
        elif graded_scores:
            avg_score = sum(graded_scores) / len(graded_scores)
            letter, gpa_pts = score_to_letter(avg_score)
            course_status = "in_progress"
            credits_earned = 0
        else:
            avg_score = None
            letter = None
            gpa_pts = None
            course_status = "upcoming" if term_phase == "upcoming" else "in_progress"
            credits_earned = 0

        evaluated_courses.append(
            {
                "id": cid,
                "title": meta.get("title") or cid,
                "short_title": meta.get("short_title") or cid,
                "institution": meta.get("institution") or "",
                "instructor": meta.get("instructor") or "",
                "area": meta.get("area") or "",
                "url": meta.get("url") or "",
                "credits": credits,
                "credits_earned": credits_earned,
                "status": course_status,
                "deliverable": entry.get("deliverable") or "",
                "note": entry.get("note") or "",
                "letter": letter,
                "gpa_points": gpa_pts,
                "average_score": round(avg_score, 4) if avg_score is not None else None,
                "graded_count": graded_count,
                "missed_count": missed_count,
                "total_units": len(unit_records),
                "stream_count": stream_count,
                "post_count": post_count,
                "weak_concepts": sorted(set(weak_concepts)),
                "next_unlocked_unit": next_unlocked,
                "units": unit_records,
            }
        )

    finalized_graded = [c for c in evaluated_courses if c["status"] in ("passed", "failed")]
    if evaluated_courses and all(c["status"] == "withdrawn" for c in evaluated_courses):
        term_phase = "withdrawn"
    if finalized_graded:
        term_credits = sum(c["credits"] for c in finalized_graded)
        term_gpa = round(
            sum(c["gpa_points"] * c["credits"] for c in finalized_graded) / term_credits,
            2,
        )
    else:
        term_gpa = None

    return {
        "term": term_id,
        "label": label,
        "starts": starts.isoformat(),
        "ends": ends.isoformat(),
        "weeks": weeks,
        "add_drop_ends": add_drop_ends.isoformat(),
        "withdraw_ends": withdraw_ends.isoformat(),
        "phase": term_phase,
        "late_days_budget": late_budget,
        "late_days_used": late_days_used,
        "dropped_in_add_drop": dropped_count,
        "term_gpa": term_gpa,
        "note": sem.get("note") or "",
        "courses": evaluated_courses,
    }


def compute_standing(terms: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute cumulative GPA, credits, and academic standing across chronological terms."""
    chron = sorted(terms, key=lambda t: t["starts"])
    total_weighted = 0.0
    credits_attempted = 0
    credits_earned = 0
    total_streams = 0
    total_posts = 0
    weak: list[str] = []
    last_finalized_term: dict[str, Any] | None = None

    for t in chron:
        term_has_final = False
        for c in t["courses"]:
            total_streams += c.get("stream_count", 0)
            total_posts += c.get("post_count", 0)
            weak.extend(c.get("weak_concepts") or [])
            if c["status"] in ("passed", "failed"):
                term_has_final = True
                credits_attempted += c["credits"]
                credits_earned += c["credits_earned"]
                total_weighted += (c["gpa_points"] or 0.0) * c["credits"]
        if term_has_final:
            last_finalized_term = t

    cumulative_gpa = round(total_weighted / credits_attempted, 2) if credits_attempted else None

    if last_finalized_term is None:
        label = "Provisional Standing"
        max_courses = 2
    else:
        fin_courses = [c for c in last_finalized_term["courses"] if c["status"] in ("passed", "failed")]
        has_fail = any(c["status"] == "failed" for c in fin_courses)
        t_gpa = last_finalized_term["term_gpa"] or 0.0
        total_units = sum(c["total_units"] for c in fin_courses)
        public_work = sum(
            1
            for c in fin_courses
            for u in c["units"]
            if u.get("stream_url") or u.get("post_url")
        )
        if has_fail or t_gpa < 2.0:
            label = "Academic Probation"
            max_courses = 2
        elif t_gpa >= 3.7 and total_units > 0 and (public_work / total_units) >= 0.5:
            label = "Dean's List"
            max_courses = 4
        elif t_gpa >= 3.0:
            label = "Good Standing"
            max_courses = 4
        else:
            label = "Provisional Standing"
            max_courses = 2

    return {
        "label": label,
        "max_courses": max_courses,
        "cumulative_gpa": cumulative_gpa,
        "credits_attempted": credits_attempted,
        "credits_earned": credits_earned,
        "total_streams": total_streams,
        "total_posts": total_posts,
        "weak_concepts": sorted(set(weak)),
    }


def build_transcript(root: Path, as_of: dt.datetime | None = None) -> dict[str, Any]:
    now_dt = as_of.astimezone(TZ) if as_of else dt.datetime.now(TZ)
    catalog = load_catalog(root)
    slips = load_grade_slips(root, catalog)

    sem_dir = root / "semesters"
    terms: list[dict[str, Any]] = []
    if sem_dir.exists():
        for path in sorted(sem_dir.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            terms.append(evaluate_term(raw, catalog, slips, now_dt))

    # Order newest-first for display
    terms_desc = sorted(terms, key=lambda t: t["starts"], reverse=True)
    standing = compute_standing(terms)

    active = next(
        (t["term"] for t in terms_desc if t["phase"] in ("add_drop", "withdraw_window", "locked")),
        None,
    )
    if active is None:
        upcoming = [t for t in terms if t["phase"] == "upcoming"]
        if upcoming:
            active = sorted(upcoming, key=lambda t: t["starts"])[0]["term"]

    catalog_summary = [
        {
            "id": cid,
            "title": meta.get("title") or cid,
            "short_title": meta.get("short_title") or cid,
            "institution": meta.get("institution") or "",
            "instructor": meta.get("instructor") or "",
            "area": meta.get("area") or "",
            "url": meta.get("url") or "",
            "unit_count": len(meta.get("units") or []),
            "solutions_policy": meta.get("solutions_policy") or "optional",
        }
        for cid, meta in sorted(catalog.items())
    ]

    return {
        "schema_version": 1,
        "generated_at": now_dt.isoformat(),
        "as_of": now_dt.date().isoformat(),
        "timezone": "America/New_York",
        "standing": standing,
        "current_term": active,
        "terms": terms_desc,
        "catalog": catalog_summary,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build derived/transcript.json")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--as-of", type=str, default=None, help="ISO date or datetime override (e.g. 2027-01-20)")
    ap.add_argument("--out", type=Path, default=None, help="Output path (default: <root>/derived/transcript.json)")
    args = ap.parse_args(argv)

    as_of_dt: dt.datetime | None = None
    if args.as_of:
        if "T" in args.as_of:
            as_of_dt = parse_dt(args.as_of)
        else:
            d = dt.date.fromisoformat(args.as_of)
            as_of_dt = dt.datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=TZ)

    doc = build_transcript(args.root, as_of=as_of_dt)
    out_path = args.out or (args.root / "derived" / "transcript.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out_path} (as_of={doc['as_of']}, terms={len(doc['terms'])}, standing={doc['standing']['label']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
