#!/usr/bin/env python3
"""
Step 2: Single-Criterion Screening (Age 40-75, Living Only) via Option A (FHIR REST Search)
        + 10-Chart Hand-Verification Audit.

Teaches & catches 4 classic FHIR screening pitfalls:
  1. FHIR pagination (HAPI returns only 20 records per page by default!)
  2. Exact age boundary math (a 75-year-old born 75y 11m ago is STILL age 75!)
  3. Deceased patients (Synthea includes deceased patients with `deceasedDateTime`)
  4. Leap-year birthdays (Feb 29)

Usage:
  python3 scripts/step2_age_filter.py
  python3 scripts/step2_age_filter.py --min-age 40 --max-age 75
"""

import argparse
import json
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

FHIR_BASE_URL = "http://127.0.0.1:8080/fhir"
PROJECT_DIR = Path(__file__).resolve().parent.parent
SYNTHEA_FHIR_DIR = PROJECT_DIR / "data" / "synthea" / "output" / "fhir"


def subtract_years(d: date, years: int) -> date:
    """Safely subtract `years` from date `d`, handling Feb 29 leap years."""
    try:
        return d.replace(year=d.year - years)
    except ValueError:
        # Feb 29 on a leap year -> Feb 28 on non-leap year
        return d.replace(year=d.year - years, day=28)


def exact_age_years(birth_date_str: str, as_of: date) -> int:
    """Calculate exact completed age in years on `as_of` date."""
    b = date.fromisoformat(birth_date_str)
    years = as_of.year - b.year
    if (as_of.month, as_of.day) < (b.month, b.day):
        years -= 1
    return years


def build_age_search_url(min_age: int, max_age: int, as_of: date, page_size: int = 100) -> str:
    """
    Build the exact FHIR R4 search URL for living patients with min_age <= age <= max_age.

    Boundary math:
      - age >= min_age  <=>  birthDate <= (as_of - min_age years)
      - age <= max_age  <=>  birthDate >  (as_of - (max_age + 1) years)
                             i.e., birthDate >= (as_of - (max_age + 1) years + 1 day)
    """
    latest_dob = subtract_years(as_of, min_age)
    earliest_dob = subtract_years(as_of, max_age + 1) + timedelta(days=1)

    # Note: HAPI FHIR disables `:missing` search indexing by default
    # (`index_missing_fields=DISABLED`), so `deceased:missing=true` returns 0 rows.
    # Instead, we query by birthdate range in FHIR and filter out deceased patients
    # (`deceasedDateTime` / `deceasedBoolean`) directly from the returned resources.
    params = [
        ("birthdate", f"ge{earliest_dob.isoformat()}"),
        ("birthdate", f"le{latest_dob.isoformat()}"),
        ("_count", str(page_size)),
    ]
    return f"{FHIR_BASE_URL}/Patient?{urllib.parse.urlencode(params)}"


def get_primary_identifier(pat: dict) -> str:
    """Return the patient's unique Synthea UUID (or first identifier / FHIR id)."""
    for ident in pat.get("identifier", []):
        if ident.get("system") == "https://github.com/synthetichealth/synthea" and ident.get("value"):
            return ident["value"]
    for ident in pat.get("identifier", []):
        if ident.get("value"):
            return ident["value"]
    return str(pat.get("id", ""))


