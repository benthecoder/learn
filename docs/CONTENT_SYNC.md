# Content sync

Course materials stay pinned to a specific offering. We always link back to the original page. Working PDFs stay in the private store and are never published.

## Hybrid policy

1. **On enroll**, `learn content prefetch --course <id>` (or `--enrolled`) writes a pinned manifest to `content/manifests/<id>.json`. The manifest lists the syllabus URL, lecture URLs, problem-set URLs, a license note, a content hash when the URL fetched cleanly, and the retrieved date. It does not download every PDF.

2. **Just in time**, when a weekly sheet is cut (`learn issue`, or `learn content fetch --week YYYY-Www`), only the PDFs or lecture notes needed for that session are downloaded. They are cached under `cache/official/` by content hash. On reuse, the cached bytes are hashed again. A mismatch is reported; the old pin is not silently replaced.

3. **Monthly**, `learn audit` re-fetches every pinned URL and writes `content/audit/YYYY-MM-DD.json`. It reports 404s, changed hashes, and leaves a note that a newer offering was not switched automatically. Nothing in the catalog changes unless you choose to update the pin.

## Commands

```
python3 -m learn content prefetch --course stat110
python3 -m learn content prefetch --enrolled
python3 -m learn content fetch --week 2026-W46
python3 -m learn audit
```

## What git stores

Text only: catalog YAML, manifests (URLs, hashes, dates, license notes), audit reports. Cached PDFs and handwriting stay out of git.

## Licenses

MIT OCW materials are typically CC BY-NC-SA. Harvard, Yale, and Stanford pages each have their own terms. The manifest records a license note next to every URL. If a license does not allow a private working copy, do not download the PDF; keep the link.
