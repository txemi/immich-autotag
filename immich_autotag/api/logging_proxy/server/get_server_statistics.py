from __future__ import annotations

from typeguard import typechecked

from immich_autotag.api.immich_proxy.assets import proxy_get_asset_statistics
from immich_autotag.logging.levels import LogLevel
from immich_autotag.logging.utils import log
from immich_autotag.types.client_types import ImmichClient


@typechecked
def fetch_total_assets(client: ImmichClient) -> int:
    """Total assets (images + videos) of the account the API key belongs to.

    It reads ``GET /assets/statistics`` (permission ``asset.statistics``), not
    ``GET /server/statistics``: that one needs ``server.statistics`` and counts
    every user of the server, while a run only walks its own account's assets.
    The number feeds progress and time estimates only."""
    stats = proxy_get_asset_statistics(client=client)
    if stats is None:
        raise RuntimeError("Failed to fetch asset statistics: API returned None")
    total_assets = stats.total
    log(
        f"Total assets (images + videos) of this account reported by Immich: {total_assets}",
        level=LogLevel.PROGRESS,
    )
    return total_assets
