from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


class CatalogError(RuntimeError):
    pass


def _load_yaml(path: Path) -> Any:
    if yaml is None:
        raise CatalogError("PyYAML is required to read the catalog")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_enrollment(root: Path) -> dict[str, Any]:
    path = Path(root) / "catalog" / "enrollment.json"
    if not path.exists():
        raise CatalogError(f"missing {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_curriculum(root: Path) -> dict[str, Any]:
    path = Path(root) / "catalog" / "curriculum.yaml"
    if not path.exists():
        return {}
    return _load_yaml(path) or {}


def load_course(root: Path, course_id: str) -> dict[str, Any]:
    path = Path(root) / "catalog" / "courses" / f"{course_id}.yaml"
    if not path.exists():
        raise CatalogError(f"missing course file {path}")
    data = _load_yaml(path)
    if not isinstance(data, dict) or data.get("id") != course_id:
        raise CatalogError(f"course file {path} must have id {course_id}")
    return data


def list_course_ids(root: Path) -> list[str]:
    folder = Path(root) / "catalog" / "courses"
    if not folder.exists():
        return []
    return sorted(p.stem for p in folder.glob("*.yaml"))


def load_courses(root: Path) -> dict[str, dict[str, Any]]:
    return {cid: load_course(root, cid) for cid in list_course_ids(root)}


def iso_week_number(week: str) -> int:
    # week like 2026-W46
    if "-W" not in week:
        raise CatalogError(f"invalid ISO week: {week!r}")
    return int(week.split("-W", 1)[1])


def pick_weekly_courses(enrollment: dict[str, Any], week: str) -> list[str]:
    mix = enrollment.get("weekly_mix") or {}
    always = list(mix.get("always") or [])
    rotate = mix.get("rotate") or {}
    index = iso_week_number(week)  # W46 -> 46, then shift so W46 is slot 0
    # Anchor so the first issued week (2026-W46) uses the first item of each bucket.
    slot = (index - 46) % 10_000
    picked = list(always)
    for bucket, ids in rotate.items():
        if not ids:
            continue
        chosen = ids[slot % len(ids)]
        if chosen not in picked:
            picked.append(chosen)
        _ = bucket
    return picked


def resolve_schedule(enrollment: dict[str, Any], week: str, courses: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    picked = pick_weekly_courses(enrollment, week)
    rotate_map = {}
    mix = enrollment.get("weekly_mix") or {}
    always = set(mix.get("always") or [])
    # map bucket -> chosen id
    slot = (iso_week_number(week) - 46) % 10_000
    for bucket, ids in (mix.get("rotate") or {}).items():
        if ids:
            rotate_map[bucket] = ids[slot % len(ids)]
    rows = []
    for item in enrollment.get("schedule") or []:
        row = dict(item)
        if row.get("kind") == "rotate":
            cid = rotate_map.get(row.get("bucket"))
            row["course_id"] = cid
            if cid and cid in courses:
                row["title"] = courses[cid].get("short_title") or courses[cid].get("title")
        cid = row.get("course_id")
        if cid and cid in courses:
            row.setdefault("title", courses[cid].get("short_title") or courses[cid]["title"])
            row["url"] = courses[cid].get("url")
        row["this_week"] = (not cid) or (cid in picked) or row.get("kind") == "issue"
        rows.append(row)
    return rows