def fetch_all_matching_patients(search_url: str) -> Tuple[Set[str], Dict[str, dict], int]:
    """
    Follow FHIR pagination (`link[relation=next]`) until all pages are fetched.
    Returns:
      - set of unique matching Patient identifiers (one per patient)
      - dict mapping identifier value -> Patient resource
      - number of pages fetched
    """
    matched_identifiers: Set[str] = set()
    by_identifier: Dict[str, dict] = {}
    pages = 0
    next_url: Optional[str] = search_url

    while next_url:
        pages += 1
        req = urllib.request.Request(next_url, headers={"Accept": "application/fhir+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            bundle = json.loads(resp.read().decode("utf-8"))

        for entry in bundle.get("entry", []):
            res = entry.get("resource", {})
            if res.get("resourceType") != "Patient":
                continue
            # Double-check living status defensively
            if res.get("deceasedDateTime") or res.get("deceasedBoolean") is True:
                continue
            uid = get_primary_identifier(res)
            if uid:
                matched_identifiers.add(uid)
                by_identifier[uid] = res

        # Find pagination "next" link
        next_url = None
        for link in bundle.get("link", []):
            if link.get("relation") == "next":
                next_url = link.get("url")
                break

    return matched_identifiers, by_identifier, pages


def extract_patient_from_synthea_file(file_path: Path) -> Optional[dict]:
    """Read a raw Synthea JSON bundle file and extract its Patient resource."""
    data = json.loads(file_path.read_text(encoding="utf-8"))
    for entry in data.get("entry", []):
        res = entry.get("resource", {})
        if res.get("resourceType") == "Patient":
            return res
    return None


def pick_10_diverse_charts(min_age: int, max_age: int, as_of: date) -> List[Tuple[Path, dict, str]]:
    """
    Select 10 diverse raw Synthea patient files for hand verification:
      - 3 eligible living patients (including near-boundary ages if available)
      - 2 too-young living patients (< min_age)
      - 2 too-old living patients (> max_age)
      - 3 deceased patients (including deceased patients who WOULD have matched age!)
    """
    patient_files = [
        f
        for f in sorted(SYNTHEA_FHIR_DIR.glob("*.json"))
        if not f.name.startswith("hospitalInformation")
        and not f.name.startswith("practitionerInformation")
    ]

    buckets: Dict[str, List[Tuple[Path, dict, str]]] = {
        "eligible": [],
        "too_young": [],
        "too_old": [],
        "deceased": [],
    }

    for f in patient_files:
        pat = extract_patient_from_synthea_file(f)
        if not pat or not pat.get("birthDate"):
            continue
        is_dead = bool(pat.get("deceasedDateTime") or pat.get("deceasedBoolean") is True)
        age = exact_age_years(pat["birthDate"], as_of)

        if is_dead and len(buckets["deceased"]) < 3:
            buckets["deceased"].append((f, pat, "Deceased"))
        elif not is_dead and min_age <= age <= max_age and len(buckets["eligible"]) < 3:
            buckets["eligible"].append((f, pat, "Eligible"))
        elif not is_dead and age < min_age and len(buckets["too_young"]) < 2:
            buckets["too_young"].append((f, pat, f"Age < {min_age}"))
        elif not is_dead and age > max_age and len(buckets["too_old"]) < 2:
            buckets["too_old"].append((f, pat, f"Age > {max_age}"))

        total_picked = sum(len(v) for v in buckets.values())
        if total_picked >= 10:
            break

    return (
        buckets["eligible"]
        + buckets["too_young"]
        + buckets["too_old"]
        + buckets["deceased"]
    )[:10]


def format_name(pat: dict) -> str:
    names = pat.get("name", [])
    if not names:
        return "Unknown"
    given = " ".join(names[0].get("given", []))
    family = names[0].get("family", "")
    return f"{given} {family}".strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 2: Age Filter + 10-Chart Hand Verification")
    parser.add_argument("--min-age", type=int, default=40, help="Minimum age (inclusive)")
    parser.add_argument("--max-age", type=int, default=75, help="Maximum age (inclusive)")
    parser.add_argument(
        "--as-of",
        type=str,
        default=date.today().isoformat(),
        help="Reference date YYYY-MM-DD (default: today)",
    )
    args = parser.parse_args()

    as_of = date.fromisoformat(args.as_of)
    search_url = build_age_search_url(args.min_age, args.max_age, as_of)

    print("=== Step 2: Single-Criterion Age Filter (Option A: FHIR REST Search) ===")
    print(f"Rule           : Living patients, age {args.min_age} to {args.max_age} (as of {as_of})")
    print(f"FHIR Query URL : {search_url}\n")

    matched_ids, _, pages = fetch_all_matching_patients(search_url)
    print(f"Pages fetched from HAPI FHIR : {pages}")
    print(f"Matching living patients     : {len(matched_ids)}\n")

    print("=== 10-Chart Hand-Verification Audit ===")
    charts = pick_10_diverse_charts(args.min_age, args.max_age, as_of)

    header = f"{'#':<3} {'Patient Name':<22} {'BirthDate':<12} {'Age':<4} {'Deceased?':<10} {'Expected':<10} {'FHIR Result':<12} {'Match?'}"
    print(header)
    print("-" * len(header))

    agreements = 0
    for idx, (file_path, pat, reason) in enumerate(charts, start=1):
        name = format_name(pat)[:21]
        dob = pat["birthDate"]
        age = exact_age_years(dob, as_of)
        is_dead = bool(pat.get("deceasedDateTime") or pat.get("deceasedBoolean") is True)
        expected_include = (not is_dead) and (args.min_age <= age <= args.max_age)

        ident = get_primary_identifier(pat)
        fhir_include = ident in matched_ids

        agree = expected_include == fhir_include
        if agree:
            agreements += 1

        print(
            f"{idx:<3} {name:<22} {dob:<12} {age:<4} "
            f"{'YES' if is_dead else 'NO':<10} "
            f"{'INCLUDE' if expected_include else 'EXCLUDE':<10} "
            f"{'INCLUDE' if fhir_include else 'EXCLUDE':<12} "
            f"{'PASS' if agree else 'MISMATCH!'}"
        )

    print("-" * len(header))
    print(f"\nVerification Score: {agreements}/{len(charts)} charts match!")
    print("\nRaw Synthea JSON files used (open any of these to double-check by hand):")
    for idx, (file_path, _, reason) in enumerate(charts, start=1):
        print(f"  {idx:>2}. [{reason:<10}] {file_path.name}")


if __name__ == "__main__":
    main()
