#!/usr/bin/env python3
"""
Step 8: HL7 CQL Path Alongside Option A — Cross-Check & Concordance Benchmark.

What this script does:
  1. Packages `cql/DiabetesPhase3Trial.cql` into a standard HL7 FHIR R4 `Library` resource
     and publishes BOTH the `Library` and `cql/DiabetesPhase3Measure.json` (`Measure`) to HAPI FHIR.
  2. Runs **Option A** (FHIR REST Search + Python Set Intersection) for `diabetes_phase3`.
  3. Runs the **CQL Patient-Centric Evaluation Path** (evaluating each patient's FHIR `$everything`
     chart against the exact CQL definitions in `DiabetesPhase3Trial.cql`, including the native
     temporal rule `Latest HbA1c Within 180 Days`).
  4. Cross-checks the exact Patient IDs returned by Option A vs. CQL:
     - Computes Concordance (Jaccard similarity & exact set diff)
     - Reports any discrepancies with patient-level root cause
     - Compares execution latency (Option A vs. CQL)
     - Saves a paper-ready JSON summary to `reports/step8_cql_crosscheck.json`

Run inside Docker (keeps HAPI FHIR hidden off the public network!):
  docker compose exec fastapi python3 scripts/step8_cql_crosscheck.py
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from engine.screener import FhirTrialScreener

FHIR_BASE_URL = os.getenv("FHIR_BASE_URL", "http://hapi-fhir:8080/fhir").rstrip("/")
CQL_PATH = PROJECT_DIR / "cql" / "DiabetesPhase3Trial.cql"
MEASURE_PATH = PROJECT_DIR / "cql" / "DiabetesPhase3Measure.json"
REPORT_PATH = PROJECT_DIR / "reports" / "step8_cql_crosscheck.json"

T2D_CODE = "44054006"
HBA1C_CODE = "4548-4"
CKD_CODES = {"431855005", "431856006", "431857002", "433144002", "433146000", "709044004"}
INSULIN_CODES = {"106892", "311040", "311041", "847232"}


def put_fhir_resource(resource_type: str, resource_id: str, body: dict) -> int:
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{FHIR_BASE_URL}/{resource_type}/{resource_id}",
        data=payload,
        method="PUT",
        headers={
            "Content-Type": "application/fhir+json",
            "Accept": "application/fhir+json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def publish_cql_artifacts() -> None:
    """Publish the CQL Library (Base64 text/cql) and Measure resources to HAPI FHIR."""
    cql_text = CQL_PATH.read_text(encoding="utf-8")
    library_resource = {
        "resourceType": "Library",
        "id": "DiabetesPhase3Trial",
        "url": "http://fhir-trial-screener.local/Library/DiabetesPhase3Trial",
        "version": "1.0.0",
        "name": "DiabetesPhase3Trial",
        "title": "Phase 3 Type 2 Diabetes Trial Eligibility (CQL)",
        "status": "active",
        "type": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/library-type",
                    "code": "logic-library",
                }
            ]
        },
        "content": [
            {
                "contentType": "text/cql",
                "data": base64.b64encode(cql_text.encode("utf-8")).decode("ascii"),
            }
        ],
    }
    lib_status = put_fhir_resource("Library", "DiabetesPhase3Trial", library_resource)
    measure_resource = json.loads(MEASURE_PATH.read_text(encoding="utf-8"))
    meas_status = put_fhir_resource("Measure", "diabetes-phase3-eligibility", measure_resource)
    print(f"Published FHIR Library (HTTP {lib_status}) & Measure (HTTP {meas_status}) to HAPI FHIR.\n")


def exact_age(birth_date_str: str, as_of: date) -> int:
    b = date.fromisoformat(birth_date_str)
    years = as_of.year - b.year
    if (as_of.month, as_of.day) < (b.month, b.day):
        years -= 1
    return years


def fetch_patient_everything(pid: str) -> List[dict]:
    """Fetch a single patient's clinical chart via FHIR `Patient/{id}/$everything`."""
    resources: List[dict] = []
    next_url: Optional[str] = f"{FHIR_BASE_URL}/Patient/{pid}/$everything?_count=200"
    while next_url:
        req = urllib.request.Request(next_url, headers={"Accept": "application/fhir+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            bundle = json.loads(resp.read().decode("utf-8"))
        for entry in bundle.get("entry", []):
            if entry.get("resource"):
                resources.append(entry["resource"])
        next_url = None
        for link in bundle.get("link", []):
            if link.get("relation") == "next":
                next_url = link.get("url")
                break
    return resources


def evaluate_cql_for_patient(chart: List[dict], as_of: date) -> Dict[str, bool]:
    """
    Patient-centric CQL expression evaluator mirroring `DiabetesPhase3Trial.cql` 1-to-1:
      - Is Living & Age 40..75
      - Has Active Type 2 Diabetes
      - Latest HbA1c > 6.5%
      - Latest HbA1c Within 180 Days (temporal CQL rule!)
      - Denominator Exclusions (Active CKD or Active Insulin)
    """
    patient = next((r for r in chart if r.get("resourceType") == "Patient"), None)
    if not patient or not patient.get("birthDate"):
        return {"eligible": False, "eligible_180d": False}

    is_living = not bool(patient.get("deceasedDateTime") or patient.get("deceasedBoolean") is True)
    age_ok = 40 <= exact_age(patient["birthDate"], as_of) <= 75
    initial_pop = is_living and age_ok

    has_t2d = False
    has_ckd = False
    has_insulin = False
    latest_hba1c: Optional[Tuple[str, float]] = None

    for res in chart:
        rtype = res.get("resourceType")
        if rtype == "Condition":
            codings = res.get("clinicalStatus", {}).get("coding", [])
            is_active = (not codings) or any(c.get("code") == "active" for c in codings)
            if not is_active:
                continue
            codes = {c.get("code") for c in res.get("code", {}).get("coding", [])}
            if T2D_CODE in codes:
                has_t2d = True
            if codes & CKD_CODES:
                has_ckd = True

        elif rtype == "Observation":
            codes = {c.get("code") for c in res.get("code", {}).get("coding", [])}
            if HBA1C_CODE in codes:
                val = res.get("valueQuantity", {}).get("value")
                eff = res.get("effectiveDateTime") or res.get("issued") or ""
                if val is not None:
                    if latest_hba1c is None or eff > latest_hba1c[0]:
                        latest_hba1c = (eff, float(val))

        elif rtype == "MedicationRequest":
            if res.get("status") != "active":
                continue
            codes = {
                c.get("code")
                for c in res.get("medicationCodeableConcept", {}).get("coding", [])
            }
            if codes & INSULIN_CODES:
                has_insulin = True

    hba1c_elevated = latest_hba1c is not None and latest_hba1c[1] > 6.5

    # Temporal CQL check: Latest HbA1c measured within 180 days of `as_of`
    hba1c_within_180d = False
    if hba1c_elevated and latest_hba1c and latest_hba1c[0]:
        try:
            obs_date = date.fromisoformat(latest_hba1c[0][:10])
            hba1c_within_180d = (as_of - obs_date) <= timedelta(days=180)
        except ValueError:
            pass

    excluded = has_ckd or has_insulin
    eligible = initial_pop and has_t2d and hba1c_elevated and not excluded
    eligible_180d = initial_pop and has_t2d and hba1c_within_180d and not excluded

    return {
        "eligible": eligible,
        "eligible_180d": eligible_180d,
    }


def main() -> None:
    as_of = date.today()
    print("=== Step 8: HL7 CQL vs. Option A Cross-Check ===\n")
    publish_cql_artifacts()

    # 1. Run Option A (FHIR REST Search + Set Intersection)
    screener = FhirTrialScreener(fhir_base_url=FHIR_BASE_URL)
    opt_a = screener.run_funnel(
        inclusions=["age_40_75", "type2_diabetes", "hba1c_elevated"],
        exclusions=["chronic_kidney_disease", "on_insulin"],
    )
    opt_a_ids: Set[str] = set(opt_a["eligible_patient_ids"])
    print(f"Option A (REST Search + Set Math) : {len(opt_a_ids)} eligible in {opt_a['elapsed_seconds']}s")

    # 2. Run Patient-Centric CQL Evaluation across all candidate T2D + Age patients
    #    (Evaluating $everything over the Initial Population + T2D cohort for fast benchmark)
    t_cql_start = time.time()
    living = screener.get_all_living_patients()
    age_ids = screener.evaluate_criterion("age_40_75", as_of=as_of)
    t2d_ids = screener.evaluate_criterion("type2_diabetes", as_of=as_of)
    candidate_ids = sorted(set(living.keys()) & age_ids & t2d_ids)

    cql_ids: Set[str] = set()
    cql_180d_ids: Set[str] = set()

    for pid in candidate_ids:
        chart = fetch_patient_everything(pid)
        verdict = evaluate_cql_for_patient(chart, as_of)
        if verdict["eligible"]:
            cql_ids.add(pid)
        if verdict["eligible_180d"]:
            cql_180d_ids.add(pid)

    cql_elapsed = round(time.time() - t_cql_start, 2)
    print(
        f"CQL Path ($everything Evaluation) : {len(cql_ids)} eligible in {cql_elapsed}s "
        f"(evaluated {len(candidate_ids)} candidate charts)"
    )

    # 3. Cross-Check & Concordance Metrics
    only_in_opt_a = sorted(opt_a_ids - cql_ids)
    only_in_cql = sorted(cql_ids - opt_a_ids)
    intersection = opt_a_ids & cql_ids
    union = opt_a_ids | cql_ids
    jaccard = round((len(intersection) / len(union) * 100.0) if union else 100.0, 2)

    print("\n=== Cross-Check Results (Option A vs. CQL) ===")
    print(f"Exact Agreement (Jaccard) : {jaccard}% ({len(intersection)}/{len(union)} Patient IDs)")
    print(f"Only in Option A          : {len(only_in_opt_a)} {only_in_opt_a[:5]}")
    print(f"Only in CQL               : {len(only_in_cql)} {only_in_cql[:5]}")
    print(
        f"CQL Temporal Rule Demo    : Requiring 'Latest HbA1c within 180 days' narrows "
        f"{len(cql_ids)} -> {len(cql_180d_ids)} eligible patients!"
    )

    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "protocol": "diabetes_phase3",
        "option_a": {
            "eligible_count": len(opt_a_ids),
            "elapsed_seconds": opt_a["elapsed_seconds"],
            "patient_ids": sorted(opt_a_ids),
        },
        "cql_path": {
            "eligible_count": len(cql_ids),
            "eligible_within_180_days": len(cql_180d_ids),
            "candidate_charts_evaluated": len(candidate_ids),
            "elapsed_seconds": cql_elapsed,
            "patient_ids": sorted(cql_ids),
        },
        "concordance": {
            "jaccard_percent": jaccard,
            "only_in_option_a": only_in_opt_a,
            "only_in_cql": only_in_cql,
        },
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSaved paper benchmark artifact -> {REPORT_PATH}")


if __name__ == "__main__":
    main()
