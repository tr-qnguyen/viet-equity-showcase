"""Data foundation: store, periods / TTM, price adjustment / valuation, adapters, orchestration, coverage.

Isolated: temporary SQLite files, synthetic source responses, fake openers; no network, no real vnstock (the VCI
adapter gets a stand-in item-id function; its fetch is never called)."""
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

import config
import foundation_market as market
import foundation_periods as periods
import foundation_sources as sources
import foundation_store as store
import foundation_update as update

ROOT = Path(__file__).resolve().parents[1]


class TempStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "foundation.db"
        self.production = Path(self.tmp.name) / "financial_data.db"
        sqlite3.connect(self.production).close()
        self.db = store.open_store(self.path, create=True, production_path=self.production)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()


def value_row(ticker="AAA", statement="income_statement", year=2024, period="FY", field="f1", value=100.0,
              source="TEST", payload="p1", item_id=None):
    return {"ticker": ticker, "statement": statement, "fiscal_year": year, "fiscal_period": period, "scope": "UNKNOWN",
            "source": source, "field_code": field, "item_id": item_id or field, "label_vi": None, "label_en": None,
            "value": value, "unit": "VND", "currency": "VND", "payload_id": payload}


class StoreTests(TempStore):
    def test_refuses_the_production_database_and_missing_files(self):
        with self.assertRaises(store.StoreError):
            store.open_store(self.production, production_path=self.production)
        with self.assertRaises(store.StoreError):
            store.open_store(Path(self.tmp.name) / "typo.db", production_path=self.production)

    def test_payload_is_stored_once(self):
        a = store.store_payload(self.db, "S", "d", "AAA", {"x": 1}, {"b": [1, 2]})
        b = store.store_payload(self.db, "S", "d", "AAA", {"x": 1}, {"b": [1, 2]})
        c = store.store_payload(self.db, "S", "d", "AAA", {"x": 1}, {"b": [1, 3]})
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM raw_payloads").fetchone()[0], 2)

    def test_restatement_creates_a_version_and_keeps_the_old_value(self):
        self.assertEqual(store.upsert_statement_values(self.db, [value_row()])["inserted"], 1)
        self.assertEqual(store.upsert_statement_values(self.db, [value_row()])["unchanged"], 1)
        self.assertEqual(store.upsert_statement_values(self.db, [value_row(value=90.0, payload="p2")])["restated"], 1)
        rows = self.db.execute("SELECT version, value, is_current FROM statement_values ORDER BY version").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, 100.0, 0), (2, 90.0, 1)])
        change = self.db.execute("SELECT kind, material, detail FROM change_log").fetchone()
        self.assertEqual((change["kind"], change["material"]), ("restatement", 1))
        self.assertEqual(json.loads(change["detail"])["old"], 100.0)

    def test_missing_value_stays_missing(self):
        store.upsert_statement_values(self.db, [value_row(value=None)])
        self.assertIsNone(self.db.execute("SELECT value FROM statement_values").fetchone()[0])
        self.assertEqual(store.upsert_statement_values(self.db, [value_row(value=None)])["unchanged"], 1)

    def test_price_revision_is_recorded(self):
        bar = {"ticker": "AAA", "trade_date": "2026-01-02", "open": 1, "high": 1, "low": 1, "close": 10.0,
               "volume": 5, "unit": "VND", "price_basis": "PROVIDER_ADJUSTED", "source": "S", "payload_id": "p"}
        store.upsert_prices(self.db, [bar])
        self.assertEqual(store.upsert_prices(self.db, [bar])["unchanged"], 1)
        self.assertEqual(store.upsert_prices(self.db, [{**bar, "close": 9.5}])["revised"], 1)
        self.assertEqual(tuple(self.db.execute("SELECT old_close, new_close FROM price_revisions").fetchone()),
                         (10.0, 9.5))

    def test_corporate_action_is_idempotent(self):
        action = {"ticker": "AAA", "action_type": "CASH_DIVIDEND", "ex_date": "2026-05-11", "cash_per_share_vnd": 500,
                  "source": "S", "payload_id": "p"}
        self.assertTrue(store.upsert_corporate_action(self.db, action))
        self.assertFalse(store.upsert_corporate_action(self.db, action))
        self.assertTrue(store.upsert_corporate_action(self.db, {**action, "cash_per_share_vnd": 600}))

    def test_news_deduplication(self):
        item = {"canonical_ref": "https://hsx.vn/a", "url": "https://hsx.vn/a", "title": "VNM: Chốt quyền cổ tức",
                "dedupe_key": sources.news_dedupe_key("VNM: Chốt quyền cổ tức", "2026-11-02"),
                "published_at": "2026-11-02", "retrieved_at": "x", "source_id": "HOSE", "source_type": "EXCHANGE",
                "category": "dividend", "tickers": ["VNM"], "payload_id": "p"}
        self.assertEqual(store.upsert_news(self.db, item), "new")
        self.assertEqual(store.upsert_news(self.db, item), "known")
        copy = {**item, "canonical_ref": "https://press.vn/b", "url": "https://press.vn/b", "source_id": "PRESS",
                "dedupe_key": sources.news_dedupe_key("VNM - chốt quyền cổ tức!", "2026-11-02T09:00:00"),
                "tickers": ["VNM", "SCIC"]}
        self.assertEqual(store.upsert_news(self.db, copy), "duplicate")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_items").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_tickers").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT duplicate_url FROM news_duplicates").fetchone()[0], "https://press.vn/b")


