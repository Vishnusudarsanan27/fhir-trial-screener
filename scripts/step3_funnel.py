#!/usr/bin/env python3
"""
Step 3: Multi-Criteria Clinical Trial Eligibility Funnel (Option A: FHIR REST + Set Intersection)

Evaluates 4 clinical rules across 3 FHIR resource types (Patient, Condition, Observation):
  1. [Inclusion] Age 40-75 (living patients only)             -> Patient
  2. [Inclusion] Active Type 2 Diabetes (SNOMED 44054006)     -> Condition
  3. [Inclusion] Most Recent HbA1c > 7.0% (LOINC 4548-4)      -> Observation
  4. [Exclusion] Active Chronic Kidney Disease (SNOMED CKD)   -> Condition (Set Difference)

Also demonstrates:
  - Clinical nuance: "Most Recent HbA1c" vs. "Any Historical HbA1c"
  - Instant "What-If" threshold test (HbA1c > 6.5% vs > 7.0%)
  - Basic gender breakdown of the final eligible cohort

Uses only Python's standard library (no pip install needed).
"""

import argparse
import json
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

FHIR_BASE_URL = "http://127.0.0.1:8080/fhir"

# Standard clinical codes used in Synthea FHIR R4
SNOMED_SYSTEM = "http://snomed.info/sct"
LOINC_SYSTEM = "http://loinc.org"

T2D_SNOMED_CODES = ["44054006"]  # Diabetes mellitus type 2 (disorder)
HBA1C_LOINC_CODE = "4548-4"      # Hemoglobin A1c/Hemoglobin.total in Blood
CKD_SNOMED_CODES = [
    "431855005",  # CKD stage 1
    "431856006",  # CKD stage 2
    "431857002",  # CKD stage 3
    "433144002",  # CKD stage 4
    "433146000",  # CKD stage 5
    "709044004",  # Chronic kidney disease
]


