#!/usr/bin/env python3
"""
Deterministic generator & CI drift detector for the 6-page Grafana Financial Intelligence suite.

Outputs:
  monitoring/grafana/dashboards/financial-intelligence/01-executive-overview.json
  monitoring/grafana/dashboards/financial-intelligence/02-cashflow-budgeting.json
  monitoring/grafana/dashboards/financial-intelligence/03-assets-liquidity-tax.json
  monitoring/grafana/dashboards/financial-intelligence/04-debt-liabilities.json
  monitoring/grafana/dashboards/financial-intelligence/05-stress-test-fire.json
  monitoring/grafana/dashboards/financial-intelligence/06-life-strategy-lenses.json

Usage:
  python3 tools/grafana_finance/generate.py          # Generate all 6 dashboards
  python3 tools/grafana_finance/generate.py --check  # Fail non-zero on drift or legacy monolith
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.grafana_finance.pages.assets import build_assets_dashboard  # noqa: E402
from tools.grafana_finance.pages.cashflow import build_cashflow_dashboard  # noqa: E402
from tools.grafana_finance.pages.debt import build_debt_dashboard  # noqa: E402
from tools.grafana_finance.pages.emergency_fund import build_emergency_fund_dashboard  # noqa: E402
from tools.grafana_finance.pages.life_strategy import build_life_strategy_dashboard  # noqa: E402
from tools.grafana_finance.pages.overview import build_overview_dashboard  # noqa: E402
from tools.grafana_finance.pages.stress_fire import build_stress_fire_dashboard  # noqa: E402

OUTPUT_DIR = REPO_ROOT / "monitoring" / "grafana" / "dashboards" / "financial-intelligence"
LEGACY_MONOLITH = OUTPUT_DIR / "actual-budget-analytics.json"

DASHBOARD_BUILDERS: list[tuple[str, Callable[[], dict[str, Any]]]] = [
    ("01-executive-overview.json", build_overview_dashboard),
    ("02-cashflow-budgeting.json", build_cashflow_dashboard),
    ("03-assets-liquidity-tax.json", build_assets_dashboard),
    ("04-debt-liabilities.json", build_debt_dashboard),
    ("05-stress-test-fire.json", build_stress_fire_dashboard),
    ("06-life-strategy-lenses.json", build_life_strategy_dashboard),
    ("07-emergency-fund.json", build_emergency_fund_dashboard),
]


def render_dashboard_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def build_all() -> dict[str, dict[str, Any]]:
    return {filename: builder() for filename, builder in DASHBOARD_BUILDERS}


def check_dashboards(output_dir: Path = OUTPUT_DIR) -> list[str]:
    errors: list[str] = []
    if (output_dir / "actual-budget-analytics.json").exists():
        errors.append(f"Legacy monolithic dashboard still exists: {output_dir / 'actual-budget-analytics.json'}")

    expected = build_all()
    for filename, data in expected.items():
        path = output_dir / filename
        rendered = render_dashboard_json(data)
        if not path.exists():
            errors.append(f"Missing generated dashboard: {path}")
            continue
        actual = path.read_text(encoding="utf-8")
        if actual != rendered:
            errors.append(f"Drift detected in {path} (re-run: python3 tools/grafana_finance/generate.py)")
    return errors


def write_dashboards(output_dir: Path = OUTPUT_DIR) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, data in build_all().items():
        path = output_dir / filename
        path.write_text(render_dashboard_json(data), encoding="utf-8")
        written.append(path)
        print(f"✓ Generated {path.relative_to(REPO_ROOT)} ({len(data['panels'])} panels, uid={data['uid']})")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or drift-check the 5-page Grafana Financial Intelligence dashboards.")
    parser.add_argument("--check", action="store_true", help="Check committed JSONs against generator output without writing.")
    args = parser.parse_args(argv)

    if args.check:
        errors = check_dashboards()
        if errors:
            for err in errors:
                print(f"❌ {err}", file=sys.stderr)
            return 1
        print(f"✓ All {len(DASHBOARD_BUILDERS)} Financial Intelligence dashboards are up-to-date (0 drift).")
        return 0

    write_dashboards()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
