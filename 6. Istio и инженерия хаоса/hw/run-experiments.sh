#!/usr/bin/env bash
# Прогон экспериментов 0–3. Пишет сырые сводки «Пульта» и ответы Prometheus.
# Запускать, когда стенд уже поднят (scripts/setup.sh) и loadgen шлёт нагрузку.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAND="$ROOT/shop-mesh-stand"
OUT="$ROOT/hw/report/raw"
CTX="${CTX:-kind-c06-mesh}"
mkdir -p "$OUT"

k() { kubectl --context "$CTX" -n shop "$@"; }

say() { printf '\n==> %s  %s\n' "$(date -u +%H:%M:%S)" "$*"; }

snap() {
  local name="$1"
  curl -fsS "http://127.0.0.1:20601/stats" > "$OUT/${name}-pult.json"
  python3 - "$OUT/${name}-pult.json" << 'PY'
import json, sys
data = json.load(open(sys.argv[1]))
for route, row in data["routes"].items():
    print(f"    {route}: success={row.get('success_pct')}% p50={row.get('p50_ms')}ms "
          f"p95={row.get('p95_ms')}ms degraded={row.get('degraded_pct')}% "
          f"n={row.get('requests')} errors={row.get('errors')}")
PY
}

prom() {
  local name="$1" query="$2"
  curl -fsS -G "http://127.0.0.1:20603/api/v1/query" \
    --data-urlencode "query=$query" -o "$OUT/${name}.json" || echo '{"status":"error"}' > "$OUT/${name}.json"
  python3 - "$OUT/${name}.json" "$name" << 'PY'
import json, sys
data = json.load(open(sys.argv[1]))
rows = data.get("data", {}).get("result", [])
if not rows:
    print(f"    prom {sys.argv[2]}: empty")
else:
    for row in rows[:6]:
        print(f"    prom {sys.argv[2]}: {row.get('metric')} = {row['value'][1]}")
PY
}

# Доля 2xx на входе в магазин и медиана ranker глазами клиента и самого ranker.
prom_common() {
  local tag="$1"
  prom "${tag}-ingress" 'sum(rate(istio_requests_total{reporter="source",source_workload="istio-ingress",response_code=~"2.."}[1m])) / sum(rate(istio_requests_total{reporter="source",source_workload="istio-ingress"}[1m]))'
  prom "${tag}-ranker-src" 'histogram_quantile(0.5, sum by (le) (rate(istio_request_duration_milliseconds_bucket{reporter="source",destination_workload="ranker"}[1m])))'
  prom "${tag}-ranker-dst" 'histogram_quantile(0.5, sum by (le) (rate(istio_request_duration_milliseconds_bucket{reporter="destination",destination_workload="ranker"}[1m])))'
  prom "${tag}-orders-amp" 'sum(rate(istio_requests_total{reporter="destination",destination_workload="orders"}[2m])) / sum(rate(istio_requests_total{reporter="source",source_workload="shop",destination_service_name="orders"}[2m]))'
  prom "${tag}-eject" 'sum(envoy_cluster_outlier_detection_ejections_active{cluster_name=~"outbound.*catalog.*"})'
}

say "норма: жду полное окно Пульта (60 с)"
sleep 65
say "READY baseline"
sleep 15
snap baseline
prom_common baseline

say "эксперимент 0. Гипотеза до удаления: при 3 подах каталога один удалённый под даст не больше нескольких ошибок в одном 5-секундном отрезке, доля успешных страниц останется около 100%, новый под станет Ready быстрее 30 с. Заказы не пострадают."
POD="$(k get pods -l app=catalog,version=v1 -o jsonpath='{.items[0].metadata.name}')"
say "удаляю $POD"
date -u +"delete %Y-%m-%dT%H:%M:%SZ $POD" | tee "$OUT/exp0-delete.txt"
k delete pod "$POD"
k rollout status deployment/catalog-v1 --timeout=90s | tee "$OUT/exp0-rollout.txt"
date -u +"ready %Y-%m-%dT%H:%M:%SZ" | tee -a "$OUT/exp0-delete.txt"
k get pods -l app=catalog -o wide > "$OUT/exp0-pods.txt"
say "READY exp0"
sleep 10
snap exp0

say "эксперимент 1: задержка ranker 3 с"
k delete -f "$STAND/fixes/01-timeout.yaml" --ignore-not-found
k apply -f "$STAND/chaos/01-ranker-delay.yaml"
sleep 75
say "READY exp1-chaos"
sleep 15
snap exp1-chaos
prom_common exp1-chaos
k logs deploy/shop --tail=40 > "$OUT/exp1-shop-before.txt" || true
k logs deploy/recommendations -c istio-proxy --tail=20 > "$OUT/exp1-rec-proxy-before.txt" || true

say "эксперимент 1: таймаут 300 мс на recommendations"
k apply -f "$STAND/fixes/01-timeout.yaml"
sleep 75
say "READY exp1-fix"
sleep 15
snap exp1-fix
prom_common exp1-fix
k logs deploy/shop --tail=40 > "$OUT/exp1-shop-after.txt" || true

say "эксперимент 2: 30% 503 на payments"
k delete -f "$STAND/chaos/01-ranker-delay.yaml" --ignore-not-found
k delete -f "$STAND/fixes/01-timeout.yaml" --ignore-not-found
k apply -f "$STAND/chaos/02-payments-errors.yaml"
sleep 75
say "READY exp2-chaos"
sleep 12
snap exp2-chaos
prom_common exp2-chaos
k logs deploy/shop -c istio-proxy --tail=80 > "$OUT/exp2-shop-proxy.txt" || true
k logs deploy/orders --tail=30 > "$OUT/exp2-orders.txt" || true

say "эксперимент 2: повторы gateway-error на orders, attempts=2"
k apply -f "$STAND/fixes/02-retries.yaml"
sleep 80
say "READY exp2-fix"
sleep 12
snap exp2-fix
prom_common exp2-fix
k logs deploy/shop -c istio-proxy --tail=200 > "$OUT/exp2-shop-proxy-after.txt" || true

say "эксперимент 3: четвёртый под catalog-v2 всегда отвечает 500"
k delete -f "$STAND/chaos/02-payments-errors.yaml" --ignore-not-found
k delete -f "$STAND/fixes/02-retries.yaml" --ignore-not-found
k apply -f "$STAND/chaos/03-catalog-bad-replica.yaml"
k rollout status deployment/catalog-v2 --timeout=120s
sleep 70
say "READY exp3-chaos"
sleep 12
snap exp3-chaos
prom_common exp3-chaos
k get pods -l app=catalog -o wide > "$OUT/exp3-pods.txt"

say "эксперимент 3: outlier detection и повторы GET каталога"
k apply -f "$STAND/fixes/03-outlier-detection.yaml"
sleep 50
say "READY exp3-fix"
sleep 12
snap exp3-fix
prom_common exp3-fix
k logs deploy/shop -c istio-proxy --tail=800 | grep EJECT > "$OUT/exp3-eject.txt" || true
say "строк EJECT: $(wc -l < "$OUT/exp3-eject.txt" | tr -d ' ')"

say "сбрасываю сбои и исправления, shop-ingress оставляю"
k delete virtualservice,destinationrule --field-selector 'metadata.name!=shop-ingress' --ignore-not-found || true
k delete -f "$STAND/chaos/03-catalog-bad-replica.yaml" --ignore-not-found
say "DONE"
