"""Writes docs/api/openapi.json and one sample response per endpoint from the live pilot data (read-only).
Large lists are cut to a few items so the samples stay readable; the cut is recorded in `_sample_note`."""
import json
import warnings
from pathlib import Path

warnings.simplefilter("ignore")
from fastapi.testclient import TestClient

import viet_api

OUT = Path("docs/api")
SAMPLES = {
    "companies": "/api/v1/companies?limit=3", "company": "/api/v1/companies/HPG",
    "profile": "/api/v1/companies/HPG/profile", "financials_annual": "/api/v1/companies/HPG/financials?statement=balance_sheet&year=2025&limit=3",
    "financials_interim": "/api/v1/companies/HVN/financials?kind=interim&limit=3", "metrics": "/api/v1/companies/HPG/metrics",
    "valuation_not_available": "/api/v1/companies/HPG/valuation", "industry": "/api/v1/companies/HPG/industry",
    "peers": "/api/v1/companies/ACB/peers", "relationships": "/api/v1/companies/HPG/relationships",
    "news": "/api/v1/companies/HPG/news", "developments": "/api/v1/companies/HPG/developments",
    "analysis": "/api/v1/companies/HPG/analysis", "coverage": "/api/v1/companies/HPG/coverage",
    "error_not_found": "/api/v1/companies/XXX", "error_invalid": "/api/v1/companies/HPG/financials?statement=x",
}


def trim(value, depth=0):
    if isinstance(value, list) and len(value) > 3:
        return [trim(v, depth + 1) for v in value[:3]] + [f"... {len(value) - 3} more"]
    if isinstance(value, dict):
        return {k: trim(v, depth + 1) for k, v in value.items()}
    return value


def main():
    client = TestClient(viet_api.create_app())
    (OUT / "samples").mkdir(parents=True, exist_ok=True)
    (OUT / "openapi.json").write_text(json.dumps(client.get("/openapi.json").json(), indent=1), encoding="utf-8")
    for name, path in SAMPLES.items():
        body = trim(client.get(path).json())
        body["_sample_note"] = f"GET {path}; lists longer than 3 items are cut"
        (OUT / "samples" / f"{name}.json").write_text(json.dumps(body, indent=1, ensure_ascii=False), encoding="utf-8")
    print(len(SAMPLES), "samples")


if __name__ == "__main__":
    main()
