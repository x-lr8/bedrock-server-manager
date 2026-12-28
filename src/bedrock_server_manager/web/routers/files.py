"""Administrator-only, confined file manager for installed Minecraft servers."""

import errno
import logging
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
from starlette.background import BackgroundTask

from ...context import AppContext
from ...core.server import file_manager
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
from ..deps.auth import require_permissions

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
