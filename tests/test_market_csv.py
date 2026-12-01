"""Owner-supplied market CSV import into a temporary foundation store (no network, no production database)."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

import foundation_market
import foundation_sources as sources
import foundation_store as store
import foundation_update as update

PRICES = ("ticker,trade_date,open,high,low,close,volume,unit,price_basis\n"
          "AAA,2026-11-20,10000,10500,9900,10200,1000,VND,RAW\n"
          "AAA,2026-11-23,10200,10800,10100,10700,1500,VND,RAW\n")
SHARES = "ticker,as_of,kind,shares\nAAA,2026-11-20,listed,1000000\n"


class MarketCsvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        production = root / "financial_data.db"
        sqlite3.connect(production).close()
        self.db = store.open_store(root / "f.db", create=True, production_path=production)
        self.addCleanup(self.db.close)
        self.root = root

    def ingest(self, dataset, text, license_ref="owner-licence-1"):
        path = self.root / f"{dataset}.csv"
        path.write_text(text, encoding="utf-8")
        return update.ingest_one(self.db, sources.MarketCsvAdapter(), dataset, None,
                                 {"path": str(path), "license_ref": license_ref})

    def test_prices_and_shares_are_stored_with_the_licence_in_the_source_and_rerun_is_a_noop(self):
        self.assertEqual(self.ingest("prices_daily", PRICES)["status"], "OK")
        self.assertEqual(self.ingest("share_counts", SHARES)["status"], "OK")
        self.assertEqual(self.ingest("prices_daily", PRICES)["rows_written"], 0)
        source = self.db.execute("SELECT DISTINCT source FROM prices_daily").fetchone()[0]
        self.assertEqual(source, "CSV_MARKET:owner-licence-1")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM prices_daily").fetchone()[0], 2)

    def test_licence_reference_is_required(self):
        self.assertNotEqual(self.ingest("prices_daily", PRICES, license_ref="")["status"], "OK")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM prices_daily").fetchone()[0], 0)

    def test_bad_rows_refuse_the_whole_file(self):
        for bad in (PRICES.replace("VND,RAW", "kVND,RAW", 1), PRICES.replace("10200", "-1", 1),
                    PRICES.replace("2026-11-20", "20/11/2026", 1)):
            self.assertNotEqual(self.ingest("prices_daily", bad)["status"], "OK")
        self.assertNotEqual(self.ingest("share_counts", SHARES.replace("listed", "total"))["status"], "OK")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM prices_daily").fetchone()[0], 0)

    def test_multiples_need_both_price_and_shares(self):
        multiples = foundation_market.valuation(10700, 1_000_000, "listed",
                                                {"ttm_net_profit_parent": 1_000_000_000, "equity_parent": 5_000_000_000}, False)
        self.assertEqual(multiples["market_cap"]["value"], 10_700_000_000)
        self.assertAlmostEqual(multiples["pe_ttm"]["value"], 10.7)
        self.assertEqual(foundation_market.valuation(None, 1_000_000, "listed", {}, False)["pe_ttm"]["status"], "MISSING")


if __name__ == "__main__":
    unittest.main()
