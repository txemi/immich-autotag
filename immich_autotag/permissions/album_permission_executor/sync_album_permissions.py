from immich_client.models.album_user_role import AlbumUserRole
from typeguard import typechecked

from immich_autotag.albums.permissions.album_policy_resolver import ResolvedAlbumPolicy
from immich_autotag.api.logging_proxy.albums.add_users_to_album import (
    logging_add_members_to_album,
)
from immich_autotag.api.logging_proxy.albums.remove_user_from_album import (
    logging_remove_members_from_album,
)
from immich_autotag.api.logging_proxy.albums.update_album_user_role import (
    logging_update_members_role,
)
from immich_autotag.context.immich_context import ImmichContext
from immich_autotag.logging.levels import LogLevel
from immich_autotag.logging.utils import log, log_debug
from immich_autotag.types.email_address import EmailAddress
from immich_autotag.types.uuid_wrappers import UserUUID
from immich_autotag.users.user_response_wrapper import UserResponseWrapper
from immich_autotag.users.user_response_wrapper_list import UserResponseWrapperList

from ._resolve_emails_result import EmailMemberResolution

if True:
    from immich_autotag.albums.album.album_response_wrapper import AlbumResponseWrapper

import attrs

# Albums named like this are provisional, waiting for a person to review them: the rules
# never give anyone access to them, whatever keywords the rest of the name carries. It
# is deliberately not a setting, so that no configuration mistake can switch it off.
NEVER_SHARE_NAME_PREFIXES: tuple[str, ...] = ("claude-",)


def is_never_shared(album_name: str) -> bool:
    return album_name.strip().casefold().startswith(NEVER_SHARE_NAME_PREFIXES)


@attrs.define(auto_attribs=True, frozen=True, slots=True)
class MemberDiff:
    members_to_add: UserResponseWrapperList = attrs.field(
        validator=attrs.validators.instance_of(UserResponseWrapperList)
    )
    members_to_remove: UserResponseWrapperList = attrs.field(
        validator=attrs.validators.instance_of(UserResponseWrapperList)
    )
    members_to_update_role: UserResponseWrapperList = attrs.field(
        validator=attrs.validators.instance_of(UserResponseWrapperList)
    )


def _resolve_target_members(
    resolved_policy: ResolvedAlbumPolicy, context: ImmichContext
) -> list[UserResponseWrapper]:
    from immich_autotag.users.user_response_wrapper import UserResponseWrapper

    email_objs = [EmailAddress.from_string(e) for e in resolved_policy.members]
    member_resolution = EmailMemberResolution()
    member_resolution.resolve_emails_to_user_ids(email_objs, context)
    # Only wrap if not already a UserResponseWrapper
    result: list[UserResponseWrapper] = []
    for u in member_resolution.get_resolved_members():
        if isinstance(u, UserResponseWrapper):
            result.append(u)
        else:
            result.append(UserResponseWrapper.from_user(u))
    return result


def _get_current_member_wrappers(
    album_wrapper: "AlbumResponseWrapper",
) -> list[UserResponseWrapper]:
    from immich_autotag.users.user_manager import UserManager

    user_manager = UserManager.get_instance()
    current_members = album_wrapper.get_album_users()
    wrappers: list[UserResponseWrapper] = []
    for album_user in current_members:
        member: UserResponseWrapper | None = user_manager.get_by_uuid(
            album_user.get_uuid()
        )
        if member is None:
            from immich_autotag.logging.utils import log_debug

            log_debug(
                f"[ALBUM_PERMISSIONS] Skipping removal for unresolved album user {album_user.get_uuid()}"
            )
            continue
        wrappers.append(member)
    return wrappers


def _get_current_role_map(
    album_wrapper: "AlbumResponseWrapper",
) -> dict[UserUUID, AlbumUserRole]:
    """
    Return a map user_uuid -> current role for each shared user in the album.
    Used by drift detection in _calculate_member_diff.
    """
    return {
        album_user.get_uuid(): album_user.get_role()
        for album_user in album_wrapper.get_album_users()
    }


def _calculate_member_diff(
    target_members: UserResponseWrapperList,
    current_members: UserResponseWrapperList,
    current_role_map: dict[UserUUID, AlbumUserRole],
    target_role: AlbumUserRole,
) -> MemberDiff:
    target = target_members.deduplicate_by_id()
    current = current_members.deduplicate_by_id()
    members_to_add = target.difference(current).deduplicate_by_id()
    members_to_remove = current.difference(target).deduplicate_by_id()

    # Drift detection: users present in BOTH target and current but with the
    # wrong role get their role updated. Without this, a one-time mismatch
    # (e.g. introduced by a manual UI share or a past bug) would persist
    # across every autotag run because add/remove logic only acts on set
    # membership, never on role.
    target_uuids = {m.get_uuid() for m in target}
    current_uuids = {m.get_uuid() for m in current}
    in_both = target_uuids & current_uuids
    drift_list: list[UserResponseWrapper] = [
        m
        for m in current
        if m.get_uuid() in in_both and current_role_map.get(m.get_uuid()) != target_role
    ]
    members_to_update_role = UserResponseWrapperList(drift_list).deduplicate_by_id()

    return MemberDiff(
        members_to_add=members_to_add,
        members_to_remove=members_to_remove,
        members_to_update_role=members_to_update_role,
    )


