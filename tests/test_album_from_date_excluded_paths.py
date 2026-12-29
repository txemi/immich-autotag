"""album_from_date_excluded_paths: some paths never get a daily album by date."""

from __future__ import annotations

from pathlib import Path, PurePath, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from immich_autotag.assets.albums import _process_album_detection
from immich_autotag.assets.albums.temporary_manager import (
    create_if_missing_classification as module,
)
from immich_autotag.assets.albums.temporary_manager import health
from immich_autotag.assets.asset_response_wrapper import AssetResponseWrapper
from immich_autotag.classification.classification_rule_set import ClassificationRuleSet
from immich_autotag.classification.classification_status import ClassificationStatus
from immich_autotag.config.manager import ConfigManager
from immich_autotag.config.models import UserConfig
from immich_autotag.config.user_config_template import user_config
from immich_autotag.report.modification_report import ModificationReport

CHAT_PHOTO = "/library/chat/phone/2026-12-28/photo.jpg"


def config_with(patterns: list[str], enabled: bool = True) -> UserConfig:
    data = user_config.model_dump()
    data["create_album_from_date_if_missing"] = enabled
    data["album_from_date_excluded_paths"] = patterns
    return UserConfig(**data)


@pytest.fixture
def run(monkeypatch):
    """Runs the function on an unclassified asset; returns the albums it asked for."""

    def _run(config: UserConfig, path: str | PurePath) -> list[str]:
        manager = SimpleNamespace(get_config=lambda: config)
        monkeypatch.setattr(ConfigManager, "get_instance", lambda: manager)
        matches = SimpleNamespace(
            classification_status=lambda: ClassificationStatus.UNCLASSIFIED
        )
        rules = SimpleNamespace(matching_rules=lambda asset: matches)
        monkeypatch.setattr(
            ClassificationRuleSet, "get_rule_set_from_config_manager", lambda: rules
        )
        monkeypatch.setattr(module, "log", lambda *a, **k: None)
        monkeypatch.setattr(module, "_extract_album_date", lambda a: "2026-12-28")
        monkeypatch.setattr(health, "is_temporary_album_healthy", lambda album: True)
        monkeypatch.setattr(
            _process_album_detection, "process_album_detection", lambda **k: None
        )
        asset = MagicMock(spec=AssetResponseWrapper)
        asset.get_original_path.return_value = (
            Path(path) if isinstance(path, str) else path
        )
        asset.get_original_file_name.return_value = Path(path).name
        create = (
            asset.get_context.return_value.get_albums_collection.return_value
        ).create_or_get_album_with_user
        create.return_value.get_album_name.return_value = "2026-12-28"
        module.create_album_if_missing_classification(
            asset, MagicMock(spec=ModificationReport)
        )
        return [call.args[0] for call in create.call_args_list]

    return _run


def test_excluded_path_creates_no_album(run):
    assert run(config_with([r"^/library/chat/"]), CHAT_PHOTO) == []


def test_patterns_use_forward_slashes_on_windows_too(run):
    assert run(config_with([r"^/library/chat/"]), PureWindowsPath(CHAT_PHOTO)) == []


def test_other_paths_still_get_their_daily_album(run):
    albums = run(config_with([r"^/library/chat/"]), "/library/camera/photo.jpg")
    assert len(albums) == 1 and albums[0].startswith("2026-12-28")


def test_without_patterns_nothing_changes(run):
    assert len(run(config_with([]), CHAT_PHOTO)) == 1


def test_field_is_optional_and_empty_by_default():
    data = user_config.model_dump()
    del data["album_from_date_excluded_paths"]
    assert UserConfig(**data).album_from_date_excluded_paths == []


def test_match_ignores_case_and_looks_anywhere_in_the_path():
    config = config_with([r"/CHAT/"])
    assert config.is_album_from_date_excluded(CHAT_PHOTO)
    assert not config.is_album_from_date_excluded("/library/chats.jpg")


@pytest.mark.parametrize("pattern", ["", "  ", "chat("])
def test_broken_or_empty_patterns_are_rejected(pattern):
    with pytest.raises(ValidationError):
        config_with([pattern])
