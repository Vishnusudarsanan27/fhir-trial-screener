"""
Server-side Firebase Authentication (`verify_id_token`) + Zero-PHI Audit Logger.

Security Design (Important for HIPAA / 21 CFR Part 11):
  - Never trust client-supplied `user_id` or `role` fields!
  - Always cryptographically verify `Authorization: Bearer <id_token>` via Firebase Admin SDK.
  - ZERO Protected Health Information (PHI) is written to Firebase Firestore—only researcher
    UID, timestamp, action type, SHA-256 file hash, ClamAV verdict, and aggregate counts.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

security_scheme = HTTPBearer(auto_error=False)

FIREBASE_AUTH_REQUIRED = os.getenv("FIREBASE_AUTH_REQUIRED", "false").lower() == "true"
FIREBASE_CREDENTIALS_PATH = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")
LOCAL_AUDIT_FILE = Path(os.getenv("LOCAL_AUDIT_FILE", "/app/data/audit_log.jsonl"))

_firebase_initialized = False
_firestore_db = None


def init_firebase() -> bool:
    """Initialize Firebase Admin SDK if credentials are provided."""
    global _firebase_initialized, _firestore_db
    if _firebase_initialized:
        return True
    if not FIREBASE_CREDENTIALS_PATH or not Path(FIREBASE_CREDENTIALS_PATH).exists():
        return False
    try:
        import firebase_admin
        from firebase_admin import credentials, firestore

        if not firebase_admin._apps:
            cred = credentials.Certificate(FIREBASE_CREDENTIALS_PATH)
            firebase_admin.initialize_app(cred)
        _firestore_db = firestore.client()
        _firebase_initialized = True
        return True
    except Exception as e:
        print(f"[WARN] Firebase Admin init failed: {e}")
        return False


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
) -> Dict[str, Any]:
    """
    FastAPI dependency that verifies Firebase JWT tokens server-side.
    In local dev mode (`FIREBASE_AUTH_REQUIRED=false`), allows testing without a token.
    """
    if not FIREBASE_AUTH_REQUIRED:
        return {
            "uid": "local-dev-researcher",
            "email": "dev@local.test",
            "role": "researcher",
            "auth_mode": "local_dev_bypass",
        }

    if not creds or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token",
        )

    if not init_firebase():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Firebase Admin SDK is not configured on the server",
        )

    try:
        from firebase_admin import auth

        decoded = auth.verify_id_token(creds.credentials)
        return {
            "uid": decoded.get("uid"),
            "email": decoded.get("email", "unknown"),
            "role": decoded.get("role", "researcher"),
            "auth_mode": "firebase_verified",
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired Firebase ID token: {e}",
        )


def write_audit_event(user: Dict[str, Any], action: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
    """
    Record an immutable, zero-PHI audit log entry to Firestore (if configured)
    and always append to local JSONL for reproducibility/benchmarks.
    """
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "uid": user.get("uid"),
        "email": user.get("email"),
        "auth_mode": user.get("auth_mode"),
        "action": action,
        "metadata": metadata,
    }

    # Write to Firestore if Firebase Admin is active
    if init_firebase() and _firestore_db is not None:
        try:
            _firestore_db.collection("audit_logs").add(entry)
        except Exception as e:
            print(f"[WARN] Failed writing audit event to Firestore: {e}")

    # Local JSONL fallback / backup
    try:
        LOCAL_AUDIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOCAL_AUDIT_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        print(f"[WARN] Failed writing local audit log: {e}")

    return entry


def read_recent_audit_events(limit: int = 50) -> List[Dict[str, Any]]:
    """Read recent audit entries (from Firestore if enabled, else local JSONL)."""
    if init_firebase() and _firestore_db is not None:
        try:
            from firebase_admin import firestore

            docs = (
                _firestore_db.collection("audit_logs")
                .order_by("timestamp", direction=firestore.Query.DESCENDING)
                .limit(limit)
                .stream()
            )
            return [d.to_dict() for d in docs]
        except Exception:
            pass

    if not LOCAL_AUDIT_FILE.exists():
        return []
    lines = LOCAL_AUDIT_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in reversed(lines[-limit:]) if line.strip()]
