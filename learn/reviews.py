from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from learn.store import Store, atomic_write_text
from learn.timeutil import today_et
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.lib.colors import Color


INK = Color(0.21, 0.37, 0.51)
MUTED = Color(0.42, 0.53, 0.64)


def _default_card(concept_id: str, title: str, course_id: str) -> dict[str, Any]:
    return {
        "id": concept_id,
        "title": title,
        "course_id": course_id,
        "status": "unseen",
        "reps": 0,
        "interval": 0,
        "ease": 2.5,
        "due_on": None,
        "weak": False,
    }


def collect_concepts(root: Path) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    weeks = Path(root) / "weeks"
    if not weeks.exists():
        return found
    for path in sorted(weeks.glob("*/assignment.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for course in data.get("courses") or []:
            cid = course.get("course_id")
            for problem in course.get("problems") or []:
                for concept in problem.get("concepts") or []:
                    if not isinstance(concept, dict) or not concept.get("id"):
                        continue
                    found[concept["id"]] = {
                        "id": concept["id"],
                        "title": concept.get("title") or concept["id"],
                        "course_id": cid,
                        "problem_id": problem.get("problem_id"),
                    }
    return found


def load_state(store: Store) -> dict[str, Any]:
    path = store.root / "reviews" / "state.json"
    if not path.exists():
        return {"schema_version": 1, "concepts": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(store: Store, state: dict[str, Any]) -> None:
    dest = store.root / "reviews" / "state.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, json.dumps(state, indent=2, sort_keys=True) + "\n")


def _update_sm2(card: dict[str, Any], *, success: bool, today: dt.date) -> dict[str, Any]:
    ease = float(card.get("ease") or 2.5)
    reps = int(card.get("reps") or 0)
    interval = int(card.get("interval") or 0)
    if not success:
        card["status"] = "weak"
        card["weak"] = True
        card["reps"] = 0
        card["interval"] = 1
        card["ease"] = max(1.3, ease - 0.2)
        card["due_on"] = (today + dt.timedelta(days=1)).isoformat()
        return card
    reps += 1
    if reps == 1:
        interval = 1
    elif reps == 2:
        interval = 6
    else:
        interval = max(1, round(interval * ease))
    card["reps"] = reps
    card["interval"] = interval
    card["ease"] = min(2.8, ease + 0.1)
    card["weak"] = False
    card["status"] = "learning" if reps < 3 else "reviewing"
    card["due_on"] = (today + dt.timedelta(days=interval)).isoformat()
    return card


def apply_grades(state: dict[str, Any], events: list[dict[str, Any]], catalog: dict[str, dict[str, Any]], today: dt.date) -> dict[str, Any]:
    cards = state.setdefault("concepts", {})
    for ev in events:
        if ev.get("type") != "assessment":
            continue
        body = ev.get("body") or {}
        course_id = body.get("course_id") or ev.get("sheet") or ""
        problem_id = body.get("problem_id")
        tagged = list(body.get("concepts") or [])
        missed = set(body.get("missed_concepts") or [])
        if not tagged:
            tagged = [
                c["id"] for c in catalog.values()
                if c.get("course_id") == course_id and c.get("problem_id") == problem_id
            ]
        correct = body.get("correct") is True
        for cid in tagged:
            meta = catalog.get(cid) or {"id": cid, "title": cid, "course_id": course_id}
            card = cards.get(cid) or _default_card(cid, meta["title"], meta.get("course_id") or course_id)
            card["title"] = meta.get("title") or card["title"]
            card["course_id"] = meta.get("course_id") or course_id
            success = correct and cid not in missed
            if (not correct) and missed:
                success = cid not in missed
                if success:
                    # concept was checked and not listed as missed
                    pass
            elif not correct:
                success = False
            cards[cid] = _update_sm2(card, success=success, today=today)
    state["concepts"] = cards
    return state


def public_review(state: dict[str, Any], today: dt.date) -> dict[str, Any]:
    week_end = today + dt.timedelta(days=(6 - today.weekday()))
    due = []
    weak = []
    for card in state.get("concepts", {}).values():
        row = {
            "id": card["id"],
            "title": card.get("title"),
            "course_id": card.get("course_id"),
            "due_on": card.get("due_on"),
            "status": card.get("status"),
        }
        due_on = card.get("due_on")
        if due_on:
            try:
                d = dt.date.fromisoformat(due_on)
            except ValueError:
                d = None
            if d and d <= week_end:
                due.append(row)
        if card.get("weak") or card.get("status") == "weak":
            weak.append(row)
    due.sort(key=lambda r: (r.get("due_on") or "9999", r.get("title") or ""))
    return {"as_of": today.isoformat(), "due": due, "weak": weak}


def write_review_today(store: Store, review: dict[str, Any], catalog: dict[str, dict[str, Any]], today: dt.date) -> Path:
    prompts = []
    seen = set()
    for row in (review.get("due") or []) + (review.get("weak") or []):
        cid = row.get("id")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        title = row.get("title") or cid
        prompts.append({
            "concept_id": cid,
            "title": title,
            "course_id": row.get("course_id"),
            "prompt": f"In your own words: {title}.",
        })
        if len(prompts) >= 4:
            break
    doc = {
        "schema_version": 1,
        "date": today.isoformat(),
        "prompts": prompts,
        "note": "A few warm-up recall questions for the daily sheet. No answers printed.",
    }
    dest = store.root / "derived" / "review-today.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, json.dumps(doc, indent=2, ensure_ascii=True) + "\n")
    return dest


def render_review_pdf(prompts: list[dict[str, Any]], dest: Path, today: dt.date) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    page_w, page_h = letter
    left, right = 0.75 * inch, page_w - 0.75 * inch
    c = canvas.Canvas(str(dest), pagesize=letter)
    c.setFillColor(INK)
    c.setFont("Times-Bold", 16)
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    label = f"School review · {months[today.month - 1]} {today.day}"
    c.drawString(left, page_h - 0.7 * inch, label)
    c.setFont("Times-Italic", 10)
    c.setFillColor(MUTED)
    c.drawString(left, page_h - 0.9 * inch, "A few things to recall before new work. Write from memory. No answers here.")
    c.setStrokeColor(INK)
    c.line(left, page_h - 1.05 * inch, right, page_h - 1.05 * inch)
    y = page_h - 1.4 * inch
    for i, item in enumerate(prompts, 1):
        c.setFillColor(INK)
        c.setFont("Times-Bold", 12)
        c.drawString(left, y, f"{i}. {item.get('title')}")
        y -= 18
        c.setFillColor(Color(0.2, 0.2, 0.2))
        c.setFont("Times-Roman", 11)
        c.drawString(left, y, item.get("prompt") or "")
        y -= 16
        c.setStrokeColor(Color(0.90, 0.89, 0.90))
        for _ in range(10):
            y -= 18
            c.line(left, y, right, y)
            if y < 80:
                break
        y -= 20
    c.save()
    return dest


def refresh_reviews(store: Store, events: list[dict[str, Any]], today: dt.date | None = None) -> dict[str, Any]:
    today = today or today_et()
    catalog = collect_concepts(store.root)
    state = {"schema_version": 1, "concepts": {}}
    for cid, meta in catalog.items():
        state["concepts"][cid] = _default_card(cid, meta["title"], meta.get("course_id") or "")
    assessments = [e for e in events if e.get("type") == "assessment"]
    assessments.sort(key=lambda e: (e.get("date") or "", (e.get("body") or {}).get("source_seq") or "", e.get("event_id") or ""))
    apply_grades(state, assessments, catalog, today)
    save_state(store, state)
    review = public_review(state, today)
    write_review_today(store, review, catalog, today)
    return review
