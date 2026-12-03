#!/usr/bin/env bash
# Разворачивает стенд для выполнения практического задания:
#   кластер kind «c06-mesh» → Istio (Helm) → Prometheus и Kiali → приложение «Магазин».
# Запуск из любой папки:  bash scripts/setup.sh
# Повторный запуск безопасен: что уже есть — не пересоздаётся, а только приводится к описанию
# из файлов стенда. Если узел кластера был остановлен (например, после перезапуска Docker),
# скрипт запустит его снова.
#
# Все команды kubectl/helm здесь явно работают с контекстом kind-c06-mesh — другие ваши
# кластеры скрипт не трогает.
set -euo pipefail

CLUSTER=c06-mesh
CTX=kind-c06-mesh
NODE=c06-mesh-control-plane
ISTIO_VERSION=1.32.0
ISTIO_REPO=https://blob.istio.io/istio-release/charts
PORTS="20600 20601 20602 20603"

# Папка стенда — относительно самого скрипта, поэтому неважно, откуда его запускают
# и есть ли в пути пробелы или кириллица.
STAND="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
START_TS=$(date +%s)

say()  { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '    ВНИМАНИЕ: %s\n' "$*" >&2; }
die()  { printf '\nОШИБКА: %s\n' "$*" >&2; exit 1; }
k()    { kubectl --context "$CTX" "$@"; }
h()    { helm --kube-context "$CTX" "$@"; }

# Версия вида 1.2.3 → число 1002003, чтобы сравнивать версии в любом bash (и в bash 3.2 на macOS).
vnum() { echo "$1" | sed -E 's/^[^0-9]*([0-9]+)\.([0-9]+)(\.([0-9]+))?.*/\1 \2 \4/' |
         awk '{ printf "%d\n", $1 * 1000000 + $2 * 1000 + ($3 == "" ? 0 : $3) }'; }

# --- 1. Проверяем инструменты ------------------------------------------------------------------------------
say "Проверяю инструменты"
need() {
  command -v "$1" >/dev/null 2>&1 || die "не найдена команда «$1». $2 Подробности — в README.md, раздел «Требования»."
}
need docker  "Установите Docker Desktop (macOS/Windows), Colima (macOS) или Docker Engine (Linux)."
need kind    "Установите kind v0.33.0 или новее: https://kind.sigs.k8s.io/docs/user/quick-start/#installation"
need kubectl "Установите kubectl 1.36–1.38: https://kubernetes.io/docs/tasks/tools/"
need helm    "Установите Helm 3.10+ или 4.x: https://helm.sh/docs/intro/install/"

docker info >/dev/null 2>&1 || die "Docker не отвечает. Запустите Docker Desktop (или «colima start») и повторите."

KIND_VER=$(kind version 2>/dev/null | awk '{print $2}')
[ "$(vnum "$KIND_VER")" -ge "$(vnum 0.33.0)" ] ||
  die "нужен kind v0.33.0 или новее (у вас ${KIND_VER:-неизвестно}): образ узла Kubernetes 1.37 собран для kind v0.33.0."
KUBECTL_VER=$(kubectl version --client 2>/dev/null | awk '/Client Version/ {print $3}')
[ "$(vnum "$KUBECTL_VER")" -ge "$(vnum 1.30.0)" ] ||
  die "kubectl ${KUBECTL_VER:-неизвестной версии} слишком старый; нужен 1.36–1.38."
[ "$(vnum "$KUBECTL_VER")" -ge "$(vnum 1.36.0)" ] ||
  warn "kubectl $KUBECTL_VER старше рекомендуемых 1.36–1.38 (кластер — Kubernetes 1.37, kubectl поддерживается в пределах ±1 минорной версии). Обычно работает, но лучше обновить."
HELM_VER=$(helm version --template '{{.Version}}' 2>/dev/null || true)
[ "$(vnum "$HELM_VER")" -ge "$(vnum 3.10.0)" ] ||
  die "нужен Helm 3.10 или новее (у вас ${HELM_VER:-неизвестно})."
info "docker $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '?'), kind $KIND_VER, kubectl $KUBECTL_VER, helm $HELM_VER"
if command -v istioctl >/dev/null 2>&1; then
  info "istioctl $(istioctl version --remote=false 2>/dev/null | head -n 1) (необязателен, только для отладки)"
fi

MEM_BYTES=$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)
MEM_MB=$((MEM_BYTES / 1024 / 1024))
CPUS=$(docker info --format '{{.NCPU}}' 2>/dev/null || echo 0)
info "Docker: CPU $CPUS, памяти $MEM_MB МБ"
if [ "$MEM_MB" -gt 0 ] && [ "$MEM_MB" -lt 3500 ]; then
  die "Docker выделено меньше 4 ГБ памяти ($MEM_MB МБ). Стенду нужно не меньше 4 ГБ — см. README.md, «Требования»."
fi
[ "$CPUS" -ge 2 ] || warn "Docker выделен $CPUS CPU; рекомендуется не меньше 2."

# Kubernetes 1.35+ не запускает kubelet на cgroup v1, а kind об этом не предупреждает.
if [ "$(docker info --format '{{.CgroupVersion}}' 2>/dev/null)" = "1" ]; then
  die "Docker работает на cgroup v1, а Kubernetes 1.35+ нужна cgroup v2 — см. README, «Требования»."
