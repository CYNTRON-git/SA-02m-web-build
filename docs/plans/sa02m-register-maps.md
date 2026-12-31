# Реестр карт регистров и типов Умного дома СА-02м

Приложение к [инвентаризации протоколов](sa02m-protocol-inventory.md). Файл создаёт `python3 scripts/dev/sa02m-protocol-inventory.py`. Проверка без записи выполняется с `--check`.

## Карты Modbus

59 карт, в том числе демонстрационная `example`. В [индексе WB](../../opt/sa02m-modbus-mqtt/wb_profiles.json) число профилей — 52, [товарных позиций](../../tools/wb_profiles/products.json) — 42. У 39 профилей заданы сигнатуры, уникальных строк модели 35. Каталог содержит 4585 позиций с повторами между вариантами.

«База» и «Доп.» получены из [рабочего парсера](../../opt/sa02m-modbus-mqtt/bridge_template_channels.py) для адресного пространства первого слота. Дополнительные каналы отключены по умолчанию. Скрытые строки WB не входят в доступные позиции. «Зап.» считает кандидатов на запись в базе. Для WB проверено кодирование значений 0 и 1, без обмена. «Усл.» считает каналы с ограничением по режиму или версии, включая дополнительные. Фактические опрос и запись требуют подходящей версии, режима и подтверждённого устройства. Специальные каналы драйвера DALI в сумму не входят.

