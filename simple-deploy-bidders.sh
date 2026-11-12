#!/usr/bin/env bash
set -euo pipefail

CLUSTER="${CLUSTER:-auction}"
IMAGE="${IMAGE:-bidder-simulation:dev}"
cd "$(dirname "$0")"

command -v envsubst >/dev/null || { echo "envsubst missing (gettext package)"; exit 1; }

echo "== build and import image"
docker build -t "$IMAGE" .
k3d image import "$IMAGE" -c "$CLUSTER"

# id  api-key      generation consumption compute grid-price
BIDDERS=(
    "alice alice-key 100 10 1 1.0"
    "bob   bob-key     0 10 1 1.0"
    "carol carol-key  30 10 2 1.0"
)

for row in "${BIDDERS[@]}"; do
    read -r id key gen cons comp price <<<"$row"
    echo "== deploy bidder $id"
    BIDDER_ID="$id" API_KEY="$key" POWER_GENERATION="$gen" POWER_CONSUMPTION="$cons" \
        COMPUTE="$comp" GRID_PRICE="$price" \
        envsubst < k8s/bidder.yaml | kubectl apply -f -
    # same image tag: restart so the pod picks up a rebuilt image
    kubectl -n auction rollout restart "deploy/bidder-$id" >/dev/null
done

for row in "${BIDDERS[@]}"; do
    read -r id _ <<<"$row"
    kubectl -n auction rollout status "deploy/bidder-$id" --timeout=60s
done
kubectl -n auction get pods -l app=bidder -o wide