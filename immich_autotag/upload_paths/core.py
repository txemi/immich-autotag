"""Core of the upload-paths command. The server calls are injected, so it is testable.

Never deletes, moves, tags or album-assigns anything. One attempt per file.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

CHUNK_SIZE = 1024 * 1024
BATCH_SIZE = 200
DEVICE_ID = "immich-autotag-upload"

ACTION_WOULD_UPLOAD = "would-upload"
ACTION_UPLOADED = "uploaded"
ACTION_SKIP_DUPLICATE = "skip-duplicate"
ACTION_MISSING = "missing"
ACTION_ERROR = "error"

# check(checksums_by_id) -> {id: existing_asset_id or "" when exists, absent if new}
CheckFn = Callable[[dict[str, str]], dict[str, Optional[str]]]
# upload(path, sha1_hex) -> (asset_id, duplicate)
UploadFn = Callable[[Path, str], tuple[str, bool]]


@dataclass
class FileEntry:
    path: str
    sha1: Optional[str] = None
    action: str = ACTION_ERROR
    asset_id: Optional[str] = None
    error: Optional[str] = None


def parse_path_list(text: str) -> list[str]:
    """One path per line; blank lines and lines starting with '#' are ignored."""
    paths = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            paths.append(line)
    return paths


def sha1_of_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _batches(items: list, size: int) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def run_upload(
    paths: list[str],
    check: CheckFn,
    upload: UploadFn,
    execute: bool,
    batch_size: int = BATCH_SIZE,
) -> list[FileEntry]:
    entries = [FileEntry(path=p) for p in paths]
    hashed: list[FileEntry] = []
    for entry in entries:
        path = Path(entry.path)
        if not path.is_file():
            entry.action = ACTION_MISSING
            entry.error = "missing file"
            continue
        try:
            entry.sha1 = sha1_of_file(path)
            hashed.append(entry)
        except OSError as exc:
            entry.action = ACTION_ERROR
            entry.error = f"unreadable: {exc.__class__.__name__}"

    for batch in _batches(hashed, batch_size):
        ids = {str(i): e.sha1 for i, e in enumerate(batch)}
        by_index = {str(i): e for i, e in enumerate(batch)}
        try:
            found = check({k: v for k, v in ids.items() if v})
        except Exception as exc:  # one attempt: the batch is counted as errors
            for e in batch:
                e.action = ACTION_ERROR
                e.error = f"bulk check failed: {exc.__class__.__name__}"
            continue
        for key, entry in by_index.items():
            if key in found:
                entry.action = ACTION_SKIP_DUPLICATE
                entry.asset_id = found[key] or None
            else:
                entry.action = ACTION_WOULD_UPLOAD

    if execute:
        for entry in hashed:
            if entry.action != ACTION_WOULD_UPLOAD:
                continue
            try:
                asset_id, duplicate = upload(Path(entry.path), entry.sha1 or "")
            except Exception as exc:
                entry.action = ACTION_ERROR
                entry.error = f"upload failed: {exc.__class__.__name__}"
                continue
            entry.asset_id = asset_id
            entry.action = ACTION_SKIP_DUPLICATE if duplicate else ACTION_UPLOADED
    return entries


def summarize(entries: list[FileEntry]) -> dict[str, int]:
    count = lambda a: sum(1 for e in entries if e.action == a)  # noqa: E731
    return {
        "total": len(entries),
        "uploaded": count(ACTION_UPLOADED),
        "would_upload": count(ACTION_WOULD_UPLOAD),
        "skipped_duplicate": count(ACTION_SKIP_DUPLICATE),
        "missing": count(ACTION_MISSING),
        "errors": count(ACTION_ERROR),
    }


def report_dict(entries: list[FileEntry], execute: bool) -> dict:
    return {
        "mode": "execute" if execute else "dry-run",
        "summary": summarize(entries),
        "files": [asdict(e) for e in entries],
    }