def quarterly_values(standalone=True, fields=6, year=2024, q=(10.0, 20.0, 30.0, 40.0)):
    values = {}
    for i in range(fields):
        scale = i + 1
        qs = [v * scale for v in q]
        reported = qs if standalone else [sum(qs[:k + 1]) for k in range(4)]
        for name, v in zip(periods.QUARTERS, reported):
            values.setdefault((year, name), {})[f"f{i}"] = v
        values.setdefault((year, "FY"), {})[f"f{i}"] = sum(qs)
    return values


class PeriodTests(unittest.TestCase):
    def test_period_from_length(self):
        self.assertEqual([periods.period_from_length(x) for x in (1, 4, 5, 6, None, "x")],
                         ["Q1", "Q4", "FY", None, None, None])

    def test_basis_detection(self):
        self.assertEqual(periods.detect_basis("income_statement", quarterly_values(True))["basis"], "STANDALONE")
        self.assertEqual(periods.detect_basis("cash_flow", quarterly_values(False))["basis"], "CUMULATIVE")
        self.assertEqual(periods.detect_basis("cash_flow", quarterly_values(True, fields=3))["basis"], "UNKNOWN")
        mixed = quarterly_values(True, fields=3)                     # 3 standalone fields + 3 cumulative ones
        for key, value in quarterly_values(False, fields=3).items():
            mixed[key].update({f"g{n}": x for n, x in value.items()})
        self.assertEqual(periods.detect_basis("cash_flow", mixed)["basis"], "UNKNOWN")
        self.assertEqual(periods.detect_basis("balance_sheet", {})["basis"], "POINT_IN_TIME")

    def test_fields_that_do_not_discriminate_are_ignored(self):
        values = quarterly_values(True, fields=6, q=(0.0, 0.0, 0.0, 40.0))   # Q4 = FY = sum: no evidence
        self.assertEqual(periods.detect_basis("income_statement", values)["basis"], "UNKNOWN")

    def test_decumulation(self):
        cumulative = {(2024, "Q1"): 10.0, (2024, "Q2"): 30.0, (2024, "Q3"): 60.0, (2024, "Q4"): 100.0}
        out = periods.standalone_quarters("CUMULATIVE", cumulative)
        self.assertEqual([out[(2024, q)]["value"] for q in periods.QUARTERS], [10.0, 20.0, 30.0, 40.0])
        gap = periods.standalone_quarters("CUMULATIVE", {(2024, "Q1"): 10.0, (2024, "Q3"): 60.0})
        self.assertIsNone(gap[(2024, "Q3")]["value"])
        unknown = periods.standalone_quarters("UNKNOWN", cumulative)
        self.assertTrue(all(v["value"] is None for v in unknown.values()))

    def test_ttm_yoy_qoq(self):
        series = periods.standalone_quarters("STANDALONE", {(y, q): float(10 * (y - 2022) + i + 1)
                                                            for y in (2023, 2024) for i, q in enumerate(periods.QUARTERS)})
        result = periods.ttm(series, (2024, "Q4"))
        # 2023: 11, 12, 13, 14   2024: 21, 22, 23, 24
        self.assertEqual((result["value"], result["status"]), (21 + 22 + 23 + 24, "OK"))
        self.assertEqual(result["quarters"], ["2024-Q1", "2024-Q2", "2024-Q3", "2024-Q4"])
        self.assertEqual(periods.ttm(series, (2024, "Q1"))["value"], 12 + 13 + 14 + 21)  # 2023-Q2 .. 2024-Q1
        self.assertEqual(periods.ttm(series, (2023, "Q2"))["status"], "MISSING")
        self.assertAlmostEqual(periods.yoy(series, (2024, "Q1"))["value"], 21 / 11 - 1)
        self.assertAlmostEqual(periods.qoq(series, (2024, "Q1"))["value"], 21 / 14 - 1)
        self.assertEqual(periods.growth(5, -1)["status"], "NOT_EVALUABLE")
        self.assertEqual(periods.growth(None, 1)["status"], "MISSING")

    def test_consecutive_quarters_and_audit_status(self):
        keys = [(2023, "Q3"), (2023, "Q4"), (2024, "Q1"), (2024, "Q3"), (2024, "Q4")]
        self.assertEqual(periods.consecutive_quarters(keys), [(2024, "Q3"), (2024, "Q4")])
        self.assertEqual(periods.audit_status("Q2")[0], "UNAUDITED")
        self.assertEqual(periods.audit_status("FY")[0], "UNKNOWN")


