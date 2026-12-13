# learn

Benedict Neo's self-directed university — public catalog, semesters, grade slips, and automated registrar powering [bneo.xyz/syllabus](https://bneo.xyz/syllabus).

No LLM runs this repository. Every Monday at 6:00am ET (and on every push), a deterministic GitHub Action (`registrar/build.py`) grades deadlines, applies late days, computes GPA and academic standing, stamps **`F`** on missed courses, and publishes `derived/transcript.json`.

## How it works

1. **Pick a semester** in `semesters/<term>.yaml` (Weeks 1–2 free add/drop, Weeks 3–6 withdraw `W`, Week 7+ locked in — see [CHARTER.md](CHARTER.md)).
2. **Study + stream (Tutor Mode):** work by hand on reMarkable using official university lectures and problem sets with [prompts/tutor.md](prompts/tutor.md) in any chat or voice AI (Socratic hints only, never answers).
3. **Grade (Grader Mode):** attach finished work + the official solution to a fresh chat with [prompts/grader.md](prompts/grader.md).
4. **Submit:** drop the resulting JSON grade slip into `grades/inbox/<term>-<course>-<unit>.json` and commit. GitHub Actions updates `derived/transcript.json` and unlocks the next week.

## Layout

```text
CHARTER.md               Academic policy (add/drop, W, F, standing, grading scale)
catalog/courses/         27 evergreen university courses with official open links
semesters/               Declarative term configs (one YAML per semester)
grades/inbox/            Certified JSON grade slips from chat grading
prompts/                 Portable tutor.md and grader.md prompts (any model)
registrar/build.py       Pure-Python deterministic registrar (~400 lines)
derived/transcript.json  Public transcript consumed live by bneo.xyz/syllabus
tests/test_registrar.py  Unit tests for every academic rule
```

## Run locally

```bash
pip install -r requirements.txt
python -m pytest tests/test_registrar.py -q
python -m registrar.build
```
