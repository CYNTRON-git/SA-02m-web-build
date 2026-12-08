# Быстрый запуск без подключения к оборудованию

Из корня этого репозитория на Linux/macOS, в изолированном Python 3:

```sh
cd tools/lab/wb-dali3-native
export PYTHONPATH="$PWD/engine:$PWD/mqtt:$PWD/lab:$PWD/integration/opt/sa02m-dali:$PWD/../../../opt/sa02m-alice"
python3 -B integration/opt/sa02m-dali/dali_runtime.py simulate --bus 3 --address 63 --level 254
python3 -B lab/dali_scenarios.py
python3 -B engine/check_all_levels.py
python3 -B -m unittest discover -s integration/tests -p test_board_dali_zones.py
python3 -B -m unittest discover -s integration/tests -p test_home_health.py
```

Первая симуляция выводит JSON с `mode=SIMULATION` и `physical=false`. Для сквозного теста с **временным отдельным** Mosquitto: в изолированном окружении с Paho 2.1, при установленном Mosquitto 2.x, из того же каталога запустите `python3 -B lab/mqtt_chain.py`. Путь к исполняемому файлу можно передать в `DALI_TEST_MOSQUITTO`; адрес чужого брокера или COM этот тест не принимает. Успех: `BROKER_SIM_PASS`, `hardware: NOT_TESTED`.

[Условия допуска на стенд](RELEASE-GATES.md), [карты диагностического чтения](../../../docs/contracts/wb-diagnostic-discovery.md). При проверке потери подтверждения нельзя считать записанный уровень измеренным. Симуляция и чтение телеметрии не разрешают управление чужой шиной и не доказывают работу с физической лампой.
