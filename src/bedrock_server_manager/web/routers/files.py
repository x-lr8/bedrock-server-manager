"""Administrator-only, confined file manager for installed Minecraft servers."""

import errno
import logging
from typing import Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    Security,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictBool
from starlette.background import BackgroundTask

from ...context import AppContext
from ...core.server import (
    file_manager,
    player_recovery,
    world_health,
    world_import,
    world_settings,
    world_trash,
)
from ...models.files import (
    FileCreate,
    FileListing,
    FileMove,
    FileResult,
    FileSave,
    FileText,
)
from ...utils.threads import run_in_thread
from ..access_policy import Permission
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import get_current_user, require_permissions, require_recent_session
from .content import resolve_content_file

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Server Files"])


async def file_server(
    request: Request,
    user=Security(require_permissions, scopes=[Permission.FILES_MANAGE]),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
):
    authorization = getattr(request.state, "authorization", None)
    if user.role != "admin" or (authorization is not None and authorization.restricted):
        raise HTTPException(
            403, "File Manager requires an unrestricted administrator session."
        )
    return app_context.get_server(server_name)


def _error(error):
    if isinstance(error, file_manager.FileManagerError):
        return HTTPException(error.code, str(error))
    if isinstance(error, FileNotFoundError):
        return HTTPException(404, "File or folder not found.")
    if isinstance(error, FileExistsError) or error.errno in {
        errno.ENOTEMPTY,
        errno.EISDIR,
    }:
        return HTTPException(409, "Destination exists or the folder is not empty.")
    if error.errno in {errno.ELOOP, errno.ENOTDIR, errno.EACCES, errno.EPERM}:
        return HTTPException(403, "Linked, protected or inaccessible path.")
    if error.errno == errno.ENOSPC:
        return HTTPException(507, "Insufficient storage space.")
    logger.warning("File manager operation failed: %s", type(error).__name__)
    return HTTPException(400, "File operation could not be completed.")


async def _operate(server, function, *args, write=False, stopped=False):
    try:
        async with server.operation_lock:
            running = await server.is_running(force_scan=True)
            if (write or stopped) and running:
                raise HTTPException(
                    409,
                    "Stop this Minecraft server before changing or downloading files.",
                )
            result = await run_in_thread(function, server.paths.server_dir, *args)
            return result, running
    except (file_manager.FileManagerError, OSError) as error:
        raise _error(error) from error


@router.get(
    "/api/server/{server_name}/files",
    operation_id="list_server_files",
    response_model=FileListing,
)
async def list_files(
    response: Response,
    path: str = Query("", max_length=2048),
    server=Depends(file_server),
):
    entries, running = await _operate(server, file_manager.listing, path)
    response.headers["Cache-Control"] = "no-store"
    return FileListing(entries=entries, running=running)


@router.get(
    "/api/server/{server_name}/files/text",
    operation_id="read_server_file",
    response_model=FileText,
)
async def read_file(
    response: Response,
    path: str = Query(..., max_length=2048),
    server=Depends(file_server),
):
    result, _ = await _operate(server, file_manager.read_text, path)
    response.headers["Cache-Control"] = "no-store"
    return FileText(**result)


@router.put(
    "/api/server/{server_name}/files/text",
    operation_id="save_server_file",
    response_model=FileText,
)
async def save_file(payload: FileSave, server=Depends(file_server)):
    result, _ = await _operate(
        server,
        file_manager.save_text,
        payload.path,
        payload.content,
        payload.revision,
        write=True,
    )
    return FileText(**result)


@router.post(
    "/api/server/{server_name}/files/upload",
    operation_id="upload_server_file",
    response_model=FileResult,
)
async def upload_file(
    file: UploadFile = File(..., json_schema_extra={"format": "binary"}),
    path: str = Form(..., max_length=2048),
    server=Depends(file_server),
):
    try:
        if file.size is not None and file.size > file_manager.TRANSFER_LIMIT:
            raise HTTPException(413, "File exceeds the upload limit (512 MiB).")
        await _operate(server, file_manager.upload, path, file.file, write=True)
    finally:
        await file.close()
    return FileResult()


