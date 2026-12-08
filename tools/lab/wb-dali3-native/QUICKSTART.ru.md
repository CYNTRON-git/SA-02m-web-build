# Быстрый запуск без подключения к оборудованию

Python 3 с чистым окружением. Из каталога распакованного архива (Linux/macOS):

```sh
python3 -B verify_bundle.py
PYTHONPATH="$PWD/engine:$PWD/mqtt:$PWD/lab" python3 -B integration/opt/sa02m-dali/dali_runtime.py simulate --bus 3 --address 63 --level 254
python3 -B lab/dali_scenarios.py
python3 -B review/run_independent.py
```

Первая симуляция выводит JSON с `mode=SIMULATION` и `physical=false`. Для сквозного теста с **временным отдельным** Mosquitto: в изолированном Python-окружении с Paho 2.1, при установленном Mosquitto 2.x, запустите `python3 -B lab/mqtt_chain.py`. При необходимости укажите путь к исполняемому Mosquitto через переменную `DALI_TEST_MOSQUITTO`; адрес чужого брокера или COM этот тест не принимает. Документация тестов содержит их ожидаемый результат и нужные зависимости.

Для плана развития откройте `research/ARCHITECTURE-PLAN.ru.md` и `research/MQTT-REGISTRY.ru.md`. Готовый лабораторный код отделён от плана оставшихся событий, групп/сцен, DT8, адресации и непрерывной очереди. Живой режим не включайте по умолчанию и не используйте рабочую сеть/шину. Ни успешные симуляции, ни данный файл не дают допуска на физический запуск или выпуск.
