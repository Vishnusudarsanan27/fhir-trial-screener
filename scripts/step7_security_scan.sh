#!/usr/bin/env bash
# Step 7 DevSecOps Security Scanning Suite (Trivy + OWASP ZAP)
# Runs both scanners inside Docker (no extra tools to install on your Mac!)
# Saves HTML & JSON reports into reports/ for your research paper!

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
REPORT_DIR="$PROJECT_DIR/reports"
mkdir -p "$REPORT_DIR"

echo "============================================================"
echo "1. Verifying Nginx Security Headers & Direct /fhir Block"
echo "============================================================"
echo "-> Checking Nginx security headers on http://127.0.0.1:8088/api/health :"
curl -sI "http://127.0.0.1:8088/api/health" | grep -iE "HTTP/|x-content-type|x-frame|content-security|strict-transport|referrer-policy|server:" || true

echo ""
echo "-> Confirming direct /fhir access is BLOCKED (expect HTTP 403):"
curl -s -o /dev/null -w "HTTP Status for /fhir/Patient: %{http_code}\n" "http://127.0.0.1:8088/fhir/Patient"

echo ""
echo "============================================================"
echo "2. Running Trivy Container Vulnerability Scan (CVE Audit)"
echo "============================================================"
IMAGE_NAME="$(docker inspect --format='{{.Config.Image}}' fhir-fastapi)"
echo "Scanning FastAPI Docker image: $IMAGE_NAME"
docker run --rm \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$REPORT_DIR:/reports" \
  aquasec/trivy:latest image \
  --severity HIGH,CRITICAL \
  --format table \
  "$IMAGE_NAME" | tee "$REPORT_DIR/trivy_fastapi_report.txt"

echo ""
echo "============================================================"
echo "3. Running OWASP ZAP Baseline Scan against Hardened Nginx"
echo "============================================================"
# Note: ZAP returns exit code 2 when warnings exist (normal), so we allow || true
docker run --rm \
  --network fhir-trial-screener_fhir-internal \
  -v "$REPORT_DIR:/zap/wrk:rw" \
  ghcr.io/zaproxy/zaproxy:stable \
  zap-baseline.py \
    -t http://nginx/api/health \
    -r zap_baseline_report.html \
    -J zap_baseline_report.json || true

echo ""
echo "============================================================"
echo "DONE! Security reports saved in: $REPORT_DIR"
echo "  - $REPORT_DIR/trivy_fastapi_report.txt"
echo "  - $REPORT_DIR/zap_baseline_report.html  (open in Chrome!)"
echo "  - $REPORT_DIR/zap_baseline_report.json"
echo "============================================================"
