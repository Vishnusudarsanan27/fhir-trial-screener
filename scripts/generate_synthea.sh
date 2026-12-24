#!/usr/bin/env bash
# Generates synthetic FHIR R4 patients using MITRE Synthea inside Docker
# (No local Java installation required!)
#
# Usage:
#   bash scripts/generate_synthea.sh 100
#   bash scripts/generate_synthea.sh 1000

set -euo pipefail

COUNT="${1:-100}"
SEED="${2:-42}" # Fixed seed so your paper experiments are 100% reproducible

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
SYNTHEA_DIR="$PROJECT_DIR/data/synthea"
JAR_PATH="$SYNTHEA_DIR/synthea-with-dependencies.jar"
OUTPUT_DIR="$SYNTHEA_DIR/output"

mkdir -p "$SYNTHEA_DIR"

if [ ! -f "$JAR_PATH" ]; then
  echo "Downloading official MITRE Synthea JAR (one-time download)..."
  curl -fL "https://github.com/synthetichealth/synthea/releases/download/master-branch-latest/synthea-with-dependencies.jar" \
    -o "$JAR_PATH"
fi

# Clean old output so counts are exact
rm -rf "$OUTPUT_DIR"
mkdir -p "$OUTPUT_DIR"

echo "Generating $COUNT synthetic FHIR R4 patients (seed=$SEED) via Docker..."
docker run --rm \
  -v "$SYNTHEA_DIR:/work" \
  -w /work \
  eclipse-temurin:17-jre \
  java -jar /work/synthea-with-dependencies.jar \
    -p "$COUNT" \
    -s "$SEED" \
    --exporter.fhir.export=true \
    --exporter.hospital.fhir.export=true \
    --exporter.practitioner.fhir.export=true \
    --exporter.ccda.export=false \
    --exporter.csv.export=false \
    --exporter.baseDirectory=/work/output

echo ""
echo "Done! FHIR R4 bundles saved in: $OUTPUT_DIR/fhir"
ls -1 "$OUTPUT_DIR/fhir" | wc -l | xargs echo "Total JSON files created:"