def _apply_member_changes(
    album_wrapper: "AlbumResponseWrapper",
    members_to_add: UserResponseWrapperList,
    members_to_remove: UserResponseWrapperList,
    members_to_update_role: UserResponseWrapperList,
    resolved_policy: ResolvedAlbumPolicy,
    context: ImmichContext,
) -> None:
    if members_to_add:
        logging_add_members_to_album(
            album=album_wrapper,
            members=list(members_to_add),
            access_level=resolved_policy.access_level,
            context=context,
            matched_rules=resolved_policy.matched_rules,
            groups=resolved_policy.groups,
        )
    if members_to_remove:
        logging_remove_members_from_album(
            album=album_wrapper,
            members=list(members_to_remove),
            context=context,
            matched_rules=resolved_policy.matched_rules,
            groups=resolved_policy.groups,
        )
    if members_to_update_role:
        logging_update_members_role(
            album=album_wrapper,
            members=list(members_to_update_role),
            role=resolved_policy.access_level,
            context=context,
            matched_rules=resolved_policy.matched_rules,
            groups=resolved_policy.groups,
        )


@typechecked
def sync_album_permissions(
    album_wrapper: "AlbumResponseWrapper",
    resolved_policy: ResolvedAlbumPolicy,
    context: ImmichContext,
) -> None:
    """
    Phase 2: Synchronize album permissions with configured rules.
    Complete sync strategy: config is source of truth.
    - PONER (add): Members in config but not in album
    - QUITAR (remove): Members in album but not in config
    Args:
        album_wrapper: Album wrapper with album data
        resolved_policy: Resolved policy with target members (emails)
        context: ImmichContext with API client
    """
    album_name: str = album_wrapper.get_album_name()
    if not resolved_policy.has_match:
        log_debug(f"[ALBUM_PERMISSIONS] Skipping {album_name}: no matching rules")
        return
    target_members: list[UserResponseWrapper] = _resolve_target_members(
        resolved_policy, context
    )
    current_member_wrappers: list[UserResponseWrapper] = _get_current_member_wrappers(
        album_wrapper
    )
    # Debug: Ensure all elements are UserResponseWrapper before set operations
    i: int
    x: UserResponseWrapper
    for i, x in enumerate(target_members):
        if not isinstance(x, UserResponseWrapper):
            print(f"[DEBUG] target_members[{i}] is {type(x)}: {x}")
    for i, x in enumerate(current_member_wrappers):
        if not isinstance(x, UserResponseWrapper):
            print(f"[DEBUG] current_member_wrappers[{i}] is {type(x)}: {x}")
    assert all(
        isinstance(x, UserResponseWrapper) for x in target_members
    ), "target_members contains non-UserResponseWrapper"
    assert all(
        isinstance(x, UserResponseWrapper) for x in current_member_wrappers
    ), "current_member_wrappers contains non-UserResponseWrapper"
    from immich_autotag.users.user_response_wrapper_list import UserResponseWrapperList

    current_role_map = _get_current_role_map(album_wrapper)
    member_diff: MemberDiff = _calculate_member_diff(
        UserResponseWrapperList(target_members),
        UserResponseWrapperList(current_member_wrappers),
        current_role_map=current_role_map,
        target_role=resolved_policy.access_level,
    )
    if is_never_shared(album_name):
        # Only what takes access away goes through: removals, and role changes when
        # the rules ask for the lowest role.
        keeps_roles = resolved_policy.access_level == AlbumUserRole.VIEWER
        role_changes = (
            member_diff.members_to_update_role
            if keeps_roles
            else UserResponseWrapperList([])
        )
        if member_diff.members_to_add or (
            member_diff.members_to_update_role and not keeps_roles
        ):
            log(
                f"[ALBUM_PERMISSIONS] Not sharing {album_name}: its name starts with "
                f"one of {NEVER_SHARE_NAME_PREFIXES}",
                level=LogLevel.FOCUS,
            )
        member_diff = attrs.evolve(
            member_diff,
            members_to_add=UserResponseWrapperList([]),
            members_to_update_role=role_changes,
        )
    _apply_member_changes(
        album_wrapper,
        member_diff.members_to_add,
        member_diff.members_to_remove,
        member_diff.members_to_update_role,
        resolved_policy,
        context,
    )
    any_change = (
        member_diff.members_to_add
        or member_diff.members_to_remove
        or member_diff.members_to_update_role
    )
    if any_change:
        log(
            f"[ALBUM_PERMISSIONS] Synced {album_name}: "
            f"+{len(member_diff.members_to_add)} PONER, "
            f"-{len(member_diff.members_to_remove)} QUITAR, "
            f"~{len(member_diff.members_to_update_role)} ROL",
            level=LogLevel.FOCUS,
        )
    else:
        log_debug(f"[ALBUM_PERMISSIONS] {album_name}: No changes needed")
