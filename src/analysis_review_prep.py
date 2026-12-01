"""Load the accepted AI items of an analysis directory into the review ledger and write the owner's review CSV.

    python analysis_review_prep.py reports/analysis/draft_v10_20261125 docs/ai_review_v10.csv

Fill `verdict` (OK / MINOR / MAJOR / CRITICAL, a note is required for MAJOR / CRITICAL), then
    python review_ledger.py import docs/ai_review_v10.csv --reviewer "<name>"
The API shows only items with OK / MINOR (api_services.Services._reviewed_items). Writes only the ledger and the CSV."""
import csv
import glob
import json
import sys
from pathlib import Path

import financial_analysis
import review_ledger


def prepare(analysis_dir, csv_path, ledger=review_ledger.DEFAULT_LEDGER, packet_dir="reports/review/packets") -> dict:
    rows, loaded = [], 0
    for path in sorted(glob.glob(str(Path(analysis_dir) / "*" / "*.json"))):
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        packet = financial_analysis.review_packet(document)
        if not packet["items"]:
            continue
        packet_path = Path(packet_dir) / f"{Path(analysis_dir).name}_{document['ticker']}.json"   # never inside analysis_dir: its *.json are drafts
        packet_path.parent.mkdir(parents=True, exist_ok=True)
        if not packet_path.exists():
            packet_path.write_text(json.dumps(packet, ensure_ascii=False, indent=1), encoding="utf-8")
        loaded += review_ledger.load_packet(ledger, packet_path)["added"]
        for item, packed in zip(document["ai"]["accepted"], packet["items"]):
            low = item["confidence"]["level"] == "low" or item["kind"] != "observation"
            rows.append({"priority": "HIGH" if low else "LOW", "ticker": document["ticker"], "item_id": item["item_id"],
                         "dimension": item["dimension"], "kind": item["kind"], "statement": item["statement"],
                         "evidence": " | ".join(f"{e['evidence_id']}: {e['source_quote']}" for e in packed["evidence"]),
                         "fingerprint": review_ledger.fingerprint(packed), "verdict": "", "note": ""})
    rows.sort(key=lambda r: (r["priority"] != "HIGH", r["ticker"], r["item_id"]))
    with open(csv_path, "x", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return {"items": len(rows), "added_to_ledger": loaded, "high_priority": sum(r["priority"] == "HIGH" for r in rows)}


if __name__ == "__main__":
    print(prepare(sys.argv[1], sys.argv[2]))