| Ключ карты | Название | Сигнатура WB и минимум ПО | База | Доп. | Скрыто | Зап. | Усл. |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [`example`](../../opt/sa02m-modbus-mqtt/templates/config-example.json) | SA-02m Example Meter | — | 8 | 0 | 0 | 2 | 0 |
| [`mp02-ahu`](../../opt/sa02m-modbus-mqtt/templates/config-mp02-ahu.json) | ПЛК ПВУ | — | 25 | 0 | 0 | 8 | 0 |
| [`mtdx62-mb`](../../opt/sa02m-modbus-mqtt/templates/config-mtdx62-mb.json) | MTD262-MB / MTD062-MB | — | 11 | 0 | 0 | 7 | 0 |
| [`pi02m`](../../opt/sa02m-modbus-mqtt/templates/config-pi02m.json) | ПИ-02м · Диагностика шлюза и пяти портов RS-485 | — | 121 | 0 | 0 | 0 | 0 |
| [`wb-dali`](../../opt/sa02m-modbus-mqtt/templates/config-wb-dali.json) | WB-DALI3 · шлюз освещения DALI | WB-DALI, WB-MDALI | 76 | 7 | 63 | 0 | 0 |
| [`wb-dali3-diag`](../../opt/sa02m-modbus-mqtt/templates/config-wb-dali3-diag.json) | WB-DALI3 (диагностика) | — | 16 | 0 | 0 | 0 | 0 |
| [`wb-led-diag`](../../opt/sa02m-modbus-mqtt/templates/config-wb-led-diag.json) | WB-LED (диагностика) | — | 8 | 0 | 0 | 0 | 0 |
| [`wb-led-fw-3.8`](../../opt/sa02m-modbus-mqtt/templates/config-wb-led-fw-3.8.json) | WB-LED · четырёхканальный диммер, от версии 3.8 | WB-LED ≥ 3.8.0 | 46 | 68 | 0 | 22 | 100 |
| [`wb-led`](../../opt/sa02m-modbus-mqtt/templates/config-wb-led.json) | WB-LED · четырёхканальный диммер | WB-LED | 41 | 26 | 0 | 20 | 46 |
| [`wb-m1w2-buttons`](../../opt/sa02m-modbus-mqtt/templates/config-wb-m1w2-buttons.json) | WB-M1W2 v.3 · интерфейс 1-Wire, кнопки | WB-M1W2 v.3 | 11 | 14 | 1 | 0 | 17 |
| [`wb-m1w2_v3-multiple_w1`](../../opt/sa02m-modbus-mqtt/templates/config-wb-m1w2_v3-multiple_w1.json) | WB-M1W2 v.3 · интерфейс 1-Wire, несколько датчиков, от версии 4.35 | WB-M1W2 v.3 ≥ 4.35.0 | 53 | 226 | 3 | 0 | 271 |
| [`wb-mai2-cc-fw-4.32`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mai2-cc-fw-4.32.json) | WB-MAI2-mini/CC v.3 · два токовых входа 0–20 мА, от версии 4.32 | WB-MAI2-mini/CC v.3 ≥ 4.32.0 | 11 | 5 | 0 | 0 | 9 |
| [`wb-mai2-cc`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mai2-cc.json) | WB-MAI2-mini/CC v.3 · два токовых входа 0–20 мА | WB-MAI2-mini/CC v.3 | 3 | 4 | 0 | 0 | 0 |
| [`wb-mai6-fw-2.2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mai6-fw-2.2.json) | WB-MAI6 · аналоговые входы, от версии 2.2 | WBMAI6 ≥ 2.2.0 | 190 | 36 | 0 | 0 | 211 |
| [`wb-mai6-fw-2.4`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mai6-fw-2.4.json) | WB-MAI6 · аналоговые входы, от версии 2.4 | WBMAI6 ≥ 2.4.0 | 196 | 36 | 0 | 0 | 216 |
| [`wb-mai6`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mai6.json) | WB-MAI6 · аналоговые входы | WBMAI6 | 190 | 35 | 0 | 0 | 210 |
| [`wb-mao4-20ma-fw-2.9`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mao4-20ma-fw-2.9.json) | WB-MAO4-20mA · четыре токовых выхода 0–20 мА, от версии 2.9 | WB-MAO4-20mA ≥ 2.9.0 | 27 | 52 | 0 | 8 | 44 |
| [`wb-mao4-20ma`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mao4-20ma.json) | WB-MAO4-20mA · четыре токовых выхода 0–20 мА | WB-MAO4-20mA | 17 | 34 | 0 | 8 | 17 |
| [`wb-mao4-fw-2.9`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mao4-fw-2.9.json) | WB-MAO4 · аналоговые выходы, от версии 2.9 | WBMAO4 ≥ 2.9.0 | 34 | 37 | 0 | 8 | 32 |
| [`wb-mao4`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mao4.json) | WB-MAO4 · аналоговые выходы | WBMAO4 | 27 | 22 | 0 | 8 | 21 |
| [`wb-map12e-fw2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-map12e-fw2.json) | WB-MAP12E fw2 · измеритель параметров сети | MAP12E ≥ 2.0.0 | 226 | 21 | 0 | 0 | 241 |
| [`wb-map3e-fw2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-map3e-fw2.json) | WB-MAP3E fw2 · измеритель параметров сети | MAP3E ≥ 2.0.0, WB-MAP3E | 55 | 24 | 0 | 0 | 1 |
| [`wb-map3et`](../../opt/sa02m-modbus-mqtt/templates/config-wb-map3et.json) | WB-MAP3ET · измеритель параметров сети | MAP3E ≥ 2.0.0, WB-MAP3ET | 55 | 24 | 0 | 0 | 1 |
| [`wb-map3ev`](../../opt/sa02m-modbus-mqtt/templates/config-wb-map3ev.json) | WB-MAP3EV · трёхфазный вольтметр | MAP3E ≥ 2.0.0, WB-MAP3EV | 14 | 9 | 0 | 0 | 1 |
| [`wb-map6s-fw2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-map6s-fw2.json) | WB-MAP6S fw2 · измеритель параметров сети | MAP6S ≥ 2.0.0, MAP6SE ≥ 2.0.0 | 70 | 31 | 0 | 0 | 1 |
| [`wb-mcm8-fw-1.12`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mcm8-fw-1.12.json) | WB-MCM8 · счётчик импульсов, от версии 1.12 | WBMCM8 ≥ 1.12.0 | 72 | 32 | 1 | 0 | 96 |
| [`wb-mcm8-hv`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mcm8-hv.json) | WB-MCM8HV · контроль сетевого напряжения | WB-MCM8HV | 49 | 8 | 1 | 0 | 1 |
| [`wb-mcm8`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mcm8.json) | WB-MCM8 · счётчик импульсов | WBMCM8 | 56 | 16 | 1 | 0 | 65 |
| [`wb-mdm3-fw-2.12`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mdm3-fw-2.12.json) | WB-MDM3 · диммер, от версии 2.12 | WBMD3 ≥ 2.12.0 | 36 | 32 | 0 | 6 | 42 |
| [`wb-mdm3`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mdm3.json) | WB-MDM3 · диммер | WBMD3 | 33 | 23 | 0 | 6 | 26 |
| [`wb-mio`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mio.json) | WB-MIO / WB-MGE v.3 · подключение модулей WBIO | WBMIO | 9 | 5 | 0 | 0 | 1 |
| [`wb-mir_v3-fw-4.35`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mir_v3-fw-4.35.json) | WB-MIR v.3 · ИК-передатчик, от версии 4.35 | WB-MIR v.3 ≥ 4.35.0 | 47 | 260 | 84 | 0 | 135 |
| [`wb-mir_v3`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mir_v3.json) | WB-MIR v.3 · ИК-передатчик | WB-MIR v.3 | 26 | 154 | 83 | 0 | 9 |
| [`wb-mr3`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mr3.json) | WB-MR3LV / WB-MRWL3 · три релейных выхода | WBMR3, MRWL3 | 16 | 43 | 9 | 3 | 47 |
| [`wb-mr6c-diag`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mr6c-diag.json) | WB-MR6C (диагностика) | — | 8 | 0 | 0 | 0 | 0 |
| [`wb-mr6c`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mr6c.json) | WB-MR6C v.2 / WB-MR6LV / WB-MR6LV/L · шесть релейных выходов | WBMR6C, WBMR6 | 33 | 73 | 18 | 6 | 92 |
| [`wb-mr6cu`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mr6cu.json) | WB-MR6CU v.2 / WB-MRPS6/S · шесть релейных выходов | MR6CU, MRPS6 | 19 | 38 | 18 | 6 | 50 |
| [`wb-mr6cv3`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mr6cv3.json) | WB-MR6C v.3 · шесть релейных выходов | WB-MR6C v.3 | 34 | 73 | 18 | 6 | 92 |
| [`wb-mrm2-mini-nc`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mrm2-mini-nc.json) | WB-MRM2-mini v.2 NC · релейные выходы | WB-MRM2-mini/NC | 7 | 28 | 6 | 0 | 24 |
| [`wb-mrm2-mini`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mrm2-mini.json) | WB-MRM2-mini v.2 NO · релейные выходы | WBMR2m, WB-MRM2-mini/NO | 11 | 28 | 6 | 2 | 30 |
| [`wb-mrwm2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mrwm2.json) | WB-MRWM2 · реле с измерением мощности | MRWM2 | 21 | 23 | 6 | 2 | 27 |
| [`wb-ms_v2-fw-4.36`](../../opt/sa02m-modbus-mqtt/templates/config-wb-ms_v2-fw-4.36.json) | WB-MS v.2 · датчик микроклимата, от версии 4.36 | WBMSv2 ≥ 4.36.0 | 57 | 242 | 3 | 0 | 272 |
| [`wb-ms_v2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-ms_v2.json) | WB-MS v.2 · датчик микроклимата | WBMSv2 | 11 | 22 | 0 | 0 | 9 |
| [`wb-msw_v4`](../../opt/sa02m-modbus-mqtt/templates/config-wb-msw_v4.json) | WB-MSW v.4 · датчик микроклимата | WBMSW4 | 22 | 269 | 82 | 0 | 149 |
| [`wb-msw_v4_th`](../../opt/sa02m-modbus-mqtt/templates/config-wb-msw_v4_th.json) | WB-MSW v.4 TH · температура и влажность | — | 3 | 13 | 0 | 0 | 3 |
| [`wb-mwac2_ver2`](../../opt/sa02m-modbus-mqtt/templates/config-wb-mwac2_ver2.json) | WB-MWAC v.2 · защита от протечек | WBMWAC-v2 | 32 | 48 | 3 | 0 | 61 |
| [`wb-ups-v3`](../../opt/sa02m-modbus-mqtt/templates/config-wb-ups-v3.json) | WB-UPS v.3 · резервное питание | WB-UPS v.3 | 11 | 38 | 1 | 0 | 2 |
| [`wbe2-i-ebus`](../../opt/sa02m-modbus-mqtt/templates/config-wbe2-i-ebus.json) | WBE2-I-EBUS · интерфейс котла eBUS | — | 18 | 2 | 0 | 0 | 7 |
| [`wbe2-i-opentherm-fw1.3`](../../opt/sa02m-modbus-mqtt/templates/config-wbe2-i-opentherm-fw1.3.json) | WBE2-I-OPENTHERM fw1.3 · интерфейс котла OpenTherm | — | 15 | 10 | 0 | 0 | 7 |
| [`wbe2-i-opentherm-fw1.4`](../../opt/sa02m-modbus-mqtt/templates/config-wbe2-i-opentherm-fw1.4.json) | WBE2-I-OPENTHERM fw1.4 · интерфейс котла OpenTherm | — | 15 | 10 | 0 | 0 | 7 |
| [`wbe2-i-opentherm-fw1.7.3`](../../opt/sa02m-modbus-mqtt/templates/config-wbe2-i-opentherm-fw1.7.3.json) | WBE2-I-OPENTHERM fw1.7.3 · интерфейс котла OpenTherm | — | 35 | 10 | 1 | 0 | 7 |
| [`wbe2-i-opentherm-fw1.93`](../../opt/sa02m-modbus-mqtt/templates/config-wbe2-i-opentherm-fw1.93.json) | WBE2-I-OPENTHERM fw1.93 · интерфейс котла OpenTherm | — | 29 | 26 | 1 | 0 | 7 |
| [`wbio-di-hvd-16`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-di-hvd-16.json) | WBIO-DI-HVD-16 · дискретные входы через WB-MIO | — | 16 | 0 | 0 | 0 | 0 |
| [`wbio-di-hvd-8`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-di-hvd-8.json) | WBIO-DI-HVD-8 · дискретные входы через WB-MIO | — | 8 | 0 | 0 | 0 | 0 |
| [`wbio-di-wd-14`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-di-wd-14.json) | WBIO-DI-WD-14 · дискретные входы через WB-MIO | — | 28 | 0 | 0 | 0 | 0 |
| [`wbio-do-r10a-8`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-do-r10a-8.json) | WBIO-DO-R10A-8 · дискретные выходы через WB-MIO | — | 8 | 0 | 0 | 0 | 0 |
| [`wbio-do-r10r-4`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-do-r10r-4.json) | WBIO-DO-R10R-4 · дискретные выходы через WB-MIO | — | 8 | 0 | 0 | 0 | 0 |
| [`wbio-do-r1g-16`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-do-r1g-16.json) | WBIO-DO-R1G-16 · дискретные выходы через WB-MIO | — | 16 | 0 | 0 | 0 | 0 |
| [`wbio-do-ssr-8`](../../opt/sa02m-modbus-mqtt/templates/config-wbio-do-ssr-8.json) | WBIO-DO-SSR-8 · дискретные выходы через WB-MIO | — | 8 | 0 | 0 | 0 | 0 |
| **Всего** |  |  | 2348 | 2237 | 409 | 128 | 2707 |

