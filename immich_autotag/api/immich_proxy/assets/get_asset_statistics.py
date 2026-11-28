from typing import Optional

from immich_client.api.assets import get_asset_statistics
from immich_client.client import AuthenticatedClient
from immich_client.models.asset_stats_response_dto import AssetStatsResponseDto


def proxy_get_asset_statistics(
    *, client: AuthenticatedClient
) -> Optional[AssetStatsResponseDto]:
    """Proxy for get_asset_statistics.sync: the asset counts of the key's own account."""
    return get_asset_statistics.sync(client=client)
