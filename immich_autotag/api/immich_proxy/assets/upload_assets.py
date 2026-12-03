"""Proxy over the two upload endpoints (bulk check and single upload).

Only plain data crosses this boundary, so callers never touch immich_client types.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

from immich_client.api.assets import check_bulk_upload as _check_bulk_upload
from immich_client.api.assets import upload_asset as _upload_asset
from immich_client.models.asset_bulk_upload_check_dto import AssetBulkUploadCheckDto
from immich_client.models.asset_bulk_upload_check_item import AssetBulkUploadCheckItem
from immich_client.models.asset_media_create_dto import AssetMediaCreateDto
from immich_client.models.asset_media_status import AssetMediaStatus
from immich_client.models.asset_upload_action import AssetUploadAction
from immich_client.types import UNSET, File

from immich_autotag.types.client_types import ImmichClient


@dataclass(frozen=True)
class BulkCheckResult:
    """Answer of the server for one checked item."""

    item_id: str
    already_exists: bool  # the server rejected it (duplicate)
    existing_asset_id: str | None


@dataclass(frozen=True)
class UploadResult:
    """Answer of the server for one uploaded file."""

    asset_id: str
    duplicate: bool


def proxy_check_bulk_upload(
    client: ImmichClient, checksums_by_id: dict[str, str]
) -> list[BulkCheckResult]:
    """Asks the server which SHA1 checksums it already has (read-only)."""
    body = AssetBulkUploadCheckDto(
        assets=[
            AssetBulkUploadCheckItem(id=item_id, checksum=checksum)
            for item_id, checksum in checksums_by_id.items()
        ]
    )
    response = _check_bulk_upload.sync(client=client, body=body)
    if response is None:
        raise RuntimeError("bulk-upload-check returned no body")
    results = []
    for r in response.results:
        existing = None if r.asset_id is UNSET else str(r.asset_id)
        results.append(
            BulkCheckResult(
                item_id=r.id,
                already_exists=r.action == AssetUploadAction.REJECT,
                existing_asset_id=existing,
            )
        )
    return results


def proxy_upload_file(
    client: ImmichClient,
    path: Path,
    device_asset_id: str,
    device_id: str,
    sha1_hex: str,
) -> UploadResult:
    """Uploads one file (a write). Timestamps come from the file mtime."""
    mtime = datetime.datetime.fromtimestamp(
        path.stat().st_mtime, tz=datetime.timezone.utc
    )
    with path.open("rb") as handle:
        body = AssetMediaCreateDto(
            file_created_at=mtime,
            file_modified_at=mtime,
            filename=path.name,
            asset_data=File(payload=handle, file_name=path.name),
        )
        body["deviceAssetId"] = device_asset_id
        body["deviceId"] = device_id
        response = _upload_asset.sync(
            client=client, body=body, x_immich_checksum=sha1_hex
        )
    if response is None:
        raise RuntimeError("upload returned no body")
    return UploadResult(
        asset_id=str(response.id),
        duplicate=response.status == AssetMediaStatus.DUPLICATE,
    )
