#!/usr/bin/env bash
# Собирает контроллер, загружает образ в kind и применяет CRD, права и Deployment.
# Кластер по умолчанию — стенд ДЗ6 (kind-c06-mesh). Свой кластер:
#   CLUSTER=my-kind bash deploy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLUSTER="${CLUSTER:-c06-mesh}"
CTX="kind-${CLUSTER}"
IMAGE="newyear-controller:hw7"

say() { printf '\n==> %s\n' "$*"; }

say "Образ $IMAGE"
docker build -t "$IMAGE" "$ROOT/controller"
kind load docker-image "$IMAGE" --name "$CLUSTER"
# Podman кладёт тег localhost/..., kubelet ищет docker.io/library/...
docker exec "${CLUSTER}-control-plane" ctr -n k8s.io images tag \
  "localhost/${IMAGE}" "docker.io/library/${IMAGE}" || true

say "CRD, RBAC, контроллер"
kubectl --context "$CTX" apply -f "$ROOT/namespace.yaml"
kubectl --context "$CTX" apply -f "$ROOT/crd/"
kubectl --context "$CTX" apply -f "$ROOT/rbac/rbac.yaml"
kubectl --context "$CTX" apply -f "$ROOT/controller/deployment.yaml"
kubectl --context "$CTX" -n newyear rollout status deployment/ball-controller --timeout=180s
kubectl --context "$CTX" -n newyear get pods,sa