## МР-02м

Порядок и числа взяты из [карты MQTT](../../opt/sa02m-modbus-mqtt/bridge_mr02m_map.py). Один физический симистор может иметь двоичное и аналоговое представление. Нули у TENZO2 относятся к обычным каналам ввода-вывода.

| Код | Исполнение | DO | DI | AO | AI |
| --- | --- | --- | --- | --- | --- |
| 1 | 6DO8DI | 6 | 8 | 0 | 0 |
| 2 | 16DO | 16 | 0 | 0 | 0 |
| 3 | 12AO | 0 | 0 | 12 | 0 |
| 4 | 6DO | 6 | 0 | 0 | 0 |
| 5 | 14DI | 0 | 14 | 0 | 0 |
| 6 | 6AI6AO | 0 | 0 | 6 | 6 |
| 7 | 12AI | 0 | 0 | 0 | 12 |
| 8 | 4DO6DI | 4 | 6 | 0 | 0 |
| 9 | TENZO2 | 0 | 0 | 0 | 0 |
| 10 | 10DIcon | 0 | 10 | 0 | 0 |
| 11 | 6DO5DI2AO | 6 | 5 | 2 | 0 |
| 12 | 6AI2AO | 0 | 0 | 2 | 6 |
| 15 | 4TO6DI | 4 | 6 | 4 | 0 |

