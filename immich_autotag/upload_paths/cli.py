"""CLI: ``immich-autotag-upload --list paths.txt [--execute] [--report out.json]``.

Dry by default: without --execute nothing is uploaded. It does not run the
autotag pipeline.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional

from immich_autotag.upload_paths.core import (
    DEVICE_ID,
    CheckFn,
    UploadFn,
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


def _build_server_calls() -> tuple[CheckFn, UploadFn]:
    from immich_autotag.api.logging_proxy.assets.upload_assets import (
        logging_check_bulk_upload,
        logging_upload_file,
    )
    from immich_autotag.context.immich_client_wrapper import ImmichClientWrapper

    client = ImmichClientWrapper.get_default_instance().get_client()

    def check(checksums_by_id: dict[str, str]) -> dict[str, Optional[str]]:
        results = logging_check_bulk_upload(client, checksums_by_id)
        return {
            r.item_id: r.existing_asset_id or "" for r in results if r.already_exists
        }

    def upload(path: Path, sha1_hex: str) -> tuple[str, bool]:
        result = logging_upload_file(
            client,
            path,
            device_asset_id=f"{path.name}-{sha1_hex[:12]}",
            device_id=DEVICE_ID,
            sha1_hex=sha1_hex,
        )
        return result.asset_id, result.duplicate

    return check, upload


def main(
    argv: Optional[list[str]] = None,
    server_calls: Optional[tuple[CheckFn, UploadFn]] = None,
) -> int:
    args = build_parser().parse_args(argv)
    paths = parse_path_list(Path(args.list).read_text(encoding="utf-8"))
    check, upload = server_calls or _build_server_calls()
    entries = run_upload(paths, check, upload, execute=args.execute)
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
    return 1 if totals["errors"] else 0
