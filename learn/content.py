from __future__ import annotations

import datetime as dt
import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from learn.catalog import load_course, load_courses, load_enrollment
from learn.store import Store, atomic_write_text
from learn.timeutil import today_et

FetchResult = tuple[int, bytes]
Fetcher = Callable[[str], FetchResult]

LICENSE_BY_HOST = (
    ("ocw.mit.edu", "CC BY-NC-SA 4.0 (MIT OpenCourseWare)"),
    ("oyc.yale.edu", "Yale Open Courses; see source page for terms"),
    ("stat110.hsites.harvard.edu", "See the Harvard Stat 110 course site"),
    ("projects.iq.harvard.edu", "See the Harvard Stat 110 course site"),
    ("cs229.stanford.edu", "See the Stanford CS229 course site"),
    ("web.stanford.edu", "See the original Stanford course site"),
    ("cs231n.stanford.edu", "See the Stanford CS231n course site"),
    ("themodernsoftware.dev", "See the original course site"),
    ("esv.org", "ESV Bible text; see esv.org for license"),
)


def infer_license(url: str | None) -> str:
    if not url:
        return "See the original source"
    low = url.lower()
    for host, note in LICENSE_BY_HOST:
        if host in low:
            return note
    return "See the original source"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def default_fetch(url: str) -> FetchResult:
    req = urllib.request.Request(url, headers={"User-Agent": "benthecoder-learn/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read() if exc.fp else b""
    except urllib.error.URLError:
        return 0, b""


def _manifest_dir(store: Store) -> Path:
    path = store.root / "content" / "manifests"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _blob_dir(store: Store) -> Path:
    path = store.root / "cache" / "official"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _hash_index_path(store: Store) -> Path:
    path = store.root / "content"
    path.mkdir(parents=True, exist_ok=True)
    return path / "hashes.json"


def load_hash_index(store: Store) -> dict[str, Any]:
    path = _hash_index_path(store)
    if not path.exists():
        return {"assets": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_hash_index(store: Store, index: dict[str, Any]) -> None:
    atomic_write_text(_hash_index_path(store), json.dumps(index, indent=2, sort_keys=True) + "\n")


def collect_pinned_urls(course: dict[str, Any]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(url: str | None, kind: str, title: str = "") -> None:
        if not url or url in seen:
            return
        seen.add(url)
        items.append({"url": url, "kind": kind, "title": title, "license": infer_license(url)})

    add(course.get("url"), "syllabus", course.get("title") or course.get("id") or "")
    add(course.get("also"), "also", "additional course page")
    for unit in course.get("units") or []:
        for lec in unit.get("lectures") or []:
            if isinstance(lec, str):
                add(lec, "lecture", unit.get("title") or "")
            elif isinstance(lec, dict):
                add(lec.get("url"), "lecture", lec.get("title") or unit.get("title") or "")
        for pset in unit.get("problem_sets") or []:
            if isinstance(pset, str):
                add(pset, "problem_set", unit.get("title") or "")
                continue
            title = pset.get("title") or unit.get("title") or ""
            add(pset.get("problems_url"), "problem_set", title)
            add(pset.get("pdf"), "problem_set_pdf", title)
    return items


def prefetch_manifest(
    store: Store,
    course_id: str,
    *,
    fetch: Fetcher = default_fetch,
    now: dt.date | None = None,
) -> dict[str, Any]:
    course = load_course(store.root, course_id)
    retrieved = (now or today_et()).isoformat()
    entries = []
    for item in collect_pinned_urls(course):
        status, body = fetch(item["url"])
        digest = sha256_bytes(body) if status == 200 and body else None
        entries.append({
            **item,
            "status": status,
            "hash": digest,
            "retrieved_on": retrieved,
            "bytes": len(body) if status == 200 else 0,
        })
    manifest = {
        "schema_version": 1,
        "course_id": course_id,
        "title": course.get("title"),
        "source_url": course.get("url"),
        "license": course.get("license") or infer_license(course.get("url")),
        "retrieved_on": retrieved,
        "pinned": True,
        "entries": entries,
        "units": [
            {"id": u.get("id"), "title": u.get("title")}
            for u in (course.get("units") or [])
            if isinstance(u, dict)
        ],
    }
    dest = _manifest_dir(store) / f"{course_id}.json"
    atomic_write_text(dest, json.dumps(manifest, indent=2, ensure_ascii=True) + "\n")
    return manifest


def prefetch_enrolled(store: Store, *, fetch: Fetcher = default_fetch) -> list[dict[str, Any]]:
    enrollment = load_enrollment(store.root)
    enrolled = [
        row["id"]
        for row in enrollment.get("courses") or []
        if row.get("lane") == "now"
    ]
    return [prefetch_manifest(store, cid, fetch=fetch) for cid in enrolled]


def cache_url(
    store: Store,
    url: str,
    *,
    hint: str | None = None,
    fetch: Fetcher = default_fetch,
    now: dt.date | None = None,
) -> dict[str, Any]:
    """Download one asset just in time. Cache by content hash. Re-verify on reuse."""
    index = load_hash_index(store)
    assets: dict[str, Any] = index.setdefault("assets", {})
    prior = assets.get(url)
    status, body = fetch(url)
    rec: dict[str, Any] = {
        "url": url,
        "source_url": url,
        "status": status,
        "retrieved_on": (now or today_et()).isoformat(),
        "license": infer_license(url),
        "hint": hint,
    }
    if status != 200 or not body:
        rec["ok"] = False
        rec["hash"] = prior.get("hash") if prior else None
        rec["changed"] = False
        rec["path"] = prior.get("path") if prior else None
        assets[url] = {**prior, **rec} if prior else rec
        save_hash_index(store, index)
        return rec
    digest = sha256_bytes(body)
    dest = _blob_dir(store) / f"{digest[:16]}{(hint and ('-' + hint)) or ''}"
    if not dest.suffix:
        dest = dest.with_suffix(".bin")
    if prior and prior.get("hash") == digest and prior.get("path"):
        existing = store.root / prior["path"] if not Path(prior["path"]).is_absolute() else Path(prior["path"])
        if not existing.exists():
            existing = dest
        if existing.exists():
            verify = sha256_bytes(existing.read_bytes())
            if verify != digest:
                rec["ok"] = False
                rec["hash"] = digest
                rec["changed"] = True
                rec["verify_error"] = "cached bytes no longer match the recorded hash"
                assets[url] = {**prior, **rec}
                save_hash_index(store, index)
                return rec
            rec["ok"] = True
            rec["hash"] = digest
            rec["changed"] = False
            rec["reverified"] = True
            rec["path"] = str(existing)
            assets[url] = {**prior, **rec}
            save_hash_index(store, index)
            return rec
    dest.write_bytes(body)
    rec.update({"ok": True, "hash": digest, "changed": bool(prior and prior.get("hash") not in (None, digest)), "path": str(dest), "bytes": len(body)})
    assets[url] = rec
    save_hash_index(store, index)
    return rec


def fetch_week_assets(store: Store, week: str, *, fetch: Fetcher = default_fetch) -> list[dict[str, Any]]:
    assign_path = store.root / "weeks" / week / "assignment.json"
    if not assign_path.exists():
        return []
    assignment = json.loads(assign_path.read_text(encoding="utf-8"))
    fetched = []
    for course in assignment.get("courses") or []:
        source = course.get("source") or {}
        for key in ("pdf", "problems_url"):
            url = source.get(key)
            if url:
                fetched.append(cache_url(store, url, hint=f"{course.get('course_id')}-{key}", fetch=fetch))
        for problem in course.get("problems") or []:
            src = problem.get("source") or {}
            url = src.get("pdf") or src.get("problems_url")
            if url:
                fetched.append(cache_url(store, url, hint=course.get("course_id"), fetch=fetch))
        # course yaml pdfs for the cut
        try:
            meta = load_course(store.root, course["course_id"])
        except Exception:
            continue
        for unit in meta.get("units") or []:
            for pset in unit.get("problem_sets") or []:
                if isinstance(pset, dict) and pset.get("pdf"):
                    fetched.append(cache_url(store, pset["pdf"], hint=f"{course['course_id']}-pdf", fetch=fetch))
    return fetched


def audit_content(store: Store, *, fetch: Fetcher = default_fetch, now: dt.date | None = None) -> dict[str, Any]:
    """Check pinned URLs. Report 404s, hash changes, and possible newer offerings. Never auto-switch."""
    as_of = (now or today_et()).isoformat()
    findings: list[dict[str, Any]] = []
    pinned: list[dict[str, Any]] = []
    manifest_dir = _manifest_dir(store)
    for path in sorted(manifest_dir.glob("*.json")):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        cid = manifest.get("course_id") or path.stem
        for entry in manifest.get("entries") or []:
            url = entry.get("url")
            if not url:
                continue
            status, body = fetch(url)
            new_hash = sha256_bytes(body) if status == 200 and body else None
            finding = {
                "course_id": cid,
                "url": url,
                "kind": entry.get("kind"),
                "pinned_hash": entry.get("hash"),
                "status": status,
                "hash": new_hash,
                "source_url": url,
            }
            if status == 404:
                finding["issue"] = "404"
            elif status != 200:
                finding["issue"] = f"http_{status}"
            elif entry.get("hash") and new_hash and new_hash != entry["hash"]:
                finding["issue"] = "hash_changed"
            else:
                finding["issue"] = None
            if finding["issue"]:
                findings.append(finding)
        # A different live course URL is not auto-adopted; just note the pin.
        try:
            course = load_course(store.root, cid)
        except Exception:
            course = {}
        offering = course.get("offering") or course.get("term") or course.get("year")
        newer = course.get("newer_offering_url")
        if newer:
            status, _body = fetch(newer)
            if status == 200:
                findings.append({
                    "course_id": cid,
                    "url": newer,
                    "kind": "newer_offering",
                    "issue": "newer_offering",
                    "pinned_offering": offering,
                    "note": "A possible newer offering URL responded 200. The pin was not switched.",
                    "source_url": manifest.get("source_url"),
                })
        pinned.append({
            "course_id": cid,
            "source_url": manifest.get("source_url"),
            "offering": offering,
            "license": manifest.get("license"),
            "retrieved_on": manifest.get("retrieved_on"),
        })
    report = {
        "schema_version": 1,
        "as_of": as_of,
        "auto_switched": False,
        "findings": [f for f in findings if f.get("issue")],
        "pinned": pinned,
        "checked": len(list(manifest_dir.glob("*.json"))),
        "notes": "This report never changes a pin. Review 404, hash_changed, and newer_offering findings, then choose whether to switch.",
    }
    dest = store.root / "content" / "audit" / f"{as_of}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, json.dumps(report, indent=2, ensure_ascii=True) + "\n")
    report["path"] = str(dest)
    return report
