#!/usr/bin/env python3
"""
Step 1 Loader: Uploads Synthea FHIR R4 bundles into HAPI FHIR in the right order.

Order matters:
  1. hospitalInformation*.json
  2. practitionerInformation*.json
  3. All patient bundle *.json files

Uses only Python's standard library (no pip install needed).
"""

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FHIR_BASE_URL = "http://127.0.0.1:8080/fhir"
PROJECT_DIR = Path(__file__).resolve().parent.parent
FHIR_DIR = PROJECT_DIR / "data" / "synthea" / "output" / "fhir"


def check_server_ready(timeout_sec: int = 120) -> None:
    """Wait until HAPI FHIR responds to /metadata."""
    print(f"Checking HAPI FHIR at {FHIR_BASE_URL}/metadata ...")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            req = urllib.request.Request(
                f"{FHIR_BASE_URL}/metadata",
                headers={"Accept": "application/fhir+json"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 200:
                    print("HAPI FHIR is UP and ready!\n")
                    return
        except Exception:
            pass
        time.sleep(3)
    print("ERROR: HAPI FHIR did not respond in time. Is Docker running?")
    sys.exit(1)


def post_bundle(file_path: Path) -> bool:
    """POST a single FHIR transaction Bundle JSON file to HAPI FHIR."""
    payload = file_path.read_bytes()
    req = urllib.request.Request(
        FHIR_BASE_URL,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/fhir+json",
            "Accept": "application/fhir+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:300]
        print(f"  [FAIL] {file_path.name} -> HTTP {e.code}: {body}")
        return False
    except Exception as e:
        print(f"  [FAIL] {file_path.name} -> {e}")
        return False


def get_patient_count() -> int:
    """Query HAPI FHIR for total Patient count."""
    req = urllib.request.Request(
        f"{FHIR_BASE_URL}/Patient?_summary=count",
        headers={"Accept": "application/fhir+json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return int(data.get("total", 0))


def main() -> None:
    start_from = 1
    if len(sys.argv) >= 3 and sys.argv[1] == "--start-from":
        start_from = max(1, int(sys.argv[2]))

    if not FHIR_DIR.exists():
        print(f"ERROR: Folder not found: {FHIR_DIR}")
        print("Run `bash scripts/generate_synthea.sh 100` first.")
        sys.exit(1)

    check_server_ready()

    all_files = sorted(FHIR_DIR.glob("*.json"))
    hospitals = [f for f in all_files if f.name.startswith("hospitalInformation")]
    practitioners = [f for f in all_files if f.name.startswith("practitionerInformation")]
    patients = [
        f
        for f in all_files
        if not f.name.startswith("hospitalInformation")
        and not f.name.startswith("practitionerInformation")
    ]

    ordered_files = hospitals + practitioners + patients
    print(
        f"Found {len(hospitals)} hospital, {len(practitioners)} practitioner, "
        f"and {len(patients)} patient bundles."
    )
    if start_from > 1:
        print(f"Resuming from file #{start_from} of {len(ordered_files)}...")

    start = time.time()
    ok, failed = 0, 0

    for idx, file_path in enumerate(ordered_files[start_from - 1 :], start=start_from):
        success = post_bundle(file_path)
        if success:
            ok += 1
        else:
            failed += 1
        if idx % 10 == 0 or idx == len(ordered_files):
            print(f"  Progress: {idx}/{len(ordered_files)} uploaded (ok={ok}, failed={failed})")

    elapsed = time.time() - start
    total_patients = get_patient_count()

    print("\n=== Step 1 Verification ===")
    print(f"Upload time   : {elapsed:.1f} seconds")
    print(f"Files OK/Fail : {ok} OK / {failed} Failed")
    print(f"HAPI FHIR Patient?_summary=count -> total: {total_patients}")


if __name__ == "__main__":
    main()
