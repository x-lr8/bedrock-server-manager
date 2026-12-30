"""Prepare an isolated destination without automatically applying a restore."""

import json
import os
import re
from pathlib import Path
from uuid import uuid4

from ..error import BackupRestoreError, UserInputError
from ..models.backup_restore import PrepareBackupCopyResponse
from ..models.install import InstallNewServerRequest
from ..state.display_name import DISPLAY_NAME_KEY
from ..utils.io import temporary_directory
from ..utils.server import core_validate_server_name_format
from ..utils.threads import run_in_thread
from .archive import write_archive
from .credentials import key_id, private_directory
from .models import PREFIXES
from .recovery import sync_tree
from .server import inventory


def _parse_properties(text: str) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if sep and key.strip():
            key, value = key.strip(), value.strip()
            if key in ("server-port", "server-portv6", "enable-lan-visibility") and (
                key in properties and properties[key] != value
            ):
                raise BackupRestoreError("Conflicting duplicate network properties.")
            properties[key] = value
    return properties


def _port(value: object) -> int:
    if not re.fullmatch(r"[0-9]+", str(value)) or not 1 <= int(str(value)) <= 65535:
        raise BackupRestoreError("Invalid configured network port.")
    return int(str(value))


def _configured_ports(properties: dict[str, str]) -> set[int]:
    ports = {
        _port(properties.get("server-port", "19132")),
        _port(properties.get("server-portv6", "19133")),
    }
    lan = properties.get("enable-lan-visibility", "true").lower()
    if lan not in ("true", "false"):
        raise BackupRestoreError("Invalid configured LAN visibility.")
    if lan == "true":
        ports.update((19132, 19133))
    return ports


def _declared_host_port(plan: object, ipv4: int, ipv6: int) -> int | None:
    if plan is None:
        return None
    if not isinstance(plan, dict) or not isinstance(plan.get("pools"), list):
        raise BackupRestoreError("Invalid saved deployment port plan.")
    internal: set[int] = set()
    external: set[int] = set()
    host = None
    for pool in plan["pools"]:
        if not isinstance(pool, dict):
            raise BackupRestoreError("Invalid saved deployment port pool.")
        first = _port(pool.get("containerStart"))
        first_host = _port(pool.get("hostStart"))
        count = _port(pool.get("count"))
        if (
            count > 128
            or len(internal) + 2 * count > 256
            or max(first, first_host) + 2 * count - 1 > 65535
        ):
            raise BackupRestoreError("Invalid saved deployment port pool range.")
        for offset in range(0, 2 * count, 2):
            pair = {first + offset, first + offset + 1}
            host_pair = {first_host + offset, first_host + offset + 1}
            if pair & internal or host_pair & external:
                raise BackupRestoreError("Overlapping saved deployment port pools.")
            internal.update(pair)
            external.update(host_pair)
            if (ipv4, ipv6) == (first + offset, first + offset + 1):
                host = first_host + offset
    return host


def _clone_properties(text: str, name: str, ipv4: int, ipv6: int, plan: object):
    properties = _parse_properties(text)
    host = _declared_host_port(plan, ipv4, ipv6)
    updates = {
        "server-name": name,
        "server-port": str(ipv4),
        "server-portv6": str(ipv6),
        "enable-lan-visibility": "false",
    }
    warnings = []
    if properties.get("transport", "").lower() == "nethernet":
        raw = properties.get("server-udp-ports", "")
        simple = re.fullmatch(r"([0-9]+):([0-9]+)", raw)
        if simple:
            try:
                old_host, old_internal = (_port(value) for value in simple.groups())
            except BackupRestoreError:
                simple = None
        if not raw or simple:
            if host is not None:
                updates["server-udp-ports"] = f"{host}:{ipv4}"
            elif not raw or old_host == old_internal:
                updates["server-udp-ports"] = f"{ipv4}:{ipv4}"
            else:
                warnings.append(
                    "No declared host pair matches the copy; review retained NetherNet UDP mapping before starting."
                )
        else:
            warnings.append(
                "Custom NetherNet UDP mapping was preserved; review it before starting."
            )
    lines = [
        line
        for line in text.splitlines()
        if line.strip().startswith("#") or line.partition("=")[0].strip() not in updates
    ]
    lines.extend(f"{key}={value}" for key, value in updates.items())
    return "\n".join(lines) + "\n", updates, warnings


async def prepare_copy(request, context) -> PrepareBackupCopyResponse:
    # Serializes preparation requests, not unrelated property edits or external
    # processes. Persist the selected ports on the stopped destination so later
    # preparations see its reservation before the archive is restored.
    async with context.state.copy_lock:
        return await _prepare_copy(request, context)


