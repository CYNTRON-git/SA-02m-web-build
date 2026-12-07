"""Offline tests of the exact scan and configuration-identity entry points."""
from unittest.mock import Mock

import pytest

from sa02m_flasher import device_config, scanner
from sa02m_flasher.runner import _device_to_dict

SERIALS = [
    ("6AO6AI", 0x0E0A7506), ("LED", 0x0E0B1171), ("CE02M3", 235596385),
    ("Sens.", 235601501), ("PI-02m", 0x80FF0001),
]


def words(*v):
    return b"".join(int(w).to_bytes(2, "big") for w in v)


def pair(sn, high_first=False):
    arr = (sn & 0xFFFF, sn >> 16)
    return words(*(arr[::-1] if high_first else arr))


def signature_payload(sig):
    return words(*sig.encode("ascii").ljust(12, b"\0"))


def io(monkeypatch, sig, sn, *, high_first=False, input_value=None, boot=False):
    h = {
        0: words(1), 270: pair(sn, high_first), 290: signature_payload(sig),
        320: words(0, 0, 0, 0) if boot else words(1, 0, 7, 42),
        330: words(*b"0.0.0.41"),
    }
    events = []
    partial = Mock()
    monkeypatch.setattr(scanner, "open_port", lambda *a, **k: Mock())
    monkeypatch.setattr(scanner, "_read_regs", lambda _port, addr, reg, *_args, **_kw: (addr, h[reg]))
    monkeypatch.setattr(scanner, "_read_input_regs", lambda _port, addr, reg, *_a, **_k: (
        (addr, pair(sn if input_value is None else input_value)) if reg == 270 else (None, None)
    ))
    monkeypatch.setattr(scanner, "_apply_carel_fc17", lambda dev, *a, **k: dev)
    return h, events, partial


@pytest.mark.parametrize("signature,serial", SERIALS)
@pytest.mark.parametrize("high_first", [False, True])
def test_standard_scan_detects_legacy_and_wb_same_serial(signature, serial, high_first, monkeypatch):
    _, events, _ = io(monkeypatch, signature, serial, high_first=high_first)
    item = scanner.scan_address("fixture", 11, [(115200, "N", 1)],
                                on_partial=lambda d: events.append(_device_to_dict(d)))
    assert item.signature.rstrip(".") == signature.rstrip(".") and item.serial == serial
    assert item.serial_state == "input_match"
    assert events[-1]["serial_dec"] == str(serial) and events[-1]["serial_hex"] == f"0x{serial:08X}"
    assert all(x["serial"] == 0 and x["serial_hex"] == "—" for x in events[:-1])


def test_fast_observation_disagrees_and_is_not_silently_substituted(monkeypatch):
    sn = 0x80FF0001
    io(monkeypatch, "PI-02m", sn, high_first=True)
    item = scanner.scan_address("fixture", 11, [(115200, "N", 1)], wb_serial_hint=sn+1,
                                wb_scan_row_serial=sn+1)
    result = _device_to_dict(item)
    assert result["wb_scan_serial"] == sn+1 and result["serial"] == 0
    assert result["serial_state"] == "conflict" and result["serial_hex"] == "—"


def test_plain_unconfirmed_holding_and_explicit_bootloader(monkeypatch):
    sn = 235596385
    io(monkeypatch, "CE02M3", sn, input_value=0)
    item = scanner.scan_address("fixture", 11, [(115200, "N", 1)])
    assert item.serial == 0 and item.serial_state == "unconfirmed"
    io(monkeypatch, "CE02M3", sn, boot=True)
    item = scanner.scan_address("fixture", 11, [(115200, "N", 1)])
    assert item.serial == sn and item.serial_state == "bootloader"
    swapped = (sn >> 16) | ((sn & 0xFFFF) << 16)
    item = scanner.scan_address("fixture", 11, [(115200, "N", 1)], wb_serial_hint=swapped)
    assert item.serial == 0 and item.serial_state == "conflict"


@pytest.mark.parametrize("input_value,expected,state", [
    (235596385, 235596385, "input_match"),
    (235596386, 0, "conflict"),
    (0, 0, "unconfirmed"),
])
def test_configuration_dialog_does_not_restore_stale_scan_serial(input_value, expected, state, monkeypatch):
    h, _, _ = io(monkeypatch, "CE02M3", 235596385, high_first=True)
    monkeypatch.setattr(device_config, "read_holding", lambda _send, _addr, reg, _count, _timeout: (h[reg], None))
    monkeypatch.setattr(
        device_config, "_read_regs",
        lambda _send, _addr, reg, _count, input_regs=False, **_kw: (
            scanner.parse_regs_be_u16(pair(input_value)) if input_regs else scanner.parse_regs_be_u16(h[reg])
        ),
    )
    result = device_config._read_live_identity(Mock(), 11, {"serial": 12345}, verify_serial=True)
    assert result["serial"] == expected and result["serial_state"] == state


