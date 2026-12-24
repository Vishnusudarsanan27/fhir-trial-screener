"""
Step 5: FastAPI Orchestration & Security Gateway
  - Exposes YAML criteria catalog & protocols
  - Runs clinical trial eligibility funnels (Option A) with What-If threshold overrides
  - Verifies Firebase JWT tokens server-side (`verify_id_token`)
  - Scans uploaded files & embedded Base64 FHIR payloads via ClamAV
  - Writes zero-PHI audit logs to Firestore / local JSONL
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from api.clamav_client import ClamAVClient, deep_scan_upload
from api.firebase_auth import (
    FIREBASE_AUTH_REQUIRED,
    get_current_user,
    init_firebase,
    read_recent_audit_events,
    write_audit_event,
)
from engine.screener import FhirTrialScreener, load_criteria_catalog, load_protocols

FHIR_BASE_URL = os.getenv("FHIR_BASE_URL", "http://hapi-fhir:8080/fhir")
CLAMAV_HOST = os.getenv("CLAMAV_HOST", "clamav")
CLAMAV_PORT = int(os.getenv("CLAMAV_PORT", "3310"))
ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if o.strip()
]

app = FastAPI(
    title="FHIR Clinical Trial Eligibility & DevSecOps Gateway",
    version="0.5.0",
    description="HIPAA-aligned clinical trial cohort screening API with ClamAV scanning & audit trails.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

screener = FhirTrialScreener(fhir_base_url=FHIR_BASE_URL)
clamav = ClamAVClient(host=CLAMAV_HOST, port=CLAMAV_PORT)


class ScreenRequest(BaseModel):
    protocol_name: Optional[str] = "Custom Screening Query"
    inclusions: List[str] = Field(..., min_length=1)
    exclusions: List[str] = Field(default_factory=list)
    overrides: Dict[str, float] = Field(default_factory=dict)


@app.get("/api/health")
def health_check() -> Dict[str, Any]:
    fhir_ok = False
    try:
        req = urllib.request.Request(
            f"{FHIR_BASE_URL}/metadata", headers={"Accept": "application/fhir+json"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            fhir_ok = resp.status == 200
    except Exception:
        fhir_ok = False

    return {
        "status": "ok" if fhir_ok else "degraded",
        "hapi_fhir_connected": fhir_ok,
        "clamav_ready": clamav.ping(),
        "firebase_auth_required": FIREBASE_AUTH_REQUIRED,
        "firebase_admin_initialized": init_firebase(),
    }


@app.get("/api/criteria")
def list_criteria(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    catalog = load_criteria_catalog()
    return {"count": len(catalog), "criteria": catalog}


@app.get("/api/protocols")
def list_protocols(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    protocols = load_protocols()
    return {"count": len(protocols), "protocols": protocols}


@app.post("/api/screen")
def run_screening(
    payload: ScreenRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        result = screener.run_funnel(
            inclusions=payload.inclusions,
            exclusions=payload.exclusions,
            overrides=payload.overrides,
        )
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"FHIR query error: {e}")

    # Zero-PHI audit log (only aggregate counts & criteria keys)
    write_audit_event(
        user=user,
        action="TRIAL_SCREEN_QUERY",
        metadata={
            "protocol_name": payload.protocol_name,
            "inclusions": payload.inclusions,
            "exclusions": payload.exclusions,
            "overrides": payload.overrides,
            "eligible_count": result["eligible_count"],
            "elapsed_seconds": result["elapsed_seconds"],
        },
    )

    # Return de-identified funnel response (omit raw patient IDs unless specifically needed)
    return {
        "protocol_name": payload.protocol_name,
        "eligible_count": result["eligible_count"],
        "gender_breakdown": result["gender_breakdown"],
        "steps": result["steps"],
        "elapsed_seconds": result["elapsed_seconds"],
    }


@app.post("/api/upload-scan")
async def upload_and_scan(
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Secure file airlock:
      1. Computes SHA-256 fingerprint
      2. Scans raw bytes + any embedded Base64 FHIR attachments via ClamAV
      3. Logs result to audit trail
      4. Blocks infected files with HTTP 422
    """
    raw_bytes = await file.read()
    if len(raw_bytes) > 10 * 1024 * 1024:  # 10 MB limit
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit")

    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
    filename = file.filename or "unnamed_upload"

    try:
        scan_result = deep_scan_upload(clamav, filename, raw_bytes)
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"ClamAV scanner unavailable (still initializing virus DB?): {e}",
        )

    audit_meta = {
        "filename": filename,
        "size_bytes": len(raw_bytes),
        "sha256": sha256_hash,
        "clamav_status": scan_result["status"],
        "scan_layer": scan_result["layer"],
        "threat": scan_result["threat"],
        "embedded_payloads_scanned": scan_result["embedded_payloads_scanned"],
    }
    write_audit_event(user=user, action="FILE_UPLOAD_SCAN", metadata=audit_meta)

    if scan_result["status"] != "CLEAN":
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Malware detected — file blocked before reaching HAPI FHIR!",
                **audit_meta,
            },
        )

    return {
        "message": "File passed ClamAV raw + embedded Base64 inspection.",
        **audit_meta,
    }


@app.get("/api/audit")
def get_audit_logs(
    limit: int = 25,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    events = read_recent_audit_events(limit=min(limit, 100))
    return {"count": len(events), "events": events}