## ДТВ

Возможные регистры датчиков и диагностики из [драйвера](../../opt/sa02m-modbus-mqtt/bridge_dtv_catalog.py). Фактическая комплектация датчика определяет доступные показания.

| Input | Контрол | Масштаб | Тип MQTT | Единица |
| --- | --- | --- | --- | --- |
| 1 | temp_ds18b20 | 0.1 | temperature | °C |
| 2 | temp_mcp9808 | 0.1 | temperature | °C |
| 3 | temp_hdc1080 | 0.1 | temperature | °C |
| 4 | temp_bme280 | 0.1 | temperature | °C |
| 5 | temp_bme680 | 0.1 | temperature | °C |
| 6 | temp_ext | 0.1 | temperature | °C |
| 7 | humidity_hdc1080 | 0.1 | rel_humidity | % |
| 8 | humidity_bme280 | 0.1 | rel_humidity | % |
| 9 | humidity_bme680 | 0.1 | rel_humidity | % |
| 10 | pressure_bme280_mmhg | 1.0 | pressure | mmHg |
| 11 | pressure_bme680_mmhg | 1.0 | pressure | mmHg |
| 12 | pressure_bme280_kpa | 0.01 | pressure | kPa |
| 13 | pressure_bme680_kpa | 0.01 | pressure | kPa |
| 14 | altitude_bme280 | 1.0 | value | m |
| 15 | altitude_bme680 | 1.0 | value | m |
| 16 | gas_resist_bme680 | 1.0 | value | kΩ |
| 17 | iaq_bme680 | 1.0 | value | IAQ |
| 18 | eco2_bme680 | 1.0 | value | ppm |
| 19 | tvoc_zmod | 0.01 | value | mg/m³ |
| 20 | iaq_zmod | 1.0 | value | IAQ |
| 21 | eco2_zmod | 1.0 | value | ppm |
| 22 | etoh_zmod | 0.01 | value | ppm |
| 25 | light_pct | 1.0 | value | % |
| 26 | input_pb2 | 1.0 | switch |  |
| 27 | presence | 1.0 | switch |  |
| 28 | moving_distance | 1.0 | value | cm |
| 29 | still_distance | 1.0 | value | cm |
| 30 | detect_distance | 1.0 | value | cm |
| 123 | mcu_vdd | 0.01 | voltage | V |
| 124 | mcu_temp | 0.1 | temperature | °C |

