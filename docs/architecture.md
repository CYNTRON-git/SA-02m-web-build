# Архитектура SA-02m web — карта, а не описание

**Это заглушка-указатель, и так задумано.** Полноценного архитектурного
документа у проекта нет: знание уже разложено по домам ниже, и переписывать его
сюда значило бы завести второй дом каждому факту (`PROTOCOL.md` инвариант 6).
Файл существует потому, что протокол ссылается на `docs/architecture.md` как на
системный канон и без него сессия отправляется по несуществующему адресу.

Полноценный документ (doc bootstrap по дереву) — в бэклоге; писать его нужно
отдельной задачей, а не попутно.

## Куда идти за чем

| Вопрос | Единственный дом |
|---|---|
| Переход с системного Python на проверенные группы, boot epoch, восстановление служб и фактический статус | [Политика обновления установки](contracts/installer-refresh-policy.md#активация-изолированного-python) |
| Независимые программные начальные показания энергии фаз, виртуальный MQTT-адаптер и его узкий пилот | [Коррекция энергии фаз](contracts/phase-energy-correction.md) |
| Стек (nginx + fcgiwrap + Bash CGI, vanilla JS без сборки), вкладки и подсистемы, дисциплина версий | `docs/agent-rules/sa02m-domain.md` |
| Фоновый RAM-сборщик dashboard, авторизованный готовый пакет, граница CGI/браузера и legacy fallback | [Опрос статусов](contracts/status-polling.md) |
| Допуск устройств мостом, сбор реестра и передача текущего опроса COM в панель | [Реестр RS-485](contracts/rs485-roster.md) |
| Исключительное владение UART, приостановка/восстановление служб, привилегированный координатор и его локальный протокол | [docs/contracts/port-ownership.md](contracts/port-ownership.md) |
| Журнал событий: `event_journal_state` — независимый модуль authority; `event_journal_startup` — оркестрация подготовки служб и восстановления | [Семантика журнала](contracts/carel-ahu.md), [подготовка и восстановление](deployment.md) |
| Установка Node-RED: единый `sa02m-vendor-install.py`, закреплённый manifest и неизменяемый шаблон unit; panel и fullrefresh делегируют проверку и замену одному helper | [Payload и установка Node-RED](contracts/nodered-payload.md), [допуск зависимостей к выпуску](contracts/dependency-release-policy.md) |
| Метаданные ДТВ: `bridge_dtv_catalog.py` — общий каталог для `bridge_dtv_ce` и `mqtt_config.cgi` | [Каталог и MQTT-темы ДТВ](MQTT_TOPICS.md) |
| Слои и границы: устройство → CGI → fetch → DOM; полы качества для CGI/JS/CSS | `docs/agent-rules/web-code-rigor.md` |
| Контракты внешних поверхностей (MQTT-топики, CGI-эндпоинты, облако, Алиса, сценарии, образ, ядро) | `docs/contracts/` (сценарии: `cloud-scenarios.md`; межпроектный Python-API `sa02m_devices` для стенда HardPy: `sa02m-devices-python-api.md`) |
| Целевое состояние служб стендовых плат (эталон 192.168.1.136, 1.0.6.37) — runbook стенда, не контракт | `docs/bench-board-target-state.md` |
| Принятые архитектурные решения с обоснованием и статусом | `docs/decisions/` |
| Как изменение попадает на плату (все пути деплоя, что OTA не делает) | `docs/deployment.md` |
| Модель угроз, границы доверия, привилегированные helper'ы | `docs/threat-model.md` |
| Для кого продукт и зачем | `docs/product.md` |
| Раскладка репозитория как overlay файловой системы устройства | `README.md` → «Структура проекта» |
| Живой перечень служб/демонов/эндпоинтов | само дерево (`ls -d opt/*/`, `ls www/network_config/cgi-bin/*.cgi`) |
| Что именно проверяется на «зелено» | `.ai-dev/quality/tools.json` |
| Единый LAN/cloud Home dispatcher, receipts, ревизии и runtime capabilities | [Home API v1](contracts/home-api-v1.md); канонические wire examples — `contracts/home-api-v1-wire.json` |
| Знание, ещё не заслужившее канонического дома | `.ai-dev/notes/` |

Драйвер Modbus/MQTT и его состав описаны в [решении о границе проекта](decisions/mqtt-driver.md).
Обновление контроллера описано в [контракте панели](contracts/web-update.md),
[сохранении и восстановлении конфигурации](contracts/config-archive.md),
[формате FIT приложений](contracts/sa02m-application-fit.md),
[плане испытаний](decisions/sa02m-update-plan.md) и [инструкции публикации](SA02M_UPDATE_SITE.md).

## Оговорка про ссылки самого протокола

`.ai-dev/PROTOCOL.md` ссылается на `docs/architecture.md` в двух разных
смыслах. Разделы `## Components`, `## Sanctioned scratch`,
`## Capability modules`, `## Integration — core / adapter` — это устройство
**самого протокола ai-dev**, они живут в его репозитории, а не здесь; искать их
в этом файле не нужно. Здесь — только системный канон проекта SA-02m, и он
разложен по таблице выше.
