"""Incremental album membership: reuse a previous run's asset ids when the
(updatedAt, assetCount) key from the bulk DTO is unchanged. No server, no disk:
the disk cache and the two API calls are replaced by fakes."""

import time
import uuid
from importlib.metadata import version

import pytest

immich_client = pytest.importorskip("immich_client")
if int(version("immich-client").split(".")[0]) < 3:
    pytest.skip("fixtures are Immich v3 DTOs", allow_module_level=True)
from immich_client.models.album_response_dto import AlbumResponseDto  # noqa: E402

from immich_autotag.albums.album import album_cache_entry as ace  # noqa: E402
from immich_autotag.config import internal_config  # noqa: E402
from immich_autotag.types.uuid_wrappers import AlbumUUID, AssetUUID  # noqa: E402

NOW = "2026-10-28T12:00:00.000Z"
LATER = "2026-10-29T12:00:00.000Z"
ALBUM_ID = str(uuid.uuid4())
ASSETS = [str(uuid.uuid4()) for _ in range(3)]


def _dto(updated=NOW, count=3) -> AlbumResponseDto:
    return AlbumResponseDto.from_dict(
        {
            "albumName": "A",
            "albumThumbnailAssetId": None,
            "albumUsers": [],
            "assetCount": count,
            "createdAt": NOW,
            "description": "",
            "hasSharedLink": False,
            "id": ALBUM_ID,
            "isActivityEnabled": True,
            "shared": False,
            "updatedAt": updated,
        }
    )


def _cached(bulk: AlbumResponseDto, age_s: float = 10) -> dict:
    d = _dto().to_dict()
    d[ace._ASSET_IDS_CACHE_KEY] = list(ASSETS)
    d[ace._BULK_KEY_CACHE_KEY] = ace._bulk_key(bulk)
    d[ace._CACHED_AT_CACHE_KEY] = time.time() - age_s
    return d


class FakeMgr:
    def __init__(self, data):
        self.data = data
        self.saved = {}

    def load(self, key, max_age_hours=3):
        return self.data

    def save(self, key, data):
        self.saved[key] = data


@pytest.fixture
def env(monkeypatch):
    calls = {"info": 0, "assets": 0}
    from immich_autotag.api.immich_proxy.albums import get_album_assets as gaa
    from immich_autotag.api.immich_proxy.albums import get_album_info as gai
    from immich_autotag.context.immich_context import ImmichContext
    from immich_autotag.utils import api_disk_cache

    class Ctx:
        def get_client_wrapper(self):
            return self

        def get_client(self):
            return None

    monkeypatch.setattr(ImmichContext, "get_default_instance", lambda: Ctx())

    def info(**kw):
        calls["info"] += 1
        return _dto(LATER, 3)

    def assets(**kw):
        calls["assets"] += 1
        return {AssetUUID(a) for a in ASSETS}

    monkeypatch.setattr(gai, "proxy_get_album_info", info)
    monkeypatch.setattr(gaa, "proxy_get_album_asset_uuids", assets)
    monkeypatch.setattr(internal_config, "USE_INCREMENTAL_ALBUM_ASSETS", True)
    monkeypatch.setattr(internal_config, "INCREMENTAL_ALBUM_CACHE_MAX_AGE_DAYS", 7)
    ace.reset_album_load_stats()

    def run(cache_data, bulk):
        mgr = FakeMgr(cache_data)
        monkeypatch.setattr(
            api_disk_cache.ApiCacheManager, "create", staticmethod(lambda **kw: mgr)
        )
        state = ace.AlbumCacheEntry._from_cache_or_api(
            album_id=AlbumUUID(ALBUM_ID), bulk_dto=bulk
        )
        return state, mgr

    return run, calls


def test_same_key_is_cache_hit_without_api_calls(env):
    run, calls = env
    bulk = _dto()
    state, _ = run(_cached(bulk), bulk)
    assert calls == {"info": 0, "assets": 0}
    assert state.get_asset_uuids() == {AssetUUID(a) for a in ASSETS}
    assert ace.get_album_load_stats() == {"cache_hit": 1}


def test_different_updated_at_reloads_and_stores_new_key(env):
    run, calls = env
    state, mgr = run(_cached(_dto()), _dto(updated=LATER))
    assert calls == {"info": 1, "assets": 1}
    assert ace.get_album_load_stats() == {"key_changed": 1}
    saved = mgr.saved[ALBUM_ID]
    assert saved[ace._BULK_KEY_CACHE_KEY] == ace._bulk_key(_dto(updated=LATER))


def test_lower_asset_count_reloads(env):
    run, calls = env
    state, _ = run(_cached(_dto(count=3)), _dto(count=2))
    assert calls == {"info": 1, "assets": 1}
    assert ace.get_album_load_stats() == {"key_changed": 1}


def test_cache_too_old_reloads(env):
    run, calls = env
    bulk = _dto()
    run(_cached(bulk, age_s=8 * 86400), bulk)
    assert calls == {"info": 1, "assets": 1}
    assert ace.get_album_load_stats() == {"too_old": 1}


def test_no_cache_reloads(env):
    run, calls = env
    run(None, _dto())
    assert calls == {"info": 1, "assets": 1}
    assert ace.get_album_load_stats() == {"no_cache": 1}


def test_mode_off_reloads_even_with_matching_key(env, monkeypatch):
    run, calls = env
    monkeypatch.setattr(internal_config, "USE_INCREMENTAL_ALBUM_ASSETS", False)
    bulk = _dto()
    data = _cached(bulk)
    data.pop(ace._ASSET_IDS_CACHE_KEY)  # legacy path needs ids; none -> miss
    run(data, bulk)
    assert calls == {"info": 1, "assets": 1}
    assert ace.get_album_load_stats() == {}