class MarketTests(unittest.TestCase):
    def bars(self):
        return [{"trade_date": d, "close": c} for d, c in
                (("2026-05-07", 30000.0), ("2026-05-08", 30000.0), ("2026-05-11", 29500.0), ("2026-05-12", 29600.0),
                 ("2026-05-25", 27000.0))]

    def test_factors(self):
        self.assertAlmostEqual(market.action_factor({"action_type": "CASH_DIVIDEND", "cash_per_share_vnd": 500},
                                                    30000)["factor"], 29500 / 30000)
        self.assertAlmostEqual(market.action_factor({"action_type": "STOCK_DIVIDEND", "new_shares_per_share": 0.1},
                                                    None)["factor"], 1 / 1.1)
        rights = market.action_factor({"action_type": "RIGHTS_ISSUE", "new_shares_per_share": 0.5,
                                       "issue_price_vnd": 10000}, 30000)
        self.assertAlmostEqual(rights["factor"], ((30000 + 0.5 * 10000) / 1.5) / 30000)
        self.assertIsNone(market.action_factor({"action_type": "RIGHTS_ISSUE", "new_shares_per_share": 0.5},
                                               30000)["factor"])

    def test_adjustment_removes_the_ex_date_drop(self):
        actions = [{"action_type": "CASH_DIVIDEND", "ex_date": "2026-05-11", "cash_per_share_vnd": 500}]
        result = market.adjust_prices(self.bars(), actions, "RAW")
        adjusted = {b["trade_date"]: b["adj_close"] for b in result["bars"]}
        self.assertAlmostEqual(adjusted["2026-05-08"], 29500.0)
        self.assertEqual(adjusted["2026-05-25"], 27000.0)
        self.assertEqual(result["status"], "OK")

    def test_refuses_non_raw_and_marks_broken_history(self):
        with self.assertRaises(market.AdjustmentError):
            market.adjust_prices(self.bars(), [], "PROVIDER_ADJUSTED")
        actions = [{"action_type": "RIGHTS_ISSUE", "ex_date": "2026-05-12", "new_shares_per_share": 0.2}]
        result = market.adjust_prices(self.bars(), actions, "RAW")
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["bars"][0]["adj_close"])
        self.assertEqual(result["bars"][-1]["adj_close"], 27000.0)

    def test_valuation(self):
        inputs = {"ttm_net_profit_parent": 1e12, "ttm_revenue": 1e13, "equity_parent": 5e12,
                  "dividends_per_share_12m": 1000, "ttm_ebitda": None, "total_debt": None, "cash": None}
        result = market.valuation(20000, 1e9, "listed", inputs, financial_institution=False)
        self.assertAlmostEqual(result["pe_ttm"]["value"], 20.0)
        self.assertAlmostEqual(result["pb"]["value"], 4.0)
        self.assertAlmostEqual(result["dividend_yield"]["value"], 0.05)
        self.assertEqual(result["ev_ebitda"]["status"], "MISSING")
        self.assertIn("treasury", result["notes"][0])
        loss = market.valuation(20000, 1e9, "outstanding", {**inputs, "ttm_net_profit_parent": -1}, True)
        self.assertEqual(loss["pe_ttm"]["status"], "NOT_EVALUABLE")
        self.assertEqual(loss["ev_ebitda"]["status"], "NOT_APPLICABLE")

    def test_dividends_unknown_vs_none(self):
        self.assertIsNone(market.dividends_last_12_months([], "2026-11-22"))
        actions = [{"action_type": "CASH_DIVIDEND", "ex_date": "2024-01-01", "cash_per_share_vnd": 500},
                   {"action_type": "CASH_DIVIDEND", "ex_date": "2026-05-11", "cash_per_share_vnd": 500},
                   {"action_type": "CASH_DIVIDEND", "ex_date": "2026-11-11", "cash_per_share_vnd": 2500}]
        self.assertEqual(market.dividends_last_12_months(actions, "2026-11-22"), 3000)
        self.assertEqual(market.dividends_last_12_months(actions[:1], "2026-11-22"), 0)


def vci_statement_body(standalone=True):
    dictionary = [{"field_name": f"isa{i}", "en_name": f"Item {i}", "name": f"Mục {i}", "report_name": "INCOME"}
                  for i in range(6)]
    dictionary += [{"field_name": f"cfa{i}", "en_name": f"Cash {i}", "name": f"Tiền {i}", "report_name": "CF"}
                   for i in range(6)]
    dictionary += [{"field_name": "bsa1", "en_name": "Total assets", "name": "Tổng tài sản", "report_name": "BS"}]
    body = {"dictionary": dictionary, "income_statement": [], "cash_flow": [], "balance_sheet": []}
    publish = {"Q1": "2024-04-25", "Q2": "2024-07-25", "Q3": "2024-10-25", "Q4": "2025-01-25", "FY": "2025-03-20"}
    for name, prefix, basis_standalone in (("income_statement", "isa", True), ("cash_flow", "cfa", standalone)):
        values = quarterly_values(basis_standalone)
        for (year, period), fields in values.items():
            length = 5 if period == "FY" else int(period[1])
            row = {"yearReport": year, "lengthReport": length, "publicDate": publish[period] + "T00:00:00",
                   "createDate": "a", "updateDate": "a"}
            row.update({f"{prefix}{k[1:]}": v for k, v in fields.items()})
            body[name].append(row)
    for period, length in (("Q4", 4), ("FY", 5)):
        body["balance_sheet"].append({"yearReport": 2024, "lengthReport": length, "publicDate": publish[period],
                                      "createDate": "a", "updateDate": "b", "bsa1": 1000.0})
    return body


class VCIAdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = sources.VCIAdapter(item_id_fn=lambda en: None if en is None else en.lower().replace(" ", "_"))

    def test_statements(self):
        tables = self.adapter.normalize("statements_quarterly", "AAA", vci_statement_body(), "p", "2026-11-22T00:00")
        periods_ = {(r["statement"], r["fiscal_period"]): r for r in tables["statement_periods"]}
        self.assertEqual(periods_[("income_statement", "Q1")]["period_status"], "VERIFIED")
        self.assertEqual(periods_[("income_statement", "Q1")]["audit_status"], "UNAUDITED")
        self.assertIn("updated", periods_[("balance_sheet", "FY")]["period_reason"])
        value = next(r for r in tables["statement_values"] if r["field_code"] == "isa1"
                     and r["fiscal_period"] == "Q2")
        self.assertEqual((value["item_id"], value["unit"], value["scope"]), ("item_1", "VND", "UNKNOWN"))

    def test_ambiguous_and_early_periods_get_no_values(self):
        body = vci_statement_body()
        body["income_statement"].append(dict(body["income_statement"][0]))         # duplicate period
        body["cash_flow"][0]["publicDate"] = "2024-03-01"                         # before the quarter end
        tables = self.adapter.normalize("statements_quarterly", "AAA", body, "p", "x")
        status = {(r["statement"], r["fiscal_year"], r["fiscal_period"]): r["period_status"]
                  for r in tables["statement_periods"]}
        first_is = body["income_statement"][0]
        key = ("income_statement", first_is["yearReport"], periods.period_from_length(first_is["lengthReport"]))
        self.assertEqual(status[key], "UNVERIFIED")
        first_cf = body["cash_flow"][0]
        self.assertEqual(status[("cash_flow", first_cf["yearReport"],
                                 periods.period_from_length(first_cf["lengthReport"]))], "UNVERIFIED")
        self.assertFalse([r for r in tables["statement_values"] if (r["statement"], r["fiscal_year"],
                                                                     r["fiscal_period"]) == key])

    def test_empty_statement_is_an_error(self):
        body = vci_statement_body()
        body["cash_flow"] = []
        with self.assertRaises(sources.SourceError):
            self.adapter.normalize("statements_quarterly", "AAA", body, "p", "x")

    def test_prices_events_overview_news(self):
        prices = self.adapter.normalize("prices_daily", "AAA", [{"time": "2026-11-20T00:00:00.000", "open": 20.45,
                                                                  "high": 20.5, "low": 20.1, "close": 20.45,
                                                                  "volume": 100}], "p", "x")["prices_daily"]
        self.assertEqual((prices[0]["close"], prices[0]["price_basis"]), (20450.0, "PROVIDER_ADJUSTED"))
        events = self.adapter.normalize("corporate_events", "AAA", [
            {"id": "1", "event_code": "DIV", "event_title_vi": "Trả cổ tức bằng tiền mặt - 500 VND",
             "exright_date": "2026-05-11", "value_per_share": 500.0, "exercise_ratio": 0.05},
            {"id": "2", "event_code": "ISS", "event_title_vi": "Phát hành cổ phiếu - Trả Cổ tức bằng Cổ phiếu tỉ lệ 10%",
             "exright_date": "2026-05-25", "value_per_share": None, "exercise_ratio": 0.1},
            {"id": "3", "event_code": "ISS", "event_title_vi": "Phát hành cổ phiếu - Cổ phiếu thưởng tỉ lệ 10%",
             "exright_date": "2024-05-23", "exercise_ratio": 0.1},
            {"id": "4", "event_code": "DDINS", "event_title_vi": "SCIC đăng ký mua", "public_date": "2026-07-14"},
        ], "p", "x")
        kinds = [a["action_type"] for a in events["corporate_actions"]]
        self.assertEqual(kinds, ["CASH_DIVIDEND", "STOCK_DIVIDEND", "BONUS_SHARES"])
        self.assertEqual(events["corporate_actions"][0]["cash_per_share_vnd"], 500.0)
        self.assertEqual(events["company_records"][0]["dataset"], "insider_transactions")
        overview = self.adapter.normalize("overview", "AAA", [{"organ_name": "A", "issue_share": 100.0,
                                                               "issue_share__2": 120.0, "free_float": 40.0}],
                                          "p", "2026-11-22T00:00")
        self.assertEqual([s["kind"] for s in overview["share_counts"]], ["free_float"])   # conflicting counts dropped
        news = self.adapter.normalize("news", "AAA", [{"news_id": 7, "news_title": "AAA: Giải trình KQKD quý 3",
                                                       "public_date": "2026-11-01T10:00:00"}], "p", "x")["news"][0]
        self.assertEqual((news["canonical_ref"], news["url"], news["category"]), ("vci-news:7", None, "earnings"))

    def test_url_and_category_helpers(self):
        self.assertEqual(sources.canonical_url("HTTPS://Example.VN/a/?utm_source=x&b=2#top"), "https://example.vn/a?b=2")
        self.assertEqual(sources.classify_news("Bổ nhiệm Tổng Giám đốc mới"), "management_change")
        self.assertEqual(sources.classify_news("Thời tiết"), "other")


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class OtherAdapterTests(unittest.TestCase):
    def test_ssi_needs_credentials_and_keeps_both_price_bases(self):
        adapter = sources.SSIFastConnectAdapter(opener=lambda *a, **k: self.fail("no request without a key"))
        adapter.consumer_id = adapter.consumer_secret = None
        with self.assertRaises(sources.NotConfigured):
            adapter.fetch("prices_daily", "HUB", from_date="01/07/2023", to_date="31/07/2023")
        rows = adapter.normalize("prices_daily", "HUB", [{"TradingDate": "19/07/2023", "ClosePrice": "20000",
                                                         "ClosePriceAdjusted": "17392", "OpenPrice": "19900",
                                                         "HighestPrice": "20100", "LowestPrice": "19800",
                                                         "TotalMatchVol": "1000"}], "p", "x")["prices_daily"]
        self.assertEqual({(r["price_basis"], r["close"]) for r in rows}, {("RAW", 20000.0),
                                                                         ("PROVIDER_ADJUSTED", 17392.0)})
        self.assertEqual(rows[0]["trade_date"], "2023-07-19")

    def test_ssi_token_and_paging(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            if request.full_url.endswith("AccessToken"):
                return FakeResponse(json.dumps({"data": {"accessToken": "T"}}).encode())
            return FakeResponse(json.dumps({"data": [{"TradingDate": "19/07/2023"}]}).encode())
        adapter = sources.SSIFastConnectAdapter(opener=opener)
        adapter.consumer_id, adapter.consumer_secret = "id", "secret"
        request, rows = adapter.fetch("prices_daily", "HUB", from_date="01/07/2023", to_date="31/07/2023")
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(calls), 2)            # token + one page (short page ends paging)

    def test_ssi_refuses_a_series_cut_by_the_page_limit(self):
        def opener(request, timeout):
            if request.full_url.endswith("AccessToken"):
                return FakeResponse(json.dumps({"data": {"accessToken": "T"}}).encode())
            page = [{"TradingDate": "19/07/2023"}] * sources.SSIFastConnectAdapter.PAGE_SIZE
            return FakeResponse(json.dumps({"data": page}).encode())
        adapter = sources.SSIFastConnectAdapter(opener=opener)
        adapter.consumer_id, adapter.consumer_secret = "id", "secret"
        with self.assertRaises(sources.SourceError):
            adapter.fetch("prices_daily", "HUB", from_date="01/07/2013", to_date="31/07/2023")

    def test_world_bank(self):
        body = [{"page": 1}, [{"indicator": {"id": "FP.CPI.TOTL.ZG"}, "date": "2024", "value": 3.6},
                              {"indicator": {"id": "FP.CPI.TOTL.ZG"}, "date": "2025", "value": None}]]
        adapter = sources.WorldBankAdapter(opener=lambda r, timeout: FakeResponse(json.dumps(body).encode()))
        request, fetched = adapter.fetch("macro_annual", None, indicator="FP.CPI.TOTL.ZG")
        rows = adapter.normalize("macro_annual", None, fetched, "p", "x")["macro_values"]
        self.assertEqual([(r["series_id"], r["period"], r["value"]) for r in rows],
                         [("WB:FP.CPI.TOTL.ZG", "2024", 3.6), ("WB:FP.CPI.TOTL.ZG", "2025", None)])
        bad = sources.WorldBankAdapter(opener=lambda r, timeout: FakeResponse(b'[{"message": "x"}]'))
        with self.assertRaises(sources.SourceError):
            bad.fetch("macro_annual", None, indicator="X")

    def test_curated_pack_is_all_or_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.json"
            good = {"ticker": "VNM", "action_type": "CASH_DIVIDEND", "ex_date": "2026-11-11",
                    "cash_per_share_vnd": 2500, "source_url": "https://www.vinamilk.com.vn/x",
                    "retrieved_at": "2026-11-22T00:00:00Z"}
            path.write_text(json.dumps({"kind": "corporate_actions", "prepared_by": "owner",
                                        "records": [good, {**good, "source_url": "http://x"}]}), encoding="utf-8")
            with self.assertRaises(sources.SourceError):
                sources.CuratedFileAdapter().fetch("corporate_actions", None, path=path)
            path.write_text(json.dumps({"kind": "corporate_actions", "prepared_by": "owner", "records": [good]}),
                            encoding="utf-8")
            request, body = sources.CuratedFileAdapter().fetch("corporate_actions", None, path=path)
            rows = sources.CuratedFileAdapter().normalize("corporate_actions", None, body, "p", "x")
            self.assertEqual(rows["corporate_actions"][0]["source"], "CURATED:owner")

    def test_legacy_database_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            with closing(sqlite3.connect(path)) as legacy:
                for table in sources.VCIAdapter.STATEMENTS:
                    legacy.execute(f"CREATE TABLE {table} (item, item_en, item_id, year, value, ticker, period_type, "
                                   "public_date, fetched_at)")
                    legacy.execute(f"INSERT INTO {table} VALUES ('Doanh thu', 'Revenue', 'net_sales', 2024, 5.0, "
                                   "'AAA', 'ANNUAL', '2025-03-01', 'x')")
                    legacy.execute(f"INSERT INTO {table} VALUES ('Doanh thu', 'Revenue', 'net_sales', 2025, 6.0, "
                                   "'AAA', 'UNVERIFIED', NULL, 'x')")
                legacy.commit()
            adapter = sources.LegacyDatabaseAdapter(path)
            request, body = adapter.fetch("statements_annual", "AAA")
            tables = adapter.normalize("statements_annual", "AAA", body, "p", "x")
            self.assertEqual({r["fiscal_year"] for r in tables["statement_values"]}, {2024})
            self.assertEqual({(r["fiscal_year"], r["period_status"]) for r in tables["statement_periods"]},
                             {(2024, "VERIFIED"), (2025, "UNVERIFIED")})