@router.post(
    "/api/server/{server_name}/files/create",
    operation_id="create_server_file",
    response_model=FileResult,
)
async def create_file(payload: FileCreate, server=Depends(file_server)):
    await _operate(
        server, file_manager.create, payload.path, payload.directory, write=True
    )
    return FileResult()


@router.delete(
    "/api/server/{server_name}/files",
    operation_id="delete_server_file",
    response_model=FileResult,
)
async def delete_file(
    path: str = Query(..., max_length=2048), server=Depends(file_server)
):
    await _operate(server, file_manager.delete, path, write=True)
    return FileResult()


@router.post(
    "/api/server/{server_name}/files/move",
    operation_id="move_server_file",
    response_model=FileResult,
)
async def move_file(payload: FileMove, server=Depends(file_server)):
    await _operate(
        server, file_manager.move, payload.path, payload.destination, write=True
    )
    return FileResult()


@router.get(
    "/api/server/{server_name}/files/download",
    operation_id="download_server_file",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        }
    },
)
async def download_file(
    path: str = Query(..., max_length=2048), server=Depends(file_server)
):
    (stream, size, name), _ = await _operate(
        server, file_manager.open_download, path, stopped=True
    )

    def chunks():
        try:
            while chunk := stream.read(file_manager.CHUNK):
                yield chunk
        finally:
            stream.close()

    return StreamingResponse(
        chunks(),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(size),
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(name, safe=""),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(stream.close),
    )


# World changes reuse the restricted file permission, operation lock and backups.
class WorldDirectory(BaseModel):
    name: str
    size: int


class WorldExperiments(BaseModel):
    flags: dict[str, bool]
    supported: dict[str, str]
    revision: str


class TrashedWorld(BaseModel):
    archive_id: str
    name: str
    size: int | None = None
    restorable: bool = True
    purgeable: bool = True


class WorldSettingsView(BaseModel):
    active: str
    running: bool
    worlds: list[WorldDirectory]
    trash: list[TrashedWorld] = Field(default_factory=list)
    experiments: WorldExperiments | None = None
    experiment_error: str | None = None


class WorldSettingsChange(BaseModel):
    action: Literal["select", "create", "rename", "experiments"]
    active: str = Field(max_length=255)
    world_name: str = Field(max_length=80)
    revision: str | None = Field(default=None, max_length=64)
    flags: dict[str, StrictBool] = Field(default_factory=dict, max_length=3)
    confirmed: Literal[True]


class WorldSettingsResult(BaseModel):
    status: Literal["success"] = "success"
    active: str
    backup: str
    message: str


async def _active_world(server):
    return (await server.properties.get_server_properties()).get(
        "level-name", "Bedrock level"
    )


@router.get(
    "/api/server/{server_name}/world/settings",
    operation_id="get_world_settings",
    response_model=WorldSettingsView,
)
async def get_world_settings(response: Response, server=Depends(file_server)):
    response.headers["Cache-Control"] = "no-store"
    try:
        async with server.operation_lock:
            active = await _active_world(server)
            root = server.paths.server_dir
            running = await server.is_running(force_scan=True)
            worlds = await run_in_thread(world_settings.list_worlds, root)
            trash = await run_in_thread(world_trash.list_trash, root)
            experiments = None
            error = None
            if not running and any(item["name"] == active for item in worlds):
                try:
                    experiments = await run_in_thread(
                        world_settings.read_experiments, root, active
                    )
                except (OSError, file_manager.FileManagerError):
                    error = "Active world metadata cannot be safely read."
            return WorldSettingsView(
                active=active,
                running=running,
                worlds=worlds,
                trash=trash,
                experiments=experiments,
                experiment_error=error,
            )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


