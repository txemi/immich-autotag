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

ACTION_WOULD_UPLOAD = "would-upload"
ACTION_UPLOADED = "uploaded"
ACTION_SKIP_DUPLICATE = "skip-duplicate"
ACTION_MISSING = "missing"
ACTION_ERROR = "error"
ACTION_REJECTED = "rejected"
ACTION_SKIP_IN_LIST = "skip-duplicate-in-list"


@dataclass(frozen=True)
class CheckHit:
    """Server verdict for a checksum it will not take: a duplicate or a rejection."""

    asset_id: Optional[str] = None
    rejected_reason: Optional[str] = None  # None means plain duplicate


# check(checksums_by_id) -> {id: CheckHit}; ids the server would accept are absent
CheckFn = Callable[[dict[str, str]], dict[str, CheckHit]]


@dataclass(frozen=True)
class UploadOutcome:
    """What the server answered to one upload."""

    asset_id: str
    duplicate: bool


# upload(path, sha1_hex) -> UploadOutcome
UploadFn = Callable[[Path, str], UploadOutcome]


@dataclass(frozen=True)
class ServerCalls:
    """The two server calls the upload needs (real ones, or fakes in tests)."""

    check: CheckFn
    upload: UploadFn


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
    seen: set[str] = set()
    for entry in entries:
        path = Path(entry.path)
        if not path.is_file():
            entry.action = ACTION_MISSING
            entry.error = "missing file"
            continue
        try:
            entry.sha1 = sha1_of_file(path)
        except OSError as exc:
            entry.action = ACTION_ERROR
            entry.error = f"unreadable: {exc.__class__.__name__}"
            continue
        if entry.sha1 in seen:
            entry.action = ACTION_SKIP_IN_LIST
            continue
        seen.add(entry.sha1)
        hashed.append(entry)

    for batch in _batches(hashed, batch_size):
        by_index = {str(i): e for i, e in enumerate(batch)}
        try:
            found = check({k: e.sha1 or "" for k, e in by_index.items()})
        except Exception as exc:  # one attempt: the batch is counted as errors
            for e in batch:
                e.action = ACTION_ERROR
                e.error = f"bulk check failed: {exc.__class__.__name__}"
            continue
        for key, entry in by_index.items():
            hit = found.get(key)
            if hit is None:
                entry.action = ACTION_WOULD_UPLOAD
            elif hit.rejected_reason:
                entry.action = ACTION_REJECTED
                entry.error = f"rejected by server: {hit.rejected_reason}"
            else:
                entry.action = ACTION_SKIP_DUPLICATE
                entry.asset_id = hit.asset_id

    if execute:
        for entry in hashed:
            if entry.action != ACTION_WOULD_UPLOAD:
                continue
            try:
                outcome = upload(Path(entry.path), entry.sha1 or "")
                asset_id, duplicate = outcome.asset_id, outcome.duplicate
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
        "skipped_duplicate_in_list": count(ACTION_SKIP_IN_LIST),
        "rejected": count(ACTION_REJECTED),
        "errors": count(ACTION_ERROR),
    }


def report_dict(entries: list[FileEntry], execute: bool) -> dict:
    return {
        "mode": "execute" if execute else "dry-run",
        "summary": summarize(entries),
        "files": [asdict(e) for e in entries],
    }
