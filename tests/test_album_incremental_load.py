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


def _dto(updated=NOW, count=3, name="A") -> AlbumResponseDto:
    return AlbumResponseDto.from_dict(
        {
            "albumName": name,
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

    def run(cache_data, bulk, serve=True):
        mgr = FakeMgr(cache_data if serve else None)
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


def test_hit_keeps_bulk_metadata_and_takes_only_cached_ids(env):
    run, calls = env
    bulk = _dto(name="New name")
    data = _cached(bulk)
    data["albumName"] = "Old name"
    state, _ = run(data, bulk)
    assert calls == {"info": 0, "assets": 0}
    assert state.get_album_name() == "New name"
    assert state.get_asset_uuids() == {AssetUUID(a) for a in ASSETS}


def test_mode_off_with_valid_entry_still_reloads(env, monkeypatch):
    run, calls = env
    monkeypatch.setattr(internal_config, "USE_INCREMENTAL_ALBUM_ASSETS", False)
    monkeypatch.setattr(internal_config, "USE_CACHE_ALBUMS", False)
    bulk = _dto()
    # Like the real ApiCacheManager, the fake serves nothing when both album
    # cache flags are off (ids present, key equal, fresh: still no hit).
    run(_cached(bulk), bulk, serve=False)
    assert calls == {"info": 1, "assets": 1}
    assert ace.get_album_load_stats() == {}


class _FakeRunManager:
    def __init__(self, current, previous):
        self.current_dir, self.previous = current, previous
        self.max_age_hours = None

    def get_run_output_dir(self):
        return self.current_dir

    def find_recent_run_dirs(self, max_age_hours=3, exclude_current=True):
        self.max_age_hours = max_age_hours
        return [self.previous]


def test_load_copies_forward_from_previous_run_keeping_cached_at(
    tmp_path, monkeypatch
):
    from immich_autotag.run_output.execution import RunExecution
    from immich_autotag.run_output.manager import RunOutputManager
    from immich_autotag.utils.api_disk_cache import ApiCacheKey, ApiCacheManager

    prev, cur = RunExecution(tmp_path / "prev"), RunExecution(tmp_path / "cur")
    (tmp_path / "prev").mkdir()
    (tmp_path / "cur").mkdir()
    fake = _FakeRunManager(cur, prev)
    monkeypatch.setattr(RunOutputManager, "current", staticmethod(lambda: fake))
    monkeypatch.setattr(internal_config, "USE_INCREMENTAL_ALBUM_ASSETS", True)
    entry = _cached(_dto())
    entry[ace._CACHED_AT_CACHE_KEY] = 1234.5
    # Written through the manager into the "previous run" dir.
    fake.current_dir = prev
    mgr = ApiCacheManager.create(cache_type=ApiCacheKey.ALBUMS)
    mgr.save(ALBUM_ID, entry)
    fake.current_dir = cur

    loaded = mgr.load(ALBUM_ID, max_age_hours=200)
    assert loaded is not None and loaded[ace._CACHED_AT_CACHE_KEY] == 1234.5
    assert fake.max_age_hours == 200
    # Copied into the current run dir with the original timestamp.
    copied = cur.get_api_cache_dir("albums") / f"{ALBUM_ID}.json"
    assert copied.exists() and "1234.5" in copied.read_text()


def test_incremental_passes_max_age_hours_to_run_dir_lookup(env, monkeypatch):
    run, _ = env
    seen = {}

    class Spy(FakeMgr):
        def load(self, key, max_age_hours=3):
            seen["h"] = max_age_hours
            return None

    from immich_autotag.utils import api_disk_cache

    monkeypatch.setattr(
        api_disk_cache.ApiCacheManager, "create", staticmethod(lambda **kw: Spy(None))
    )
    ace.AlbumCacheEntry._from_cache_or_api(
        album_id=AlbumUUID(ALBUM_ID), bulk_dto=_dto()
    )
    assert seen["h"] == 7 * 24 + 1
