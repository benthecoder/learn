# learn

Private store for Benedict's open-course school. The working copy on the box is `/workspace/learn-store`. This repo versions the text files. PDFs and handwriting stay out of git (`blobs/` is ignored) until a blob backend is chosen.

Any agent can grade from `AGENTS.md`. The public site reads an allowlisted `learn.json` and shows a syllabus: this week's timetable, the lessons on the tablet, the curriculum list, a small streak strip, and links to YouTube recordings.

## Weekly loop

Times are America/New_York. There is no two-course cap. Each week mixes Stat 110 and 18.01SC with one rotating science, one humanities or theology reading, and one engineering or CS item. Loads stay light.

```
# Sunday: cut real problem sets, render worksheets, put them on the tablet
python3 -m learn issue --week 2026-W46

# After a work night: pull ink, ingest inbox grades, write feedback next to the work
python3 -m learn collect --week 2026-W46
python3 -m learn grade --week 2026-W46 --grader claude
python3 -m learn export --out derived/progress.json

# After a class night: mark unfinished sheets late, then missed
python3 -m learn mark-late
```

`issue` writes `weeks/YYYY-Www/assignment.json` (problem references only), renders a private worksheet that quotes the official problems and never the solutions, and uploads it to `/✍️ Notebooks/School/<course>`. It never runs `rmapi rm` and never touches Life OS, Library files, or `/Today`.

`collect` looks for those visible names and, if they are there, runs `rmapi geta --a`. `grade` does not invent an answer key or OCR the page. An agent reads the submission against the official solutions, drops a file in `grades/inbox/`, then runs `grade` to merge it and upload `… · feedback.pdf` to the same tablet folder.

## Layout

```
catalog/curriculum.yaml
catalog/enrollment.json          # lanes and the weekly mix; max_now is unset
catalog/courses/<id>.yaml
weeks/YYYY-Www/assignment.json
events.jsonl                    # canonical append-only log
grades/inbox/                   # any-agent drop files
streams/YYYY-MM-DD.json         # YouTube permalink for a work night
derived/progress.json           # constructed public document
blobs/sha256/…                  # gitignored binaries
```

Set `LEARN_STORE` or `LEARN_STORE_URI` to point at a store. `file:///workspace/learn-store` is the default. Other schemes (`github://`, `hf://`, `r2://`, `gdrive://`) are reserved so the backend can swap without rewriting events.

## Public export

`python3 -m learn export --out learn.json` builds a document from scratch. It includes course percents (certified only), the weekly schedule, current lessons, feedback summaries, streaks, and stream URLs. It never includes `item_id`, answers, official solution text, handwriting, or raw events.

## Content sync

Course pages stay pinned. `learn content prefetch` records syllabus, lecture, and pset URLs with licenses and hashes. `learn content fetch` (also run by `learn issue`) downloads only the PDFs needed for that week's sheet and caches them by hash. `learn audit` rechecks those URLs each month and writes a report; it never switches a pin on its own. See [docs/CONTENT_SYNC.md](docs/CONTENT_SYNC.md).

