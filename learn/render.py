from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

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


def render_assignment_pdf(
    course: dict[str, Any],
    *,
    week: str,
    cache: Path,
    dest: Path,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    page_w, page_h = letter
    left, right = 0.75 * inch, page_w - 0.75 * inch
    width = right - left
    c = canvas.Canvas(str(dest), pagesize=letter)
    source = course.get("source") or {}

    def header(title: str, subtitle: str) -> float:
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
        return page_h - 1.3 * inch

    y = header(course["title"], f"{week}  ·  write by hand  ·  solutions stay off this page")
    src_bits = []
    if source.get("title"):
        src_bits.append(source["title"])
    if source.get("problems_url"):
        src_bits.append(source["problems_url"])
    y = _wrap(
        c,
        "Source: " + " — ".join(src_bits) + ". Cut from the official set. Do not open the published solutions before you write.",
        left, y, width, leading=13, font="Times-Italic", size=9,
    )
    y -= 8

    for problem in course.get("problems") or []:
        if y < 180:
            c.showPage()
            y = header(course["title"], f"{week}  ·  continued")
        ref = (problem.get("source") or {}).get("ref") or problem.get("problem_id")
        c.setFillColor(INK)
        c.setFont("Times-Bold", 12)
        c.drawString(left, y, ref)
        y -= 16
        c.setFillColor(black)
        extracted = _extract_official(course["course_id"], problem["problem_id"], cache)
        if extracted:
            y = _wrap(c, extracted, left, y, width, leading=14, font="Times-Roman", size=11)
        else:
            y = _wrap(
                c,
                f"Work {ref} from the official source above. The official problem text was not cached on this machine, so it is not copied here. Do not invent a substitute problem.",
                left, y, width, leading=14, font="Times-Italic", size=11,
            )
        y -= 6
        c.setFont("Times-Italic", 9)
        c.setFillColor(MUTED)
        c.drawString(left, y, "Work space")
        c.setFillColor(black)
        y = _lines(c, y - 4, left, right, count=16 if problem.get("kind") == "notes" else 14)
        y -= 16

    c.setFont("Times-Italic", 8)
    c.setFillColor(MUTED)
    c.drawString(left, 0.5 * inch, "Private worksheet. Not for the public site. Solutions are not printed here.")
    c.save()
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
