"""CLI: ``immich-autotag-upload --list paths.txt [--execute] [--report out.json]``.

Dry by default: without --execute nothing is uploaded. It does not run the
autotag pipeline.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional

from immich_autotag.dry_run.dry_run_mode import is_dry_run_active
from immich_autotag.upload_paths.core import (
    CheckHit,
    ServerCalls,
    UploadOutcome,
    parse_path_list,
    report_dict,
    run_upload,
    summarize,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="immich-autotag-upload",
        description="Upload local files listed in a text file to Immich, "
        "skipping the ones Immich already has. Dry by default.",
    )
    parser.add_argument(
        "--list", required=True, help="text file, one absolute path per line"
    )
    parser.add_argument(
        "--execute", action="store_true", help="really upload (default: plan only)"
    )
    parser.add_argument(
        "--report", help="JSON report path (default: ./upload_paths_report.json)"
    )
    return parser


def _build_server_calls() -> ServerCalls:
    from immich_autotag.api.logging_proxy.assets.upload_assets import (
        logging_check_bulk_upload,
        logging_upload_file,
    )
    from immich_autotag.context.immich_client_wrapper import ImmichClientWrapper

    client = ImmichClientWrapper.get_default_instance().get_client()

    def check(checksums_by_id: dict[str, str]) -> dict[str, CheckHit]:
        hits: dict[str, CheckHit] = {}
        for r in logging_check_bulk_upload(client, checksums_by_id):
            if r.already_exists:
                hits[r.item_id] = CheckHit(asset_id=r.existing_asset_id)
            elif r.rejected_reason:
                hits[r.item_id] = CheckHit(rejected_reason=r.rejected_reason)
        return hits

    def upload(path: Path, sha1_hex: str) -> UploadOutcome:
        result = logging_upload_file(
            client,
            path,
            sha1_hex=sha1_hex,
        )
        return UploadOutcome(asset_id=result.asset_id, duplicate=result.duplicate)

    return ServerCalls(check=check, upload=upload)


def main(
    argv: Optional[list[str]] = None,
    server_calls: Optional[ServerCalls] = None,
) -> int:
    args = build_parser().parse_args(argv)
    if args.execute and is_dry_run_active():
        print(
            "[upload-paths] refusing --execute: the repo dry-run mode is active "
            "(IMMICH_AUTOTAG_DRY_RUN) and would fake the uploads."
        )
        return 2
    try:
        paths = parse_path_list(Path(args.list).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        print(f"[upload-paths] cannot read --list file: {exc.__class__.__name__}")
        return 2
    calls = server_calls or _build_server_calls()
    entries = run_upload(paths, calls.check, calls.upload, execute=args.execute)
    mode = "EXECUTE" if args.execute else "DRY-RUN (nothing uploaded)"
    print(f"[upload-paths] mode: {mode}")
    for e in entries:
        suffix = f" ({e.error})" if e.error else ""
        print(f"  {e.action}: {e.path}{suffix}")
    totals = summarize(entries)
    print("[upload-paths] " + ", ".join(f"{k}={v}" for k, v in totals.items()))
    report_path = Path(args.report) if args.report else Path("upload_paths_report.json")
    report_path.write_text(
        json.dumps(report_dict(entries, args.execute), indent=2), encoding="utf-8"
    )
    print(f"[upload-paths] report: {report_path}")
    bad = totals["errors"] + totals["missing"] + totals["rejected"]
    return 1 if bad else 0