@router.post(
    "/api/server/{server_name}/world/settings",
    operation_id="change_world_settings",
    response_model=WorldSettingsResult,
)
async def change_world_settings(
    payload: WorldSettingsChange, server=Depends(file_server)
):
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(
                    409, "Stop this Minecraft server before changing its world."
                )
            active = await _active_world(server)
            if active != payload.active:
                raise HTTPException(409, "Active world changed. Refresh and review.")
            root = server.paths.server_dir
            target = world_settings.name_ok(payload.world_name)
            valid = await run_in_thread(world_settings.valid_world, root, active)
            if payload.action == "experiments":
                if (
                    not valid
                    or target != active
                    or not payload.revision
                    or not payload.flags
                    or not set(payload.flags) <= world_settings.FLAGS.keys()
                ):
                    raise HTTPException(
                        400, "Select the active world and supported experiment flags."
                    )
                current = await run_in_thread(
                    world_settings.read_experiments, root, active
                )
                if current["revision"] != payload.revision:
                    raise HTTPException(
                        409, "World metadata changed. Refresh and review."
                    )
            elif payload.action == "select":
                if target == active or not await run_in_thread(
                    world_settings.valid_world, root, target
                ):
                    raise HTTPException(409, "Choose a different existing world.")
            elif payload.action in {"create", "rename"}:
                if target == active or await run_in_thread(
                    world_settings.exists_name, root, target
                ):
                    raise HTTPException(
                        409, "A world folder with this name already exists."
                    )
                if payload.action == "rename" and not valid:
                    raise HTTPException(409, "Active world is missing or unsafe.")
            # Always back up current properties; capture the world and its packs when it exists.
            components = (
                ["world", "server.properties"] if valid else ["server.properties"]
            )
            backup = await server.backups.create_snapshot(
                mode="selected", components=components
            )
            if (
                await server.is_running(force_scan=True)
                or await _active_world(server) != active
            ):
                raise HTTPException(
                    409, "Server state changed during backup. Refresh and review."
                )
            if payload.action == "experiments":
                await run_in_thread(
                    world_settings.write_experiments,
                    root,
                    active,
                    payload.revision,
                    payload.flags,
                )
                message = "Experiments saved. Start the server to apply changes."
            else:
                if payload.action == "rename":
                    await run_in_thread(world_settings.copy_world, root, active, target)
                elif payload.action == "create" and await run_in_thread(
                    world_settings.exists_name, root, target
                ):
                    raise HTTPException(409, "Destination appeared during backup.")
                elif payload.action == "select" and not await run_in_thread(
                    world_settings.valid_world, root, target
                ):
                    raise HTTPException(409, "Selected world is no longer available.")
                await server.properties.set_server_property("level-name", target)
                active = target
                message = "World selected. Start the server to apply changes."
                if payload.action == "rename":
                    message = "World copied and selected under the new name. The original folder is retained."
                elif payload.action == "create":
                    message = (
                        "New world selected. Minecraft will generate it at next start."
                    )
            logger.info(
                "World settings action %s completed for %s, backup %s",
                payload.action,
                server.server_name,
                backup.backup_id,
            )
            return WorldSettingsResult(
                active=active, backup=backup.backup_id, message=message
            )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


class WorldImportPreview(BaseModel):
    revision: str
    world_name: str | None = None
    game_mode: int | None = None
    difficulty: int | None = None
    seed: str | None = None
    expanded_size: int
    file_count: int
    experiments: dict[str, bool]
    cheats: bool | None = None
    creative_history: bool | None = None
    behavior_packs: int
    resource_packs: int
    warnings: list[str]


class WorldImportRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    active: str = Field(max_length=255)
    world_name: str = Field(min_length=1, max_length=80)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmed: Literal[True]


@router.get(
    "/api/server/{server_name}/world/import-preview",
    operation_id="preview_world_archive",
    response_model=WorldImportPreview,
)
async def preview_world_archive(
    response: Response,
    filename: str = Query(..., max_length=255),
    server=Depends(file_server),
    app_context: AppContext = Depends(get_app_context),
):
    response.headers["Cache-Control"] = "no-store"
    try:
        archive = await resolve_content_file(app_context, "worlds", filename)
        return WorldImportPreview(
            **await run_in_thread(world_import.inspect_archive, archive)
        )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


