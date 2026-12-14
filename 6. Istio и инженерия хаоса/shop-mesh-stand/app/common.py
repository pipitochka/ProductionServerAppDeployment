"""Общий код сервисов учебного «Магазина». Только стандартная библиотека Python.

Что здесь есть (одинаково для shop, catalog, recommendations, ranker, orders, payments):
  * HTTP-сервер: ThreadingHTTPServer — отдельный поток на каждое входящее соединение;
  * пул рабочих слотов WORKERS: как у настоящего сервера с фиксированным числом воркеров
    (gunicorn, php-fpm, пул потоков Tomcat). Запрос, которому не хватило слота, ждёт в очереди;
  * вызовы соседних сервисов с таймаутом клиента UPSTREAM_TIMEOUT и передачей заголовков
    трассировки — так Envoy и мы можем связать все шаги одного запроса пользователя;
  * одна JSON-строка в stdout на каждый обработанный запрос (кроме /healthz);
  * аккуратное завершение по SIGTERM: ещё пару секунд принимаем запросы, затем дорабатываем
    начатые и выходим.

Переменные окружения:
  SERVICE, VERSION, POD_NAME  — что писать в логи (задаются в манифестах Deployment);
  PORT                        — порт HTTP-сервера, по умолчанию 8080;
  WORKERS                     — число рабочих слотов на под (0 — без ограничения);
  UPSTREAM_TIMEOUT            — таймаут клиента при вызове соседних сервисов, секунды;
  ALWAYS_FAIL                 — учебная неисправность: если задан код (например 500), сервис
                                отвечает им на каждый запрос, кроме /healthz.
"""
import json
import os
import random
import signal
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVICE = os.environ.get("SERVICE", "app")
VERSION = os.environ.get("VERSION", "v1")
POD = os.environ.get("POD_NAME") or socket.gethostname()
PORT = int(os.environ.get("PORT", "8080"))
WORKERS = int(os.environ.get("WORKERS", "0"))
UPSTREAM_TIMEOUT = float(os.environ.get("UPSTREAM_TIMEOUT", "10"))
ALWAYS_FAIL = int(os.environ.get("ALWAYS_FAIL") or 0)
SHUTDOWN_DELAY = 2.0  # сколько секунд после SIGTERM ещё принимать запросы (пока Envoy-клиенты узнают об уходе пода)

# Заголовки, которые сервис передаёт дальше в каждом исходящем запросе. x-request-id создаёт
# ingress gateway; по нему можно найти один и тот же запрос в access-логах всех Envoy.
# Остальные — заголовки распределённой трассировки (W3C Trace Context и Zipkin B3).
TRACE_HEADERS = ("x-request-id", "traceparent", "tracestate", "x-b3-traceid", "x-b3-spanid",
                 "x-b3-parentspanid", "x-b3-sampled", "x-b3-flags", "b3")

_slots = threading.BoundedSemaphore(WORKERS) if WORKERS > 0 else None
_state_lock = threading.Lock()
_state = {"inflight": 0, "stopping": False}
_log_lock = threading.Lock()


