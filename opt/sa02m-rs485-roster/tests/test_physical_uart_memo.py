"""Offline roster fixture for changing kernel alias evidence."""
import json
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
from unittest.mock import patch

PKG = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", sys.path[:]):
    sys.path.insert(0, str(PKG))
    sys.path.insert(0, str(PKG.parent / "sa02m-modbus-mqtt"))
    import bridge_bus
    import polling_roster


def test_cold_and_warm_membership_share_uart_evidence(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    memo = tmp_path / "memo"
    a = {"type": "template", "id": "primary", "port": "/dev/COM4", "address": 20}
    b = dict(a, id="alias", port="/dev/RS-485-3")
    cfg.write_text(json.dumps({"devices": [a, b]}))
    old = cfg.read_bytes()
    node = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=os.makedev(4, 69))
    records = {a["port"]: node}

    def local_stat(name):
        if name not in records:
            raise FileNotFoundError(name)
        return records[name]

    monkeypatch.setattr(bridge_bus, "_stat_uart_node", local_stat, raising=False)
    assert len(polling_roster.configured_rows(cfg, memo)[1]) == 2
    # Change only matched UART metadata. The saved config and COM text aliases
    # are unchanged; a warm memo must not preserve the now-unsafe membership.
    records[b["port"]] = node
    assert polling_roster.configured_rows(cfg, memo)[1] == []
    assert polling_roster.configured_rows(cfg, tmp_path / "cold")[1] == []
    assert cfg.read_bytes() == old