@router.post(
    "/api/server/{server_name}/world/import-inactive",
    operation_id="import_inactive_world",
    response_model=WorldSettingsResult,
)
async def import_inactive_world(
    payload: WorldImportRequest,
    server=Depends(file_server),
    app_context: AppContext = Depends(get_app_context),
):
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(409, "Stop this Minecraft server before importing.")
            active = await _active_world(server)
            if active != payload.active:
                raise HTTPException(409, "Active world changed. Refresh and review.")
            root = server.paths.server_dir
            name = world_settings.name_ok(payload.world_name)
            if name.casefold() == active.casefold() or await run_in_thread(
                world_settings.exists_name, root, name
            ):
                raise HTTPException(
                    409, "A world folder with this name already exists or is active."
                )
            archive = await resolve_content_file(
                app_context, "worlds", payload.filename
            )
            preview = await run_in_thread(world_import.inspect_archive, archive)
            if preview["revision"] != payload.revision:
                raise HTTPException(409, "Archive changed since preview.")
            valid = await run_in_thread(world_settings.valid_world, root, active)
            backup = await server.backups.create_snapshot(
                mode="selected",
                components=(
                    ["world", "server.properties"] if valid else ["server.properties"]
                ),
            )
            if (
                await server.is_running(force_scan=True)
                or await _active_world(server) != active
            ):
                raise HTTPException(
                    409, "Server state changed during backup. Refresh and review."
                )
            await run_in_thread(
                world_import.import_inactive, root, archive, name, payload.revision
            )
            logger.info(
                "Inactive world imported for %s, backup %s",
                server.server_name,
                backup.backup_id,
            )
            return WorldSettingsResult(
                active=active,
                backup=backup.backup_id,
                message="World imported as inactive. Select it separately when ready.",
            )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


class RecoveryItem(BaseModel):
    name: str
    count: int
    slot: int | None = Field(default=None, ge=0, le=255)


class RecoveryRecord(BaseModel):
    key: str
    kind: Literal["local", "server"]
    accounts: list[str]
    supported: bool
    level: int | None = None
    progress: float | None = None
    position: list[float] | None = None
    dimension: int | None = None
    health: float | None = None
    inventory: list[RecoveryItem] = Field(default_factory=list)
    armor: list[RecoveryItem] = Field(default_factory=list)
    ender_chest: list[RecoveryItem] = Field(default_factory=list)


class WorldHealthFinding(BaseModel):
    severity: Literal["info", "warning"]
    message: str


class MissingWorldPack(BaseModel):
    kind: Literal["behavior", "resource"]
    pack_id: str = Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
    version: tuple[int, int, int]


class WorldHealthReport(BaseModel):
    world: str
    revision: str
    metadata: Literal["readable", "unavailable"]
    database: Literal["player_records_readable", "unavailable"]
    pack_references: int | None
    missing_packs: list[MissingWorldPack] = Field(default_factory=list)
    records: list[RecoveryRecord]
    findings: list[WorldHealthFinding]
    omitted_findings: int


@router.get(
    "/api/server/{server_name}/world/health",
    operation_id="inspect_world_health",
    response_model=WorldHealthReport,
)
async def inspect_world_health(
    response: Response,
    world: str = Query(..., min_length=1, max_length=80),
    server=Depends(file_server),
):
    response.headers["Cache-Control"] = "no-store"
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(
                    409, "Stop the Minecraft server before diagnostics."
                )
            world_settings.name_ok(world)
            active = await _active_world(server)
            result = await run_in_thread(
                world_health.inspect, server.paths.server_dir, world
            )
            if (
                await server.is_running(force_scan=True)
                or await _active_world(server) != active
            ):
                raise HTTPException(409, "Server state changed. Inspect again.")
            return WorldHealthReport(**result)
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


class MissingPackCopyRequest(BaseModel):
    active: str = Field(min_length=1, max_length=80)
    destination: str = Field(min_length=1, max_length=80)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    missing_packs: list[MissingWorldPack] = Field(min_length=1, max_length=512)
    confirmed: Literal[True]


