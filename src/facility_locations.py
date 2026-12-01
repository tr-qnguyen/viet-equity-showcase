"""Company facility locations (factories, farms, plants, ports, ...) by province, from official annual reports.

Pack: evidence/facilities_fy<YEAR>.json (curated by hand). Every facility carries the exact quote of the annual report,
its page, and the province as printed. `validate` checks, against the checksummed PDF, that the quote is on that page,
that the printed province is inside the quote, and that the province maps to the stated unit of the 34-unit map.

Old (63) province names map to the 34 units of Resolution 202/2025/QH15, Article 1 (clauses 1-24); names printed after
the merger map to themselves. Read-only: nothing here writes a database.

CLI:  python facility_locations.py validate evidence/facilities_fy2025.json
"""
import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS_DIR = ROOT / "data/company_documents"
TYPES = {"factory", "farm", "mine", "refinery", "power_plant", "processing_plant", "port", "depot", "hotel",
         "shopping_mall", "industrial_park", "airport", "branch", "subsidiary", "other"}
STATUSES = {"COMPLETE", "PARTIAL", "NOT_DISCLOSED", "NOT_APPLICABLE", "BLOCKED"}

# 34 units (codes of frontend/public/data/vn-provinces.json) -> the old provinces merged into each, Resolution 202/2025/QH15.
UNITS: Dict[str, List[str]] = {
    "01": ["Ha Noi", "Hanoi"], "46": ["Hue", "Thua Thien Hue"], "12": ["Lai Chau"], "11": ["Dien Bien"],
    "14": ["Son La"], "20": ["Lang Son"], "22": ["Quang Ninh"], "38": ["Thanh Hoa"], "40": ["Nghe An"],
    "42": ["Ha Tinh"], "04": ["Cao Bang"],
    "08": ["Tuyen Quang", "Ha Giang"], "15": ["Lao Cai", "Yen Bai"], "19": ["Thai Nguyen", "Bac Kan"],
    "25": ["Phu Tho", "Vinh Phuc", "Hoa Binh"], "24": ["Bac Ninh", "Bac Giang"], "33": ["Hung Yen", "Thai Binh"],
    "31": ["Hai Phong", "Haiphong", "Hai Duong"], "37": ["Ninh Binh", "Ha Nam", "Nam Dinh"],
    "44": ["Quang Tri", "Quang Binh"], "48": ["Da Nang", "Quang Nam"], "51": ["Quang Ngai", "Kon Tum"],
    "52": ["Gia Lai", "Binh Dinh"], "56": ["Khanh Hoa", "Ninh Thuan"], "68": ["Lam Dong", "Dak Nong", "Binh Thuan"],
    "66": ["Dak Lak", "Phu Yen"], "79": ["Ho Chi Minh", "Ba Ria - Vung Tau", "Binh Duong"],
    "75": ["Dong Nai", "Binh Phuoc"], "80": ["Tay Ninh", "Long An"], "92": ["Can Tho", "Soc Trang", "Hau Giang"],
    "86": ["Vinh Long", "Ben Tre", "Tra Vinh"], "82": ["Dong Thap", "Tien Giang"], "96": ["Ca Mau", "Bac Lieu"],
    "91": ["An Giang", "Kien Giang"],
}
NAME_PREFIX = re.compile(r"^(tinh|thanh pho|tp\.?|province of|city of)\s+|\s+(province|city)$")