## Карточки Умного дома

В [каталоге панели](../../opt/sa02m-alice/sa02m_alice/config/device_types.py) 89 типов, из них 53 основных и 36 расширенных. Это варианты представления в приложении. Они не подтверждают наличие драйвера конкретной модели. Прочерк означает передачу собственного типа.

| Группа | Карточка | Тип | Замена типа для Алисы |
| --- | --- | --- | --- |
| Датчики | Датчик | devices.types.sensor | — |
| Датчики | Умная кнопка | devices.types.sensor.button | — |
| Датчики | Климат-датчик | devices.types.sensor.climate | — |
| Датчики | Датчик газа | devices.types.sensor.gas | — |
| Датчики | Датчик освещённости | devices.types.sensor.illumination | — |
| Датчики | Датчик движения | devices.types.sensor.motion | — |
| Датчики | Датчик открытия двери | devices.types.sensor.open | — |
| Датчики | Датчик дыма | devices.types.sensor.smoke | — |
| Датчики | Датчик вибрации | devices.types.sensor.vibration | — |
| Датчики | Датчик протечки воды | devices.types.sensor.water_leak | — |
| Счётчики | Счётчик | devices.types.smart_meter | — |
| Счётчики | Счётчик холодной воды | devices.types.smart_meter.cold_water | — |
| Счётчики | Счётчик электроэнергии | devices.types.smart_meter.electricity | — |
| Счётчики | Счётчик газа | devices.types.smart_meter.gas | — |
| Счётчики | Счётчик тепла | devices.types.smart_meter.heat | — |
| Счётчики | Счётчик горячей воды | devices.types.smart_meter.hot_water | — |
| Медиаустройства | Видеокамера | devices.types.camera | — |
| Медиаустройства | Медиаустройство | devices.types.media_device | — |
| Медиаустройства | Ресивер | devices.types.media_device.receiver | — |
| Медиаустройства | Телевизор | devices.types.media_device.tv | — |
| Медиаустройства | ТВ-приставка | devices.types.media_device.tv_box | — |
| Кухонная техника | Кухонная техника | devices.types.cooking | — |
| Кухонная техника | Кофеварка | devices.types.cooking.coffee_maker | — |
| Кухонная техника | Чайник | devices.types.cooking.kettle | — |
| Кухонная техника | Мультиварка | devices.types.cooking.multicooker | — |
| Кухонная техника | Посудомоечная машина | devices.types.dishwasher | — |
| Бытовая техника | Утюг | devices.types.iron | — |
| Бытовая техника | Робот-пылесос | devices.types.vacuum_cleaner | — |
| Бытовая техника | Стиральная машина | devices.types.washing_machine | — |
| Устройства для животных | Поилка | devices.types.pet_drinking_fountain | — |
| Устройства для животных | Кормушка | devices.types.pet_feeder | — |
| Климатическая техника | Увлажнитель воздуха | devices.types.humidifier | — |
| Климатическая техника | Очиститель воздуха | devices.types.purifier | — |
| Климатическая техника | Термостат | devices.types.thermostat | — |
| Климатическая техника | Кондиционер | devices.types.thermostat.ac | — |
| Климатическая техника | Вентустановка | devices.types.ventilation | — |
| Климатическая техника | Вентилятор | devices.types.ventilation.fan | — |
| Электрооборудование | Освещение | devices.types.light | — |
| Электрооборудование | Люстра | devices.types.light.ceiling | — |
| Электрооборудование | Диммер | devices.types.light.dimmable | — |
| Электрооборудование | Гирлянда | devices.types.light.garland | — |
| Электрооборудование | Настольная лампа | devices.types.light.lamp | — |
| Электрооборудование | Бра | devices.types.light.sconce | — |
| Электрооборудование | Диодная лента | devices.types.light.strip | — |
| Электрооборудование | Торшер | devices.types.light.torchere | — |
| Электрооборудование | Розетка | devices.types.socket | — |
| Электрооборудование | Выключатель | devices.types.switch | — |
| Электрооборудование | Реле | devices.types.switch.relay | — |
| Открытие/закрытие | Открываемое | devices.types.openable | — |
| Открытие/закрытие | Шторы | devices.types.openable.curtain | — |
| Открытие/закрытие | Шаровой кран | devices.types.openable.valve | — |
| Открытие/закрытие | Замок | devices.types.openable.door_lock | — |
| Остальные устройства | Другое | devices.types.other | — |
| Датчики | Датчик качества воздуха | devices.types.sensor.air_quality | devices.types.sensor |
| Датчики | Датчик дыма и CO | devices.types.sensor.smoke_co | devices.types.sensor.smoke |
| Датчики | Датчик присутствия | devices.types.sensor.occupancy | devices.types.sensor.motion |
| Датчики | Датчик дождя | devices.types.sensor.rain | devices.types.sensor |
| Датчики | Датчик замерзания | devices.types.sensor.freeze | devices.types.sensor |
| Датчики | Датчик почвы | devices.types.sensor.soil | devices.types.sensor |
| Датчики | Датчик расхода | devices.types.sensor.flow | devices.types.sensor |
| Датчики | Датчик окна | devices.types.sensor.window | devices.types.sensor.open |
| Датчики | Датчик угарного газа | devices.types.sensor.carbon_monoxide | devices.types.sensor.gas |
| Датчики | Датчик PM2.5 | devices.types.sensor.pm25 | devices.types.sensor |
| Датчики | Датчик ЛОВ | devices.types.sensor.voc | devices.types.sensor |
| Датчики | Погода | devices.types.weather | devices.types.other |
| Медиаустройства | Колонка | devices.types.media_device.speaker | devices.types.media_device |
| Медиаустройства | Пульт | devices.types.remote | devices.types.other |
| Кухонная техника | Духовой шкаф | devices.types.cooking.oven | devices.types.cooking |
| Кухонная техника | Микроволновка | devices.types.cooking.microwave | devices.types.cooking |
| Кухонная техника | Кухонная вытяжка | devices.types.cooking.hood | devices.types.ventilation.fan |
| Кухонная техника | Варочная панель | devices.types.cooking.cooktop | devices.types.cooking |
| Бытовая техника | Холодильник | devices.types.refrigerator | devices.types.other |
| Бытовая техника | Сушильная машина | devices.types.dryer | devices.types.other |
| Климатическая техника | Водонагреватель | devices.types.water_heater | devices.types.thermostat |
| Климатическая техника | Тепловой насос | devices.types.heat_pump | devices.types.thermostat |
| Электрооборудование | Насос | devices.types.pump | devices.types.switch |
| Электрооборудование | Зарядная станция | devices.types.ev_charger | devices.types.socket |
| Открытие/закрытие | Жалюзи | devices.types.openable.blind | devices.types.openable.curtain |
| Открытие/закрытие | Рольставни | devices.types.openable.shutter | devices.types.openable.curtain |
| Открытие/закрытие | Гаражные ворота | devices.types.openable.garage | devices.types.openable |
| Открытие/закрытие | Ворота | devices.types.openable.gate | devices.types.openable |
| Открытие/закрытие | Заслонка | devices.types.openable.damper | devices.types.openable |
| Открытие/закрытие | Дверь | devices.types.openable.door | devices.types.openable |
| Открытие/закрытие | Окно | devices.types.openable.window | devices.types.openable |
| Открытие/закрытие | Маркиза | devices.types.openable.awning | devices.types.openable.curtain |
| Открытие/закрытие | Полив | devices.types.irrigation | devices.types.openable.valve |
| Охрана | Охранная панель | devices.types.alarm_panel | devices.types.other |
| Охрана | Сирена | devices.types.siren | devices.types.switch |
| Остальные устройства | Сцена | devices.types.scene | devices.types.switch |