@router.post(
    "/api/server/{server_name}/world/missing-pack-copy",
    operation_id="copy_without_missing_world_packs",
    response_model=WorldSettingsResult,
)
async def copy_without_missing_world_packs(
    payload: MissingPackCopyRequest, server=Depends(file_server)
):
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(
                    409, "Stop the Minecraft server before pack cleanup."
                )
            active = await _active_world(server)
            if payload.active != active:
                raise HTTPException(409, "Active world changed. Inspect again.")
            root = server.paths.server_dir
            name = world_settings.name_ok(payload.destination)
            if name.casefold() == active.casefold() or await run_in_thread(
                world_settings.exists_name, root, name
            ):
                raise HTTPException(
                    409, "A world folder with this name already exists."
                )
            if not await run_in_thread(world_settings.valid_world, root, active):
                raise HTTPException(409, "Active world is missing or unsafe.")
            backup = await server.backups.create_snapshot(
                mode="selected", components=["world", "server.properties"]
            )
            verified = await server.backups.verify_snapshot(backup.backup_id)
            if verified.status != "verified":
                raise HTTPException(409, "Safety backup could not be verified.")
            if (
                await server.is_running(force_scan=True)
                or await _active_world(server) != active
            ):
                raise HTTPException(
                    409, "Server state changed during backup. Inspect again."
                )
            await run_in_thread(
                world_health.copy_without_missing_packs,
                root,
                active,
                name,
                payload.revision,
                [entry.model_dump(mode="json") for entry in payload.missing_packs],
            )
            return WorldSettingsResult(
                active=active,
                backup=backup.backup_id,
                message="Pack cleanup copy created as inactive. Inspect it before selecting.",
            )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


class PlayerRecoveryPreview(BaseModel):
    active: str
    revision: str
    records: list[RecoveryRecord]


class PlayerRecoveryRequest(BaseModel):
    active: str = Field(min_length=1, max_length=80)
    destination: str = Field(min_length=1, max_length=80)
    target: str = Field(min_length=1, max_length=128)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmed: Literal[True]


@router.get(
    "/api/server/{server_name}/world/player-recovery",
    operation_id="preview_player_recovery",
    response_model=PlayerRecoveryPreview,
)
async def preview_player_recovery(response: Response, server=Depends(file_server)):
    response.headers["Cache-Control"] = "no-store"
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(
                    409, "Stop the Minecraft server before inspecting players."
                )
            active = await _active_world(server)
            result = await run_in_thread(
                player_recovery.inspect, server.paths.server_dir, active
            )
            if (
                await server.is_running(force_scan=True)
                or await _active_world(server) != active
            ):
                raise HTTPException(409, "Server state changed. Inspect again.")
            return PlayerRecoveryPreview(active=active, **result)
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


@router.post(
    "/api/server/{server_name}/world/player-recovery",
    operation_id="recover_player_copy",
    response_model=WorldSettingsResult,
)
async def recover_player_copy(
    payload: PlayerRecoveryRequest, server=Depends(file_server)
):
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(409, "Stop the Minecraft server before recovery.")
            active = await _active_world(server)
            if active != payload.active:
                raise HTTPException(409, "Active world changed. Inspect again.")
            root = server.paths.server_dir
            name = world_settings.name_ok(payload.destination)
            if name.casefold() == active.casefold() or await run_in_thread(
                world_settings.exists_name, root, name
            ):
                raise HTTPException(
                    409, "A world folder with this name already exists."
                )
            preview = await run_in_thread(player_recovery.inspect, root, active)
            if preview["revision"] != payload.revision:
                raise HTTPException(409, "World changed since preview. Inspect again.")
            records = {record["key"]: record for record in preview["records"]}
            local = records.get("~local_player")
            target = records.get(payload.target)
            if (
                not local
                or not local["supported"]
                or not target
                or target["kind"] != "server"
                or not target["supported"]
                or not target["accounts"]
            ):
                raise HTTPException(
                    409,
                    "Choose a supported linked server player and a valid local player.",
                )
            backup = await server.backups.create_snapshot(
                mode="selected", components=["world", "server.properties"]
            )
            verified = await server.backups.verify_snapshot(backup.backup_id)
            if verified.status != "verified":
                raise HTTPException(409, "Safety backup could not be verified.")
            if (
                await server.is_running(force_scan=True)
                or await _active_world(server) != active
            ):
                raise HTTPException(
                    409, "Server state changed during backup. Inspect again."
                )
            await run_in_thread(
                player_recovery.recover,
                root,
                active,
                name,
                payload.target,
                payload.revision,
            )
            logger.info(
                "Player recovery copy created for %s, backup %s",
                server.server_name,
                backup.backup_id,
            )
            return WorldSettingsResult(
                active=active,
                backup=backup.backup_id,
                message="Recovery copy created as inactive. Select it separately to test the recovered player.",
            )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