def plain(name: str) -> str:
    """Diacritics, case, hyphen spacing and 'province' / 'city' words removed: 'Tỉnh Bà Rịa-Vũng Tàu' -> 'ba ria vung tau'."""
    text = unicodedata.normalize("NFD", name.replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()
    text = re.sub(r"[\s\-–]+", " ", text).strip(" .,")
    text = NAME_PREFIX.sub("", text).strip()
    return {"ho chi minh city": "ho chi minh", "tp hcm": "ho chi minh", "tphcm": "ho chi minh"}.get(text, text)


LOOKUP = {plain(old): code for code, olds in UNITS.items() for old in olds}


def unit_code(province_as_printed: str) -> Optional[str]:
    return LOOKUP.get(plain(province_as_printed))


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def problems(pack: dict, documents_dir: Path = DOCUMENTS_DIR, reader: Optional[Callable] = None) -> List[str]:
    """Everything wrong with the pack; empty = valid. `reader(path) -> DocumentText` (company_evidence) checks quotes;
    without it only the structure and the province mapping are checked."""
    found: List[str] = []
    year = pack.get("fiscal_year")
    if not isinstance(year, int):
        found.append("fiscal_year missing")
    seen = set()
    for company in pack.get("companies", []):
        t = company.get("ticker", "?")
        if t in seen:
            found.append(f"{t}: listed twice")
        seen.add(t)
        status = company.get("status")
        if status not in STATUSES:
            found.append(f"{t}: status {status!r}")
        facilities = company.get("facilities", [])
        if status in ("COMPLETE", "PARTIAL") and not facilities:
            found.append(f"{t}: {status} without facilities")
        if status not in ("COMPLETE", "PARTIAL") and (facilities or not company.get("reason")):
            found.append(f"{t}: {status} needs a reason and no facilities")
        if facilities and not company.get("scope"):
            found.append(f"{t}: scope note missing (what the list covers)")
        doc = company.get("document") or {}
        text = None
        if facilities:
            path = documents_dir / doc.get("file", "")
            if not doc.get("file") or not doc.get("sha256") or not (doc.get("url") or doc.get("provenance_note")):
                found.append(f"{t}: document needs file, sha256 and a url (or a provenance_note saying why not)")
            elif reader is not None:
                if not path.exists():
                    found.append(f"{t}: {path.name} not found")
                else:
                    import company_evidence
                    if company_evidence.sha256_of(path) != doc["sha256"]:
                        found.append(f"{t}: {path.name} sha256 differs")
                    else:
                        text = reader(path)
        for i, f in enumerate(facilities, 1):
            where = f"{t} #{i} {f.get('name', '?')}"
            if f.get("type") not in TYPES:
                found.append(f"{where}: type {f.get('type')!r}")
            province, quote, code = f.get("province_as_printed", ""), f.get("quote", ""), f.get("unit_code")
            if unit_code(province) is None:
                found.append(f"{where}: province {province!r} not a known name")
            elif unit_code(province) != code:
                found.append(f"{where}: {province!r} maps to {unit_code(province)}, not {code}")
            if squash(province) not in squash(quote):
                found.append(f"{where}: province not inside the quote")
            if not isinstance(f.get("page"), int):
                found.append(f"{where}: page missing")
            elif text is not None and not text.contains(f["page"], quote):
                found.append(f"{where}: quote not on page {f['page']}")
    return found


def load(path: Path) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def by_unit(pack: dict, ticker: Optional[str] = None) -> Dict[str, Counter]:
    """{unit_code: Counter(type -> number of facilities)} over the listed companies (or one ticker)."""
    out: Dict[str, Counter] = {}
    for company in pack.get("companies", []):
        if ticker and company["ticker"] != ticker:
            continue
        for f in company.get("facilities", []):
            out.setdefault(f["unit_code"], Counter())[f["type"]] += 1
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["validate"])
    parser.add_argument("pack", type=Path)
    parser.add_argument("--documents", type=Path, default=DOCUMENTS_DIR)
    args = parser.parse_args(argv)
    import company_evidence
    pack = load(args.pack)
    found = problems(pack, args.documents, company_evidence.read_document_text)
    sys.stdout.reconfigure(encoding="utf-8")
    for line in found:
        print("PROBLEM", line)
    n = sum(len(c.get("facilities", [])) for c in pack.get("companies", []))
    print(f"{len(pack.get('companies', []))} companies, {n} facilities, {len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
