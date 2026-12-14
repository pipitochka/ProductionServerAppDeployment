"""loadgen — генератор нагрузки и страница «Пульт»: магазин глазами пользователей.

Работает ВНЕ сервисной сетки (под без sidecar) и ходит в магазин так же, как пользователи, —
через ingress gateway Istio:
  * страницы товаров  GET  /product/<случайный id 1..20>  ~PRODUCT_RPS запросов/с;
  * оформление заказа POST /checkout                      ~CHECKOUT_RPS запросов/с.
Запросы уходят по расписанию (случайный поток с заданной средней частотой) и не ждут ответов
на предыдущие — так ведут себя тысячи независимых пользователей. Таймаут клиента
CLIENT_TIMEOUT (5 с): дольше пользователь не ждёт и закрывает страницу.

  GET /         «Пульт»: последние 60 секунд по каждому маршруту, страница обновляется сама
  GET /stats    то же в JSON
  GET /metrics  метрики для Prometheus: loadgen_requests_total, loadgen_degraded_pages_total,
                loadgen_request_duration_seconds
Раз в 10 секунд та же сводка пишется JSON-строкой в лог: kubectl logs deploy/loadgen.
"""
import html
import json
import math
import os
import random
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TARGET = os.environ.get("TARGET", "http://istio-ingress.istio-ingress.svc.cluster.local").rstrip("/")
PRODUCT_RPS = float(os.environ.get("PRODUCT_RPS", "5"))
CHECKOUT_RPS = float(os.environ.get("CHECKOUT_RPS", "1"))
CLIENT_TIMEOUT = float(os.environ.get("CLIENT_TIMEOUT", "5"))
PORT = int(os.environ.get("PORT", "8080"))
WINDOW = 60          # окно «Пульта», секунды
BUCKET = 5           # шаг хронологии на «Пульте», секунды
MAX_INFLIGHT = 500   # предохранитель: не больше стольких одновременных запросов
USER_AGENT = "shop-loadgen/1.0"
ROUTES = {"product": ("Страница товара", "GET /product/<id>"), "checkout": ("Оформление заказа", "POST /checkout")}
HIST_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)

lock = threading.Lock()
recent = deque()      # (время завершения monotonic, маршрут, успех?, мс, итог, деградация?)
totals = Counter()    # (маршрут, итог) -> число запросов с момента запуска
degraded_total = Counter()
hist = {r: [0] * len(HIST_BUCKETS) for r in ROUTES}
hist_sum = Counter()
inflight = threading.BoundedSemaphore(MAX_INFLIGHT)
started_at = time.time()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def record(route, ok, ms, outcome, degraded=False):
    with lock:
        recent.append((time.monotonic(), route, ok, ms, outcome, degraded))
        totals[(route, outcome)] += 1
        if degraded:
            degraded_total[route] += 1
        for i, le in enumerate(HIST_BUCKETS):
            if ms / 1000 <= le:
                hist[route][i] += 1
        hist_sum[route] += ms / 1000