class LegacyDuplicateTests(TempStore):
    def test_repeated_item_ids_are_separate_lines_not_restatements(self):
        legacy_path = Path(self.tmp.name) / "legacy.db"
        with closing(sqlite3.connect(legacy_path)) as legacy:
            for table in sources.VCIAdapter.STATEMENTS:
                legacy.execute(f"CREATE TABLE {table} (item, item_en, item_id, year, value, ticker, period_type)")
            for label, value in (("Hao mòn TSCĐ hữu hình", -5.0), ("Hao mòn TSCĐ thuê tài chính", 0.0),
                                 ("Nguyên giá", 10.0), ("Nguyên giá", 20.0)):
                item_id = "accumulated_depreciation" if label.startswith("Hao") else "cost"
                legacy.execute("INSERT INTO balance_sheet VALUES (?, 'x', ?, 2024, ?, 'AAA', 'ANNUAL')",
                               (label, item_id, value))
            legacy.commit()
        adapter = sources.LegacyDatabaseAdapter(legacy_path)
        for _ in range(2):                                   # idempotent re-import
            self.assertEqual(update.ingest_one(self.db, adapter, "statements_annual", "AAA", {})["status"], "OK")
        codes = [r[0] for r in self.db.execute("SELECT field_code FROM statement_values ORDER BY field_code")]
        self.assertEqual(len(codes), 4)
        self.assertIn("cost|Nguyên giá#2", codes)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM change_log WHERE kind = 'restatement'").fetchone()[0], 0)
        self.assertEqual(update.resolve_item(self.db, "AAA", "balance_sheet", ["cost"]), (None, None))  # ambiguous