class WorldTrashRequest(BaseModel):
    action: Literal["archive", "restore"]
    active: str = Field(max_length=255)
    world_name: str = Field(min_length=1, max_length=80)
    archive_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    confirmed: Literal[True]


class WorldTrashResult(BaseModel):
    status: Literal["success"] = "success"
    message: str
    entry: TrashedWorld


@router.post(
    "/api/server/{server_name}/world/trash",
    operation_id="change_world_trash",
    response_model=WorldTrashResult,
)
async def change_world_trash(payload: WorldTrashRequest, server=Depends(file_server)):
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(
                    409, "Stop the Minecraft server before moving worlds."
                )
            active = await _active_world(server)
            if active != payload.active:
                raise HTTPException(409, "Active world changed. Refresh and review.")
            root = server.paths.server_dir
            if payload.action == "archive":
                if payload.archive_id is not None:
                    raise HTTPException(400, "Archive ID is only used for restoration.")
                entry = await run_in_thread(
                    world_trash.archive_world, root, payload.world_name, active
                )
                message = "World moved to World Trash. Its files are retained."
            else:
                if not payload.archive_id:
                    raise HTTPException(400, "Select a world trash entry to restore.")
                entry = await run_in_thread(
                    world_trash.restore_world,
                    root,
                    payload.archive_id,
                    payload.world_name,
                    active,
                )
                message = "World restored as inactive."
            logger.info(
                "World trash action %s completed for %s",
                payload.action,
                server.server_name,
            )
            return WorldTrashResult(message=message, entry=TrashedWorld(**entry))
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error


class WorldTrashEntryRef(BaseModel):
    archive_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=80)


class WorldTrashPurgeRequest(BaseModel):
    action: Literal["delete", "empty"]
    active: str = Field(max_length=255)
    entries: list[WorldTrashEntryRef] = Field(min_length=1, max_length=1000)
    confirmed: Literal[True]


class WorldTrashPurgeResult(BaseModel):
    status: Literal["success"] = "success"
    message: str
    deleted: list[str]


@router.post(
    "/api/server/{server_name}/world/trash/purge",
    operation_id="purge_world_trash",
    response_model=WorldTrashPurgeResult,
)
async def purge_world_trash(
    payload: WorldTrashPurgeRequest,
    request: Request,
    server=Depends(file_server),
    user=Depends(get_current_user),
    app_context: AppContext = Depends(get_app_context),
):
    await require_recent_session(request, user, app_context)
    try:
        async with server.operation_lock:
            if await server.is_running(force_scan=True):
                raise HTTPException(
                    409, "Stop the Minecraft server before deleting worlds."
                )
            active = await _active_world(server)
            if active != payload.active:
                raise HTTPException(409, "Active world changed. Refresh and review.")
            deleted = await run_in_thread(
                world_trash.purge_worlds,
                server.paths.server_dir,
                [(entry.archive_id, entry.name) for entry in payload.entries],
                active,
                payload.action == "empty",
                server.settings.get("paths.backups"),
            )
            logger.info(
                "Permanently removed %d trash entries for %s",
                len(deleted),
                server.server_name,
            )
            return WorldTrashPurgeResult(
                deleted=deleted,
                message=f"Permanently deleted {len(deleted)} world(s) from World Trash. Existing backups were not changed.",
            )
    except (OSError, file_manager.FileManagerError) as error:
        raise _error(error) from error