fi

# --- 2. Кластер kind -------------------------------------------------------------------------------------------
say "Кластер kind «$CLUSTER»"
if kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
  info "кластер уже есть"
  if [ "$(docker inspect -f '{{.State.Running}}' "$NODE" 2>/dev/null || echo false)" != "true" ]; then
    info "узел $NODE остановлен — запускаю"
    docker start "$NODE" >/dev/null
  fi
  # Контекст мог пропасть из kubeconfig (например, файл пересоздали) — восстановим.
  kubectl config get-contexts "$CTX" >/dev/null 2>&1 || kind export kubeconfig --name "$CLUSTER"
else
  for port in $PORTS; do
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
      die "порт 127.0.0.1:$port уже занят другой программой. Найдите её (macOS/Linux: lsof -iTCP:$port -sTCP:LISTEN, Windows: netstat -ano | findstr :$port) и остановите — см. README.md, «Если что-то не работает»."
    fi
  done
  info "создаю кластер (первый раз скачивается образ узла ≈ 350–390 МБ)"
  kind create cluster --config "$STAND/kind-config.yaml" --wait 180s
fi
info "жду, пока API-сервер и узел будут готовы"
for i in $(seq 1 60); do
  k get --raw /readyz >/dev/null 2>&1 && break
  [ "$i" -lt 60 ] || die "API-сервер кластера не отвечает. Посмотрите «docker logs $NODE»."
  sleep 3
done
k wait --for=condition=Ready node --all --timeout=180s >/dev/null

# --- 3. Istio через Helm ----------------------------------------------------------------------------------
say "Istio $ISTIO_VERSION (Helm-чарты base, istiod, gateway)"
info "base — CRD Istio (VirtualService, DestinationRule, Gateway...)"
# Вывод Helm (длинные NOTES) прячем; ошибки Helm пишет в stderr — их будет видно.
h upgrade --install istio-base base --repo "$ISTIO_REPO" --version "$ISTIO_VERSION" \
  --namespace istio-system --create-namespace --wait --timeout 5m >/dev/null
info "istiod — управляющая часть (выдаёт конфигурацию всем Envoy)"
h upgrade --install istiod istiod --repo "$ISTIO_REPO" --version "$ISTIO_VERSION" \
  --namespace istio-system -f "$STAND/istio/istiod-values.yaml" --wait --timeout 10m >/dev/null
info "istio-ingress — ingress gateway, вход в магазин (NodePort 30180 → 127.0.0.1:20600)"
h upgrade --install istio-ingress gateway --repo "$ISTIO_REPO" --version "$ISTIO_VERSION" \
  --namespace istio-ingress --create-namespace -f "$STAND/istio/gateway-values.yaml" --wait --timeout 10m >/dev/null
h list --all-namespaces --filter '^istio' | sed 's/^/    /'

# --- 4. Prometheus и Kiali -------------------------------------------------------------------------------
say "Prometheus и Kiali"
k apply -k "$STAND/addons" >/dev/null
k -n istio-system rollout status deployment/prometheus --timeout=10m
k -n istio-system rollout status deployment/kiali --timeout=10m

# --- 5. Приложение «Магазин» ----------------------------------------------------------------------------
say "Приложение «Магазин» (пространство имён shop)"
APPLY_OUT=$(k apply -k "$STAND/app")
printf '%s\n' "$APPLY_OUT" | sed 's/^/    /'
if printf '%s\n' "$APPLY_OUT" | grep -q '^configmap/shop-code configured'; then
  info "код сервисов изменился — перезапускаю поды"
  k -n shop rollout restart deployment >/dev/null
fi
info "жду готовности подов (первый раз скачиваются образы, это несколько минут)"
for d in $(k -n shop get deployments -o name); do
  k -n shop rollout status "$d" --timeout=10m
done

# --- 6. Проверка снаружи --------------------------------------------------------------------------------
say "Проверяю магазин снаружи: http://127.0.0.1:20600/product/1"
if command -v curl >/dev/null 2>&1; then
  ok=""
  for i in $(seq 1 30); do
    if curl -fsS -m 5 http://127.0.0.1:20600/product/1 >/dev/null 2>&1; then ok=yes; break; fi
    sleep 2
  done
  [ -n "$ok" ] && info "магазин отвечает" ||
    warn "магазин пока не отвечает на 127.0.0.1:20600 — см. README.md, «Если что-то не работает»."
else
  warn "curl не найден — проверьте адреса ниже в браузере."
fi

ELAPSED=$(( $(date +%s) - START_TS ))
cat <<EOF

Готово за $((ELAPSED / 60)) мин $((ELAPSED % 60)) с. Адреса стенда (только с этого компьютера):

  Магазин (ingress gateway)   http://127.0.0.1:20600/product/1
  Пульт (взгляд пользователя) http://127.0.0.1:20601
  Kiali (граф сетки)          http://127.0.0.1:20602/kiali
  Prometheus                  http://127.0.0.1:20603

Состояние подов:  kubectl --context $CTX -n shop get pods
Остановить стенд: docker stop $NODE   (запустить снова: bash scripts/setup.sh)
Удалить стенд:    bash scripts/teardown.sh
EOF
