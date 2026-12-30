"""Clone network planning is conservative and independent of host infrastructure."""

import pytest

from bedrock_server_manager.backups.clone import (
    _clone_properties,
    _configured_ports,
    _declared_host_port,
    _parse_properties,
)
from bedrock_server_manager.error import BackupRestoreError


def test_default_and_discovery_ports_reserved():
    assert _configured_ports({}) == {19132, 19133}
    assert _configured_ports(
        _parse_properties(" server-port = 30000\nserver-portv6=30001\n")
    ) == {19132, 19133, 30000, 30001}
    assert _configured_ports(
        _parse_properties(
            "server-port=30000\nserver-portv6=30001\nenable-lan-visibility=false\n"
        )
    ) == {30000, 30001}
    with pytest.raises(BackupRestoreError):
        _parse_properties("server-port=30000\nserver-port=30002")
    with pytest.raises(BackupRestoreError):
        _configured_ports({"server-port": "bad"})


def test_copy_mapping_and_other_properties():
    pools = {"pools": [{"containerStart": "20000", "hostStart": "21000", "count": "2"}]}
    source = "transport=nethernet\nserver-udp-ports=25000:19132\nserver-name=Source\nlevel-name=Unchanged\n# comment\n"
    text, updates, warnings = _clone_properties(source, "Copy", 20002, 20003, pools)
    assert updates["server-udp-ports"] == "21002:20002"
    assert updates["enable-lan-visibility"] == "false"
    assert updates["server-name"] == "Copy"
    assert "level-name=Unchanged" in text and "# comment" in text
    assert not warnings
    text, updates, warnings = _clone_properties(
        source.replace("25000:19132", "203.0.113.1:25000:19132"),
        "Copy",
        20002,
        20003,
        pools,
    )
    assert "server-udp-ports" not in updates
    assert "203.0.113.1:25000:19132" in text
    assert warnings
    text, updates, warnings = _clone_properties(source, "Copy", 20002, 20003, None)
    assert "server-udp-ports" not in updates and warnings


def test_invalid_pool_rejected():
    with pytest.raises(BackupRestoreError):
        _declared_host_port(
            {
                "pools": [
                    {"containerStart": "65535", "hostStart": "21000", "count": "2"}
                ]
            },
            20002,
            20003,
        )
    pool = {"containerStart": "20000", "hostStart": "21000", "count": "2"}
    with pytest.raises(BackupRestoreError):
        _declared_host_port({"pools": [pool, pool]}, 20002, 20003)