class FakeAdapter(sources.Adapter):
    name = "FAKE"
    authorization = "AUTHORIZED"

    def __init__(self, responses, tables):
        self.responses, self.tables, self.calls = list(responses), tables, 0

    def fetch(self, dataset, ticker, **params):
        self.calls += 1
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return {"n": self.calls}, response

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        if body == "bad":
            raise sources.SourceError("bad body")
        return {k: [{**r, "payload_id": payload_id} for r in v] for k, v in self.tables(ticker).items()}


def quarter_tables(ticker, standalone_cf=False, years=(2021, 2022, 2023, 2024, 2025)):
    values, period_rows = [], []
    concepts = {"income_statement": ("isa", config.INCOME_STATEMENT_MAP["net_profit_parent"][0],
                                     config.INCOME_STATEMENT_MAP["revenue"][0]),
                "cash_flow": ("cfa", config.CASH_FLOW_MAP["operating_cash_flow"][0], "cf_other")}
    for year in years:
        for statement, (prefix, first, second) in concepts.items():
            standalone = statement == "income_statement" or standalone_cf
            data = quarterly_values(standalone, fields=6, year=year)
            for (y, p), fields in data.items():
                period_rows.append({"ticker": ticker, "statement": statement, "fiscal_year": y, "fiscal_period": p,
                                    "scope": "UNKNOWN", "source": "FAKE", "length_report": None, "public_date": None,
                                    "period_status": "VERIFIED", "period_reason": None,
                                    "basis": "ANNUAL" if p == "FY" else "UNKNOWN", "basis_evidence": None,
                                    "audit_status": "UNKNOWN", "audit_reason": None})
                for field, v in fields.items():
                    item = {"f0": first, "f1": second}.get(field, f"{prefix}_{field}")
                    values.append({**value_row(ticker, statement, y, p, f"{prefix}{field}", v, "FAKE"),
                                   "item_id": item})
        for p in ("Q4", "FY"):
            period_rows.append({"ticker": ticker, "statement": "balance_sheet", "fiscal_year": year,
                                "fiscal_period": p, "scope": "UNKNOWN", "source": "FAKE", "length_report": None,
                                "public_date": None, "period_status": "VERIFIED", "period_reason": None,
                                "basis": "POINT_IN_TIME", "basis_evidence": None, "audit_status": "UNKNOWN",
                                "audit_reason": None})
            for item, v in (("owners_equity", 5000.0), ("minority_interests", 500.0)):
                values.append({**value_row(ticker, "balance_sheet", year, p, item, v, "FAKE"), "item_id": item})
    return {"statement_values": values, "statement_periods": period_rows}