def utc_now():
    """Текущее время в UTC с миллисекундами: 2026-11-13T10:03:12.345Z"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def log(**fields):
    """Одно событие = одна JSON-строка в stdout (её читает kubectl logs)."""
    event = {"time": utc_now(), "service": SERVICE, "version": VERSION, "pod": POD, **fields}
    line = json.dumps(event, ensure_ascii=False)
    with _log_lock:
        print(line, flush=True)


def work(min_ms, max_ms):
    """Имитация полезной работы: просто ждём случайное время из диапазона, мс."""
    time.sleep(random.uniform(min_ms, max_ms) / 1000)


class Handler(BaseHTTPRequestHandler):
    """Базовый обработчик. Сервис наследует его и реализует метод process(method, path)."""
    server_version = "shop-mesh/1.0"

    def log_message(self, format, *args):
        pass  # стандартный access-лог http.server выключен: пишем свои JSON-строки

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    # --- входящий запрос ------------------------------------------------------------
    def dispatch(self, method):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            # Проверка готовности для kubelet. Идёт мимо пула слотов: иначе при перегрузке
            # Kubernetes счёл бы под неготовым и убрал его из балансировки — на семинаре
            # мы хотим видеть именно исчерпание пула, а не это.
            with _state_lock:
                stopping = _state["stopping"]
            return self.send_json(503 if stopping else 200, {"ready": not stopping})

        started = time.monotonic()
        self.calls, self.extra, self.status, self.client_gone = [], {}, None, False
        with _state_lock:
            _state["inflight"] += 1
        queue_ms = 0
        if _slots:
            _slots.acquire()  # нет свободного слота — ждём, как запрос в очереди настоящего сервера
            queue_ms = round((time.monotonic() - started) * 1000)
        try:
            if ALWAYS_FAIL:
                work(5, 20)
                self.reply(ALWAYS_FAIL, {"error": "internal error"})
            else:
                self.process(method, path)
            if self.status is None:
                self.reply(404, {"error": "not found"})
        except Exception as error:  # ошибка в коде сервиса — 500, а подробности в лог
            self.extra["exception"] = f"{type(error).__name__}: {error}"
            if self.status is None:
                self.reply(500, {"error": "internal error"})
        finally:
            if _slots:
                _slots.release()
            with _state_lock:
                _state["inflight"] -= 1
            fields = {"method": method, "path": self.path, "status": self.status,
                      "duration_ms": round((time.monotonic() - started) * 1000),
                      "request_id": self.headers.get("x-request-id")}
            if _slots:
                fields["queue_ms"] = queue_ms  # сколько запрос ждал свободный слот
            if self.calls:
                fields["calls"] = self.calls
            if self.client_gone:
                fields["client_gone"] = True  # клиент не дождался ответа и закрыл соединение
            log(**fields, **self.extra)

    def process(self, method, path):
        raise NotImplementedError

    def query(self, name):
        """Значение параметра строки запроса (?name=...) или None."""
        values = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(name)
        return values[0] if values else None

    def read_json(self):
        """Тело запроса как JSON-объект (dict) или None."""
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 65536)
            body = json.loads(self.rfile.read(length)) if length > 0 else None
        except ValueError:
            return None
        return body if isinstance(body, dict) else None

    def send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def reply(self, status, body):
        """Ответ клиенту. Если клиент уже ушёл (например, сработал его таймаут) — отмечаем в логе."""
        self.status = status
        try:
            self.send_json(status, body)
        except (BrokenPipeError, ConnectionResetError):
            self.client_gone = True

    # --- исходящий запрос к соседнему сервису -----------------------------------------
    def call(self, name, method, url, body=None):
        """Вызывает соседний сервис. Возвращает (HTTP-код или None, тело-JSON или None).

        Код None означает, что ответа не было вообще: таймаут клиента или ошибка соединения.
        Каждый вызов попадает в поле "calls" строки лога: куда, код, сколько длился.
        """
        headers = {h: self.headers[h] for h in TRACE_HEADERS if self.headers.get(h)}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        started = time.monotonic()
        status, raw, error = None, b"", None
        try:
            with urllib.request.urlopen(request, timeout=UPSTREAM_TIMEOUT) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as response:  # 4xx и 5xx — это тоже ответ
            status, raw = response.code, response.read()
        except urllib.error.URLError as failure:
            error = "timeout" if isinstance(failure.reason, TimeoutError) else str(failure.reason)
        except TimeoutError:
            error = "timeout"
        except OSError as failure:
            error = f"{type(failure).__name__}: {failure}"
        record = {"to": name, "status": status, "ms": round((time.monotonic() - started) * 1000)}
        if error:
            record["error"] = error
        self.calls.append(record)
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        return status, payload


def serve(handler_class):
    """Запускает HTTP-сервер и обрабатывает SIGTERM (так Kubernetes просит под завершиться)."""
    server = ThreadingHTTPServer(("0.0.0.0", PORT), handler_class)

    def stop_later():
        time.sleep(SHUTDOWN_DELAY)  # даём Envoy-клиентам узнать, что под уходит
        server.shutdown()

    def on_sigterm(signum, frame):
        with _state_lock:
            if _state["stopping"]:
                return
            _state["stopping"] = True
        log(event="shutdown", message="SIGTERM received, finishing in-flight requests")
        threading.Thread(target=stop_later, daemon=True).start()

    signal.signal(signal.SIGTERM, on_sigterm)
    signal.signal(signal.SIGINT, on_sigterm)
    log(event="start", message=f"listening on :{PORT}", workers=WORKERS or None,
        upstream_timeout_s=UPSTREAM_TIMEOUT, always_fail=ALWAYS_FAIL or None)
    server.serve_forever()
    deadline = time.monotonic() + 15  # дорабатываем начатые запросы, но не дольше 15 с
    while time.monotonic() < deadline:
        with _state_lock:
            if _state["inflight"] == 0:
                break
        time.sleep(0.1)
    log(event="stopped")
