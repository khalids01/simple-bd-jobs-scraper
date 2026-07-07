#!/usr/bin/env bash
set -euo pipefail

IMAGE_NAME="${IMAGE_NAME:-bd-job-scraper}"
CONTAINER_NAME="${CONTAINER_NAME:-bd-job-scraper}"
PORT_BIND="${PORT_BIND:-127.0.0.1:8010:8010}"

cd "$(dirname "$0")"

if docker ps -a --format '{{.Names}}' | grep -Fxq "$CONTAINER_NAME"; then
  docker rm -f "$CONTAINER_NAME"
fi

docker build -t "$IMAGE_NAME" .
docker run -d \
  --name "$CONTAINER_NAME" \
  -p "$PORT_BIND" \
  "$IMAGE_NAME"

docker ps --filter "name=^/${CONTAINER_NAME}$"
