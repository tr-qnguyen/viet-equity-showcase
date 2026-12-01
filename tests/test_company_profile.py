"""Company Profile: parsing, storage, refresh safety and Company Report integration.

Fake VCI responses shaped like the real ones (verified 2026-11-19); the company "AAA" and its text
are invented test data. No network, no vnstock, temporary databases only. Run from the project folder:
    python -m unittest tests.test_company_profile -v
"""
import hashlib
import json
import logging
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import company_profile as cp  # noqa: E402
import company_report as cr  # noqa: E402

_previous_logging_disable = logging.NOTSET

PROFILE_HTML_VI = (
    '<div style="FONT-FAMILY: Arial;">C&ocirc;ng ty Cổ phần AAA (AAA) được th&agrave;nh lập năm 1990. '
    'C&ocirc;ng ty hoạt&nbsp;động ch&iacute;nh trong lĩnh vực sản xuất sữa. '
    'Sản phẩm của AAA c&oacute; mặt tại 200.000 điểm b&aacute;n và được xuất khẩu đến 50 quốc gia. '
    'AAA được ni&ecirc;m yết tr&ecirc;n HOSE từ năm 2006.</div><quillbot-extension-portal></quillbot-extension-portal>'
)
PROFILE_HTML_EN = (
    '<div><p>AAA Joint Stock Company (AAA) was established in 1990. The Company has its main business in '
    'dairy production. Its products are sold at 200,000 points of sale and exported to 50 countries. '
    'AAA has been listed on HOSE since 2006.</p></div>'
)


def details(ticker="AAA", **overrides):
    data = {
        "organCode": ticker, "ticker": ticker, "currentPrice": 52000.0, "marketCap": 1.0e14,
        "numberOfSharesMktCap": 2.0e9, "issueShare": 2000000000, "rating": "BUY", "targetPrice": 72500.0,
        "enOrganName": "AAA Joint Stock Company", "enOrganShortName": "AAA Co",
        "viOrganName": "Công ty Cổ phần AAA", "viOrganShortName": "AAA",
        "comTypeCode": "CT", "comGroupCode": "VNINDEX", "sector": "Food & Beverage",
        "sectorVn": "Thực phẩm và đồ uống", "foreignerPercentage": 0.49, "maximumForeignPercentage": 1.0,
        "statePercentage": 0.36, "enProfile": PROFILE_HTML_EN, "profile": PROFILE_HTML_VI,
        "icbCodeLv2": "3500", "icbCodeLv4": "3577", "freeFloat": 800000000, "freeFloatPercentage": 0.4,
        "listingDate": "2006-01-19T00:00:00", "firstPrice": 53000, "isBank": False,
    }
    data.update(overrides)
    return data


def exchange_list(rows=(("AAA", "HSX"), ("BBB", "HNX"))):
    return pd.DataFrame([{"symbol": symbol, "exchange": board, "type": "STOCK",
                          "organ_name": "Công ty Cổ phần AAA" if symbol == "AAA" else "Công ty BBB",
                          "organ_short_name": symbol} for symbol, board in rows])


def industries(language, symbols=("AAA", "BBB")):
    names = {"vi": ["Hàng Tiêu dùng", "Thực phẩm và đồ uống", "Sản xuất thực phẩm", "Thực phẩm"],
             "en": ["Consumer Goods", "Food & Beverage", "Food Producers", "Food Products"]}[language]
    codes = ["3000", "3500", "3570", "3577"]
    return pd.DataFrame([{"symbol": symbol, "organ_name": symbol, "com_type_code": "CT", "icb_level": level,
                          "icb_code": codes[level - 1], "icb_name": names[level - 1]}
                         for symbol in symbols for level in range(1, 5)])


def fake_sources(symbols, details_by_ticker=None, errors=None):
    details_by_ticker = details_by_ticker if details_by_ticker is not None else {s: details(s) for s in symbols}
    return {"details": details_by_ticker, "errors": dict(errors or {}), "exchange": exchange_list(),
            "industries_vi": industries("vi"), "industries_en": industries("en")}


def setUpModule():
    global _previous_logging_disable
    _previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(_previous_logging_disable)


