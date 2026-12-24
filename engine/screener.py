"""
Reusable YAML-Driven FHIR R4 Clinical Trial Screening Engine (Option A: REST Search + Set Math).

Supports:
  - Patient (age_range, living only)
  - Condition (SNOMED CT, clinicalStatus=active)
  - Observation (LOINC, most recent value, including panel components like Systolic BP)
  - MedicationRequest (RxNorm, status=active)
  - Procedure (SNOMED CT)
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

DEFAULT_FHIR_BASE_URL = "http://127.0.0.1:8080/fhir"
PROJECT_DIR = Path(__file__).resolve().parent.parent
CRITERIA_YAML_PATH = PROJECT_DIR / "config" / "criteria_valuesets.yaml"
PROTOCOLS_YAML_PATH = PROJECT_DIR / "config" / "protocols.yaml"


def load_criteria_catalog(path: Path = CRITERIA_YAML_PATH) -> Dict[str, dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data.get("criteria", {})


def load_protocols(path: Path = PROTOCOLS_YAML_PATH) -> Dict[str, dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data.get("protocols", {})


def _subtract_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:
        return d.replace(year=d.year - years, day=28)


def _compare(val: float, operator: str, threshold: float) -> bool:
    if operator == "gt":
        return val > threshold
    if operator == "ge":
        return val >= threshold
    if operator == "lt":
        return val < threshold
    if operator == "le":
        return val <= threshold
    if operator == "eq":
        return val == threshold
    raise ValueError(f"Unsupported operator: {operator}")


def _extract_patient_id(resource: dict) -> Optional[str]:
    ref = resource.get("subject", {}).get("reference", "")
    if ref.startswith("Patient/"):
        return ref.split("/", 1)[1]
    return None


def _extract_obs_value(obs: dict, component_code: Optional[str]) -> Optional[float]:
    """Extract numeric value from either top-level valueQuantity or a panel component (e.g. BP)."""
    if component_code:
        for comp in obs.get("component", []):
            codings = comp.get("code", {}).get("coding", [])
            if any(c.get("code") == component_code for c in codings):
                v = comp.get("valueQuantity", {}).get("value")
                if v is not None:
                    return float(v)
        return None
    v = obs.get("valueQuantity", {}).get("value")
    return float(v) if v is not None else None


class FhirTrialScreener:
    def __init__(self, fhir_base_url: str = DEFAULT_FHIR_BASE_URL):
        self.fhir_base_url = fhir_base_url.rstrip("/")
        self.catalog = load_criteria_catalog()

    def _fetch_all(self, url: str) -> List[dict]:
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

    def get_all_living_patients(self) -> Dict[str, dict]:
        url = f"{self.fhir_base_url}/Patient?_count=200"
        living: Dict[str, dict] = {}
        for p in self._fetch_all(url):
            if p.get("resourceType") != "Patient":
                continue
            if p.get("deceasedDateTime") or p.get("deceasedBoolean") is True:
                continue
            pid = str(p.get("id", ""))
            if pid:
                living[pid] = p
        return living

    def evaluate_criterion(
        self,
        criterion_key: str,
        override_value: Optional[float] = None,
        as_of: Optional[date] = None,
    ) -> Set[str]:
        if criterion_key not in self.catalog:
            raise KeyError(f"Unknown criterion: {criterion_key}")

        spec = self.catalog[criterion_key]
        resource = spec["resource"]
        as_of_date = as_of or date.today()

        if resource == "Patient" and spec.get("type") == "age_range":
            latest_dob = _subtract_years(as_of_date, int(spec["min_age"]))
            earliest_dob = _subtract_years(as_of_date, int(spec["max_age"]) + 1) + timedelta(days=1)
            params = [
                ("birthdate", f"ge{earliest_dob.isoformat()}"),
                ("birthdate", f"le{latest_dob.isoformat()}"),
                ("_count", "200"),
            ]
            url = f"{self.fhir_base_url}/Patient?{urllib.parse.urlencode(params)}"
            ids: Set[str] = set()
            for p in self._fetch_all(url):
                if p.get("deceasedDateTime") or p.get("deceasedBoolean") is True:
                    continue
                if p.get("id"):
                    ids.add(str(p["id"]))
            return ids

        if resource == "Condition":
            system = spec["system"]
            code_param = ",".join(f"{system}|{c}" for c in spec["codes"])
            url = f"{self.fhir_base_url}/Condition?{urllib.parse.urlencode([('code', code_param), ('_count', '200')])}"
            wanted_status = spec.get("clinical_status")
            ids = set()
            for c in self._fetch_all(url):
                if wanted_status:
                    codings = c.get("clinicalStatus", {}).get("coding", [])
                    if codings and not any(x.get("code") == wanted_status for x in codings):
                        continue
                pid = _extract_patient_id(c)
                if pid:
                    ids.add(pid)
            return ids

        if resource == "Observation":
            system = spec["system"]
            code_param = ",".join(f"{system}|{c}" for c in spec["codes"])
            url = f"{self.fhir_base_url}/Observation?{urllib.parse.urlencode([('code', code_param), ('_count', '200')])}"
            threshold = float(override_value if override_value is not None else spec["value"])
            operator = spec["operator"]
            component_code = spec.get("component_code")
            latest_only = bool(spec.get("latest_only", True))

            latest_by_patient: Dict[str, Tuple[str, float]] = {}
            any_match: Set[str] = set()

            for obs in self._fetch_all(url):
                pid = _extract_patient_id(obs)
                val = _extract_obs_value(obs, component_code)
                eff_date = obs.get("effectiveDateTime") or obs.get("issued") or ""
                if not pid or val is None:
                    continue
                if not latest_only and _compare(val, operator, threshold):
                    any_match.add(pid)
                prev = latest_by_patient.get(pid)
                if prev is None or eff_date > prev[0]:
                    latest_by_patient[pid] = (eff_date, val)

            if latest_only:
                return {
                    pid
                    for pid, (_, v) in latest_by_patient.items()
                    if _compare(v, operator, threshold)
                }
            return any_match

        if resource == "MedicationRequest":
            system = spec["system"]
            code_param = ",".join(f"{system}|{c}" for c in spec["codes"])
            params = [("code", code_param), ("_count", "200")]
            if spec.get("status"):
                params.append(("status", spec["status"]))
            url = f"{self.fhir_base_url}/MedicationRequest?{urllib.parse.urlencode(params)}"
            ids = set()
            for mr in self._fetch_all(url):
                pid = _extract_patient_id(mr)
                if pid:
                    ids.add(pid)
            return ids

        if resource == "Procedure":
            system = spec["system"]
            code_param = ",".join(f"{system}|{c}" for c in spec["codes"])
            url = f"{self.fhir_base_url}/Procedure?{urllib.parse.urlencode([('code', code_param), ('_count', '200')])}"
            ids = set()
            for proc in self._fetch_all(url):
                pid = _extract_patient_id(proc)
                if pid:
                    ids.add(pid)
            return ids

        raise ValueError(f"Unsupported FHIR resource type: {resource}")

    def run_funnel(
        self,
        inclusions: List[str],
        exclusions: List[str],
        overrides: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """Execute a full clinical trial screening funnel and return structured metrics."""
        t0 = time.time()
        overrides = overrides or {}
        living_map = self.get_all_living_patients()
        current_set: Set[str] = set(living_map.keys())

        steps: List[Dict[str, Any]] = [
            {
                "key": "baseline",
                "role": "BASELINE",
                "label": "All Living Patients in HAPI FHIR",
                "remaining": len(current_set),
                "dropped": 0,
                "drop_pct": 0.0,
            }
        ]

        for key in inclusions:
            prev_n = len(current_set)
            matched = self.evaluate_criterion(key, override_value=overrides.get(key))
            current_set = current_set & matched
            dropped = prev_n - len(current_set)
            steps.append(
                {
                    "key": key,
                    "role": "INC",
                    "label": self.catalog[key]["label"],
                    "remaining": len(current_set),
                    "dropped": dropped,
                    "drop_pct": round((dropped / prev_n * 100.0) if prev_n else 0.0, 1),
                }
            )

        for key in exclusions:
            prev_n = len(current_set)
            matched = self.evaluate_criterion(key, override_value=overrides.get(key))
            current_set = current_set - matched
            dropped = prev_n - len(current_set)
            steps.append(
                {
                    "key": key,
                    "role": "EXC",
                    "label": f"No {self.catalog[key]['label']}",
                    "remaining": len(current_set),
                    "dropped": dropped,
                    "drop_pct": round((dropped / prev_n * 100.0) if prev_n else 0.0, 1),
                }
            )

        gender_counts: Dict[str, int] = {}
        for pid in current_set:
            g = living_map.get(pid, {}).get("gender", "unknown")
            gender_counts[g] = gender_counts.get(g, 0) + 1

        return {
            "eligible_count": len(current_set),
            "eligible_patient_ids": sorted(current_set),
            "gender_breakdown": gender_counts,
            "steps": steps,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