class UpdateTests(TempStore):
    def setUp(self):
        super().setUp()
        update.load_config(self.db)

    def test_config_files(self):
        universe = json.loads((ROOT / "data_sources" / "universe.json").read_text(encoding="utf-8"))
        proposed = [s["ticker"] for s in universe["securities"] if s["in_proposed"]]
        current = [s["ticker"] for s in universe["securities"] if s["in_current"]]
        self.assertEqual(len(proposed), 60)
        self.assertEqual(sorted(current), sorted(config.COMPANIES))
        for s in universe["securities"]:
            if s["in_current"]:
                self.assertEqual(s["financial_institution"], s["ticker"] in config.FINANCIAL_INSTITUTION_TICKERS)
        self.assertEqual(len(update.universe_tickers(self.db, "proposed")), 60)
        providers = json.loads((ROOT / "data_sources" / "providers.json").read_text(encoding="utf-8"))
        allowed = set(providers["authorization_states"])
        self.assertEqual(allowed, {"AUTHORIZED", "REQUIRES_CREDENTIALS", "REQUIRES_CONTRACT",
                                   "REQUIRES_WRITTEN_CONFIRMATION", "UNAUTHORIZED", "UNVERIFIED"})
        for p in providers["providers"]:
            self.assertIn(p["authorization"], allowed, p["id"])
            self.assertEqual(set(p["permissions"]), set(providers["permission_keys"]), p["id"])
            self.assertTrue(set(p["permissions"].values()) <= set(providers["permission_values"]), p["id"])
            if p["authorization"] not in ("AUTHORIZED", "REQUIRES_CREDENTIALS"):   # access is not a redistribution right
                self.assertNotEqual(p["permissions"]["redistribution"], "YES", p["id"])

    def test_unauthorized_adapter_is_refused_unless_allowed(self):
        adapter = FakeAdapter([[1]], lambda t: {})
        adapter.authorization = "UNAUTHORIZED"
        with self.assertRaises(update.UpdateError):
            update.ingest_one(self.db, adapter, "news", "VNM", {})
        self.assertEqual(adapter.calls, 0)
        result = update.ingest_one(self.db, adapter, "news", "VNM", {}, allow_unauthorized="owner test")
        self.assertEqual(result["status"], "NO_DATA")
        self.assertIn("owner test", self.db.execute("SELECT error FROM ingestion_runs").fetchone()[0])

    def test_transient_errors_are_retried(self):
        adapter = FakeAdapter([sources.TransientSourceError("429"), [1]], lambda t: {})
        waits = []
        result = update.ingest_one(self.db, adapter, "news", "VNM", {}, sleep=waits.append)
        self.assertEqual((result["status"], adapter.calls, waits), ("NO_DATA", 2, [5]))   # empty but answered
        always = FakeAdapter([sources.TransientSourceError("x")] * 3, lambda t: {})
        self.assertEqual(update.ingest_one(self.db, always, "news", "VNM", {}, sleep=waits.append)["status"], "FAILED")

    def test_failed_normalization_writes_nothing(self):
        adapter = FakeAdapter(["bad"], lambda t: {})
        result = update.ingest_one(self.db, adapter, "statements_quarterly", "VNM", {})
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM raw_payloads").fetchone()[0], 0)
        run = self.db.execute("SELECT status, error FROM ingestion_runs").fetchone()
        self.assertEqual(run["status"], "FAILED")

    def test_not_configured(self):
        adapter = FakeAdapter([sources.NotConfigured("needs key")], lambda t: {})
        self.assertEqual(update.ingest_one(self.db, adapter, "prices_daily", "VNM", {})["status"], "NOT_CONFIGURED")

    def test_quarterly_pipeline_basis_ttm_valuation_coverage(self):
        adapter = FakeAdapter([["q"]], lambda t: quarter_tables(t, standalone_cf=False))
        self.assertEqual(update.ingest_one(self.db, adapter, "statements_quarterly", "VNM", {})["status"], "OK")
        bases = {r["statement"]: r["basis"] for r in self.db.execute(
            "SELECT DISTINCT statement, basis FROM statement_periods WHERE fiscal_period = 'Q4'")}
        self.assertEqual(bases, {"income_statement": "STANDALONE", "cash_flow": "CUMULATIVE",
                                 "balance_sheet": "POINT_IN_TIME"})
        ttm = update.ttm_value(self.db, "VNM", "cash_flow", config.CASH_FLOW_MAP["operating_cash_flow"])
        self.assertEqual((ttm["value"], ttm["status"]), (100.0, "OK"))        # de-cumulated 10+20+30+40
        store.upsert_prices(self.db, [{"ticker": "VNM", "trade_date": "2026-11-20", "open": None, "high": None,
                                       "low": None, "close": 60000.0, "volume": 1, "unit": "VND", "price_basis": "RAW",
                                       "source": "FAKE", "payload_id": "p"}])
        self.db.execute("INSERT INTO share_counts VALUES ('VNM', '2026-11-20', 'outstanding', 2.0, 'FAKE', 'p')")
        snapshot = update.valuation_snapshot(self.db, "VNM")
        self.assertAlmostEqual(snapshot["pe_ttm"]["value"], 120000.0 / 100.0)
        self.assertAlmostEqual(snapshot["pb"]["value"], 120000.0 / 4500.0)
        rows = {r["domain"]: r for r in update.coverage_rows(self.db, "VNM", date(2026, 11, 22))}
        self.assertEqual((rows["financial_annual"]["status"], rows["financial_annual"]["periods"]), ("VERIFIED", 5))
        self.assertEqual(rows["financial_quarterly"]["status"], "VERIFIED")
        self.assertEqual(rows["financial_quarterly"]["periods"], 20)
        self.assertEqual(rows["prices_daily"]["status"], "VERIFIED")
        self.assertEqual(rows["valuation_inputs"]["status"], "VERIFIED")
        self.assertEqual(rows["statement_scope"]["status"], "MISSING")
        bundle = update.analysis_bundle(self.db, "VNM")
        self.assertEqual(bundle["quarterly_key_items"]["operating_cash_flow"]["quarters"]["2025-Q2"]["value"], 20.0)
        self.assertIn("SAB", bundle["peers"])                                 # retail_consumer framework
        self.assertTrue(bundle["macro_links"])

    def test_coverage_of_an_empty_ticker_is_explicit(self):
        rows = update.coverage_rows(self.db, "DHG", date(2026, 11, 22))
        self.assertEqual({r["domain"] for r in rows}, set(update.DOMAINS))
        self.assertTrue(all(r["status"] in store.STATUSES and (r["status"] != "MISSING" or r["reason"]) for r in rows))
        self.assertEqual({r["domain"]: r["status"] for r in rows}["peers"], "PARTIAL")

    def test_stale_prices(self):
        store.upsert_prices(self.db, [{"ticker": "VNM", "trade_date": "2026-10-01", "open": None, "high": None,
                                       "low": None, "close": 1.0, "volume": 1, "unit": "VND", "price_basis": "RAW",
                                       "source": "FAKE", "payload_id": "p"}])
        rows = {r["domain"]: r["status"] for r in update.coverage_rows(self.db, "VNM", date(2026, 11, 22))}
        self.assertEqual(rows["prices_daily"], "STALE")

    def test_refresh_queue(self):
        prices = FakeAdapter([[1]], lambda t: {"prices_daily": [
            {"ticker": t, "trade_date": "2026-11-20", "open": None, "high": None, "low": None, "close": 1.0,
             "volume": 1, "unit": "VND", "price_basis": "RAW", "source": "FAKE"}]})
        update.ingest_one(self.db, prices, "prices_daily", "VNM", {})
        queue = update.pending_refresh(self.db)
        self.assertEqual((queue["VNM"]["recompute_deterministic"], queue["VNM"]["ai_review_suggested"]), (True, False))
        statements = FakeAdapter([["q"]], lambda t: quarter_tables(t, years=(2025,)))
        update.ingest_one(self.db, statements, "statements_quarterly", "VNM", {})
        queue = update.pending_refresh(self.db)
        self.assertTrue(queue["VNM"]["ai_review_suggested"])
        self.assertEqual(queue["VNM"]["material_changes"][0]["kind"], "new_period")
        self.assertGreater(update.mark_processed(self.db), 0)
        self.assertEqual(update.pending_refresh(self.db), {})

    def test_cli_refuses_vci_without_a_reason_and_missing_stores(self):
        self.db.commit()
        self.assertEqual(update.main(["ingest", "--db", str(self.path), "--source", "vci", "--dataset", "news",
                                      "--tickers", "VNM"]), 2)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ingestion_runs").fetchone()[0], 0)
        with self.assertRaises(SystemExit):
            update.main(["coverage", "--db", str(Path(self.tmp.name) / "missing.db")])

    def test_cli_refuses_the_production_database(self):
        with self.assertRaises(SystemExit):
            update.main(["init", "--db", str(update.store.PRODUCTION_DB)])


if __name__ == "__main__":
    unittest.main()
