from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.lib.colors import Color, black, white

INK = Color(0.21, 0.37, 0.51)
MUTED = Color(0.42, 0.53, 0.64)
RULE = Color(0.90, 0.89, 0.90)


def _pdftotext(pdf: Path) -> str:
    proc = subprocess.run(
        ["pdftotext", "-layout", str(pdf), "-"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pdftotext failed for {pdf}: {proc.stderr}")
    return proc.stdout


def _cut_between(text: str, start: str, end: str | None) -> str:
    idx = text.find(start)
    if idx < 0:
        raise RuntimeError(f"could not find {start!r} in official PDF text")
    chunk = text[idx:]
    if end:
        stop = chunk.find(end)
        if stop > 0:
            chunk = chunk[:stop]
    return chunk.strip()


def _stat110_problem(text: str, number: int) -> str:
    hw = _cut_between(text, "Stat 110 Homework 1, Fall 2011", "Stat 110 Homework 1 Solutions")
    # problems start with "N. " at column 0
    lines = hw.splitlines()
    collected: list[str] = []
    capture = False
    prefix = f"{number}."
    next_prefix = f"{number + 1}."
    for line in lines:
        stripped = line.lstrip()
        if line.startswith(prefix) or (stripped.startswith(prefix) and not capture and line[:4].strip().startswith(prefix)):
            if line.startswith(prefix) or line.lstrip().startswith(prefix) and lines.index(line) > 2:
                capture = True
        if capture and line.startswith(next_prefix):
            break
        if capture:
            collected.append(line.rstrip())
    body = "\n".join(collected).strip()
    if not body:
        raise RuntimeError(f"could not extract Stat 110 Homework 1 problem {number}")
    return body


def _extract_official(course_id: str, problem_id: str, cache: Path) -> str | None:
    try:
        if course_id == "stat110" and problem_id.startswith("hw1-p"):
            n = int(problem_id.rsplit("p", 1)[-1])
            return _stat110_problem(_pdftotext(cache / "stat110-hw1.pdf"), n)
        if course_id == "mit-1801sc" and problem_id.startswith("ex02"):
            raw = _pdftotext(cache / "mit-1801sc-ex02.pdf")
            return _cut_between(raw, "The Derivative of |x|", "MIT OpenCourseWare")
        if course_id == "mit-801sc" and problem_id == "pset1-p2":
            raw = _pdftotext(cache / "mit-801sc-pset1.pdf")
            return _cut_between(raw, "2. Elevator Trip", "3. Rocket Launch")
        if course_id == "mit-6006" and problem_id == "ps1-1a":
            raw = _pdftotext(cache / "mit-6006-ps1.pdf")
            chunk = _cut_between(raw, "Problem 1-1.", "Problem 1-2.")
            # Keep the statement and part (a). The official table is the problem.
            return chunk.strip()
        if course_id == "yale-rlst145" and problem_id == "lec1-notes":
            return (
                "Official assignment from Open Yale Courses, RLST 145, Lecture 1 "
                "(\"The Parts of the Whole,\" Christine Hayes):\n\n"
                "1. Watch or listen to Lecture 1.\n"
                "   https://oyc.yale.edu/religious-studies/rlst-145/lecture-1\n\n"
                "2. Read, as listed on that lecture page:\n"
                "   Jewish Study Bible: Introduction to Genesis, pp. 8–11; Genesis 1–4.\n\n"
                "Write notes in your own words. Cover what Hayes says the Hebrew Bible "
                "is (and is not), and anything from the Genesis reading you want to sit with. "
                "This is a notes sheet, not a problem set."
            )
        if course_id == "stanford-cs234" and problem_id == "lec1-a1":
            return (
                "Official from Stanford CS234, Winter 2026, Lecture 1 "
                "(\"Introduction to Reinforcement Learning\") and Assignment 1:\n\n"
                "1. Work through Lecture 1.\n"
                "   Slides: https://web.stanford.edu/class/cs234/slides/lecture1post.pdf\n"
                "   Course page: https://web.stanford.edu/class/cs234/\n\n"
                "2. Start Assignment 1 from the public handout and starter code.\n"
                "   Questions: https://web.stanford.edu/class/cs234/assignments/a1/CS234_A1_Questions.pdf\n"
                "   Starter code: https://web.stanford.edu/class/cs234/assignments/a1/code.zip\n\n"
                "Write notes on the lecture by hand, then begin Assignment 1. "
                "Work from the official slides and questions. Do not invent a substitute problem. "
                "Solutions are not published."
            )
    except (RuntimeError, FileNotFoundError, ValueError):
        return None
    return None


def _wrap(c: canvas.Canvas, text: str, x: float, y: float, width: float, leading: float = 14, font="Times-Roman", size=11) -> float:
    c.setFont(font, size)
    for paragraph in text.split("\n"):
        if paragraph.strip() == "":
            y -= leading
            continue
        words = paragraph.split(" ")
        line = ""
        for word in words:
            trial = (line + " " + word).strip()
            if c.stringWidth(trial, font, size) <= width:
                line = trial
            else:
                c.drawString(x, y, line)
                y -= leading
                line = word
        if line:
            c.drawString(x, y, line)
            y -= leading
    return y


def _lines(c: canvas.Canvas, y: float, left: float, right: float, count: int = 18, gap: float = 18) -> float:
    c.setStrokeColor(RULE)
    for _ in range(count):
        y -= gap
        c.line(left, y, right, y)
        if y < 72:
            break
    c.setStrokeColor(black)
    return y


def _fmt_due(raw: str | None) -> str:
    if not raw:
        return ""
    when = dt.datetime.fromisoformat(raw)
    hour = when.strftime("%I:%M%p").lstrip("0").lower()
    return f"{when.strftime('%a %b')} {when.day}, {hour} ET"


def _problem_pages(official: Path, markers: dict[str, str] | None) -> list[int]:
    """0-based page indexes holding only the problems (never the solutions)."""
    reader = PdfReader(str(official))
    texts = [(page.extract_text() or "") for page in reader.pages]
    if not markers:
        bad = [i for i, t in enumerate(texts) if re.search(r"\bSolutions?\b", t)]
        if bad:
            raise RuntimeError(f"{official.name} mentions solutions; refusing to embed it whole")
        return list(range(len(texts)))
    start = markers["start_marker"]
    end = markers["end_marker"]
    first = next((i for i, t in enumerate(texts) if start in t), None)
    if first is None:
        raise RuntimeError(f"{start!r} not found in {official.name}")
    stop = next((i for i in range(first, len(texts)) if end in texts[i]), len(texts))
    pages = list(range(first, stop))
    for i in pages:
        if "Solution" in texts[i]:
            raise RuntimeError(f"page {i + 1} of {official.name} contains solutions")
    return pages


def _cover_and_work(course: dict[str, Any], week: str, dest: Path) -> None:
    page_w, page_h = letter
    left, right = 0.75 * inch, page_w - 0.75 * inch
    width = right - left
    c = canvas.Canvas(str(dest), pagesize=letter)
    title = course["title"]

    def header(subtitle: str) -> float:
        c.setFillColor(INK)
        c.setFont("Times-Bold", 16)
        c.drawString(left, page_h - 0.7 * inch, title)
        c.setFont("Times-Italic", 10)
        c.setFillColor(MUTED)
        c.drawString(left, page_h - 0.9 * inch, subtitle)
        c.setStrokeColor(INK)
        c.setLineWidth(1)
        c.line(left, page_h - 1.05 * inch, right, page_h - 1.05 * inch)
        c.setFillColor(black)
        return page_h - 1.35 * inch

    def heading(y: float, text: str) -> float:
        c.setFillColor(INK)
        c.setFont("Times-Bold", 12)
        c.drawString(left, y, text)
        c.setFillColor(black)
        return y - 16

    def footer() -> None:
        c.setFont("Times-Italic", 8)
        c.setFillColor(MUTED)
        c.drawString(left, 0.5 * inch, "Private worksheet. Official problems only; solutions are never printed here.")
        c.setFillColor(black)

    lectures = [p for p in course.get("problems") or [] if p.get("part") == "lectures"]
    pset_items = [p for p in course.get("problems") or [] if p.get("part") == "pset"]
    psets = course.get("psets") or []
    cw, total = course.get("course_week"), course.get("course_weeks")
    sub = f"{week}  ·  course week {cw} of {total}  ·  write by hand" if cw else f"{week}  ·  write by hand"

    # Cover page: what is due and when.
    y = header(sub)
    y = heading(y, f"Class night: {course.get('lectures_title') or 'Lectures'}  ·  due {_fmt_due(course.get('lectures_due'))}")
    for item in lectures:
        src = item.get("source") or {}
        y = _wrap(c, f"• {src.get('ref')}", left, y, width, leading=13, size=10.5)
        for key, label in (("url", "watch"), ("video", "video"), ("slides", "slides")):
            if src.get(key):
                y = _wrap(c, f"   {label}: {src[key]}", left, y, width, leading=12, font="Times-Italic", size=9)
    if course.get("unit_page"):
        y = _wrap(c, f"Course page: {course.get('unit_page_title') or ''} {course['unit_page']}", left, y, width, leading=12, font="Times-Italic", size=9)
    y -= 8
    if psets:
        label = "Readings" if all(ps.get("readings") for ps in psets) else "Problem set"
        y = heading(y, f"{label}: {course.get('pset_title')}  ·  due {_fmt_due(course.get('pset_due'))}")
        for ps in psets:
            n = len([p for p in pset_items if (p.get("source") or {}).get("pset") == ps["id"]])
            if ps.get("readings"):
                line = f"Every reading Hayes assigned for these lectures, with handwritten notes. Source: {ps.get('problems_url')}"
            else:
                line = f"{ps.get('title')}: all {n} problems. Source: {ps.get('problems_url')}"
            y = _wrap(c, line, left, y, width, leading=13, size=10.5)
            if ps.get("starter_url"):
                y = _wrap(c, f"   starter code: {ps['starter_url']}", left, y, width, leading=12, font="Times-Italic", size=9)
            if ps.get("note"):
                y = _wrap(c, f"   {ps['note']}", left, y, width, leading=12, font="Times-Italic", size=9)
        for item in pset_items:
            ref = (item.get("source") or {}).get("ref")
            y = _wrap(c, f"  [ ]  {ref}", left, y, width, leading=13, size=10)
            if y < 160:
                footer()
                c.showPage()
                y = header(f"{week}  ·  continued")
    if course.get("due_note"):
        y -= 6
        y = _wrap(c, course["due_note"], left, y, width, leading=12, font="Times-Italic", size=9.5)
    if course.get("unit_note"):
        y -= 6
        y = _wrap(c, course["unit_note"], left, y, width, leading=12, font="Times-Italic", size=9.5)
    y -= 8
    y = _wrap(
        c,
        "Lecture notes are due 11:59pm ET on class night. The problem set is due when the next class night starts. "
        "Late work stays late; work still unfinished at the following deadline is missed and still has to be done.",
        left, y, width, leading=12, font="Times-Italic", size=9,
    )
    footer()
    c.showPage()

    # One notes page per lecture.
    for item in lectures:
        y = header(f"{week}  ·  lecture notes")
        y = heading(y, (item.get("source") or {}).get("ref") or "Lecture")
        _lines(c, y, left, right, count=40, gap=16)
        footer()
        c.showPage()

    # One work page per problem set item (readings get a notes page).
    for item in pset_items:
        y = header(f"{week}  ·  {course.get('pset_title')}")
        ref = (item.get("source") or {}).get("ref") or item.get("problem_id")
        c.setFillColor(INK)
        y = _wrap(c, ref, left, y, width, leading=15, font="Times-Bold", size=12)
        c.setFillColor(black)
        _lines(c, y - 4, left, right, count=40, gap=16)
        footer()
        c.showPage()
    c.save()


def render_assignment_pdf(
    course: dict[str, Any],
    *,
    week: str,
    cache: Path,
    dest: Path,
) -> Path:
    """Cover page, lecture notes pages, the official problem pages, then work pages."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        own = Path(tmp) / "own.pdf"
        _cover_and_work(course, week, own)
        own_reader = PdfReader(str(own))
        n_lectures = len([p for p in course.get("problems") or [] if p.get("part") == "lectures"])
        writer = PdfWriter()
        for page in own_reader.pages[: 1 + n_lectures]:
            writer.add_page(page)
        for ps in course.get("psets") or []:
            if not ps.get("cache"):
                continue
            official = cache / ps["cache"]
            if not official.exists():
                raise FileNotFoundError(f"official problems PDF missing from cache: {official}")
            reader = PdfReader(str(official))
            for i in _problem_pages(official, ps.get("problem_pages")):
                writer.add_page(reader.pages[i])
        for page in own_reader.pages[1 + n_lectures:]:
            writer.add_page(page)
        with dest.open("wb") as fh:
            writer.write(fh)
    return dest


def render_feedback_pdf(
    course: dict[str, Any],
    grades: list[dict[str, Any]],
    *,
    week: str,
    dest: Path,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    page_w, page_h = letter
    left, right = 0.75 * inch, page_w - 0.75 * inch
    width = right - left
    c = canvas.Canvas(str(dest), pagesize=letter)
    c.setFillColor(INK)
    c.setFont("Times-Bold", 16)
    c.drawString(left, page_h - 0.7 * inch, f"{course.get('title') or course.get('visible_name')} · feedback")
    c.setFont("Times-Italic", 10)
    c.setFillColor(MUTED)
    c.drawString(left, page_h - 0.9 * inch, f"{week}  ·  short notes only  ·  official solutions are not copied here")
    c.setStrokeColor(INK)
    c.line(left, page_h - 1.05 * inch, right, page_h - 1.05 * inch)
    y = page_h - 1.35 * inch
    by_pid = {g.get("problem_id"): g for g in grades}
    for problem in course.get("problems") or []:
        g = by_pid.get(problem.get("problem_id"))
        ref = (problem.get("source") or {}).get("ref") or problem.get("problem_id")
        if g is None:
            status = "not graded yet"
            note = "No inbox grade for this problem."
        else:
            prov = g.get("provenance") or {}
            if g.get("correct") is True:
                status = "certified" if (prov.get("grader_kind") in ("agent", "human", "script") and prov.get("method") == "official_solutions") else "marked correct"
            else:
                status = "needs another look"
            note = prov.get("note") or ""
        c.setFillColor(INK)
        c.setFont("Times-Bold", 12)
        c.drawString(left, y, ref)
        c.setFont("Times-Roman", 11)
        c.drawRightString(right, y, status)
        y -= 16
        c.setFillColor(black)
        y = _wrap(c, note or " ", left, y, width, leading=14)
        y -= 14
    c.setFont("Times-Italic", 8)
    c.setFillColor(MUTED)
    c.drawString(left, 0.5 * inch, "Feedback only. No official solution text.")
    c.save()
    return dest
