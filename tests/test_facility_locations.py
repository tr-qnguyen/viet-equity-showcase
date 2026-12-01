"""Facility location packs: province mapping (Resolution 202/2025/QH15), pack checks, API envelope. No network, no database."""
import copy
import json
import shutil
import unittest
import unittest.mock
from pathlib import Path

import facility_locations as fl

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "evidence/facilities_fy2025.json"


class FakeText:
    def __init__(self, pages):
        self.pages = pages

    def contains(self, page, text):
        return fl.squash(text) in fl.squash(self.pages.get(page, ""))


def tiny_pack():
    return {"fiscal_year": 2025, "companies": [{
        "ticker": "AAA", "status": "PARTIAL", "scope": "test",
        "document": {"file": "AAA.pdf", "sha256": "x", "url": "https://example.invalid/a.pdf"},
        "facilities": [{"name": "Plant 1", "type": "factory", "province_as_printed": "Tỉnh Bình Dương",
                        "unit_code": "79", "page": 3, "quote": "Plant 1 – KCN Mỹ Phước, Tỉnh Bình Dương"}]}]}


class MappingTest(unittest.TestCase):
    def test_63_old_provinces_map_onto_the_34_map_units(self):
        units = json.loads((ROOT / "frontend/public/data/vn-provinces.json").read_text(encoding="utf-8"))
        codes = {f["properties"]["code"] for f in units["features"] if f["properties"]["kind"] != "archipelago"}
        self.assertEqual(set(fl.UNITS), codes)
        aliases = {"hanoi", "haiphong", "thua thien hue"}   # spellings of the same old province
        self.assertEqual(len({n for n in fl.LOOKUP if n not in aliases}), 63)

    def test_printed_variants(self):
        for printed, code in [("Tỉnh Bình Dương", "79"), ("Binh Duong Province", "79"), ("TP. Hải Phòng", "31"),
                              ("Hai Duong", "31"), ("Thành phố Thanh Hoá, Tỉnh Thanh Hoá".split(", ")[1], "38"),
                              ("Ho Chi Minh City", "79"), ("tỉnh Đắk Lắk", "66"), ("Tỉnh Đăk Lăk", "66"),
                              ("Ba Ria - Vung Tau Province", "79"), ("Kien Giang", "91"), ("Ha Noi City", "01")]:
            self.assertEqual(fl.unit_code(printed), code, printed)
        self.assertIsNone(fl.unit_code("Nha Trang"))          # a city inside a province is not guessed


class PackCheckTest(unittest.TestCase):
    def test_valid_pack(self):
        self.assertEqual(fl.problems(tiny_pack()), [])

    def test_each_rule(self):
        cases = {"maps to": ("unit_code", "01"), "not inside the quote": ("quote", "Plant 1 – KCN Mỹ Phước"),
                 "type": ("type", "castle"), "not a known name": ("province_as_printed", "Tỉnh Atlantis")}
        for expected, (key, value) in cases.items():
            pack = tiny_pack()
            pack["companies"][0]["facilities"][0][key] = value
            self.assertTrue(any(expected in p for p in fl.problems(pack)), expected)

    def test_document_needs_url_or_provenance_note(self):
        pack = tiny_pack()
        pack["companies"][0]["document"]["url"] = None
        self.assertTrue(fl.problems(pack))
        pack["companies"][0]["document"]["provenance_note"] = "local copy"
        self.assertEqual(fl.problems(pack), [])

    def test_quote_must_be_on_the_cited_page(self):
        import company_evidence
        pack = tiny_pack()
        with unittest.mock.patch.object(company_evidence, "sha256_of", return_value="x"), \
                unittest.mock.patch.object(Path, "exists", return_value=True):
            ok = fl.problems(pack, Path("."), lambda p: FakeText({3: "... Plant 1 – KCN Mỹ Phước,\nTỉnh Bình Dương ..."}))
            wrong_page = fl.problems(pack, Path("."), lambda p: FakeText({4: "Plant 1 – KCN Mỹ Phước, Tỉnh Bình Dương"}))
        self.assertEqual(ok, [])
        self.assertTrue(any("not on page 3" in p for p in wrong_page))

    def test_status_rules(self):
        pack = tiny_pack()
        pack["companies"].append({"ticker": "BBB", "status": "BLOCKED", "facilities": []})
        self.assertTrue(any("needs a reason" in p for p in fl.problems(pack)))

    def test_real_pack_structure(self):
        pack = fl.load(PACK)
        self.assertEqual(fl.problems(pack), [])
        self.assertTrue(all(f["unit_code"] for c in pack["companies"] for f in c["facilities"]))

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not on PATH")
    def test_real_pack_quotes_on_the_pdf_page(self):
        import company_evidence
        pack = fl.load(PACK)
        files = [c["document"]["file"] for c in pack["companies"] if c.get("facilities")]
        if not all((fl.DOCUMENTS_DIR / f).exists() for f in files):
            self.skipTest("local annual-report PDFs not present")
        self.assertEqual(fl.problems(pack, fl.DOCUMENTS_DIR, company_evidence.read_document_text), [])


class ApiTest(unittest.TestCase):
    def test_envelope_and_filters(self):
        import api_services
        svc = api_services.Services()
        env = svc.facilities()
        self.assertEqual(env["status"], "PARTIAL")
        pack = fl.load(PACK)
        total = sum(len(c["facilities"]) for c in pack["companies"])
        self.assertEqual(sum(u["total"] for u in env["data"]["units"].values()), total)
        one = svc.facilities(ticker="vnm")
        self.assertEqual({c["ticker"] for c in one["data"]["companies"]}, {"VNM"})
        with self.assertRaises(api_services.NotFound):
            svc.facilities(year=1999)

    def test_a_broken_pack_is_not_served(self):
        import api_services
        broken = copy.deepcopy(fl.load(PACK))
        broken["companies"][0]["facilities"][0]["unit_code"] = "01" if broken["companies"][0]["facilities"][0]["unit_code"] != "01" else "79"
        svc = api_services.Services()
        with unittest.mock.patch.object(api_services, "_load", return_value=broken):
            env = svc.facilities()
        self.assertEqual(env["status"], "BLOCKED")
        self.assertEqual(env["data"]["companies"], [])


if __name__ == "__main__":
    unittest.main()