class TestParsing(unittest.TestCase):
    def test_description_is_cleaned_but_not_reworded(self):
        text = cp.clean_description(PROFILE_HTML_VI)
        self.assertTrue(text.startswith("Công ty Cổ phần AAA (AAA) được thành lập năm 1990."))
        self.assertIn("hoạt động chính trong lĩnh vực", text)     # &nbsp; inside the phrase normalised
        self.assertNotIn("<", text)
        self.assertNotIn("quillbot", text)
        for empty in (None, "", "<div> </div>", 12):
            self.assertIsNone(cp.clean_description(empty))

    def test_sentences_do_not_split_vietnamese_thousands(self):
        sentences = cp.split_sentences(cp.clean_description(PROFILE_HTML_VI))
        self.assertEqual(len(sentences), 4)
        self.assertIn("200.000 điểm bán", sentences[2])

    def test_excerpts_are_verbatim_sentences(self):
        text = cp.clean_description(PROFILE_HTML_EN)
        quotes = cp.excerpt_sentences(text, ["main business"])
        self.assertEqual(quotes, ["The Company has its main business in dairy production."])
        for quote in quotes:
            self.assertIn(quote, text)
        self.assertEqual(cp.excerpt_sentences(text, ["semiconductor"]), [])


class TestBuildRecord(unittest.TestCase):
    def build(self, **kwargs):
        sources = {"details": details(), "exchange_list": exchange_list(),
                   "industries_vi": industries("vi"), "industries_en": industries("en")}
        sources.update(kwargs)
        return cp.build_profile_record("AAA", sources["details"], sources["exchange_list"],
                                       sources["industries_vi"], sources["industries_en"], "2026-11-19T10:00:00+00:00")

    def test_all_source_fields_are_mapped_with_provenance(self):
        record = self.build()
        expected = {
            "ticker": "AAA", "company_name_vi": "Công ty Cổ phần AAA", "company_name_en": "AAA Joint Stock Company",
            "short_name_vi": "AAA", "exchange": "HOSE", "exchange_code": "HSX", "security_type": "STOCK",
            "listing_date": "2006-01-19", "listing_reference_price": 53000.0, "company_type_code": "CT",
            "is_bank": 0, "sector_vi": "Thực phẩm và đồ uống", "sector_en": "Food & Beverage",
            "icb_code_lv1": "3000", "icb_code_lv4": "3577", "icb_name_lv2_vi": "Thực phẩm và đồ uống",
            "icb_name_lv3_en": "Food Producers", "listed_shares": 2.0e9, "free_float_ratio": 0.4,
            "foreign_ownership_ratio": 0.49, "foreign_ownership_limit_ratio": 1.0, "state_ownership_ratio": 0.36,
            "source": "VCI", "retrieved_at": "2026-11-19T10:00:00+00:00",
        }
        for column, value in expected.items():
            with self.subTest(column=column):
                self.assertEqual(record[column], value)
        sources = json.loads(record["field_sources"])
        self.assertEqual(sources["company_name_vi"], "details.viOrganName")
        self.assertEqual(sources["exchange_code"], "exchange.board")
        self.assertEqual(json.loads(record["quality_checks"]), [])

    def test_market_and_analyst_data_are_not_stored(self):
        record = self.build()
        for value in (52000.0, 1.0e14, "BUY", 72500.0):
            self.assertNotIn(value, record.values())
        self.assertEqual(set(record), set(cp.PROFILE_COLUMNS))

    def test_response_for_another_ticker_is_rejected(self):
        self.assertIsNone(self.build(details=details("ZZZ")))
        self.assertIsNone(self.build(details={}))

    def test_missing_fields_stay_null_never_invented(self):
        record = self.build(details=details(enProfile=None, sectorVn="", listingDate="garbage", isBank=None))
        for column in ("description_en", "sector_vi", "listing_date", "is_bank"):
            self.assertIsNone(record[column], column)

    def test_ticker_missing_from_exchange_list_is_explained(self):
        record = self.build(exchange_list=exchange_list(rows=(("BBB", "HNX"),)))
        self.assertIsNone(record["exchange"])
        self.assertIn("not found in the exchange list", record["quality_checks"])

    def test_unrecognised_exchange_code_is_not_guessed(self):
        record = self.build(exchange_list=exchange_list(rows=(("AAA", "XYZ"),)))
        self.assertEqual(record["exchange_code"], "XYZ")
        self.assertIsNone(record["exchange"])

    def test_inconsistent_icb_code_is_flagged(self):
        record = self.build(details=details(icbCodeLv2="9999"))
        self.assertIn("ICB level 2 code differs", record["quality_checks"])


class StorageCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "profile.db"
        sqlite3.connect(self.db).close()

    def tearDown(self):
        self.temp.cleanup()

    def ingest(self, symbols, **kwargs):
        return cp.ingest_company_profiles(symbols, self.db, fetcher=lambda tickers: fake_sources(tickers, **kwargs))

    def rows(self):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT ticker, company_name_vi, retrieved_at FROM company_profile "
                                      "ORDER BY ticker").fetchall()


class TestStorage(StorageCase):
    def test_profiles_are_saved_one_row_per_ticker(self):
        summary = self.ingest(["AAA", "BBB"])
        self.assertEqual(summary, {"saved": ["AAA", "BBB"], "failed": {}})
        self.assertEqual([row[0] for row in self.rows()], ["AAA", "BBB"])
        self.ingest(["AAA", "BBB"])
        self.assertEqual(len(self.rows()), 2)   # refresh replaces, never duplicates

    def test_failed_ticker_keeps_its_stored_row_and_others_still_update(self):
        self.ingest(["AAA", "BBB"])
        before = dict((row[0], row) for row in self.rows())
        summary = self.ingest(["AAA", "BBB"], details_by_ticker={"BBB": details("BBB")},
                              errors={"AAA": "ConnectionError: timeout"})
        self.assertEqual(summary["failed"], {"AAA": "ConnectionError: timeout"})
        after = dict((row[0], row) for row in self.rows())
        self.assertEqual(after["AAA"], before["AAA"])

    def test_empty_details_do_not_overwrite_a_stored_profile(self):
        self.ingest(["AAA"])
        before = self.rows()
        summary = self.ingest(["AAA"], details_by_ticker={"AAA": {}})
        self.assertIn("AAA", summary["failed"])
        self.assertEqual(self.rows(), before)

    def test_table_migration_is_additive(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE company_profile (ticker TEXT NOT NULL PRIMARY KEY, company_name_vi TEXT)")
            connection.execute("INSERT INTO company_profile VALUES ('OLD', 'Old Co')")
            connection.commit()
        self.ingest(["AAA"])
        with closing(sqlite3.connect(self.db)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(company_profile)")]
            old = connection.execute("SELECT company_name_vi FROM company_profile WHERE ticker='OLD'").fetchone()
        self.assertEqual(columns[:2], ["ticker", "company_name_vi"])
        self.assertTrue(set(cp.PROFILE_COLUMNS) <= set(columns))
        self.assertEqual(old, ("Old Co",))

    def test_write_failure_rolls_back_every_ticker(self):
        self.ingest(["AAA"])
        before = self.rows()
        original = cp.ensure_profile_table

        def broken(conn):
            original(conn)
            raise sqlite3.OperationalError("disk full")

        with mock.patch.object(cp, "ensure_profile_table", side_effect=broken):
            with self.assertRaises(sqlite3.OperationalError):
                self.ingest(["AAA", "BBB"])
        self.assertEqual(self.rows(), before)

    def test_load_profile_is_read_only(self):
        self.ingest(["AAA"])
        digest = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.assertEqual(cp.load_profile(self.db, "aaa")["company_name_vi"], "Công ty Cổ phần AAA")
        self.assertIsNone(cp.load_profile(self.db, "ZZZ"))
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), digest)

    def test_load_profile_without_table_returns_none(self):
        self.assertIsNone(cp.load_profile(self.db, "AAA"))

    def test_module_import_did_not_import_vnstock(self):
        self.assertFalse(any(name == "vnstock" or name.startswith("vnstock.") for name in sys.modules
                             if not getattr(sys.modules[name], "is_vnstock_test_stub", False)))


