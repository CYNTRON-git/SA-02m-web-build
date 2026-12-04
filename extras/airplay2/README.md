# Опытный приёмник AirPlay 2 для СА-02м 1ETH

Пакет `sa02m-airplay2` для Ubuntu Noble armhf совместно устанавливает
Shairport Sync 5.6.3 и NQPTP 1.2.9. Это отдельная поставка для приёма аудио
на одной плате. Предложение по [модулю расширения](../../docs/decisions/airplay2-expansion-module.md)
описывает его роль в системе. Установка пакета оставляет приёмник выключенным
до явного запуска. UID отдельной системной учётной записи приёмника создаёт
`systemd-sysusers`; системная шина D-Bus на СА разрешает его через локальные
файлы пользователей. Сборка штатного образа и список файлов OTA задаются отдельно.

## Сборка в чистой Ubuntu Noble

Для перекрёстной сборки, например, на Linux arm64 с репозиторием Ubuntu Ports
добавьте архитектуру armhf. Пакеты сборки устанавливаются в отдельную среду.

```sh
dpkg --add-architecture armhf
apt-get update
apt-get install --no-install-recommends build-essential g++-arm-linux-gnueabihf libc6-dev-armhf-cross \
    git ca-certificates autoconf automake libtool pkg-config xxd libplist-utils \
    libasound2-dev:armhf libavahi-client-dev:armhf libssl-dev:armhf libconfig-dev:armhf \
    libpopt-dev:armhf libplist-dev:armhf libsodium-dev:armhf uuid-dev:armhf libgcrypt20-dev:armhf \
    libavutil-dev:armhf libavcodec-dev:armhf libavformat-dev:armhf libswresample-dev:armhf libsoxr-dev:armhf
./build.sh /work/source /work/output
```

Для сборки на родной armhf используйте штатный компилятор g++ этой архитектуры.
Скрипт проверяет SHA обоих upstream-проектов, встраивает их исходники и лицензии
в пакет. Зависимости ELF определяет `dpkg-shlibdeps`. Для автономной доставки
скопируйте `/var/lib/dpkg/status` целевой платы в среду сборки и выполните
`./offline.sh /work/output/sa02m-airplay2_5.6.3+1.2.9-2_armhf.deb /work/board-status /work/output`.
Архив содержит файлы Ubuntu armhf, перечень версий, SHA-256 каждого пакета и
отпечаток использованного состояния dpkg. Файл состояния остаётся в среде сборки.

## Запуск с аудиомодулем

Определите LAN-интерфейс, его адрес и идентификатор ALSA-карты через `aplay -l`.
В сети клиента должны быть доступны mDNS (UDP 5353), порты синхронизации
UDP 319/320, приёмник TCP 7000 и согласуемые порты потока. NQPTP требует свободных
UDP 319/320. В комплекте предусмотрен один приёмник на одну плату 1ETH.

На выделенной тестовой системе с согласованной установкой системных зависимостей
проверьте SHA-256 внешнего архива, распакуйте его и выполните:

```sh
./install-offline.sh check
sudo ./install-offline.sh install
```

Скрипт сверяет внутренние хеши, архитектуру, состояние dpkg и расчёт apt.
Для apt доступны лишь локальные файлы из комплекта и установленные пакеты.
На другой плате Noble armhf скрипт повторно рассчитывает зависимости. Если доступных файлов недостаточно или требуется замена установленной версии, соберите комплект по инвентаризации этой платы.
Если ранее установлена опытная ревизия `5.6.3+1.2.9-1`, выполните
`apt-get remove sa02m-airplay2` и установите ревизию `-2` обычным способом.
Внешняя конфигурация в `/etc/sa02m-airplay2` сохраняется. Системный UID
ревизии `-2` остаётся зарезервированным после удаления пакета.
При установке пакета Ubuntu
`avahi-daemon` может самостоятельно стартовать его общесистемная служба.
Для теста со временным извлечением на общем стенде применяется отдельная
локальная шина D-Bus и изолированный Avahi.

```sh
install -d /etc/sa02m-airplay2
install -m644 /usr/share/doc/sa02m-airplay2/examples/receiver.conf.example /etc/sa02m-airplay2/receiver.conf
# Set the actual LAN IP, interface, room name and card in receiver.conf.
systemctl daemon-reload
systemctl start sa02m-airplay2
systemctl status sa02m-airplay2 sa02m-airplay2-clock
```

Клиент выбирает указанное имя комнаты в списке AirPlay. Контроль объявления
в сети с другого устройства (`dns-sd -B _airplay._tcp local.` на Mac) и
фактический выбор комнаты на iPhone — отдельные проверки.
Бэкенд ALSA выводит звук на выбранную карту. Для проверки сетевого обнаружения
можно запустить приёмник с отдельным конфигом и `-o stdout`, направив stdout
в `/dev/null`. Это не проверяет ЦАП или звучание.

Для остановки выполните `systemctl stop sa02m-airplay2`. Связанный процесс
NQPTP также останавливается. При обычной пакетной установке для удаления
используйте `apt remove sa02m-airplay2`; решение об удалении Avahi и других
общесистемных библиотек зависит от их использования другими службами платы.
