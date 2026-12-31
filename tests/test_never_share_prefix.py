"""The permission rules never share an album that waits for a person's review."""

from unittest.mock import MagicMock

import pytest
from immich_client.models.album_user_role import AlbumUserRole

from immich_autotag.albums.album.album_response_wrapper import AlbumResponseWrapper
from immich_autotag.albums.permissions.album_policy_resolver import ResolvedAlbumPolicy
from immich_autotag.context.immich_context import ImmichContext
from immich_autotag.permissions.album_permission_executor import (
    sync_album_permissions as module,
)
from immich_autotag.users.user_response_wrapper import UserResponseWrapper


def user(uuid):
    wrapper = MagicMock(spec=UserResponseWrapper)
    wrapper.get_uuid.return_value = uuid
    return wrapper


def sync(monkeypatch, album_name, access_level=AlbumUserRole.EDITOR):
    """Runs the sync for an album where one member is missing, one is extra and one has
    the wrong role, and returns who was added, removed and changed."""
    missing, wrong_role, extra = user("missing"), user("wrong-role"), user("extra")
    calls = {"add": [], "remove": [], "role": []}

    def record(key):
        return lambda **kwargs: calls[key].extend(
            member.get_uuid() for member in kwargs["members"]
        )

    monkeypatch.setattr(
        module, "_resolve_target_members", lambda *_: [missing, wrong_role]
    )
    monkeypatch.setattr(
        module, "_get_current_member_wrappers", lambda *_: [wrong_role, extra]
    )
    monkeypatch.setattr(
        module,
        "_get_current_role_map",
        lambda *_: {
            "wrong-role": (
                AlbumUserRole.VIEWER
                if access_level == AlbumUserRole.EDITOR
                else AlbumUserRole.EDITOR
            ),
            "extra": AlbumUserRole.VIEWER,
        },
    )
    monkeypatch.setattr(module, "logging_add_members_to_album", record("add"))
    monkeypatch.setattr(module, "logging_remove_members_from_album", record("remove"))
    monkeypatch.setattr(module, "logging_update_members_role", record("role"))

    album = MagicMock(spec=AlbumResponseWrapper)
    album.get_album_name.return_value = album_name
    policy = MagicMock(spec=ResolvedAlbumPolicy)
    policy.has_match = True
    policy.access_level = access_level
    policy.matched_rules = []
    policy.groups = []

    module.sync_album_permissions(album, policy, MagicMock(spec=ImmichContext))
    return calls


@pytest.mark.parametrize(
    "album_name",
    ["claude-2012-family", "Claude-friends", "  claude-review family"],
)
def test_a_review_album_is_never_shared(monkeypatch, album_name):
    calls = sync(monkeypatch, album_name)

    assert calls == {"add": [], "remove": ["extra"], "role": []}


@pytest.mark.parametrize(
    "album_name", ["2012 family", "family claude-picks", "claudette family"]
)
def test_any_other_album_is_shared_as_the_rules_say(monkeypatch, album_name):
    calls = sync(monkeypatch, album_name)

    assert calls == {"add": ["missing"], "remove": ["extra"], "role": ["wrong-role"]}


def test_a_review_album_still_has_roles_lowered(monkeypatch):
    calls = sync(monkeypatch, "claude-2012-family", AlbumUserRole.VIEWER)

    assert calls == {"add": [], "remove": ["extra"], "role": ["wrong-role"]}
