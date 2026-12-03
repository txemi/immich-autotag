"""Logging-proxy entry point for the upload endpoints (no extra behaviour yet)."""

from immich_autotag.api.immich_proxy.assets.upload_assets import (
    BulkCheckResult as BulkCheckResult,
)
from immich_autotag.api.immich_proxy.assets.upload_assets import (
    UploadResult as UploadResult,
)
from immich_autotag.api.immich_proxy.assets.upload_assets import (
    proxy_check_bulk_upload as logging_check_bulk_upload,
)
from immich_autotag.api.immich_proxy.assets.upload_assets import (
    proxy_upload_file as logging_upload_file,
)

__all__ = [
    "BulkCheckResult",
    "UploadResult",
    "logging_check_bulk_upload",
    "logging_upload_file",
]
