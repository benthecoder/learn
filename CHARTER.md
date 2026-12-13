# Charter — Personal University

This repository is the Registrar for Benedict Neo's self-directed university.
Every rule here is enforced deterministically by `registrar/build.py` in GitHub Actions — zero LLM dependencies, zero manual scorekeeping.

## 1. Terms and calendar

- Three terms per year: **Spring** (Jan–Apr), **Summer** (May–Aug), **Fall** (Sep–Dec).
- Each term runs **10–12 weeks**, followed by at least a **2-week recess**.
- One weekly deadline per course: **Monday 4:00am ET** (so late-night Sunday work counts).
- Each semester includes a **2-day late budget** across all courses.

## 2. Add, drop, withdraw, and failure

Semesters are declared in `semesters/<term>.yaml`.

- **Weeks 1–2 (Add/Drop):** Add or remove courses freely. Dropped courses leave no trace on the transcript.
- **Weeks 3–6 (Withdraw):** Dropping a course stamps **`W`** on the public transcript (0 GPA impact).
- **After Week 6 (Locked):** Every remaining course receives a final letter grade at term end.
  - Missing a weekly deliverable past the deadline (once late days are exhausted) records **0% (`MISSED`)** automatically.
  - A final average below **60%** stamps a permanent **`F`** on the public transcript.
  - Failed courses may be retaken in a future term; both attempts remain on the transcript.

## 3. Credit cap and academic standing

- **Provisional Standing (2-course cap):** Default starting load alongside full-time work. Pass one term with GPA ≥ 3.0 and no `F`s to unlock **Good Standing**.
- **Good Standing (up to 4 courses):** Earned after a passing term (GPA ≥ 3.0, no `F`s).
- **Dean's List:** Term GPA ≥ 3.7 with at least half of deliverables streamed or published as public Feynman notes.
- **Academic Probation (2-course cap):** Triggered by any `F` or term GPA < 2.0.

## 4. Pull-based progression

A course never advances just because a PDF was uploaded.
Unit `N + 1` unlocks only when unit `N` is **graded** or explicitly **missed**, and progression stops cleanly at the final unit.

## 5. Grading provenance and positive conditioning

- **Official solution required:** Quantitative problem sets are graded only against official course solutions (`official_solution_ref`). Models never solve assignments before grading.
- **Any chat AI can grade:** Use `prompts/tutor.md` while working (Socratic hints only) and `prompts/grader.md` when finished to emit a JSON grade slip into `grades/inbox/`.
- **Stream Honors:** Attaching a public `stream_url` grants a **+3% participation bonus** (capped at 100%) and displays the VOD on the transcript.
- **Feynman Note:** Attaching a `post_url` links your short public explanation directly from the course syllabus on `bneo.xyz/syllabus`.

## 6. Grading scale

| Score | Letter | GPA |
| --- | --- | --- |
| ≥ 93% | A | 4.0 |
| ≥ 90% | A- | 3.7 |
| ≥ 87% | B+ | 3.3 |
| ≥ 83% | B | 3.0 |
| ≥ 80% | B- | 2.7 |
| ≥ 77% | C+ | 2.3 |
| ≥ 73% | C | 2.0 |
| ≥ 70% | C- | 1.7 |
| ≥ 60% | D | 1.0 |
| < 60% | F | 0.0 |
