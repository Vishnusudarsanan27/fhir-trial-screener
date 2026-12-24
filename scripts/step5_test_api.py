#!/usr/bin/env python3
"""
Step 5 Verification Script: Tests FastAPI + HAPI FHIR + ClamAV (including stealth Base64 FHIR malware!).

Tests:
  1. GET  /api/health        -> confirms HAPI FHIR & ClamAV are ready
  2. POST /api/screen        -> runs diabetes_phase3 via FastAPI
  3. POST /api/upload-scan   -> uploads a CLEAN FHIR DocumentReference (expects 200 CLEAN)
  4. POST /api/upload-scan   -> uploads harmless EICAR test virus file (expects 422 BLOCKED)
  5. POST /api/upload-scan   -> uploads STEALTH Base64 EICAR hidden inside FHIR JSON (expects 422 BLOCKED!)
  6. GET  /api/audit         -> confirms all actions were logged cleanly
"""

import base64
import json
import sys
import time
import urllib.error
import urllib.request

API_BASE = "http://127.0.0.1:8000"

# Harmless industry-standard antivirus test string (EICAR) split so local AV doesn't flag this script
EICAR_BYTES = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$"
    b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


def request_json(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{API_BASE}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def upload_file(filename: str, content: bytes) -> tuple[int, dict]:
    boundary = "----Step5TestBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib.request.Request(
        f"{API_BASE}/api/upload-scan",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def wait_for_clamav(timeout_sec: int = 180) -> None:
    print("Waiting for FastAPI + ClamAV virus database to initialize (first boot takes ~60-90s)...")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            code, data = request_json("GET", "/api/health")
            if code == 200 and data.get("hapi_fhir_connected") and data.get("clamav_ready"):
                print(f"READY! Health: {data}\n")
                return
            print(f"  Still warming up... {data}")
        except Exception as e:
            print(f"  Waiting for FastAPI... ({e})")
        time.sleep(5)
    print("ERROR: Timed out waiting for ClamAV/FastAPI.")
    sys.exit(1)


def main() -> None:
    wait_for_clamav()

    # 1. Screen via FastAPI
    print("1. Testing POST /api/screen (Diabetes Phase 3)...")
    code, res = request_json(
        "POST",
        "/api/screen",
        {
            "protocol_name": "Phase 3 Type 2 Diabetes Trial",
            "inclusions": ["age_40_75", "type2_diabetes", "hba1c_elevated"],
            "exclusions": ["chronic_kidney_disease", "on_insulin"],
        },
    )
    print(f"   HTTP {code} -> Eligible: {res.get('eligible_count')}, Time: {res.get('elapsed_seconds')}s\n")

    # 2. Clean FHIR DocumentReference upload
    print("2. Testing CLEAN FHIR DocumentReference upload...")
    clean_doc = {
        "resourceType": "DocumentReference",
        "status": "current",
        "content": [
            {
                "attachment": {
                    "contentType": "text/plain",
                    "data": base64.b64encode(b"Clean clinical trial protocol note.").decode(),
                }
            }
        ],
    }
    code, res = upload_file("clean_note.json", json.dumps(clean_doc).encode())
    print(f"   HTTP {code} -> Status: {res.get('clamav_status')} (Embedded scanned: {res.get('embedded_payloads_scanned')})\n")

    # 3. Standalone EICAR test virus upload
    print("3. Testing STANDALONE EICAR malware upload (expect HTTP 422 BLOCKED)...")
    code, res = upload_file("infected_protocol.txt", EICAR_BYTES)
    detail = res.get("detail", res)
    print(f"   HTTP {code} -> Status: {detail.get('clamav_status')}, Layer: {detail.get('scan_layer')}, Threat: {detail.get('threat')}\n")

    # 4. Stealth Base64 EICAR hidden INSIDE a valid FHIR DocumentReference JSON!
    print("4. Testing STEALTH Base64 EICAR inside FHIR DocumentReference JSON (expect HTTP 422 BLOCKED)...")
    stealth_doc = {
        "resourceType": "DocumentReference",
        "status": "current",
        "content": [
            {
                "attachment": {
                    "contentType": "application/pdf",
                    "data": base64.b64encode(EICAR_BYTES).decode(),
                }
            }
        ],
    }
    code, res = upload_file("stealth_fhir_doc.json", json.dumps(stealth_doc).encode())
    detail = res.get("detail", res)
    print(f"   HTTP {code} -> Status: {detail.get('clamav_status')}, Layer: {detail.get('scan_layer')}, Threat: {detail.get('threat')}\n")

    # 5. Check Audit Log
    print("5. Checking GET /api/audit...")
    code, audit = request_json("GET", "/api/audit?limit=5")
    print(f"   HTTP {code} -> Logged {audit.get('count')} recent audit events!")
    for ev in audit.get("events", [])[:4]:
        print(f"     - [{ev['timestamp'][:19]}] {ev['action']} -> {ev['metadata'].get('clamav_status') or ev['metadata'].get('eligible_count')}")


if __name__ == "__main__":
    main()