@pytest.mark.parametrize("boot", [False, True])
def test_wrong_live_pair_never_rebinds_selected_card(monkeypatch, boot):
    expected, observed = 0x80FF0001, 235596386
    h, _, _ = io(monkeypatch, "CE02M3", observed, high_first=not boot, boot=boot)
    monkeypatch.setattr(device_config, "read_holding", lambda _, a, reg, n, t: (h[reg], None))
    monkeypatch.setattr(device_config, "_read_regs", lambda _, a, reg, n, input_regs=False, **kw:
                        scanner.parse_regs_be_u16(pair(observed) if input_regs else h[reg]))
    # A bare legacy display value has no authority. A selected row is a constraint.
    for selected in ({"wb_scan_serial": expected}, {"config_expected_serial": expected},
                     {"serial_state": "input_match", "serial": expected}):
        result = device_config._read_live_identity(Mock(), 11, selected, verify_serial=True)
        assert (result["serial"], result["serial_state"]) == (0, "conflict")
        with pytest.raises(ValueError, match="не подтверждён"):
            device_config._card_write_identity(Mock(), 11, selected)
    h[270] = pair(expected, high_first=not boot)
    observed = expected
    live = device_config._read_live_identity(Mock(), 11, {"config_expected_serial": expected},
                                              verify_serial=True)
    assert live["serial"] == expected and live["serial_state"] == ("bootloader" if boot else "input_match")


def test_missing_second_bank_never_uses_pinned_row_as_live_proof(monkeypatch):
    sn = 235596385
    h, _, _ = io(monkeypatch, "CE02M3", sn)
    monkeypatch.setattr(device_config, "read_holding", lambda _, a, reg, n, t: (h[reg], None))
    monkeypatch.setattr(device_config, "_read_regs", lambda _, a, reg, n, input_regs=False, **kw:
                        [] if input_regs else scanner.parse_regs_be_u16(h[reg]))
    dev = {"config_expected_serial": sn}
    result = device_config._read_live_identity(Mock(), 11, dev, verify_serial=True)
    assert (result["serial"], result["serial_state"]) == (0, "unconfirmed")
    with pytest.raises(ValueError, match="не подтверждён"):
        device_config._card_write_identity(Mock(), 11, dev)


def test_network_write_does_not_begin_if_selected_card_changed(monkeypatch):
    sn = 235596385
    h, _, _ = io(monkeypatch, "CE02M3", sn)
    write = Mock(side_effect=AssertionError("no write permitted"))
    monkeypatch.setattr(device_config, "write_single", write)
    monkeypatch.setattr(device_config, "_open_transport", lambda *a, **k: (Mock(), Mock()))
    monkeypatch.setattr(device_config, "read_holding", lambda _, a, reg, n, t: (h[reg], None))
    monkeypatch.setattr(device_config, "_read_regs", lambda _, a, reg, n, input_regs=False, **kw:
                        scanner.parse_regs_be_u16(pair(sn) if input_regs else h[reg]))
    with pytest.raises(ValueError, match="не подтверждён"):
        device_config.apply_network_settings("fixture", {"address": 11, "signature":"CE02M3",
            "config_expected_serial": sn+1}, {"address": 11, "baudrate": 115200, "stopbits": 1})
    write.assert_not_called()


@pytest.mark.parametrize("empty_h", [0, 0xFFFFFFFF])
def test_blank_bootloader_h_never_promotes_old_fast_observation(monkeypatch, empty_h):
    sn = 235596385
    io(monkeypatch, "CE02M3", empty_h, boot=True)
    item = scanner.scan_address("fixture", 11, [(115200, "N", 1)], wb_serial_hint=sn, wb_scan_row_serial=sn)
    row = _device_to_dict(item)
    assert row["serial"] == 0 and row["serial_state"] == "unconfirmed"
    assert row["wb_scan_serial"] == sn and row["serial_hex"] == "—"
    from types import SimpleNamespace
    from sa02m_flasher.runner import _resolve_flash_route_for_device
    assert _resolve_flash_route_for_device(row, SimpleNamespace(file="unused.fw"))[1]


@pytest.mark.parametrize("h,i,fast,state,shown", [
    (235596385, 0, 235596385, "bootloader", 235596385),
    (235596385, 0, 0, "bootloader", 235596385),
    (235596385, 0, 235596386, "conflict", 0),
    (0, 235596385, 235596385, "unconfirmed", 0),
    (0xFFFFFFFF, 235596385, 235596385, "unconfirmed", 0),
])
def test_bootloader_identity_uses_only_fresh_h_with_optional_fast_veto(h, i, fast, state, shown):
    from sa02m_flasher.modbus_io import resolve_web_device_serial
    assert resolve_web_device_serial(h, i, fast, bootloader=True) == (shown, state)