async def _prepare_copy(request, context) -> PrepareBackupCopyResponse:
    from ..api.install import install_new_server

    core_validate_server_name_format(request.target_server)
    if request.server_port == request.server_portv6:
        raise BackupRestoreError("Choose distinct IPv4 and IPv6 ports.")
    if request.target_server in context.state.servers.servers:
        raise UserInputError(
            "Destination server name is already registered. Choose an unused name or resolve the orphaned server registration before retrying."
        )
    target_directory = (
        Path(context.settings.get("paths.servers")) / request.target_server
    )
    if await run_in_thread(target_directory.exists):
        raise UserInputError(
            "Destination directory already exists; choose an unused server name."
        )
    source = context.get_server(request.server_name, require_installation=False).backups
    async with source.server.operation_lock:
        archive = await run_in_thread(source.resolve_backup, request.backup_id)
        key = request.recovery_key.get_secret_value() if request.recovery_key else None
        password = await run_in_thread(source._password, archive, key)
        async with temporary_directory(
            prefix=".bsm-copy-stage-", parent=archive.parent
        ) as directory:
            staging = Path(directory)
            manifest = await run_in_thread(
                source.unpack_snapshot, archive, staging, password
            )
            if manifest.components.get("server_directory") == "included":
                raise BackupRestoreError(
                    "Use a selected-components backup to prepare a separate server copy."
                )
            if manifest.components["server.properties"] != "included":
                raise BackupRestoreError("A server copy requires server.properties.")
            properties = staging / PREFIXES["server.properties"]
            text = await run_in_thread(properties.read_text, encoding="utf-8-sig")
            prepared_text, updates, warnings = _clone_properties(
                text,
                request.target_server,
                request.server_port,
                request.server_portv6,
                context.settings.get("custom.network_port_plan"),
            )
            # Refuse conflicting ports, including default/LAN reservations.
            requested = {request.server_port, request.server_portv6}
            for name in list(context.state.servers.servers):
                server = context.get_server(name, require_installation=False)
                path = Path(server.paths.server_properties_path)
                try:
                    peer_text = await run_in_thread(
                        path.read_text, encoding="utf-8-sig"
                    )
                    reserved = _configured_ports(_parse_properties(peer_text))
                except (OSError, UnicodeError, BackupRestoreError) as exc:
                    raise BackupRestoreError(
                        "Registered server network configuration could not be verified."
                    ) from exc
                if requested & reserved:
                    raise BackupRestoreError(
                        "Choose ports that are not used by another registered server."
                    )
            await context.task_manager.report_stage(
                "Installing stopped destination server"
            )
            result = await install_new_server(
                InstallNewServerRequest(
                    server_name=request.target_server,
                    target_version=request.target_version,
                ),
                app_context=context,
            )
            if result.status != "success":
                raise BackupRestoreError("Destination installation did not complete.")
            destination = context.get_server(request.target_server).backups
            async with destination.server.operation_lock:
                await destination.server.ensure_stopped()
                # Set only the new install's name, ports and LAN visibility,
                # not any source world, access or script settings.
                for key, value in updates.items():
                    if key != "server-udp-ports":
                        await destination.server.properties.set_server_property(
                            key, value
                        )
                await run_in_thread(
                    properties.write_text, prepared_text, encoding="utf-8"
                )
                if manifest.components["bsm_settings"] == "included":
                    path = staging / PREFIXES["bsm_settings"]
                    exported = json.loads(await run_in_thread(path.read_bytes))
                    exported["autostart"] = False
                    # Remove just the source's label; the target ID is its
                    # unique default display name. Preserve all other settings.
                    exported.get("custom", {}).pop(DISPLAY_NAME_KEY, None)
                    await run_in_thread(
                        path.write_text, json.dumps(exported), encoding="utf-8"
                    )
                files, directories = await run_in_thread(
                    inventory, staging, manifest.components
                )
                manifest = manifest.model_copy(
                    update={
                        "backup_id": uuid4(),
                        "files": files,
                        "directories": directories,
                        "warnings": [
                            *manifest.warnings,
                            "Prepared copy uses new name and ports, disables LAN visibility and autostart; review before restoring.",
                            *warnings,
                        ],
                    }
                )
                root = await run_in_thread(
                    private_directory, Path(destination._directory())
                )
                filename = (
                    manifest.created_at.strftime("%Y%m%dT%H%M%SZ")
                    + "_"
                    + uuid4().hex
                    + ".bsmbackup"
                )
                temporary = staging / "copy.bsmbackup"
                await run_in_thread(
                    write_archive,
                    staging,
                    temporary,
                    manifest,
                    password,
                    None if password is None else key_id(password),
                )
                verify = await run_in_thread(private_directory, staging / "verify-copy")
                await run_in_thread(
                    destination.unpack_snapshot, temporary, verify, password
                )
                await run_in_thread(sync_tree, temporary)
                await run_in_thread(os.replace, temporary, root / filename)
                await run_in_thread(
                    destination._record_verified, root / filename, manifest
                )
                await destination.pin_snapshot(filename, True)
    return PrepareBackupCopyResponse(
        server_name=request.target_server,
        backup_id=filename,
        message="Stopped destination prepared. Review and restore the copied archive on that server. The archive is pinned; no restore has run.",
    )
