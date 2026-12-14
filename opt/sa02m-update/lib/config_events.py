"""Small, bounded panel log. Never serialize a request, token or file contents."""
from contextlib import closing
from datetime import datetime
import fcntl
import grp
import os
import stat
import sys

from .state_security import require_secure_state


NAME = "config-archive.log"
MAX_LOG = 512 * 1024
OPERATIONS = {"export": "Создание копии", "preview": "Проверка архива", "restore": "Восстановление"}
GROUPS = {"mqtt": "MQTT", "network": "Сеть", "templates": "Шаблоны", "profiles": "Профили",
          "rules": "Правила", "services": "Службы", "home": "Умный дом", "widgets": "Виджеты"}


def _line(operation, report, size):
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    fields = [stamp, "[Настройки]", OPERATIONS[operation]]
    if report["ok"]:
        groups = ", ".join(GROUPS[g] for g in report["groups"])
        fields.extend(["успешно", "архив от " + report["created_at"], f'файлов {report["files"]}', groups])
        if operation != "restore":
            fields.append(f"{size} байт")
        if operation != "export":
            fields.append(f'различий {report["changed"]}')
            fields.extend(report["changes"])
        if operation == "restore" and report["reboot_required"]:
            fields.append("перезагрузка принята" if report["reboot_accepted"]
                          else "запуск перезагрузки не подтверждён")
    else:
        fields.append("отказ " + report["error_code"])
    # Source fields are policy-checked. Keep the journal one event per line.
    return (" | ".join(" ".join(part.splitlines()) for part in fields) + "\n").encode("utf-8")


def _open(path, gid):
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.geteuid() or info.st_mode & 0o022):
            raise PermissionError
        if info.st_gid != gid:
            os.fchown(fd, -1, gid)
        if stat.S_IMODE(info.st_mode) != 0o640:
            os.fchmod(fd, 0o640)
        return os.fdopen(fd, "ab", buffering=0)
    except BaseException:
        os.close(fd)
        raise


def record(controller, operation, report, size):
    # A logging failure must never turn a committed restore into a retry.
    try:
        if controller.require_secure:
            require_secure_state(controller.state)
        gid = grp.getgrnam("www-data").gr_gid if controller.require_secure else os.getegid()
        path = controller.state / NAME
        line = _line(operation, report, size)
        directory = os.open(controller.state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with closing(_open(path, gid)) as log:
                if os.fstat(log.fileno()).st_size + len(line) <= MAX_LOG:
                    log.write(line)
                    return
            os.replace(path, controller.state / (NAME + ".1"))
            with closing(_open(path, gid)) as log:
                log.write(line)
        finally:
            os.close(directory)
    except Exception:
        print("configuration archive event unavailable", file=sys.stderr)