class TestReportIntegration(StorageCase):
    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as connection:
            for table in ("balance_sheet", "income_statement", "cash_flow"):
                connection.execute(f"CREATE TABLE {table} (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                                   f"value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.execute("INSERT INTO income_statement VALUES ('VN', 'Net sales', 'net_sales', 2024, 100.0, "
                               "'AAA', 'UNKNOWN', 'ANNUAL')")
            connection.commit()

    def profile(self):
        return cr.build_company_report("AAA", self.db)["sections"]["overview"]["company_profile"]

    def test_profile_fields_are_filled_with_status_and_provenance(self):
        self.ingest(["AAA"])
        profile = self.profile()
        self.assertEqual(set(profile), set(cr.PROFILE_FIELDS))
        self.assertEqual(profile["company_name"]["value"], "Công ty Cổ phần AAA")
        self.assertEqual(profile["company_name"]["detail"]["english_name"], "AAA Joint Stock Company")
        self.assertEqual(profile["exchange"]["value"], "HOSE")
        self.assertEqual(profile["listing"]["value"]["listing_date"], "2006-01-19")
        self.assertEqual(profile["industry"]["value"], "Thực phẩm và đồ uống")
        self.assertEqual([level["code"] for level in profile["icb_classification"]["value"]],
                         ["3000", "3500", "3570", "3577"])
        self.assertEqual(profile["icb_classification"]["status"], "ok")
        self.assertEqual(profile["company_description"]["value"]["vi"],
                         cp.clean_description(PROFILE_HTML_VI))
        self.assertEqual(profile["company_name"]["source"]["source_fields"]["company_name_vi"],
                         "details.viOrganName")
        self.assertEqual(profile["ownership_snapshot"]["value"]["foreign_ownership_ratio"], 0.49)

    def test_qualitative_fields_are_evidence_backed_items_or_explicitly_missing(self):
        # Schema 1.3 (replaces the keyword excerpts of 1.2): items with an exact supporting quote,
        # machine-extracted from the VCI description and labelled extracted_unverified.
        self.ingest(["AAA"])
        profile = self.profile()
        description = profile["company_description"]["value"]
        activities = profile["main_business_activities"]
        self.assertEqual(activities["status"], "extracted_unverified")
        self.assertIn("sản xuất sữa", [item["name"] for item in activities["value"]])
        geography = profile["geographic_presence"]
        self.assertEqual([(item["name"], item["presence_type"]) for item in geography["value"]
                          if item["evidence"]["text"] in description["vi"]],
                         [("50 quốc gia", "sales_or_export_market")])
        for record in (activities, geography):
            for item in record["value"]:
                self.assertEqual(item["verification_status"], "extracted_unverified")
                self.assertTrue(any(item["evidence"]["text"] in text for text in description.values()))
        # "Sản phẩm của AAA ..." / "Its products ..." name no product category: not available.
        self.assertEqual(profile["products_services"]["status"], "not_available")
        for name in ("business_model", "revenue_sources"):
            self.assertIsNone(profile[name]["value"])
            self.assertEqual(profile[name]["status"], "not_available")

    def test_description_without_relevant_sentences_gives_not_available(self):
        self.ingest(["AAA"], details_by_ticker={"AAA": details(profile="<p>AAA được thành lập năm 1990.</p>",
                                                               enProfile="<p>AAA was founded in 1990.</p>")})
        record = self.profile()["geographic_presence"]
        self.assertIsNone(record["value"])
        self.assertEqual(record["status"], "not_available")

    def test_profile_meta_and_json(self):
        self.ingest(["AAA"])
        report = cr.build_company_report("AAA", self.db)
        meta = report["sections"]["overview"]["company_profile_meta"]
        self.assertEqual(meta["status"], "ok")
        self.assertEqual(meta["provider"], "VCI")
        self.assertIn("details", meta["source_endpoints"])
        # 1.6 (Pass 7 stabilisation): additive over 1.5 > 1.4 > 1.3; every change list is in the report.
        self.assertEqual(report["meta"]["schema_version"], "1.7")
        changes = report["meta"]["schema_changes"]
        self.assertEqual((changes["compatible_with"], changes["previous"]["compatible_with"],
                          changes["previous"]["previous"]["compatible_with"]), ("1.6", "1.5", "1.4"))
        json.loads(cr.to_json(report))

    def test_report_without_profile_explains_how_to_get_one(self):
        profile = self.profile()
        for record in profile.values():
            self.assertIsNone(record["value"])
            self.assertEqual(record["status"], "not_available")
            self.assertIn("not ingested", record["reason"])

    def test_report_building_never_writes(self):
        self.ingest(["AAA"])
        digest = hashlib.sha256(self.db.read_bytes()).hexdigest()
        cr.build_company_report("AAA", self.db)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), digest)


class TestMainStage(unittest.TestCase):
    def test_profile_failure_never_stops_the_pipeline(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _vnstock_stub import import_without_vnstock
        main = import_without_vnstock("main")
        logger = logging.getLogger("test")
        with mock.patch.object(cp, "ingest_company_profiles", side_effect=RuntimeError("VCI down")):
            main.run_company_profiles(["AAA"], "unused.db", logger)   # must not raise


if __name__ == "__main__":
    unittest.main()
