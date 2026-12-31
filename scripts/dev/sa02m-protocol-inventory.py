#!/usr/bin/env python3
"""Rebuild the public register-map and Home inventory without opening any buses."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
MQTT = ROOT / "opt/sa02m-modbus-mqtt"
OUT = ROOT / "docs/plans/sa02m-register-maps.md"
sys.dont_write_bytecode = True
sys.path[:0] = [str(MQTT), str(ROOT / "opt/sa02m-alice")]

from bridge_template_channels import channel_catalog, parse_channels
from bridge_mr02m_map import MR02M_MODULE_TYPES, MR02M_TYPE_NAMES
from bridge_dtv_catalog import DTV_REGS
from sa02m_alice.config import device_types
from wb_profile import output_word


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(headings, rows):
    def line(values):
        return "| " + " | ".join(map(cell, values)) + " |"

    return "\n".join([line(headings), line(["---"] * len(headings)), *map(line, rows)])


def templates():
    wb = json.loads((MQTT / "wb_profiles.json").read_text(encoding="utf-8"))
    products = json.loads((ROOT / "tools/wb_profiles/products.json").read_text(encoding="utf-8"))
    if {k for keys in products.values() for k in keys} != set(wb):
        raise ValueError("WB products and profile index disagree")
    totals = [0, 0, 0, 0, 0]
    found = set()
    rows = []
    for path in sorted((MQTT / "templates").glob("config-*.json")):
        key = path.stem.removeprefix("config-")
        doc = json.loads(path.read_text(encoding="utf-8"))
        device = doc["device"]
        profile = wb.get(key, {})
        if bool(profile) != (device.get("wb_profile") is True):
            raise ValueError("WB index mismatch: " + key)
        if profile:
            found.add(key)
        base = parse_channels(device, lambda *_: None)
        catalog = channel_catalog(doc)
        optional = sum(bool(ch.get("optional")) for ch in catalog)
        writable = [ch for ch in base if ch.writable]
        if not base or len(base) + optional != len(catalog):
            raise ValueError("unclassified channels: " + key)
        if profile:
            # Pure encoders only. No command is ever sent.
            for channel in writable:
                for payload in ("0", "1"):
                    output_word(channel, payload)
        name = profile.get("title") or device.get("title") or device["name"]
        hardware = [h["signature"] + (" ≥ " + h["fw"] if h.get("fw") else "")
                    for h in profile.get("hw", [])]
        hidden = sum(1 for row in device["channels"] if row.get("hidden")) if profile else 0
        if profile and len(catalog) + hidden != profile["channels"]:
            raise ValueError("WB row count mismatch: " + key)
        counts = [len(base), optional, hidden, len(writable),
                  sum("condition" in ch or "fw" in ch for ch in catalog)]
        totals = [a + b for a, b in zip(totals, counts)]
        link = f"[`{key}`](../../opt/sa02m-modbus-mqtt/templates/{path.name})"
        rows.append([link, name, ", ".join(hardware) or "—", *counts])
    if found != set(wb):
        raise ValueError("WB profiles without register maps: " + str(set(wb) - found))
    signatures = {h["signature"] for v in wb.values() for h in v["hw"]}
    summary = (f"{len(rows)} карт, в том числе демонстрационная `example`. "
               f"В [индексе WB](../../opt/sa02m-modbus-mqtt/wb_profiles.json) число профилей — {len(wb)}, "
               f"[товарных позиций](../../tools/wb_profiles/products.json) — {len(products)}. "
               f"У {sum(bool(v['hw']) for v in wb.values())} профилей заданы сигнатуры, "
               f"уникальных строк модели {len(signatures)}. "
               f"Каталог содержит {sum(totals[:2])} позиций с повторами между вариантами.")
    rows.append(["**Всего**", "", "", *totals])
    return summary, table(["Ключ карты", "Название", "Сигнатура WB и минимум ПО", "База", "Доп.", "Скрыто", "Зап.", "Усл."], rows)


def home():
    entries = []
    for group, items in device_types.DEVICE_TYPE_GROUPS:
        for key, title in items:
            entries.append([group, title, key, "—"])
    for group, items in device_types.EXTENDED_DEVICE_TYPE_GROUPS:
        for key, title, _, wire, _origin in items:
            entries.append([group, title, key, wire])
    if len(entries) != len(device_types.CATALOG_DEVICE_TYPES):
        raise ValueError("Home type count mismatch")
    official = len(device_types.OFFICIAL_DEVICE_TYPES)
    summary = (f"В [каталоге панели](../../opt/sa02m-alice/sa02m_alice/config/device_types.py) "
               f"{len(entries)} типов, из них {official} основных и {len(entries) - official} расширенных. "
               "Это варианты представления в приложении. Они не подтверждают наличие драйвера "
               "конкретной модели. Прочерк означает передачу собственного типа.")
    return summary, table(["Группа", "Карточка", "Тип", "Замена типа для Алисы"], entries)


def render():
    maps, register_table = templates()
    summary, home_table = home()
    return "\n\n".join([
        "# Реестр карт регистров и типов Умного дома СА-02м",
        "Приложение к [инвентаризации протоколов](sa02m-protocol-inventory.md). "
        "Файл создаёт `python3 scripts/dev/sa02m-protocol-inventory.py`. Проверка без записи выполняется с `--check`.",
        "## Карты Modbus",
        maps,
        "«База» и «Доп.» получены из [рабочего парсера](../../opt/sa02m-modbus-mqtt/bridge_template_channels.py) "
        "для адресного пространства первого слота. Дополнительные каналы отключены по умолчанию. Скрытые строки WB не входят в доступные позиции. "
        "«Зап.» считает кандидатов на запись в базе. Для WB проверено кодирование значений 0 и 1, без обмена. "
        "«Усл.» считает каналы с ограничением по режиму или версии, включая дополнительные. "
        "Фактические опрос и запись требуют подходящей версии, режима и подтверждённого устройства. "
        "Специальные каналы драйвера DALI в сумму не входят.",
        register_table,
        "## МР-02м",
        "Порядок и числа взяты из [карты MQTT](../../opt/sa02m-modbus-mqtt/bridge_mr02m_map.py). "
        "Один физический симистор может иметь двоичное и аналоговое представление. "
        "Нули у TENZO2 относятся к обычным каналам ввода-вывода.",
        table(["Код", "Исполнение", "DO", "DI", "AO", "AI"],
              [[k, MR02M_TYPE_NAMES[k], *v] for k, v in sorted(MR02M_MODULE_TYPES.items())]),
        "## ДТВ",
        "Возможные регистры датчиков и диагностики из [драйвера](../../opt/sa02m-modbus-mqtt/bridge_dtv_catalog.py). "
        "Фактическая комплектация датчика определяет доступные показания.",
        table(["Input", "Контрол", "Масштаб", "Тип MQTT", "Единица"],
              [[k, *v] for k, v in sorted(DTV_REGS.items())]),
        "## Карточки Умного дома",
        summary,
        home_table,
    ]) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render().encode("utf-8")
    if args.check:
        if not OUT.exists() or OUT.read_bytes() != content:
            raise SystemExit("Regenerate " + str(OUT.relative_to(ROOT)))
    else:
        OUT.write_bytes(content)
    print(f"{OUT.relative_to(ROOT)} ({len(content)} bytes)")


if __name__ == "__main__":
    main()
