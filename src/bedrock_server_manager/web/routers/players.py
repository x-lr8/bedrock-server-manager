"""FastAPI router for central player database management."""

import logging

from fastapi import APIRouter, Depends, Security

from ...api import allowlist as allowlist_api
from ...api import player as player_api
from ...context import AppContext
from ...error import BSMError, ResourceNotFoundError
from ...models import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    AddPlayersPayload,
    GetAllKnownPlayersRequest,
    GetAllKnownPlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
)
from ...models.allowlist import AddToAllowlistRequest, AllowlistPlayer
from ...models.friends import AddFriendPayload, DeleteFriendPayload, FriendResult
from ..access_policy import Permission
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..schemas import UserResponse

logger = logging.getLogger(__name__)

router = APIRouter()


@router.put(
    "/api/players/scan",
    operation_id="scan_players",
    tags=["Player Management"],
    response_model=ScanAndUpdatePlayerDbResponse,
)
async def put_scan_players(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ScanAndUpdatePlayerDbResponse:
    """
    Scans all server logs to discover and update the central player database.
    """
    identity = current_user.username
    logger.info("Request to scan logs for players by user '%s'.", identity)
    return await player_api.scan_and_update_player_db(
        request=ScanAndUpdatePlayerDbRequest(), app_context=app_context
    )


@router.get(
    "/api/players/get",
    operation_id="list_players",
    tags=["Player Management"],
    response_model=GetAllKnownPlayersResponse,
)
async def get_all_players(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetAllKnownPlayersResponse:
    """Return the list of all known players from the central player database."""
    identity = current_user.username
    logger.debug("Request to retrieve all players by user '%s'.", identity)
    result = await player_api.get_all_known_players(
        request=GetAllKnownPlayersRequest(), app_context=app_context
    )

    logger.debug(
        "API Get All Players: Successfully retrieved %s players. Message: %s",
        len(result.players),
        result.message,
    )
    return result


@router.post(
    "/api/players/add",
    operation_id="add_players",
    tags=["Player Management"],
    response_model=AddPlayersManuallyResponse,
)
async def post_add_players(
    payload: AddPlayersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> AddPlayersManuallyResponse:
    """
    Manually adds or updates player entries in the central player database.
    """
    identity = current_user.username
    logger.info(
        "Player registration requested by user '%s' (%s entries).",
        identity,
        len(payload.players),
    )
    return await player_api.add_players_manually(
        request=AddPlayersManuallyRequest(player_strings=payload.players),
        app_context=app_context,
    )


@router.post(
    "/api/players/friends/add",
    operation_id="add_friend",
    tags=["Player Management"],
    response_model=FriendResult,
)
async def add_friend(
    payload: AddFriendPayload,
    current_user: UserResponse = Security(
        require_permissions,
        scopes=[Permission.ALLOWLIST_MANAGE, Permission.PLAYERS_MANAGE],
    ),
    app_context: AppContext = Depends(get_app_context),
) -> FriendResult:
    """Register a name and optionally add it to selected server allowlists."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    server_names = list(dict.fromkeys(payload.server_names))
    for name in server_names:
        app_context.get_server(name)
    await storage.add_pending_player(payload.name)
    completed, failed = [], []
    for name in server_names:
        try:
            await allowlist_api.add_to_allowlist(
                request=AddToAllowlistRequest(
                    server_name=name,
                    new_players_data=[AllowlistPlayer(name=payload.name)],
                ),
                app_context=app_context,
            )
            completed.append(name)
        except BSMError:
            logger.exception("Could not add friend to server %s", name)
            failed.append(name)
    return FriendResult(
        status="partial" if failed else "success",
        message=(
            "Friend registered. XUID will be learned on first connection."
            if not failed
            else "Friend registered, but some allowlists could not be updated."
        ),
        completed_servers=completed,
        failed_servers=failed,
    )


@router.delete(
    "/api/players/friends/delete",
    operation_id="delete_friend",
    tags=["Player Management"],
    response_model=FriendResult,
)
async def delete_friend(
    payload: DeleteFriendPayload,
    current_user: UserResponse = Security(
        require_permissions,
        scopes=[
            Permission.ALLOWLIST_MANAGE,
            Permission.PERMISSIONS_MANAGE,
            Permission.PLAYERS_MANAGE,
        ],
    ),
    app_context: AppContext = Depends(get_app_context),
) -> FriendResult:
    """Delete a known player; optionally revoke allowlist and permission entries."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    current = await storage.get_all_players()
    if not any(
        p["name"] == payload.name and p["xuid"] == payload.xuid for p in current
    ):
        raise ResourceNotFoundError(
            "Player not found or identity has changed. Refresh the player list."
        )
    completed, failed = [], []
    if payload.remove_access:
        for name in app_context.get_valid_server_names():
            try:
                server = app_context.get_server(name)
                await server.allowlist.remove_from_allowlist(
                    payload.name, identity_xuid=payload.xuid
                )
                await server.permissions.remove_player_permission(payload.xuid)
                completed.append(name)
            except BSMError:
                logger.exception("Could not revoke friend access to server %s", name)
                failed.append(name)
    if failed:
        return FriendResult(
            status="partial",
            message="Some servers could not be updated. The global record was kept so you can retry.",
            completed_servers=completed,
            failed_servers=failed,
        )
    if not await storage.delete_player(payload.name, payload.xuid):
        raise ResourceNotFoundError("Player identity changed; refresh and retry.")
    return FriendResult(
        message="Player record deleted. Server bans and world data were preserved.",
        completed_servers=completed,
    )
