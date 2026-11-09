"""Storage backends. The file adapter is the working store.

Swap backends by setting LEARN_STORE_URI. Events keep the same shape.
Text files can live on git (github://owner/repo). Binaries stay out of
git and go to the local blob store, later an R2 bucket or similar.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from learn.store import Store


@dataclass(frozen=True)
class StoreURI:
    scheme: str
    path: str
    raw: str


def parse_store_uri(raw: str | None, default: str) -> StoreURI:
    value = raw or default
    if "://" not in value:
        return StoreURI(scheme="file", path=str(Path(value).resolve()), raw=f"file://{Path(value).resolve()}")
    parsed = urlparse(value)
    scheme = parsed.scheme or "file"
    if scheme == "file":
        path = parsed.path or parsed.netloc
        return StoreURI(scheme="file", path=path, raw=value)
    rest = value.split("://", 1)[1]
    return StoreURI(scheme=scheme, path=rest, raw=value)


def open_store(raw: str | None, default: str) -> Store:
    uri = parse_store_uri(raw, default)
    if uri.scheme == "file":
        return Store(Path(uri.path))
    raise RuntimeError(
        f"backend {uri.scheme!r} is not wired yet. "
        "Supported now: file:///workspace/learn-store. "
        "Documented later: github://, hf://, r2://, gdrive://. "
        "Copy the text tree and point LEARN_STORE_URI at the new backend; events do not change."
    )
