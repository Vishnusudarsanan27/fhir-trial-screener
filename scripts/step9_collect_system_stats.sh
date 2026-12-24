#!/usr/bin/env bash
# Collects PostgreSQL disk usage + live RAM/CPU across all 5 Docker containers
# and runs the Step 9 latency benchmark inside `fhir-fastapi`.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
REPORT_DIR="$PROJECT_DIR/reports"
mkdir -p "$REPORT_DIR"

echo "=== 1. Docker Container RAM & CPU Snapshot (All 5 Containers) ==="
docker stats --no-stream --format "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}" \
  fhir-postgres hapi-fhir fhir-clamav fhir-fastapi fhir-nginx \
  | tee "$REPORT_DIR/step9_docker_stats.txt"

echo ""
echo "=== 2. PostgreSQL Database Disk Size ==="
docker compose exec -T postgres psql -U hapi -d hapi -c \
  "SELECT pg_size_pretty(pg_database_size('hapi')) AS hapi_db_size;" \
  | tee "$REPORT_DIR/step9_postgres_size.txt"

echo ""
echo "=== 3. Running Step 9 Query & ClamAV Latency Benchmark ==="
docker compose up -d --build fastapi
docker compose exec fastapi python3 scripts/step9_benchmark.py
