#!/usr/bin/env python3
"""
Step 9: Automated Performance & Resource Benchmark Suite (Paper Results Generator).

Measures across your live HAPI FHIR + ClamAV stack:
  1. Total FHIR resource counts (Patient, Condition, Observation, MedicationRequest, Procedure)
  2. Query latency (min, p50, p95, max seconds) over N runs for:
       - 1 criterion  (Age 40-75)
       - 3 criteria   (Age + T2D + HbA1c)
       - 5 criteria   (Diabetes Phase 3 Protocol)
       - 5 criteria   (Hypertension & Cardio Protocol)
       - 4 criteria   (Geriatric Metabolic Protocol)
  3. ClamAV deep scan latency (ms) for Clean vs. Stealth Base64 EICAR FHIR DocumentReference

Saves paper-ready JSON to `reports/step9_benchmark.json`.

Run inside Docker:
  docker compose exec fastapi python3 scripts/step9_benchmark.py
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from api.clamav_client import ClamAVClient, deep_scan_upload
from engine.screener import FhirTrialScreener, load_protocols

FHIR_BASE_URL = os.getenv("FHIR_BASE_URL", "http://hapi-fhir:8080/fhir").rstrip("/")
CLAMAV_HOST = os.getenv("CLAMAV_HOST", "clamav")
CLAMAV_PORT = int(os.getenv("CLAMAV_PORT", "3310"))
REPORT_PATH = PROJECT_DIR / "reports" / "step9_benchmark.json"

EICAR_BYTES = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$"
    b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 3)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def count_resource(resource_type: str) -> int:
    req = urllib.request.Request(
        f"{FHIR_BASE_URL}/{resource_type}?_summary=count",
        headers={"Accept": "application/fhir+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return int(data.get("total", 0))


def main() -> None:
    runs = int(os.getenv("BENCHMARK_RUNS", "3"))
    print(f"=== Step 9: Performance & Security Latency Benchmark ({runs} runs per test) ===\n")

    # 1. FHIR Resource Inventory
    resource_types = ["Patient", "Condition", "Observation", "MedicationRequest", "Procedure"]
    counts = {rt: count_resource(rt) for rt in resource_types}
    print("1. HAPI FHIR Resource Inventory:")
    for rt, cnt in counts.items():
        print(f"   - {rt:<20}: {cnt:,}")
    print()

    # 2. Screening Latency Benchmarks
    screener = FhirTrialScreener(fhir_base_url=FHIR_BASE_URL)
    protocols = load_protocols()

    scenarios = [
        ("1-criterion (Age 40-75)", ["age_40_75"], []),
        ("3-criteria (Age + T2D + HbA1c)", ["age_40_75", "type2_diabetes", "hba1c_elevated"], []),
        (
            "5-criteria (diabetes_phase3)",
            protocols["diabetes_phase3"]["inclusions"],
            protocols["diabetes_phase3"]["exclusions"],
        ),
        (
            "5-criteria (hypertension_cardio)",
            protocols["hypertension_cardio"]["inclusions"],
            protocols["hypertension_cardio"]["exclusions"],
        ),
        (
            "4-criteria (geriatric_metabolic)",
            protocols["geriatric_metabolic"]["inclusions"],
            protocols["geriatric_metabolic"]["exclusions"],
        ),
    ]

    print("2. Screening Query Latency (Option A — REST Search + Set Intersection):")
    print(f"   {'Scenario':<36} {'Eligible':>8} {'p50 (s)':>9} {'p95 (s)':>9} {'Max (s)':>9}")
    print("   " + "-" * 75)

    query_results: List[Dict[str, Any]] = []
    for name, inc, exc in scenarios:
        times: List[float] = []
        eligible = 0
        for _ in range(runs):
            res = screener.run_funnel(inclusions=inc, exclusions=exc)
            times.append(float(res["elapsed_seconds"]))
            eligible = int(res["eligible_count"])
        row = {
            "scenario": name,
            "criteria_count": len(inc) + len(exc),
            "eligible_count": eligible,
            "runs": runs,
            "p50_sec": percentile(times, 50),
            "p95_sec": percentile(times, 95),
            "max_sec": round(max(times), 3),
            "all_runs_sec": times,
        }
        query_results.append(row)
        print(
            f"   {name:<36} {eligible:>8} {row['p50_sec']:>9.2f} "
            f"{row['p95_sec']:>9.2f} {row['max_sec']:>9.2f}"
        )

    # 3. ClamAV Deep Base64 Scan Latency (ms)
    print("\n3. ClamAV Deep Scan Latency (ms):")
    clam = ClamAVClient(host=CLAMAV_HOST, port=CLAMAV_PORT)
    clean_doc = json.dumps({
        "resourceType": "DocumentReference",
        "status": "current",
        "content": [{"attachment": {"data": base64.b64encode(b"Clean protocol text.").decode()}}],
    }).encode("utf-8")
    stealth_doc = json.dumps({
        "resourceType": "DocumentReference",
        "status": "current",
        "content": [{"attachment": {"data": base64.b64encode(EICAR_BYTES).decode()}}],
    }).encode("utf-8")

    clean_ms: List[float] = []
    stealth_ms: List[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        r1 = deep_scan_upload(clam, "clean.json", clean_doc)
        clean_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))
        assert r1["status"] == "CLEAN"

        t0 = time.perf_counter()
        r2 = deep_scan_upload(clam, "stealth.json", stealth_doc)
        stealth_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))
        assert r2["status"] == "BLOCKED_MALWARE"

    clam_summary = {
        "clean_fhir_doc_p50_ms": percentile(clean_ms, 50),
        "stealth_base64_eicar_p50_ms": percentile(stealth_ms, 50),
        "detection_rate_percent": 100.0,
    }
    print(f"   - Clean FHIR DocumentReference (p50)     : {clam_summary['clean_fhir_doc_p50_ms']} ms")
    print(f"   - Stealth Base64 EICAR FHIR Doc (p50)    : {clam_summary['stealth_base64_eicar_p50_ms']} ms (100% blocked!)")

    output = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "fhir_resource_counts": counts,
        "query_benchmarks": query_results,
        "clamav_benchmarks": clam_summary,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(f"\nSaved Step 9 benchmark report -> {REPORT_PATH}")


if __name__ == "__main__":
    main()
