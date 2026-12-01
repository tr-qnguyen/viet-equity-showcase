"""Per-item staleness of AI drafts (draft_freshness): changed inputs, wording on inputs the draft never saw."""
import unittest

import draft_freshness as df


def doc(items, facts=None, gaps=None):
    return {"fact_sheet": {"facts": facts or {}, "findings": {}, "gaps": gaps or {}}, "ai": {"accepted": items}}


def item(item_id, ids, statement="x"):
    return {"item_id": item_id, "evidence_ids": ids, "statement": statement}


class ChangedInputs(unittest.TestCase):
    def test_changed_fact_and_changed_gap_withhold_only_their_items(self):
        stored = doc([item("A01", ["F01"]), item("A02", ["G01"]), item("A03", ["F02"])],
                     facts={"F01": {"v": 1}, "F02": {"v": 2}}, gaps={"G01": {"text": "no NPL, no CAR"}})
        rebuilt = {"facts": {"F01": {"v": 1}, "F02": {"v": 3}, "F09": {"v": 9}}, "findings": {}, "gaps": {"G01": {"text": "no CAR"}}}
        self.assertEqual(df.items_on_changed_inputs(stored, rebuilt), ["A02", "A03"])   # F01 equal; the new F09 touches nobody

    def test_an_id_that_disappeared_counts_as_changed(self):
        stored = doc([item("A01", ["F01"])], facts={"F01": {"v": 1}})
        self.assertEqual(df.items_on_changed_inputs(stored, {"facts": {}, "findings": {}, "gaps": {}}), ["A01"])


class StaleStatus(unittest.TestCase):
    def test_wording_about_an_unseen_input_kind_is_withheld(self):
        document = doc([item("A01", [], "Dữ liệu chưa được đối chiếu với báo cáo kiểm toán."), item("A02", [], "Doanh thu tăng 5,0%."),
                        item("A03", [], "Phạm vi báo cáo chưa được xác minh.")])
        self.assertEqual(df.items_on_stale_status(document, ["audited reconciliation"]), ["A01", "A03"])
        self.assertEqual(df.items_on_stale_status(document, ["developments"]), [])          # no wording depends on it
        self.assertEqual(df.items_on_stale_status(document, ["scope verification"]), ["A03"])
        self.assertEqual(df.items_on_stale_status(document, []), [])


if __name__ == "__main__":
    unittest.main()
