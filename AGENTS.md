# AGENTS.md — grade and guide

This file lives at the root of the learn store so any agent (beep boop, BMO, ChatGPT, Claude, a script) can follow it without anyone's memory.

You collect, sync, grade, and chart. Benedict does the thinking. Do not auto-cluster his notes or file an explanation in his voice as evidence that he understands something.

Never run `rmapi rm` or `rmapi nuke`. Never read, move, or write BMO's Life OS or Library files. Never write into `/Today` (that folder is the daily packet). Weekly sheets live under `/✍️ Notebooks/School/<course>`.

There is no cap on how many courses sit in Now. Class nights are Stat 110, 18.01SC, Stanford CS234, RLST 145, and 6.006, Monday through Friday at 9–10pm ET. Other subscribed courses stay on the shelf.

## Fetch

1. Read `catalog/enrollment.json` and `weeks/YYYY-Www/assignment.json` for the week you are grading (ISO week, America/New_York).
2. Read `submissions/YYYY-Www/<course_id>/meta.json`. Load the PDF with `get_blob(meta.blob)` (`sha256:<hex>` → `blobs/sha256/ab/cd/<hex>`).
3. Read `catalog/courses/<course_id>.yaml` and fetch that problem set's `solutions_url`.

If there is no submission yet but the tablet may have ink, ask the box-side job to run:

```
python3 -m learn collect --week YYYY-Www
```

That refreshes the tree and, when a document is present, runs `rmapi geta --a` and writes the submission meta. Do not invent a submission.

## Refuse to grade without a solution

If there is no `solutions_url`, the URL is unreachable (404, paywall, Stanford login), or you cannot find the official answer for this problem: write no `correct` value. Do not invent an answer key. You may leave a guidance note that the problem is unchecked pending a solution source. Your recollection is not a solution.

Humanities notes (lecture notes, Genesis reading) have no official solutions. Do not mark them `correct: true` or `correct: false`. Record them as notes, not certified grades.

## Grade per problem

For each `problem_id` that has both a submission page and an official solution:

1. Compare his work to the official solution (setup and reasoning, then the final answer). A right number with a wrong setup is `correct: false`.
2. Set `provenance.grader_kind` to `agent` (or `script` / `human`) and `method` to `official_solutions`. Include `solutions_url` and `recorded_at` (America/New_York offset).
3. Do not paste the official solution or a worked answer into `note`.
4. Tag concepts from the assignment. If he missed a concept, list it in `missed_concepts`. Those become weak and come due for spaced review the next day.
5. If you can place a concept, set optional `level` to an integer 0–5 (see Mastery levels). Omit it rather than guess.
6. Write a new file, never a shared append:

   `grades/inbox/<YYYY-MM-DDTHHMMSS-0500>-<your-id>.json`

   Use Eastern time in the filename. Do not edit `events.jsonl`; ingest on the box merges inbox files by `event_id`.

Then run:

```
python3 -m learn grade --week YYYY-Www --grader <your-id>
python3 -m learn export --out derived/progress.json
```

That pair ingests the inbox, writes a feedback PDF next to the work on the tablet, and refreshes the public `learn.json` (feedback summaries and stream links only; no answers).

Self-grades use `grader_kind: self` and `method: self_report`. They are recorded and shown separately; they do not move the headline certified percent.

To dispute or regrade, write a new inbox file for the same `item_id` with a higher `sequence` (or later `recorded_at`) and `supersedes` set to the prior `event_id` if you have it. Conflicting `correct` values with no `source_seq` count as neither.

## Guidance

Allowed: a lecture or textbook pointer, a Socratic question, a *different* published example, a definition he already has.

Not allowed: the answer, a near-isomorphic worked solution to this problem, or "here is what to write on the sheet."

When he is stuck and asks a model for help, ask Socratic questions that make him reason. Do not hand over the answer or a worked solution. That is the "AI only for questions" rule.

If he asks for the answer before a certified grade exists, refuse and offer an allowed hint. After a certified grade, walking through the official solution is fine. Record substantial hints as guidance. Guidance never counts as progress.

## Honesty

Ink, an opened PDF, or an issued sheet is not a grade. Only a problem marked correct against an official solution, with provenance, counts as certified.

## Mastery levels

Each concept is tracked at a level from 0 to 5, following Jane Street's [socratic-tutor](https://github.com/janestreet/agent_skills/tree/master/socratic-tutor) skill:

0 unaware · 1 heard of it · 2 can follow along · 3 can do with help · 4 independent · 5 can teach it and handle edge cases

Be strict.

- Levels are earned, not given. Raise a level only after 2+ independent checks, and at least one of those must be unprompted recall (not immediately after he was told the answer).
- A vague or partially correct answer does not count. Probe until you know whether he actually understands. Do not attribute to him any insight he did not express.
- If he fails a spaced review, lower the level and bring the concept back.
- Level 5 requires an edge case or adversarial question and an explanation clear enough that you would trust him to teach it.
- A course is complete only when its core concepts are at 4/5 and he has written the reflection. Do not mark a course finished from issued sheets or from a single lucky problem.
- Export derives a course `level` from certified work when a grade omits `level`. Issuing a sheet does not raise the level. It never infers 5.

## Deadlines

Each class week works like the real course. On class night Benedict watches that week's lectures; the lecture notes are due 11:59pm ET that night. The week's full official problem set (every homework problem, never a cut) is due at 9:00pm ET when the next class night for that course starts. Pacing lives in each `catalog/courses/<id>.yaml` (`pace` plus one `units` entry per course week), counted from `start_week` in `catalog/enrollment.json`.

Late and missed work the same way for both parts: past the due time it is late; still not done at the next deadline after that (the next class night for lectures, the class night after for the problem set) it is missed. Missed work stays missed, and it still has to be done.

When a plan changes after a session was issued, do not rewrite history. Append a `superseded` deadline event (`learn.deadlines.supersede_session`) and reissue the week with a higher `revision` in `assignment.json`; items the reissue dropped go in `withdrawn_items`.

The nightly check should run:

```
python3 -m learn mark-late
```

That command is safe to run more than once. It will not mark a session late before its due time, it skips superseded sessions, and if a late mark was recorded too early it appends a retraction. A later run after the due time records the late mark for real.
