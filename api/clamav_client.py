"""
Lightweight pure-Python ClamAV `clamd` INSTREAM client + Deep Base64 FHIR payload scanner.

Why INSTREAM?
  - Streams file bytes directly over TCP to the isolated ClamAV container (port 3310).
  - Never writes untrusted/infected files to disk before scanning.

Novel Security Feature:
  - Recursively inspects FHIR R4 JSON (Bundle / DocumentReference / Binary) for embedded
    Base64 payloads (`attachment.data` or `Binary.data`), decodes them in memory, and
    scans each embedded payload through ClamAV.
"""

from __future__ import annotations

import base64
import json
import socket
import struct
from typing import Any, Dict, List, Tuple


class ClamAVClient:
    def __init__(self, host: str = "clamav", port: int = 3310, timeout: float = 30.0):
        self.host = host
        self.port = port
        self.timeout = timeout

    def ping(self) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=3.0) as sock:
                sock.sendall(b"zPING\0")
                resp = sock.recv(64)
                return b"PONG" in resp
        except Exception:
            return False

    def scan_bytes(self, data: bytes) -> Tuple[bool, str]:
        """
        Scan raw bytes via ClamAV INSTREAM protocol.
        Returns: (is_clean, detail_message)
        """
        chunk_size = 8192
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            sock.settimeout(self.timeout)
            sock.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), chunk_size):
                chunk = data[i : i + chunk_size]
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            # Zero-length chunk signals end of stream
            sock.sendall(struct.pack("!I", 0))

            response = b""
            while True:
                part = sock.recv(1024)
                if not part:
                    break
                response += part
                if b"\0" in part:
                    break

        text = response.decode("utf-8", errors="ignore").strip("\x00\r\n ")
        if text.endswith("OK"):
            return True, "OK"
        if "FOUND" in text:
            # Example: "stream: Eicar-Signature FOUND"
            threat = text.replace("stream:", "").replace("FOUND", "").strip()
            return False, threat
        raise RuntimeError(f"Unexpected ClamAV response: {text}")


def _extract_fhir_base64_payloads(obj: Any, path: str = "$") -> List[Tuple[str, bytes]]:
    """
    Recursively find Base64-encoded binary attachments inside FHIR R4 JSON:
      - DocumentReference.content[*].attachment.data
      - Binary.data
    """
    found: List[Tuple[str, bytes]] = []
    if isinstance(obj, dict):
        res_type = obj.get("resourceType")
        # Binary.data
        if res_type == "Binary" and isinstance(obj.get("data"), str):
            try:
                found.append((f"{path}.Binary.data", base64.b64decode(obj["data"], validate=True)))
            except Exception:
                pass
        # attachment.data (DocumentReference, DiagnosticReport, etc.)
        if "attachment" in obj and isinstance(obj["attachment"], dict):
            b64 = obj["attachment"].get("data")
            if isinstance(b64, str):
                try:
                    found.append((f"{path}.attachment.data", base64.b64decode(b64, validate=True)))
                except Exception:
                    pass
        for k, v in obj.items():
            if k not in ("data",):
                found.extend(_extract_fhir_base64_payloads(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(_extract_fhir_base64_payloads(item, f"{path}[{idx}]"))
    return found


def deep_scan_upload(
    client: ClamAVClient, filename: str, raw_bytes: bytes
) -> Dict[str, Any]:
    """
    1. Scan raw uploaded bytes with ClamAV.
    2. If the file is JSON (e.g., a FHIR Bundle or DocumentReference), also extract and
       scan every embedded Base64 payload!
    """
    is_clean, detail = client.scan_bytes(raw_bytes)
    if not is_clean:
        return {
            "status": "BLOCKED_MALWARE",
            "layer": "raw_file",
            "threat": detail,
            "embedded_payloads_scanned": 0,
        }

    embedded_count = 0
    if filename.lower().endswith(".json") or raw_bytes.lstrip().startswith(b"{"):
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
            payloads = _extract_fhir_base64_payloads(parsed)
            for loc, decoded_bytes in payloads:
                embedded_count += 1
                sub_clean, sub_detail = client.scan_bytes(decoded_bytes)
                if not sub_clean:
                    return {
                        "status": "BLOCKED_MALWARE",
                        "layer": f"embedded_base64 ({loc})",
                        "threat": sub_detail,
                        "embedded_payloads_scanned": embedded_count,
                    }
        except Exception:
            # Not valid JSON; raw scan already passed
            pass

    return {
        "status": "CLEAN",
        "layer": "raw_file+embedded_base64",
        "threat": None,
        "embedded_payloads_scanned": embedded_count,
    }