def fetch_all_resources(url: str) -> List[dict]:
    """Fetch all FHIR resources across all pagination pages (`link[relation=next]`)."""
    resources: List[dict] = []
    next_url: Optional[str] = url
    while next_url:
        req = urllib.request.Request(next_url, headers={"Accept": "application/fhir+json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            bundle = json.loads(resp.read().decode("utf-8"))
        for entry in bundle.get("entry", []):
            res = entry.get("resource")
            if res:
                resources.append(res)
        next_url = None
        for link in bundle.get("link", []):
            if link.get("relation") == "next":
                next_url = link.get("url")
                break
    return resources


def subtract_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:
        return d.replace(year=d.year - years, day=28)


def extract_patient_ref_id(resource: dict) -> Optional[str]:
    """Extract '123' from resource.subject.reference == 'Patient/123'."""
    ref = resource.get("subject", {}).get("reference", "")
    if ref.startswith("Patient/"):
        return ref.split("/", 1)[1]
    return None


def is_active_condition(cond: dict) -> bool:
    """Return True if Condition.clinicalStatus is active (or unspecified)."""
    codings = cond.get("clinicalStatus", {}).get("coding", [])
    if not codings:
        return True
    return any(c.get("code") == "active" for c in codings)


def get_all_living_patients() -> Dict[str, dict]:
    """Return dict of {fhir_patient_id: Patient_resource} for all living patients."""
    url = f"{FHIR_BASE_URL}/Patient?_count=200"
    patients = fetch_all_resources(url)
    living: Dict[str, dict] = {}
    for p in patients:
        if p.get("resourceType") != "Patient":
            continue
        if p.get("deceasedDateTime") or p.get("deceasedBoolean") is True:
            continue
        pid = str(p.get("id", ""))
        if pid:
            living[pid] = p
    return living


def get_age_eligible_ids(min_age: int, max_age: int, as_of: date) -> Set[str]:
    """Query HAPI FHIR for living patients within [min_age, max_age]."""
    latest_dob = subtract_years(as_of, min_age)
    earliest_dob = subtract_years(as_of, max_age + 1) + timedelta(days=1)
    params = [
        ("birthdate", f"ge{earliest_dob.isoformat()}"),
        ("birthdate", f"le{latest_dob.isoformat()}"),
        ("_count", "200"),
    ]
    url = f"{FHIR_BASE_URL}/Patient?{urllib.parse.urlencode(params)}"
    patients = fetch_all_resources(url)
    ids: Set[str] = set()
    for p in patients:
        if p.get("deceasedDateTime") or p.get("deceasedBoolean") is True:
            continue
        pid = str(p.get("id", ""))
        if pid:
            ids.add(pid)
    return ids


def get_condition_patient_ids(snomed_codes: List[str]) -> Set[str]:
    """Query HAPI FHIR for patients with an ACTIVE Condition matching any SNOMED code."""
    code_param = ",".join(f"{SNOMED_SYSTEM}|{c}" for c in snomed_codes)
    params = [("code", code_param), ("_count", "200")]
    url = f"{FHIR_BASE_URL}/Condition?{urllib.parse.urlencode(params)}"
    conditions = fetch_all_resources(url)
    ids: Set[str] = set()
    for c in conditions:
        if not is_active_condition(c):
            continue
        pid = extract_patient_ref_id(c)
        if pid:
            ids.add(pid)
    return ids


def get_hba1c_patient_ids(min_value: float) -> Tuple[Set[str], Set[str]]:
    """
    Query all HbA1c Observations (LOINC 4548-4) and return TWO sets:
      1. latest_gt: patients whose MOST RECENT HbA1c > min_value (clinically accurate!)
      2. any_gt   : patients who EVER had an HbA1c > min_value (naive historical check)
    """
    params = [("code", f"{LOINC_SYSTEM}|{HBA1C_LOINC_CODE}"), ("_count", "200")]
    url = f"{FHIR_BASE_URL}/Observation?{urllib.parse.urlencode(params)}"
    observations = fetch_all_resources(url)

    latest_by_patient: Dict[str, Tuple[str, float]] = {}
    any_gt: Set[str] = set()

    for obs in observations:
        pid = extract_patient_ref_id(obs)
        vq = obs.get("valueQuantity", {})
        val = vq.get("value")
        eff_date = obs.get("effectiveDateTime") or obs.get("issued") or ""
        if not pid or val is None:
            continue
        val_f = float(val)
        if val_f > min_value:
            any_gt.add(pid)
        prev = latest_by_patient.get(pid)
        if prev is None or eff_date > prev[0]:
            latest_by_patient[pid] = (eff_date, val_f)

    latest_gt = {pid for pid, (_, v) in latest_by_patient.items() if v > min_value}
    return latest_gt, any_gt


def print_funnel(steps: List[Tuple[str, Set[str]]]) -> None:
    print(f"{'Step':<48} {'Remaining':>10} {'Dropped':>10} {'Drop %':>9}")
    print("-" * 81)
    prev_count: Optional[int] = None
    for label, current_set in steps:
        count = len(current_set)
        if prev_count is None:
            dropped_str = "-"
            pct_str = "-"
        else:
            dropped = prev_count - count
            pct = (dropped / prev_count * 100.0) if prev_count > 0 else 0.0
            dropped_str = f"-{dropped}"
            pct_str = f"{pct:.1f}%"
        print(f"{label:<48} {count:>10} {dropped_str:>10} {pct_str:>9}")
        prev_count = count
    print("-" * 81)


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 3: 3-Criteria Trial Funnel + Exclusion")
    parser.add_argument("--min-age", type=int, default=40)
    parser.add_argument("--max-age", type=int, default=75)
    parser.add_argument("--hba1c-gt", type=float, default=7.0, help="HbA1c threshold in percent")
    args = parser.parse_args()

    as_of = date.today()
    t0 = time.time()

    print("=== Step 3: Clinical Trial Eligibility Funnel (Option A: Set Intersection) ===\n")

    living_map = get_all_living_patients()
    s0_all_living = set(living_map.keys())

    s1_age = get_age_eligible_ids(args.min_age, args.max_age, as_of)
    s2_t2d = get_condition_patient_ids(T2D_SNOMED_CODES)
    s3_hba1c_latest, s3_hba1c_any = get_hba1c_patient_ids(args.hba1c_gt)
    s4_ckd_excl = get_condition_patient_ids(CKD_SNOMED_CODES)

    # Sequential Set Intersections & Exclusion (Set Difference)
    after_age = s0_all_living & s1_age
    after_t2d = after_age & s2_t2d
    after_hba1c = after_t2d & s3_hba1c_latest
    after_excl = after_hba1c - s4_ckd_excl

    elapsed = time.time() - t0

    print_funnel([
        ("0. All Living Patients in HAPI FHIR", s0_all_living),
        (f"1. [INC] Age {args.min_age}-{args.max_age} (Patient)", after_age),
        ("2. [INC] Active Type 2 Diabetes (Condition)", after_t2d),
        (f"3. [INC] Latest HbA1c > {args.hba1c_gt}% (Observation)", after_hba1c),
        ("4. [EXC] No Active CKD (Set Difference)", after_excl),
    ])

    # Highlight the clinical difference between "Latest" vs "Any Historical" lab
    naive_final = (after_t2d & s3_hba1c_any) - s4_ckd_excl
    print(f"\nQuery execution time : {elapsed:.2f} seconds")
    print(f"Final Eligible Cohort: {len(after_excl)} patients")
    print(
        f"Clinical Nuance Check: Using 'Latest HbA1c > {args.hba1c_gt}%' gives {len(after_excl)} patients, "
        f"vs. 'Any Historical HbA1c' = {len(naive_final)} patients."
    )

    # Quick Gender Diversity Breakdown
    gender_counts: Dict[str, int] = {}
    for pid in after_excl:
        g = living_map.get(pid, {}).get("gender", "unknown")
        gender_counts[g] = gender_counts.get(g, 0) + 1
    if after_excl:
        breakdown = ", ".join(f"{g}: {c} ({c/len(after_excl)*100:.1f}%)" for g, c in sorted(gender_counts.items()))
        print(f"Eligible Gender Split: {breakdown}")

    # Quick "What-If" Simulator Preview (relax HbA1c threshold to > 6.0%)
    s3_relaxed, _ = get_hba1c_patient_ids(6.0)
    relaxed_final = (after_t2d & s3_relaxed) - s4_ckd_excl
    print(
        f"What-If Preview      : Relaxing HbA1c from > {args.hba1c_gt}% to > 6.0% -> "
        f"{len(relaxed_final)} eligible patients (gain: +{len(relaxed_final) - len(after_excl)})."
    )


if __name__ == "__main__":
    main()