def send(route):
    """Один запрос пользователя. Итог — HTTP-код строкой, "timeout" или "error"."""
    if route == "product":
        request = urllib.request.Request(f"{TARGET}/product/{random.randint(1, 20)}",
                                         headers={"User-Agent": USER_AGENT})
    else:
        body = json.dumps({"product": random.randint(1, 20), "quantity": random.randint(1, 3)}).encode()
        request = urllib.request.Request(f"{TARGET}/checkout", data=body, method="POST",
                                         headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
    expected = 200 if route == "product" else 201
    started = time.monotonic()
    degraded = False
    try:
        with urllib.request.urlopen(request, timeout=CLIENT_TIMEOUT) as response:
            outcome = str(response.status)
            if route == "product":
                degraded = bool(json.loads(response.read() or b"{}").get("degraded"))
    except urllib.error.HTTPError as error:
        outcome = str(error.code)
    except urllib.error.URLError as error:
        outcome = "timeout" if isinstance(error.reason, TimeoutError) else "error"
    except TimeoutError:
        outcome = "timeout"
    except (OSError, ValueError):
        outcome = "error"
    finally:
        inflight.release()
    ms = round((time.monotonic() - started) * 1000)
    record(route, outcome == str(expected), ms, outcome, degraded)


def generator(route, rps):
    """Отправляет запросы со средней частотой rps (экспоненциальные интервалы — поток Пуассона)."""
    if rps <= 0:
        return
    next_at = time.monotonic()
    while True:
        next_at += random.expovariate(rps)
        time.sleep(max(0.0, next_at - time.monotonic()))
        if not inflight.acquire(blocking=False):
            record(route, False, 0, "client_overload")
            continue
        threading.Thread(target=send, args=(route,), daemon=True).start()


def percentile(sorted_values, q):
    if not sorted_values:
        return None
    return sorted_values[max(0, math.ceil(q * len(sorted_values)) - 1)]


def summarize(route, rows, seconds):
    """Сводка по списку запросов одного маршрута."""
    latencies = sorted(r[3] for r in rows)
    ok = sum(1 for r in rows if r[2])
    errors = Counter(r[4] for r in rows if not r[2])
    result = {
        "requests": len(rows),
        "rps": round(len(rows) / seconds, 2),
        "success_pct": round(100 * ok / len(rows), 1) if rows else None,
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "max_ms": latencies[-1] if latencies else None,
        "errors": dict(sorted(errors.items())),
    }
    if route == "product":  # доля успешных страниц товара без рекомендаций ("degraded": true)
        degraded = sum(1 for r in rows if r[2] and r[5])
        result["degraded_pct"] = round(100 * degraded / ok, 1) if ok else None
    return result


def stats():
    now = time.monotonic()
    with lock:
        while recent and recent[0][0] < now - WINDOW:
            recent.popleft()
        rows = list(recent)
    window = min(WINDOW, max(1.0, time.time() - started_at))
    result = {"time": utc_now(), "window_s": WINDOW, "target": TARGET,
              "load": {"product_rps": PRODUCT_RPS, "checkout_rps": CHECKOUT_RPS, "client_timeout_s": CLIENT_TIMEOUT},
              "routes": {route: summarize(route, [r for r in rows if r[1] == route], window) for route in ROUTES},
              "timeline": []}
    for start in range(-WINDOW, 0, BUCKET):  # хронология: 12 отрезков по 5 секунд
        part = [r for r in rows if now + start <= r[0] < now + start + BUCKET]
        result["timeline"].append({"from_s": start, "to_s": start + BUCKET, **{
            route: summarize(route, [r for r in part if r[1] == route], BUCKET) for route in ROUTES}})
    return result


# --- «Пульт» ---------------------------------------------------------------------------------------------
PAGE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta http-equiv="refresh" content="3">
<title>Пульт магазина</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 24px; color: #222; }}
  table {{ border-collapse: collapse; margin: 8px 0 20px; }}
  th, td {{ border: 1px solid #ccc; padding: 6px 10px; text-align: right; font-size: 15px; white-space: nowrap; }}
  th {{ background: #f2f2f2; }} td.name, th.name {{ text-align: left; }}
  .ok {{ background: #e3f4e4; }} .warn {{ background: #fff3c4; }} .bad {{ background: #f8d0d0; font-weight: bold; }}
  table.small th, table.small td {{ font-size: 13px; padding: 4px 6px; }} small, .muted {{ color: #666; }}
  p.muted {{ font-size: 13px; }}
</style></head><body>
<h1>Пульт магазина</h1>
<p>Магазин глазами пользователей: запросы идут через ingress gateway ({target}).
Нагрузка: ~{product_rps:g} страниц товаров/с и ~{checkout_rps:g} заказа/с, таймаут клиента {timeout:g} с.
Окно — последние {window} секунд, страница обновляется каждые 3 секунды.<br>
<small>Обновлено: {now} UTC <span id="local"></span> · <a href="/stats">JSON</a> · <a href="/metrics">metrics</a></small></p>
<table>
<tr><th class="name">Маршрут</th><th>Запросов<br>за {window} с</th><th>Успешно</th><th>p50</th><th>p95</th><th>max</th>
<th>Деградировано<br><small>(без рекомендаций)</small></th><th class="name">Неуспешные ответы</th></tr>
{rows}
</table>
<h3>Хронология: отрезки по 5 секунд <small>(сколько секунд назад начался отрезок; справа — сейчас)</small></h3>
<table class="small">
<tr><th class="name">начало, с</th>{heads}</tr>
{timeline}
</table>
<p class="muted">Успешно: страница товара — код 200, заказ — код 201. Таймаут — ответа нет дольше {timeout:g} с.
p50/p95/max — время ответа с точки зрения пользователя, включая неуспешные запросы.</p>
<script>document.getElementById("local").textContent = "(у вас: " + new Date().toLocaleTimeString() + ")";</script>
</body></html>
"""


def css_success(value):
    return "" if value is None else "ok" if value >= 99 else "warn" if value >= 95 else "bad"


def css_latency(value):
    return "" if value is None else "ok" if value < 300 else "warn" if value < 1000 else "bad"


def css_degraded(value):
    return "" if value is None else "ok" if value <= 1 else "warn" if value <= 20 else "bad"


def fmt(value, suffix=""):
    return "—" if value is None else f"{value:g}{suffix}"


def fmt_errors(errors):
    if not errors:
        return "—"
    names = {"timeout": "таймаут", "error": "ошибка соединения", "client_overload": "перегрузка loadgen"}
    return ", ".join(f"{names.get(k, k)} ×{v}" for k, v in errors.items())


def render_page():
    s = stats()
    rows = []
    for route, title in ROUTES.items():
        r = s["routes"][route]
        degraded = fmt(r.get("degraded_pct"), " %")
        rows.append(
            f'<tr><td class="name">{html.escape(title[0])}<br><small>{html.escape(title[1])}</small></td>'
            f'<td>{r["requests"]} <small>({r["rps"]:g}/с)</small></td>'
            f'<td class="{css_success(r["success_pct"])}">{fmt(r["success_pct"], " %")}</td>'
            f'<td class="{css_latency(r["p50_ms"])}">{fmt(r["p50_ms"], " мс")}</td>'
            f'<td class="{css_latency(r["p95_ms"])}">{fmt(r["p95_ms"], " мс")}</td>'
            f'<td>{fmt(r["max_ms"], " мс")}</td>'
            f'<td class="{css_degraded(r.get("degraded_pct"))}">{degraded}</td>'
            f'<td class="name">{html.escape(fmt_errors(r["errors"]))}</td></tr>')
    heads = "".join(f'<th>{b["from_s"]}</th>' for b in s["timeline"])
    lines = []
    for route, label in (("product", "Товар"), ("checkout", "Заказ")):
        cells_ok = "".join(f'<td class="{css_success(b[route]["success_pct"])}">{fmt(b[route]["success_pct"], "%")}</td>'
                           for b in s["timeline"])
        cells_p95 = "".join(f'<td class="{css_latency(b[route]["p95_ms"])}">{fmt(b[route]["p95_ms"])}</td>'
                            for b in s["timeline"])
        lines.append(f'<tr><td class="name">{label}: успешно</td>{cells_ok}</tr>')
        lines.append(f'<tr><td class="name">{label}: p95, мс</td>{cells_p95}</tr>')
        if route == "product":
            cells_deg = "".join(f'<td class="{css_degraded(b[route]["degraded_pct"])}">{fmt(b[route]["degraded_pct"], "%")}</td>'
                                for b in s["timeline"])
            lines.append(f'<tr><td class="name">{label}: без рекомендаций</td>{cells_deg}</tr>')
    return PAGE.format(target=html.escape(TARGET), product_rps=PRODUCT_RPS, checkout_rps=CHECKOUT_RPS,
                       timeout=CLIENT_TIMEOUT, window=WINDOW, now=s["time"][11:19], rows="\n".join(rows),
                       heads=heads, timeline="\n".join(lines))


def render_metrics():
    out = ["# HELP loadgen_requests_total Requests sent by loadgen through the ingress gateway, by route and result "
           "(HTTP code, timeout or error).",
           "# TYPE loadgen_requests_total counter"]
    with lock:
        for (route, outcome), value in sorted(totals.items()):
            out.append(f'loadgen_requests_total{{route="{route}",code="{outcome}"}} {value}')
        out += ["# HELP loadgen_degraded_pages_total Product pages returned with \"degraded\": true (no recommendations).",
                "# TYPE loadgen_degraded_pages_total counter",
                f'loadgen_degraded_pages_total{{route="product"}} {degraded_total["product"]}',
                "# HELP loadgen_request_duration_seconds Request duration as seen by the user (loadgen).",
                "# TYPE loadgen_request_duration_seconds histogram"]
        for route in ROUTES:
            count = sum(v for (r, _), v in totals.items() if r == route)
            for le, value in zip(HIST_BUCKETS, hist[route]):
                out.append(f'loadgen_request_duration_seconds_bucket{{route="{route}",le="{le}"}} {value}')
            out += [f'loadgen_request_duration_seconds_bucket{{route="{route}",le="+Inf"}} {count}',
                    f'loadgen_request_duration_seconds_sum{{route="{route}"}} {hist_sum[route]:.3f}',
                    f'loadgen_request_duration_seconds_count{{route="{route}"}} {count}']
    return "\n".join(out) + "\n"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_body(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.send_body(200, render_page().encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/stats":
            self.send_body(200, json.dumps(stats(), ensure_ascii=False, indent=2).encode("utf-8"),
                           "application/json; charset=utf-8")
        elif path == "/metrics":
            self.send_body(200, render_metrics().encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8")
        elif path == "/healthz":
            self.send_body(200, b'{"ready": true}', "application/json")
        else:
            self.send_body(404, b'{"error": "not found"}', "application/json")


def reporter():
    """Раз в 10 секунд — сводка за последние 60 секунд одной JSON-строкой в лог."""
    while True:
        time.sleep(10)
        s = stats()
        brief = {route: {k: v for k, v in r.items() if k != "errors" or v} for route, r in s["routes"].items()}
        print(json.dumps({"time": s["time"], "service": "loadgen", "window_s": WINDOW, **brief},
                         ensure_ascii=False), flush=True)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(json.dumps({"time": utc_now(), "service": "loadgen", "event": "start", "target": TARGET,
                      "product_rps": PRODUCT_RPS, "checkout_rps": CHECKOUT_RPS,
                      "client_timeout_s": CLIENT_TIMEOUT}), flush=True)
    for route, rps in (("product", PRODUCT_RPS), ("checkout", CHECKOUT_RPS)):
        threading.Thread(target=generator, args=(route, rps), daemon=True).start()
    threading.Thread(target=reporter, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
