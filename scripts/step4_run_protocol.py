#!/usr/bin/env python3
"""
Step 4 CLI: Run YAML-driven Clinical Trial Protocols (20 Criteria Catalog).

Examples:
  python3 scripts/step4_run_protocol.py --list
  python3 scripts/step4_run_protocol.py --protocol diabetes_phase3
  python3 scripts/step4_run_protocol.py --protocol hypertension_cardio
  python3 scripts/step4_run_protocol.py --protocol geriatric_metabolic
"""

import argparse
import sys
from pathlib import Path

# Allow importing from project root `engine/`
PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from engine.screener import FhirTrialScreener, load_criteria_catalog, load_protocols


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 4: YAML-Driven 20-Criteria Trial Screener")
    parser.add_argument("--list", action="store_true", help="List all 20 YAML criteria and 3 protocols")
    parser.add_argument(
        "--protocol",
        type=str,
        default="diabetes_phase3",
        help="Protocol key from config/protocols.yaml",
    )
    args = parser.parse_args()

    catalog = load_criteria_catalog()
    protocols = load_protocols()

    if args.list:
        print(f"=== YAML Criteria Catalog ({len(catalog)} Criteria) ===")
        for i, (key, spec) in enumerate(catalog.items(), start=1):
            print(f"  {i:>2}. {key:<24} [{spec['resource']:<17}] {spec['label']}")
        print(f"\n=== Pre-Built Protocols ({len(protocols)}) ===")
        for key, proto in protocols.items():
            print(f"  - {key:<22}: {proto['name']}")
        return

    if args.protocol not in protocols:
        print(f"Unknown protocol '{args.protocol}'. Available: {', '.join(protocols.keys())}")
        sys.exit(1)

    proto = protocols[args.protocol]
    screener = FhirTrialScreener()
    result = screener.run_funnel(
        inclusions=proto["inclusions"],
        exclusions=proto["exclusions"],
    )

    print(f"\n=== Protocol: {proto['name']} ===\n")
    print(f"{'Step':<52} {'Remaining':>10} {'Dropped':>9} {'Drop pct':>9}")
    print("-" * 84)
    for idx, s in enumerate(result["steps"]):
        prefix = "0." if s["role"] == "BASELINE" else f"{idx}. [{s['role']}]"
        label = f"{prefix} {s['label']}"[:51]
        dropped = "-" if s["role"] == "BASELINE" else f"-{s['dropped']}"
        pct = "-" if s["role"] == "BASELINE" else f"{s['drop_pct']:.1f}%"
        print(f"{label:<52} {s['remaining']:>10} {dropped:>9} {pct:>9}")
    print("-" * 84)
    print(f"\nEligible Patients : {result['eligible_count']}")
    print(f"Gender Breakdown  : {result['gender_breakdown']}")
    print(f"Execution Time    : {result['elapsed_seconds']}s")


if __name__ == "__main__":
    main()
