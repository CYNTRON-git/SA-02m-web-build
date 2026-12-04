"""PID job ownership, write-ahead recovery and private flasher-to-bridge RPC."""
import contextlib
import grp
import hashlib
import json
import logging
import os
from pathlib import Path
import socketserver
import sys
import threading
import uuid

# Sibling package on an installed board and in a development checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sa02m-flasher"))
from sa02m_flasher.pid import ahu_job as pid

log = logging.getLogger("carel-pid")
SOCKET = "/run/sa02m-modbus-mqtt/carel-pid.sock"
STATE_DIR = Path("/var/lib/sa02m-modbus-mqtt/pid")
BUSY = {"precheck", "measuring", "applying", "verifying", "restoring"}


class Task:
    def __init__(self, device_id, state_dir):
        self.device_id = device_id
        self.file = state_dir / (hashlib.sha256(device_id.encode()).hexdigest() + ".json")
        self.data = {"device_id": device_id, "state": "idle"}
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.thread = None
        if self.file.exists():
            record = self.read_record()
            self.data.update(state="recovery", job_id=record["job_id"],
                             message="Требуется восстановить исходные настройки", original=record["original"])

    def read_record(self):
        with self.file.open(encoding="utf-8") as src:
            record = json.load(src)
        if record["device_id"] != self.device_id:
            raise ValueError("Устройство в резервной копии не совпало")
        return record

    def journal(self, target, identity, original, keys):
        record = dict(device_id=self.device_id, job_id=self.data["job_id"], target=target,
                      identity=identity, original=original, keys=list(keys))
        self.file.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(record, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.file)
        self.sync_dir()

    def sync_dir(self):
        fd = os.open(self.file.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def clear_journal(self):
        self.file.unlink()
        self.sync_dir()

    def update(self, **fields):
        with self.lock:
            self.data.update(fields)

    def snapshot(self):
        with self.lock:
            return dict(self.data)


def endpoint(p):
    return [p.bus.transport, p.bus.port, p.bus.baudrate, p.bus.host, p.bus.tcp_port, p.stopbits, p.address]


@contextlib.contextmanager
def own_setpoint(poller):
    with poller.pid_gate:
        if poller.pid_owns_setpoint:
            raise RuntimeError("Уставка уже занята настройкой")
        poller.pid_owns_setpoint = True
    try:
        yield
    finally:
        with poller.pid_gate:
            poller.pid_owns_setpoint = False


class Jobs:
    def __init__(self, pollers, state_dir=STATE_DIR):
        self.pollers = pollers
        self.state_dir = state_dir
        self.tasks = {}
        self.lock = threading.Lock()
        self.closing = False

    def recover_interrupted(self):
        for poller in self.pollers:
            if poller.cfg.get("type") != "carel" or poller.family != "crst":
                continue
            try:
                state = self.request({"action": "status", "device_id": poller.device_id})
                if state["state"] == "recovery":
                    self.request({"action": "restore", "device_id": poller.device_id, "job_id": state["job_id"]})
            except (OSError, ValueError, RuntimeError) as exc:
                log.error("PID %s recovery: %s", poller.device_id, exc)

    def request(self, req):
        if not isinstance(req, dict) or set(req) - {"action", "device_id", "job_id"}:
            raise ValueError("Недопустимые параметры автонастройки")
        action, device_id = req.get("action"), req.get("device_id")
        if not isinstance(device_id, str) or not 1 <= len(device_id) <= 128:
            raise ValueError("Установка не привязана к устройству моста")
        with self.lock:
            if self.closing:
                raise RuntimeError("Мост завершает работу")
            matches = [p for p in self.pollers if p.device_id == device_id]
            if len(matches) != 1 or matches[0].cfg.get("type") != "carel" or matches[0].family != "crst":
                raise ValueError("Устройство Carel CRST отсутствует в действующей конфигурации моста")
            poller = matches[0]
            if sum((p.bus.port, p.bus.host, p.bus.tcp_port, p.address) ==
                   (poller.bus.port, poller.bus.host, poller.bus.tcp_port, poller.address)
                   for p in self.pollers) != 1:
                raise ValueError("Несколько привязок одного адреса на линии")
            if device_id not in self.tasks:
                self.tasks[device_id] = Task(device_id, self.state_dir)
            task = self.tasks[device_id]
            snap = task.snapshot()
            state = snap["state"]
            if action == "status":
                return snap
            if action != "start" and (not snap.get("job_id") or req.get("job_id") != snap["job_id"]):
                raise ValueError("Задача установки изменилась. Обновите состояние.")
            if action == "cancel":
                with task.lock:
                    if task.data["state"] in BUSY:
                        task.cancel.set()
                    return task.snapshot()
            if state in BUSY or (task.thread and task.thread.is_alive()):
                raise RuntimeError("Автонастройка установки уже выполняется")
            if action == "start" and state != "recovery":
                with task.lock:
                    task.data = {"device_id": device_id, "job_id": uuid.uuid4().hex, "state": "precheck"}
            elif action == "restore" and state == "recovery":
                task.update(state="restoring")
            else:
                raise ValueError("Действие недоступно в текущем состоянии")
            task.cancel.clear()
            task.thread = threading.Thread(target=self.run, args=(task, poller, action), daemon=True)
            task.thread.start()
            return task.snapshot()

    def run(self, task, poller, action):
        try:
            with own_setpoint(poller):
                sup = pid.JobSupervisor(pid.BridgeTransport(poller, pid.identify(poller)), task.cancel)
                try:
                    self.execute(task, poller, action, sup)
                except Exception:
                    if action != "restore" and task.file.exists():
                        self.restore(task, poller, sup)
                    raise
        except Exception as exc:
            recovery = task.file.exists()
            message = str(exc)
            if recovery:
                message = "Требуется восстановление: " + message
            state = "recovery" if recovery else ("cancelled" if task.cancel.is_set() else "error")
            task.update(state=state, message=message)
            log.warning("PID %s: %s", task.device_id, message)

    @staticmethod
    def restore(task, poller, sup):
        record = task.read_record()
        if record["target"] != endpoint(poller) or record["identity"] != pid.identify(poller):
            raise RuntimeError("Привязка или версия контроллера изменилась, восстановление заблокировано")
        task.update(state="restoring")
        sup.backups.update(record["original"])
        failed = sup.restore(record["keys"])
        if failed:
            raise RuntimeError("Нет подтверждения восстановления " + ", ".join(failed))
        task.clear_journal()

    def execute(self, task, poller, action, sup):
        if action == "restore":
            self.restore(task, poller, sup)
            task.update(state="restored", message="Исходные значения восстановлены и считаны")
            return
        identity = sup.tr.identity
        target = endpoint(poller)
        pid.preflight(sup)
        original = sup.backup(list(pid.WRITABLE)).copy()
        if task.cancel.is_set():
            raise RuntimeError("Остановлено оператором")
        task.update(identity=identity, original=original, message="")
        clock = pid.Clock(task.cancel)
        task.journal(target, identity, original, [pid.KEY_SP_WRITE])
        task.update(state="measuring")
        result = pid.step(sup, clock, original, task.update)
        task.clear_journal()
        candidate = pid.recommend(sup, result)
        task.update(state="applying", recommendation=candidate)
        if identity != pid.identify(poller) or target != endpoint(poller):
            raise ValueError("Изменилась привязка контроллера")
        pid.preflight(sup)
        for key, words in original.items():
            if sup.tr.read_words(sup.profile, key) != words:
                raise ValueError("Уставка или коэффициенты изменились во время измерения")
        if task.cancel.is_set():
            raise RuntimeError("Остановлено оператором")
        task.journal(target, identity, original, pid.WRITABLE)
        sup.write_settings(candidate["xp"], candidate["ti"])
        task.update(state="verifying", elapsed_s=0)
        verified = pid.step(sup, clock, original, task.update)
        quality = pid.verify_response(result, verified)
        for key in (pid.KEY_XP, pid.KEY_TI):
            if sup.tr.read_words(sup.profile, key) != sup.profile.reg(key).encode(candidate[key]):
                raise ValueError("Контрольное чтение коэффициентов не совпало")
        with task.lock:
            if task.cancel.is_set():
                raise RuntimeError("Остановлено оператором")
            task.clear_journal()
            task.update(state="done", quality=quality, message="Коэффициенты записаны, подтверждены повторной ступенью")

    def shutdown(self):
        with self.lock:
            self.closing = True
            active = list(self.tasks.values())
            for task in active:
                task.cancel.set()
        for task in active:
            if task.thread:
                task.thread.join(timeout=5)


def serve(pollers):
    jobs = Jobs(pollers)

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(3)
            try:
                line = self.rfile.readline(1025)
                if len(line) > 1024 or not line.endswith(b"\n"):
                    raise ValueError("Некорректный запрос")
                response = {"ok": True, "task": jobs.request(json.loads(line))}
            except Exception as exc:
                response = {"ok": False, "error": str(exc)}
            self.wfile.write(json.dumps(response, ensure_ascii=False).encode() + b"\n")

    # Only this root-owned service and the authenticated flasher can reach the job API.
    gid = grp.getgrnam("sa02m-flasher").gr_gid
    Path(SOCKET).unlink(missing_ok=True)
    server = socketserver.UnixStreamServer(SOCKET, Handler, bind_and_activate=False)
    try:
        server.server_bind()
        os.chown(SOCKET, 0, gid)
        os.chmod(SOCKET, 0o660)
        server.server_activate()
    except Exception:
        server.server_close()
        raise
    jobs.recover_interrupted()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return jobs
