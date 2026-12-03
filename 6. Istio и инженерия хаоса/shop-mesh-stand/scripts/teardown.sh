#!/usr/bin/env bash
# Полностью удаляет стенд: кластер kind «c06-mesh» вместе со всеми подами, Istio, Prometheus,
# Kiali и скачанными внутри кластера образами, а также контекст kind-c06-mesh из kubeconfig.
# Другие кластеры и образы Docker на компьютере не трогаются.
#
# Запуск из любой папки:  bash scripts/teardown.sh
# Вернуть стенд: bash scripts/setup.sh (образы Istio, Prometheus, Kiali и Python скачаются заново).
# Если нужно только освободить память до следующего раза — не удаляйте, а остановите узел:
#   docker stop c06-mesh-control-plane
set -euo pipefail

CLUSTER=c06-mesh

command -v kind >/dev/null 2>&1 || { echo "ОШИБКА: не найдена команда kind." >&2; exit 1; }
if kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
  kind delete cluster --name "$CLUSTER"
  echo "Кластер $CLUSTER удалён."
else
  echo "Кластера $CLUSTER нет — удалять нечего."
fi
