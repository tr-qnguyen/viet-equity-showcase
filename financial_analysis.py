"""AI Financial Analysis Core: a local model (Gemma via Ollama) writes the analysis, deterministic code supplies and checks
every number.

Layers (each one reads only the layer below it):
  1. data       company_report.build_company_report (statement metrics, read-only) + sector_metrics.compute (banks /
                securities firms, identity-checked statement lines)
  2. computed   financial_explain.explain: named deterministic rules (growth mix, margin bridge, DuPont, cash
                conversion, accruals, multi-year trend, bank / broker rules); no model
  3. fact sheet one id per item the model may use: F = a metric value of one year (formatted exactly as it may be
                quoted), E = a computed conclusion of a rule, G = a gap (not evaluable / not available, with the reason)
  4. model      one request per group of dimensions; JSON items {dimension, kind, statement, evidence_ids, reasoning}
  5. validator  fail-closed checks of every item (validate_item): ids exist, every number is copied from a cited
                F / E entry (the model never computes), years are cited years, the direction word before a number
                matches the cited change, explicit comparisons between two numbers hold, every metric named is a cited
                metric, no metric the data does not have (NPL, CAR, P/E ...), no outside context unless it is in the
                cited text, no recommendation / forecast / certainty wording, "unknown" items cite gaps and carry no
                number
  6. confidence a rule-based level per accepted item with its reasons (not a model score)
  7. output     one JSON document per run (write-once file, fact sheet SHA-256, prompt / validator / model identity),
                per dimension the deterministic findings next to the accepted AI items; every AI item is
                "needs_human_review"; review_packet() feeds review_ledger. Nothing is published: public_report has no
                path for this document and the financial database is never written.

The model's role is wording and connecting cited facts. A dimension without an accepted AI item still has its
deterministic findings; a dimension without data is "not_evaluable" with the gaps.

    python financial_analysis.py VNM HPG --db <db> --out-dir reports/analysis --audit-log logs/llm_audit/<run>.jsonl
    python financial_analysis.py --facts-only TCB --db <db>        (fact sheet + prompts, no model)
    python financial_analysis.py --compare a.json b.json            (stability between two runs)
"""
import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
import fact_context
import financial_explain as fe
import sector_metrics as sm

PIPELINE_VERSION = "financial_analysis v1"
PROMPT_VERSION = "fin-analysis-v3"
VALIDATOR_VERSION = "fa-v4"
DOCUMENT_SCHEMA = "financial-analysis-1"
DEFAULT_OUT_DIR = config.BASE_DIR / "reports" / "analysis"

NUM_CTX = 12288
OUTPUT_RESERVE = 3072
INPUT_LIMIT = int(NUM_CTX * 0.78) - OUTPUT_RESERVE          # 6,512 tokens (same safety fraction as business_analysis)
REQUEST_OPTIONS = {"num_ctx": NUM_CTX, "num_predict": OUTPUT_RESERVE}
MAX_ITEMS = 14
KINDS = ("observation", "interpretation", "unknown")

DIMENSIONS = {
    "growth": "Tăng trưởng doanh thu và lợi nhuận: mức tăng/giảm năm gần nhất, lợi nhuận tăng nhanh hay chậm hơn doanh thu",
    "trends": "Xu hướng nhiều năm: hướng đi của doanh thu, lợi nhuận, ROE qua các năm có trong dữ liệu",
    "profitability": "Khả năng sinh lời: các biên lợi nhuận (hoặc cơ cấu thu nhập với ngân hàng / chứng khoán) và nguyên "
                     "nhân thay đổi có trong dữ liệu",
    "liquidity_leverage": "Thanh khoản và đòn bẩy: nợ / vốn chủ, tài sản ngắn hạn / nợ ngắn hạn (ngân hàng: cho vay / "
                          "tiền gửi, vốn chủ / tài sản; chứng khoán: vay / vốn chủ)",
    "cash_flow_quality": "Chất lượng dòng tiền: dòng tiền kinh doanh so với lợi nhuận, chi đầu tư, dòng tiền tự do",
    "earnings_quality": "Chất lượng lợi nhuận: phần lợi nhuận chưa thu bằng tiền (dồn tích), lợi nhuận có đến từ hoạt động "
                        "chính không (ngân hàng: chi phí dự phòng; chứng khoán: phụ thuộc lãi FVTPL)",
    "capital_efficiency": "Hiệu quả sử dụng vốn: ROE, ROA, phân rã DuPont (biên ròng, vòng quay tài sản, đòn bẩy)",
    "strengths": "Điểm mạnh tài chính thể hiện trong dữ liệu",
    "weaknesses": "Điểm yếu tài chính thể hiện trong dữ liệu",
    "risks": "Rủi ro tài chính phát hiện từ dữ liệu (không phải rủi ro thị trường bên ngoài)",
}
GROUPS = (("growth", "trends", "profitability"), ("liquidity_leverage", "cash_flow_quality", "earnings_quality"),
          ("capital_efficiency", "strengths", "weaknesses", "risks"))
NOT_APPLICABLE = {"financial_institution": {"cash_flow_quality": "dòng tiền kinh doanh của ngân hàng / công ty chứng "
                                                                 "khoán chủ yếu là dòng tiền cho vay và tiền gửi, không "
                                                                 "đo chất lượng lợi nhuận như doanh nghiệp sản xuất"}}

# Finding rules (financial_explain) shown with each dimension; a rule may serve several dimensions.
RULE_DIMENSIONS = {
    "growth_mix": ("growth",), "trend": ("trends", "growth"), "margin_bridge": ("profitability",),
    "dupont": ("capital_efficiency", "profitability"), "leverage": ("liquidity_leverage",),
    "liquidity": ("liquidity_leverage",), "cash_conversion": ("cash_flow_quality", "earnings_quality"),
    "investment_funding": ("cash_flow_quality",), "earnings_quality": ("earnings_quality",),
    "solvency_scores": ("risks", "liquidity_leverage"), "bank_income_mix": ("profitability", "growth"),
    "bank_asset_quality": ("earnings_quality", "risks"), "bank_funding_capital": ("liquidity_leverage", "growth"),
    "broker_revenue_mix": ("profitability", "growth", "earnings_quality"),
    "broker_balance_sheet": ("liquidity_leverage", "risks"),
}
SYNTHESIS_DIMENSIONS = ("strengths", "weaknesses", "risks")
# Each negative / watch finding is listed once: weaknesses = how the business earns (growth, margins, returns, trend);
# risks = balance sheet, cash flow, earnings quality, solvency. Strengths: every positive finding.
SYNTHESIS_TOPICS = {"strengths": None,
                    "weaknesses": {"growth", "profitability", "returns", "trend"},
                    "risks": {"balance_sheet", "cash_flow", "earnings_quality", "risk"}}

# --- fact sheet -------------------------------------------------------------------------------------------------

# (section, metric, label, format, groups); format: amount | pct | pct2 | growth | times | score | int
REPORT_FACTS = {
    "non_financial": [
        ("revenue_earnings", "revenue", "Doanh thu thuần", "amount", (0,)),
        ("revenue_earnings", "net_profit", "Lợi nhuận sau thuế", "amount", (0,)),
        ("revenue_earnings", "net_profit_parent", "Lợi nhuận sau thuế của cổ đông công ty mẹ", "amount", (0,)),
        ("revenue_earnings", "revenue_growth", "Tăng trưởng doanh thu", "growth", (0,)),
        ("revenue_earnings", "net_profit_parent_growth", "Tăng trưởng lợi nhuận của cổ đông công ty mẹ", "growth", (0,)),
        ("profitability", "gross_margin", "Biên lợi nhuận gộp", "pct", (0,)),
        ("profitability", "operating_margin", "Biên lợi nhuận hoạt động", "pct", (0,)),
        ("profitability", "net_margin", "Biên lợi nhuận ròng", "pct", (0,)),
        ("profitability", "roe", "ROE (tổng lợi nhuận / vốn chủ bình quân)", "pct", (2,)),
        ("profitability", "roe_parent", "ROE của cổ đông công ty mẹ", "pct", (2,)),
        ("profitability", "roa", "ROA", "pct", (2,)),
        ("financial_health", "debt_to_equity", "Nợ phải trả / vốn chủ sở hữu", "times", (1,)),
        ("financial_health", "current_ratio", "Tài sản ngắn hạn / nợ ngắn hạn", "times", (1,)),
        ("financial_health", "altman_z_score", "Altman Z''", "score", (1,)),
        ("financial_health", "piotroski_f_score", "Piotroski F-score (trên 9)", "int", (1,)),
        ("cash_flow", "operating_cash_flow", "Dòng tiền từ hoạt động kinh doanh", "amount", (1,)),
        ("cash_flow", "capex", "Chi mua sắm tài sản cố định (âm = chi ra)", "amount", (1,)),
        ("cash_flow", "free_cash_flow", "Dòng tiền tự do", "amount", (1,)),
        ("cash_flow", "cfo_to_net_profit", "Dòng tiền kinh doanh / lợi nhuận sau thuế", "times", (1,)),
    ],
    "financial_institution": [
        ("revenue_earnings", "net_profit", "Lợi nhuận sau thuế", "amount", (0,)),
        ("revenue_earnings", "net_profit_growth", "Tăng trưởng lợi nhuận sau thuế", "growth", (0,)),
        ("profitability", "roe", "ROE (tổng lợi nhuận / vốn chủ bình quân)", "pct", (2,)),
        ("profitability", "roa", "ROA", "pct2", (2,)),
        ("financial_health", "total_assets", "Tổng tài sản", "amount", (1,)),
        ("financial_health", "total_equity", "Vốn chủ sở hữu", "amount", (1,)),
    ],
}
SECTOR_FORMATS = {"credit_cost": "pct2", "nii_to_avg_assets": "pct2", "loan_loss_reserve_ratio": "pct2",
                  "loan_to_deposit": "times", "margin_loans_to_equity": "times", "borrowings_to_equity": "times",
                  "loan_growth": "growth", "deposit_growth": "growth", "total_operating_income_growth": "growth",
                  "operating_revenue_growth": "growth", "margin_loan_growth": "growth"}
SECTOR_LABELS = dict(sm.BANK_METRICS, **sm.BROKER_METRICS)
SECTOR_GROUPS = {"nii_share": 0, "fee_share": 0, "cost_to_income": 0, "total_operating_income_growth": 0,
                 "brokerage_share": 0, "lending_income_share": 0, "fvtpl_net_share": 0, "net_margin_operating": 0,
                 "operating_revenue_growth": 0}                    # everything else: group 1 (balance sheet / risk)


def display(value: float, fmt: str) -> str:
    if fmt == "amount":
        return f"{fe._num(value / 1e9, 1)} tỷ đồng"
    if fmt == "pct":
        return fe.pct(value)
    if fmt == "pct2":
        return fe.pct(value, 2)
    if fmt == "growth":
        return ("+" if value >= 0 else "-") + fe.pct(abs(value))
    if fmt == "times":
        return fe.times(value)
    if fmt == "score":
        return fe._num(value, 2)
    return str(int(round(value)))


def _entry(report: dict, section: str, year: int, metric: str) -> dict:
    return (((report.get("sections") or {}).get(section) or {}).get("by_year") or {}).get(str(year), {}).get(metric) or {}


_NO_NPL_SENTENCE = re.compile(r"\s*Dữ liệu không có tỷ lệ nợ xấu, nên không đánh giá được mức bao phủ nợ xấu\.")
_NO_NPL_SENTENCE_EN = re.compile(r"\s*The data has no NPL ratio, so NPL coverage cannot be assessed\.")


def build_fact_sheet(report: dict, sector: Optional[dict], explanation: dict, extra: Optional[List[dict]] = None) -> dict:
    """{"facts": {F..: fact}, "findings": {E..: finding}, "gaps": {G..: gap}, "company_type", "fiscal_year", ...}.
    Ids are assigned in a fixed order, so the same data gives the same ids (and the same prompt)."""
    meta = report.get("meta") or {}
    years = sorted(int(y) for y in meta.get("years_reported") or [])
    kind = ((report.get("sections") or {}).get("overview") or {}).get("company_type") or "non_financial"
    kind = kind if kind in REPORT_FACTS else "non_financial"
    facts, gaps = {}, {}
    latest = years[-1] if years else None

    def add_gap(text: str, year: Optional[int] = None, metric: Optional[str] = None):
        gaps[f"G{len(gaps) + 1:02d}"] = {"id": f"G{len(gaps) + 1:02d}", "text": text, "year": year, "metric": metric}

    for section, metric, label, fmt, groups in REPORT_FACTS[kind]:
        for year in years:
            entry = _entry(report, section, year, metric)
            value = entry.get("value")
            if entry.get("status") == "ok" and isinstance(value, (int, float)) and math.isfinite(value):
                fid = f"F{len(facts) + 1:02d}"
                facts[fid] = {"id": fid, "metric": metric, "label": label, "year": year, "value": float(value),
                              "display": display(float(value), fmt), "format": fmt, "groups": list(groups),
                              "source": "company_report." + section, "caveats": []}
            elif year == latest:
                add_gap(f"{label} năm {year}: không đánh giá được ({entry.get('status') or 'missing'}"
                        + (f": {str(entry.get('reason'))[:160]}" if entry.get("reason") else "") + ")", year, metric)
    if sector and sector.get("status") == "ok":
        for year in years:
            for metric, entry in (sector.get("by_year") or {}).get(str(year), {}).items():
                fmt = SECTOR_FORMATS.get(metric, "pct")
                group = SECTOR_GROUPS.get(metric, 1)
                label, definition, _ = SECTOR_LABELS.get(metric, (metric, None, None))
                entry = dict({"label": label, "definition": definition}, **entry)
                if entry.get("status") == "ok":
                    fid = f"F{len(facts) + 1:02d}"
                    facts[fid] = {"id": fid, "metric": metric, "label": entry["label"], "year": year,
                                  "value": float(entry["value"]), "display": display(float(entry["value"]), fmt),
                                  "format": fmt, "groups": [group], "source": sector.get("version"),
                                  "definition": entry.get("definition"),
                                  "caveats": ["dòng báo cáo chỉ qua kiểm tra đồng nhất nội bộ, chưa đối chiếu BCTC kiểm toán"]}
                elif year == latest:
                    add_gap(f"{entry['label']} năm {year}: không đánh giá được ({entry['status']}: "
                            f"{str(entry.get('reason'))[:160]})", year, metric)
    for item in extra or []:                  # verified D4 parent metrics, official bank asset-quality figures (appended: older ids stay)
        fid = f"F{len(facts) + 1:02d}"
        facts[fid] = dict(item, id=fid, value=float(item["value"]), display=display(float(item["value"]), item["format"]))
    findings, findings_en = {}, {}
    has_npl = any(f["metric"] == "npl_ratio" for f in facts.values())
    for finding in explanation.get("findings") or []:
        eid = f"E{len(findings) + 1:02d}"
        # English display text lives outside the findings: it must not change the sheet's sha256 / freshness signature
        findings[eid] = dict({k: v for k, v in finding.items() if k != "text_en"}, id=eid,
                             dimensions=list(RULE_DIMENSIONS.get(finding["rule"], ())))
        findings_en[eid] = finding.get("text_en") or ""
        if has_npl and _NO_NPL_SENTENCE.search(finding["text"]):
            # the rule text was written without the bank's official NPL figure; once that fact is in the sheet the sentence is false
            findings[eid]["text"] = _NO_NPL_SENTENCE.sub("", finding["text"]).strip()
            findings_en[eid] = _NO_NPL_SENTENCE_EN.sub("", findings_en[eid]).strip()
    for skipped in explanation.get("not_evaluated") or []:
        if "decision D4" in str(skipped["reason"]):
            add_gap("Các chỉ số dành cho doanh nghiệp phi tài chính (biên lợi nhuận gộp / hoạt động, nợ phải trả / vốn "
                    "chủ, tài sản ngắn hạn / nợ ngắn hạn, dòng tiền tự do, Altman, Piotroski) không áp dụng cho tổ chức "
                    "tài chính; thay bằng chỉ số ngành nếu có.")
        else:
            add_gap(f"Quy tắc {skipped['rule']} không đánh giá được: {str(skipped['reason'])[:220]}")
    for text in _standing_gaps(kind, sector, {f["metric"] for f in facts.values()}):
        add_gap(text)
    sheet = {"ticker": meta.get("ticker"), "company_type": kind, "sector": (sector or {}).get("sector"),
             "fiscal_year": latest, "years": years, "facts": facts, "findings": findings, "gaps": gaps,
             "limitations": explanation.get("limitations") or []}
    sheet["sha256"] = hashlib.sha256(json.dumps({k: sheet[k] for k in ("facts", "findings", "gaps")}, sort_keys=True,
                                                ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    sheet["findings_en"] = findings_en           # display only, outside sha256 and draft_freshness.signature
    return sheet


def _standing_gaps(kind: str, sector: Optional[dict], have: frozenset = frozenset()) -> List[str]:
    gaps = ["Không có dữ liệu giá cổ phiếu, định giá (P/E, P/B), cổ tức hay số liệu trung bình ngành / đối thủ trong "
            "hệ thống: không so sánh với ngành và không đánh giá định giá.",
            "Phạm vi báo cáo (hợp nhất hay riêng lẻ) của nguồn VCI chưa được xác minh."]
    if kind == "financial_institution" and (sector or {}).get("sector") == "securities_firm":
        gaps.append("Không có tỷ lệ vốn khả dụng, chất lượng danh mục cho vay ký quỹ, thị phần môi giới, giá trị giao "
                    "dịch thị trường: các chỉ số này không được đánh giá.")
    elif kind == "financial_institution":
        names = {"npl_ratio": "tỷ lệ nợ xấu (NPL)", "car": "hệ số an toàn vốn (CAR)", "nim": "NIM", "casa_ratio": "CASA"}
        missing = [text for key, text in names.items() if key not in have]
        if len(missing) == len(names):
            gaps.append("Không có tỷ lệ nợ xấu (NPL), hệ số an toàn vốn (CAR), NIM theo tài sản sinh lãi, CASA: các chỉ số "
                        "này không được đánh giá.")
        elif missing:
            gaps.append("Chỉ các chỉ tiêu chất lượng tài sản và vốn có trong dữ kiện mới được dùng; không có: "
                        + ", ".join(missing) + ". Định nghĩa của từng ngân hàng theo tài liệu nguồn, không so sánh giữa các ngân hàng.")
        else:
            gaps.append("Các chỉ tiêu chất lượng tài sản và vốn lấy từ tài liệu của từng ngân hàng, định nghĩa theo tài liệu "
                        "nguồn: không so sánh giữa các ngân hàng.")
        if "net_profit_parent" in have:
            gaps.append("Lợi nhuận và ROE của cổ đông công ty mẹ chỉ có cho các năm đã xác minh (D4); các năm còn lại chưa được đánh giá.")
        else:
            gaps.append("Lợi nhuận và ROE của cổ đông công ty mẹ của tổ chức tài chính chưa được đánh giá (quyết định D4).")
        if (sector or {}).get("sector") == "insurer" or not sector or sector.get("status") != "ok":
            gaps.append("Chỉ số ngành (cơ cấu thu nhập, dự phòng, cho vay / tiền gửi) không có cho doanh nghiệp này.")
    return gaps


# --- prompt -----------------------------------------------------------------------------------------------------

TYPE_LABEL = {"non_financial": "doanh nghiệp phi tài chính", "bank": "ngân hàng", "securities_firm": "công ty chứng khoán",
              "insurer": "công ty bảo hiểm", "financial_institution": "tổ chức tài chính"}

PROMPT_TEMPLATE = """Bạn là chuyên viên phân tích tài chính. Viết phân tích tài chính bằng tiếng Việt cho {ticker} ({type_label}), năm tài chính gần nhất {year}. Đơn vị tiền: tỷ đồng.

DỮ LIỆU - chỉ được dùng các dòng dưới đây, mỗi dòng có một mã:
Số liệu (mã F: chỉ số | năm | giá trị):
{facts}
Kết luận đã tính bằng quy tắc (mã E):
{findings}
Dữ liệu thiếu hoặc không đánh giá được (mã G):
{gaps}{status}

CÁC CHIỀU CẦN VIẾT (dimension):
{dimensions}

QUY TẮC BẮT BUỘC:
1. kind = "observation": nêu một số liệu hoặc kết luận đã có. kind = "interpretation": giải thích mối liên hệ giữa ít nhất hai dữ kiện (ví dụ lợi nhuận so với doanh thu, ROE so với biên lợi nhuận và đòn bẩy, lợi nhuận so với dòng tiền) và ghi lập luận vào "reasoning". kind = "unknown": điều không đánh giá được, chỉ trích mã G, không ghi con số.
2. Mọi con số phải CHÉP NGUYÊN VĂN từ dòng dữ liệu được trích, giữ dấu phẩy thập phân (ví dụ 41,2% hoặc 1,96 lần). Không tự tính thêm, không làm tròn lại, không đổi đơn vị. Muốn nói một chỉ số tăng hay giảm thì dùng số tăng trưởng, kết luận E, hoặc trích cả hai năm của chỉ số đó.
3. evidence_ids gồm mọi mã F, E hoặc G có chứa số liệu hay ý được nhắc trong statement và reasoning. Chỉ dùng mã có trong DỮ LIỆU.
4. Không dùng kiến thức bên ngoài dữ liệu (giá bán, nhu cầu, thị trường, ngành, đối thủ, kế hoạch, sự kiện). Không dự báo tương lai, không khuyến nghị mua / bán, không nói về giá cổ phiếu hay định giá.
5. Chỉ số không có trong dữ liệu thì không nhắc tới, hoặc ghi một mục "unknown" có mã G. Không ghi "unknown" cho chỉ số đã có trong DỮ LIỆU.
6. Viết 2 đến 4 mục cho mỗi chiều. Mỗi statement là một hoặc hai câu ngắn, cụ thể. Ưu tiên giải thích ý nghĩa và mối liên hệ hơn là liệt kê lại số liệu.
7. Không dùng từ đánh giá mạnh (mạnh mẽ, đáng kể, rõ rệt, vượt trội, nghiêm trọng...) trừ khi trích một kết luận E nói điều đó.

Trả về JSON đúng schema."""


def _fact_line(fact: dict) -> str:
    line = f"{fact['id']} | {fact['label']} | {fact['year']} | {fact['display']}"
    return line + (f" (định nghĩa: {fact['definition']})" if fact.get("definition") else "")


def request_schema(dimensions: Tuple[str, ...]) -> dict:
    item = {"type": "object", "properties": {
        "dimension": {"type": "string", "enum": list(dimensions)},
        "kind": {"type": "string", "enum": list(KINDS)},
        "statement": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "reasoning": {"type": "string"}},
        "required": ["dimension", "kind", "statement", "evidence_ids", "reasoning"]}
    return {"type": "object", "properties": {"items": {"type": "array", "items": item, "maxItems": MAX_ITEMS}},
            "required": ["items"]}


def plan_requests(sheet: dict) -> List[dict]:
    """One request per dimension group: the facts of the group's statements, the findings of its dimensions (all
    findings for the synthesis group) and every gap. Dimensions not applicable to the company type are left out."""
    skip = NOT_APPLICABLE.get(sheet["company_type"], {})
    type_label = TYPE_LABEL.get(sheet.get("sector") or sheet["company_type"], sheet["company_type"])
    requests = []
    for number, group in enumerate(GROUPS):
        dims = tuple(d for d in group if d not in skip)
        if not dims:
            continue
        facts = [f for f in sheet["facts"].values() if number in f["groups"]]
        if number == 2:                       # synthesis: latest two years of every metric + all findings
            recent = set(sheet["years"][-2:])
            facts = [f for f in sheet["facts"].values() if f["year"] in recent]
            findings = list(sheet["findings"].values())
        else:
            findings = [e for e in sheet["findings"].values() if set(e["dimensions"]) & set(dims)]
        prompt = PROMPT_TEMPLATE.format(
            ticker=sheet["ticker"], type_label=type_label, year=sheet["fiscal_year"],
            facts="\n".join(_fact_line(f) for f in facts) or "(không có)",
            findings="\n".join(f"{e['id']} | {e['text']}" for e in findings) or "(không có)",
            gaps="\n".join(f"{g['id']} | {g['text']}" for g in sheet["gaps"].values()) or "(không có)",
            status=("\n" + fact_context.prompt_block(sheet["context"])) if sheet.get("context") else "",
            dimensions="\n".join(f"- {d}: {DIMENSIONS[d]}" for d in dims))
        requests.append({"group": number, "dimensions": dims, "prompt": prompt,
                         "fact_ids": [f["id"] for f in facts], "finding_ids": [e["id"] for e in findings]})
    return requests


# --- validator --------------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"(?<![\w.,])([-+−]?)(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?)(?![\d])")
_UNIT_AFTER = re.compile(r"^\s*(điểm %|điểm phần trăm|%|phần trăm|lần|tỷ đồng|tỷ|nghìn tỷ|/9|/năm)")
_UNIT_NAMES = {"điểm phần trăm": "điểm %", "phần trăm": "%", "tỷ": "tỷ đồng", "/năm": "%"}
_UP = re.compile(r"\b(tăng|mở rộng|cải thiện|đi lên|lên|cao lên)\b", re.IGNORECASE)
_DOWN = re.compile(r"\b(giảm|thu hẹp|suy giảm|đi xuống|xuống|sụt|thấp đi)\b", re.IGNORECASE)
_COMPARATOR = re.compile(r"\b(cao hơn|lớn hơn|nhanh hơn|vượt|nhiều hơn|thấp hơn|nhỏ hơn|chậm hơn|ít hơn|dưới)\b",
                         re.IGNORECASE)
_GREATER = ("cao hơn", "lớn hơn", "nhanh hơn", "vượt", "nhiều hơn")

FORBIDDEN = tuple(w for w in fe.FORBIDDEN_WORDS if w != "định giá") + (     # "định giá": UNAVAILABLE below

    "dự báo", "dự kiến", "kỳ vọng", "triển vọng", "chắc chắn", "đảm bảo", "tuyệt đối", "cơ hội đầu tư", "hấp dẫn",
    "nhà đầu tư nên", "đáng mua", "đáng đầu tư", "nắm giữ", "tích lũy cổ phiếu")
_FORBIDDEN_WORDS = re.compile(r"\bsẽ\b", re.IGNORECASE)    # forecasts ("nên" alone also means "so"; advice is caught
                                                            # by the phrases in FORBIDDEN)
_VIETNAMESE = re.compile(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]")
STRONG_WORDS = re.compile(r"(?:tăng|giảm|tăng trưởng|cải thiện|suy giảm) mạnh|đột biến|rõ rệt|vượt xa|vượt trội|ấn tượng|xuất sắc|rất mạnh|rất tốt|rất cao|rất thấp|rất lớn|đáng kể|mạnh mẽ|"
                          r"bùng nổ|tuyệt vời|nghiêm trọng|đáng báo động|vững chắc|vững mạnh", re.IGNORECASE)
# fa-v3 (2026-11-23, from the 50-ticker evaluation): causal wording must be backed by a decomposition finding, parent-
# attributable profit and a total-profit margin may not be linked causally, no comparisons with other companies or
# the sector, no intensifiers that the cited text does not contain, and a strengths / weaknesses / risks item may not
# only repeat numbers already stated by an earlier item.
_CAUSAL = re.compile(r"(?<!\w)(?<!tự )(vì|do|nhờ|bởi vì|chủ yếu do)(?!\w)", re.IGNORECASE)   # "tự do" (free cash flow) is not causal
CAUSAL_BACKING_RULES = {"dupont", "margin_bridge", "investment_funding"}
_PARENT_METRICS = {"net_profit_parent", "net_profit_parent_growth", "roe_parent"}
_CROSS_COMPANY = re.compile(r"trong nhóm|ngân hàng khác|doanh nghiệp khác|công ty khác|các ngân hàng|các công ty|so với ngành|"
                            r"cao nhất|thấp nhất|đầu ngành|đối thủ|hơn hẳn|nhiều ngân hàng", re.IGNORECASE)
_INTENSIFIER = re.compile(r"(?<!\w)(rất|mạnh|nặng|đáng kể|rõ rệt|khổng lồ|quá)(?!\w)", re.IGNORECASE)
_REPEAT_DIMENSIONS = {"strengths", "weaknesses", "risks"}
_SIGNAL_DIMENSIONS = {"strengths": {"negative"}, "weaknesses": {"positive"}, "risks": {"positive"}}
UNAVAILABLE = re.compile(r"nợ xấu|\bnpl\b|\bcar\b|an toàn vốn|\bnim\b|biên lãi ròng|\bcasa\b|p/e|p/b|\beps\b|cổ tức|"
                         r"giá cổ phiếu|thị giá|vốn hóa|định giá|giá mục tiêu|trung bình ngành|so với ngành|"
                         r"các doanh nghiệp cùng ngành|đối thủ|dẫn đầu|cao nhất ngành|thị phần", re.IGNORECASE)
EXTERNAL_TERMS = ("nhu cầu", "giá bán", "nguyên liệu", "giá thép", "thị trường", "cạnh tranh", "vĩ mô", "kinh tế",
                  "chính sách", "lãi suất", "tỷ giá", "khách hàng", "sản phẩm", "chiến lược", "ban lãnh đạo", "quản trị",
                  "mùa vụ", "xuất khẩu", "dự án", "nhà máy", "công suất", "sáp nhập", "thương hiệu", "dịch bệnh",
                  "chu kỳ", "ngành")
_OBSERVATION_CAUSAL = re.compile(r"\b(nhờ|bởi vì|do đó|dẫn đến|nguyên nhân|kéo theo|cho thấy|phản ánh|vì vậy)\b",
                                 re.IGNORECASE)

# words in a statement -> the metrics it talks about; such a word needs one of these metrics among the cited items
METRIC_TERMS = [
    (r"biên (?:lợi nhuận )?gộp|lợi nhuận gộp", {"gross_margin", "gross_profit"}),
    (r"biên (?:lợi nhuận )?hoạt động|lợi nhuận hoạt động", {"operating_margin", "operating_profit"}),
    (r"biên (?:lợi nhuận )?ròng", {"net_margin", "net_margin_operating"}),
    (r"\broe\b|lợi nhuận trên vốn", {"roe", "roe_parent"}),
    (r"\broa\b|lợi nhuận trên tài sản", {"roa"}),
    (r"vòng quay tài sản", {"asset_turnover"}),
    (r"thanh toán hiện hành|tài sản ngắn hạn|nợ ngắn hạn", {"current_ratio"}),
    (r"thanh khoản", {"current_ratio", "loan_to_deposit"}),
    (r"đòn bẩy", {"equity_multiplier", "debt_to_equity", "borrowings_to_equity", "equity_to_assets",
                  "margin_loans_to_equity", "loan_to_deposit"}),
    (r"dòng tiền tự do", {"free_cash_flow"}),
    (r"dòng tiền (?:từ )?(?:hoạt động )?kinh doanh|dòng tiền hoạt động", {"operating_cash_flow", "cfo_to_net_profit"}),
    (r"chi đầu tư|capex|mua sắm tài sản cố định|đầu tư tài sản cố định", {"capex"}),
    (r"nợ xấu|npl", {"npl_ratio"}),
    (r"an toàn vốn|car", {"car"}),
    (r"nim|biên lãi ròng", {"nim"}),
    (r"casa", {"casa_ratio"}),
    (r"altman", {"altman_z_score"}),
    (r"piotroski", {"piotroski_f_score"}),
    (r"dồn tích|chưa thu (?:được )?(?:thành |bằng )?tiền", {"accruals_ratio", "cfo_to_net_profit"}),
    (r"thu nhập lãi thuần", {"nii_share", "nii_to_avg_assets"}),
    (r"lãi thuần từ dịch vụ|thu nhập (?:từ )?dịch vụ|phí dịch vụ", {"fee_share"}),
    (r"\bcir\b|chi phí hoạt động", {"cost_to_income"}),
    (r"dự phòng|chi phí tín dụng", {"credit_cost", "provision_to_pre_provision", "loan_loss_reserve_ratio"}),
    (r"tiền gửi", {"loan_to_deposit", "deposit_growth"}),
    (r"môi giới", {"brokerage_share"}),
    (r"fvtpl|tự doanh", {"fvtpl_net_share"}),
    (r"ký quỹ", {"lending_income_share", "margin_loans_to_equity", "margin_loan_growth"}),
    (r"tổng thu nhập hoạt động", {"total_operating_income_growth", "nii_share", "fee_share", "cost_to_income"}),
    (r"doanh thu hoạt động", {"operating_revenue_growth", "brokerage_share", "lending_income_share", "fvtpl_net_share",
                              "net_margin_operating"}),
    (r"doanh thu", {"revenue", "revenue_growth", "operating_revenue_growth", "brokerage_share", "lending_income_share",
                    "fvtpl_net_share", "net_margin_operating", "gross_margin", "operating_margin", "net_margin"}),
    (r"tổng tài sản", {"total_assets", "roa", "asset_turnover", "equity_to_assets", "nii_to_avg_assets", "accruals_ratio"}),
]
# metrics a finding is about beyond its inputs (derived quantities named in its text)
RULE_METRICS = {
    "dupont": {"asset_turnover", "equity_multiplier", "debt_to_equity"},
    "margin_bridge": {"gross_profit", "operating_profit", "revenue"},
    "growth_mix": {"revenue", "net_profit_parent"},
    "earnings_quality": {"accruals_ratio", "cfo_to_net_profit", "net_profit"},
    "cash_conversion": {"operating_cash_flow", "net_profit"},
    "investment_funding": {"cfo_to_net_profit"},
    "leverage": {"total_liabilities"},
    "liquidity": set(),
    "trend": {"revenue_growth", "net_profit_growth"},
    "bank_income_mix": {"total_operating_income_growth", "operating_expenses"},
    "bank_asset_quality": {"loan_growth"},
    "bank_funding_capital": {"total_assets"},
    "broker_revenue_mix": {"revenue"},
    "broker_balance_sheet": {"margin_loans_to_equity"},
}
METRIC_ALIASES = {"revenue_growth": {"revenue"}, "net_profit_parent_growth": {"net_profit_parent", "net_profit"},
                  "net_profit_growth": {"net_profit"}, "roe_parent": {"roe"}, "net_profit_parent": {"net_profit"},
                  "total_equity": {"equity_to_assets"}, "debt_to_equity": {"equity_multiplier"},
                  "operating_revenue_growth": {"revenue"}, "net_margin_operating": {"revenue"},
                  "cfo_to_net_profit": {"operating_cash_flow"}}


def _decimal(text: str) -> Optional[Decimal]:
    try:
        return Decimal(text.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def numbers_in(text: str) -> List[dict]:
    """Every number of a Vietnamese text: value (absolute), explicit sign, unit after it, year flag, direction word
    between the previous number (or clause start) and this one."""
    found, previous_end = [], 0
    for match in _NUMBER.finditer(text):
        sign, digits = match.group(1), match.group(2)
        value = _decimal(digits)
        if value is None:
            continue
        unit_match = _UNIT_AFTER.match(text[match.end():])
        unit = _UNIT_NAMES.get(unit_match.group(1), unit_match.group(1)) if unit_match else None
        is_year = unit is None and "," not in digits and "." not in digits and 1990 <= value <= 2100 and len(digits) == 4
        start = max(previous_end, match.start() - 40)
        window = re.split(r"[;.!?]\s", text[start:match.start()])[-1]
        direction = None
        ups, downs = list(_UP.finditer(window)), list(_DOWN.finditer(window))
        if sign in ("-", "−"):
            direction = "down"
        elif sign == "+":
            direction = "up"
        elif ups or downs:
            last_up = ups[-1].start() if ups else -1
            last_down = downs[-1].start() if downs else -1
            direction = "up" if last_up > last_down else "down"
        found.append({"value": value, "text": match.group(0), "unit": unit, "year": is_year, "direction": direction,
                      "start": match.start(), "end": match.end()})
        if not is_year:
            previous_end = match.end()
    return found


class _Cited:
    """What the cited ids make available: numbers (with direction), years, metrics, text corpus."""

    def __init__(self, sheet: dict, ids: List[str]):
        self.numbers: Dict[Tuple[Decimal, Optional[str]], set] = {}    # (value, unit) -> directions
        self.years, self.metrics, self.corpus = set(), set(), []
        self.kinds = {i[:1] for i in ids}
        self.signals = {sheet["findings"][i]["signal"] for i in ids if i in sheet["findings"]}
        self.rules = {sheet["findings"][i]["rule"] for i in ids if i in sheet["findings"]}
        self.sector_cited = False
        self.level_signed: set = set()          # negative LEVELS shown by a cited fact: the minus sign is the value's own sign
        for fid in ids:
            if fid in sheet["facts"]:
                fact = sheet["facts"][fid]
                self.years.add(fact["year"])
                self.metrics |= {fact["metric"]} | METRIC_ALIASES.get(fact["metric"], set())
                self.corpus.append(f"{fact['label']} {fact.get('definition') or ''}")
                self.sector_cited |= bool(fact.get("caveats"))
                for number in numbers_in(fact["display"]):
                    if fact["format"] != "growth" and number["text"][:1] in ("-", "−"):
                        self.level_signed.add((number["value"], number["unit"]))
                    # a growth fact carries its direction; a level fact only supports a direction through the
                    # other cited years of the same metric (checked in _level_direction)
                    direction = number["direction"] if fact["format"] == "growth" else ("level", fid)
                    self.numbers.setdefault((number["value"], number["unit"]), set()).add(direction)
            elif fid in sheet["findings"]:
                finding = sheet["findings"][fid]
                self.corpus.append(finding["text"])
                self.metrics |= finding_metrics(finding)
                self.metrics |= {m for i in finding.get("inputs") or [] for m in METRIC_ALIASES.get(i["metric"], set())}
                self.years |= {int(i["year"]) for i in finding.get("inputs") or []}
                self.sector_cited |= finding["rule"].startswith(("bank_", "broker_"))
                for number in numbers_in(finding["text"]):
                    if number["year"]:
                        self.years.add(int(number["value"]))
                    else:
                        self.numbers.setdefault((number["value"], number["unit"]), set()).add(number["direction"])
            elif fid in sheet["gaps"]:
                gap = sheet["gaps"][fid]
                self.corpus.append(gap["text"])
                if gap.get("year"):
                    self.years.add(gap["year"])
        self.text = " ".join(self.corpus).lower()
        self.fact_ids = [i for i in ids if i in sheet["facts"]]


def _level_direction(sheet: dict, cited: "_Cited", fid: str) -> Optional[str]:
    """Direction of the change of a level metric between the cited years of that metric (earliest -> latest);
    None when only one year of it is cited. Amounts compare absolute values (capex is stored negative)."""
    fact = sheet["facts"][fid]
    same = sorted((sheet["facts"][i] for i in cited.fact_ids if sheet["facts"][i]["metric"] == fact["metric"]),
                  key=lambda f: f["year"])
    if len(same) < 2:
        return None
    first, last = same[0]["value"], same[-1]["value"]
    if fact["format"] == "amount":
        first, last = abs(first), abs(last)
    if last == first:
        return "flat"
    return "up" if last > first else "down"


def _direction_supported(sheet: dict, cited: "_Cited", claimed: str, directions: set) -> bool:
    if claimed in directions or None in directions:          # a growth fact / a finding sentence says so
        return True
    return any(isinstance(d, tuple) and _level_direction(sheet, cited, d[1]) == claimed for d in directions)


def _comparison_problems(text: str, numbers: List[dict]) -> List[str]:
    problems = []
    values = [n for n in numbers if not n["year"]]
    for match in _COMPARATOR.finditer(text):
        before = [n for n in values if n["end"] <= match.start() and match.start() - n["end"] <= 80
                  and not re.search(r"[;.]\s", text[n["end"]:match.start()])]
        after = [n for n in values if n["start"] >= match.end() and n["start"] - match.end() <= 80
                 and not re.search(r"[;.]\s", text[match.end():n["start"]])]
        if not before or not after:
            continue
        a, b = before[-1], after[0]
        if (a["unit"] or "") != (b["unit"] or ""):
            continue
        greater = match.group(1).lower() in _GREATER
        holds = a["value"] > b["value"] if greater else a["value"] < b["value"]
        if not holds:
            problems.append(f"comparison '{a['text']} {match.group(1)} {b['text']}' does not hold")
    return problems


def finding_metrics(finding: dict) -> set:
    """Metrics a finding is about: its inputs and the derived quantities its rule names. A financial institution's
    DuPont has no margin / asset turnover (ROE = ROA x equity multiplier)."""
    inputs = {i["metric"] for i in finding.get("inputs") or []}
    extra = set(RULE_METRICS.get(finding["rule"], set()))
    if finding["rule"] == "dupont" and "net_margin" not in inputs:
        extra -= {"asset_turnover"}
    return inputs | extra


def available_metrics(sheet: dict) -> set:
    metrics = {f["metric"] for f in sheet["facts"].values()}
    for finding in sheet["findings"].values():
        metrics |= finding_metrics(finding)
    return metrics


def validate_item(item, sheet: dict, dimensions: Tuple[str, ...]) -> Tuple[Optional[dict], Optional[str]]:
    """(accepted item with confidence, None) or (None, rejection reason). Fail-closed: anything not understood is a
    rejection."""
    if not isinstance(item, dict):
        return None, "item is not an object"
    dimension, kind = item.get("dimension"), item.get("kind")
    statement = item.get("statement")
    reasoning = item.get("reasoning") if isinstance(item.get("reasoning"), str) else ""
    ids = item.get("evidence_ids")
    if dimension not in dimensions:
        return None, f"dimension {dimension!r} not requested"
    if kind not in KINDS:
        return None, f"kind {kind!r} unknown"
    if not isinstance(statement, str) or not statement.strip() or len(statement) > 700:
        return None, "statement empty or longer than 700 characters"
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        return None, "evidence_ids missing"
    ids = list(dict.fromkeys(i.strip().upper() for i in ids))
    unknown_ids = [i for i in ids if i not in sheet["facts"] and i not in sheet["findings"] and i not in sheet["gaps"]]
    if unknown_ids:
        return None, f"evidence ids not in the fact sheet: {unknown_ids}"
    invalid = fact_context.invalid_years(sheet.get("context"))
    if invalid and fact_context.cites_invalid(sheet, ids, invalid):
        return None, "cites an input of a year whose stored statements conflict with the audited document (INVALID)"
    if kind == "unknown" and fact_context.scope_gap_is_stale(sheet, ids):
        return None, "cites the standing 'scope not verified' gap although the context says the latest year's scope IS verified"
    cited = _Cited(sheet, ids)
    text = statement.strip() + ("\n" + reasoning.strip() if reasoning.strip() else "")
    lower = text.lower()
    if kind == "unknown":
        if cited.kinds - {"G"}:
            return None, "an unknown item may cite only gaps (G ids)"
    elif "G" in cited.kinds and len(cited.kinds) == 1:
        return None, f"a {kind} item must cite data (F / E ids), not only gaps"
    if kind == "interpretation":
        data_ids = [i for i in ids if i[:1] in "FE"]
        if not reasoning.strip():
            return None, "interpretation without reasoning"
        if len(data_ids) < 2 and not any(i.startswith("E") for i in data_ids):
            return None, "interpretation must connect at least two cited facts (or a computed finding)"
    for phrase in FORBIDDEN:
        if phrase in lower:
            return None, f"forbidden wording: '{phrase}'"
    if _FORBIDDEN_WORDS.search(text):
        return None, f"forecast / advice wording: '{_FORBIDDEN_WORDS.search(text).group(0)}'"
    unavailable = UNAVAILABLE.search(text)
    if unavailable and kind != "unknown" and unavailable.group(0).lower() not in cited.text:
        return None, f"names data the system does not have: '{unavailable.group(0)}'"
    for term in EXTERNAL_TERMS if kind != "unknown" else ():      # an unknown item may say such data is missing
        if re.search(rf"\b{re.escape(term)}\b", lower) and term not in cited.text:
            return None, f"outside context not in the cited data: '{term}'"
    if kind == "unknown":
        for pattern, metrics in METRIC_TERMS:
            match = re.search(pattern, statement.lower())
            if match and metrics & available_metrics(sheet):
                return None, f"says '{match.group(0)}' cannot be evaluated, but the fact sheet has data on it"
    if not _VIETNAMESE.search(lower):
        return None, "statement is not in Vietnamese"
    strong = STRONG_WORDS.search(text)
    if strong and "E" not in cited.kinds:
        return None, f"strong judgement '{strong.group(0)}' without a cited rule finding (E id)"
    opposite = _SIGNAL_DIMENSIONS.get(dimension)
    if opposite and "F" not in cited.kinds and cited.signals and cited.signals <= opposite:
        return None, f"a {dimension} item cites only findings with signal {sorted(cited.signals)}"
    if kind != "unknown":
        cross = _CROSS_COMPANY.search(statement)
        if cross and cross.group(0).lower() not in cited.text:
            return None, f"comparison with other companies or the sector: '{cross.group(0)}'"
        intensifier = _INTENSIFIER.search(statement)
        if intensifier and intensifier.group(0).lower() not in cited.text:
            return None, f"intensifier '{intensifier.group(0)}' not in the cited data"
        causal = _CAUSAL.search(statement)
        if causal:
            if not cited.rules & CAUSAL_BACKING_RULES:
                return None, (f"causal wording '{causal.group(0)}' without a cited decomposition finding "
                              f"({sorted(CAUSAL_BACKING_RULES)})")
            if cited.metrics & _PARENT_METRICS and "net_margin" in cited.metrics:
                return None, (f"causal wording '{causal.group(0)}' links parent-attributable profit to a margin "
                              "computed on total profit")
    if kind == "observation" and _OBSERVATION_CAUSAL.search(statement):     # its reasoning is not shown as a claim
        return None, (f"causal / interpretive wording in an observation: "
                      f"'{_OBSERVATION_CAUSAL.search(statement).group(0)}'")
    numbers = numbers_in(text)
    checked = 0
    for number in numbers:
        if number["year"]:
            if int(number["value"]) not in cited.years:
                return None, f"year {number['text']} is not a year of the cited data"
            continue
        if kind == "unknown":
            return None, f"an unknown item carries a number ({number['text']})"
        shown = number["text"] + (f" {number['unit']}" if number["unit"] else "")
        directions = cited.numbers.get((number["value"], number["unit"]))
        if directions is None:
            return None, f"number {shown} is not in the cited data with this unit (the model must copy, not compute)"
        own_sign = number["text"][:1] in ("-", "−") and (number["value"], number["unit"]) in cited.level_signed
        if number["direction"] and not own_sign and not _direction_supported(sheet, cited, number["direction"], directions):
            return None, (f"'{number['direction']}' before {shown} is not supported: the cited data shows another "
                          "direction, or only one year of this metric is cited")
        checked += 1
    comparison = _comparison_problems(text, numbers)
    if comparison:
        return None, comparison[0]
    if kind != "unknown":
        for pattern, metrics in METRIC_TERMS:
            match = re.search(pattern, lower)
            if match and not (metrics & cited.metrics):
                return None, f"names '{match.group(0)}' but cites no item about it"
    accepted = {"dimension": dimension, "kind": kind, "statement": statement.strip(), "reasoning": reasoning.strip(),
                "evidence_ids": ids, "numbers_checked": checked,
                "confidence": confidence(kind, checked, ids, cited.sector_cited),
                "review_status": "needs_human_review"}
    return accepted, None


def confidence(kind: str, numbers_checked: int, ids: List[str], sector_cited: bool) -> dict:
    """Rule-based level with its reasons. high: an observation whose every number was matched to cited computed data.
    medium: an interpretation with checked numbers and >= 2 cited items (the numbers are right; the link between them
    is the model's and is not machine-checked). low: anything whose content could not be checked by numbers."""
    reasons = []
    if kind == "unknown":
        return {"level": "not_applicable", "reasons": ["states a gap in the data"]}
    if kind == "observation":
        level = "high" if numbers_checked else "medium"
        reasons.append(f"{numbers_checked} number(s) matched exactly to cited data" if numbers_checked
                       else "no number to check; wording only")
    else:
        level = "medium" if numbers_checked and len(ids) >= 2 else "low"
        reasons.append("the link between the cited facts is the model's reasoning and is not machine-checked")
        reasons.append(f"{numbers_checked} number(s) matched exactly to cited data")
    if sector_cited and level == "high":
        level = "medium"
    if sector_cited:
        reasons.append("cites sector metrics checked only for internal consistency (not reconciled with audited "
                       "statements)")
    return {"level": level, "reasons": reasons}


def validate_output(output, sheet: dict, dimensions: Tuple[str, ...]) -> Tuple[List[dict], List[dict]]:
    items = output.get("items") if isinstance(output, dict) else None
    if not isinstance(items, list):
        return [], [{"item": output, "reason": "output has no items list"}]
    accepted, rejected, seen = [], [], set()
    for item in items[:MAX_ITEMS]:
        result, reason = validate_item(item, sheet, dimensions)
        if result:
            key = re.sub(r"\W+", " ", result["statement"].lower()).strip()
            if key in seen:
                rejected.append({"item": item, "reason": "duplicate statement"})
                continue
            seen.add(key)
            accepted.append(result)
        else:
            rejected.append({"item": item, "reason": reason})
    for item in items[MAX_ITEMS:]:
        rejected.append({"item": item, "reason": f"more than {MAX_ITEMS} items"})
    return accepted, rejected


# --- model calls ------------------------------------------------------------------------------------------------

def _send(client, request: dict) -> Tuple[Optional[dict], dict]:
    import profile_extraction as pe
    record = {"group": request["group"], "dimensions": list(request["dimensions"]), "num_ctx": NUM_CTX,
              "input_limit": INPUT_LIMIT, "output_reserve": OUTPUT_RESERVE, "exact_prompt_tokens": None,
              "prompt_eval_count": None, "eval_count": None, "done_reason": None, "status": None,
              "fingerprint": None, "output_source": None}
    schema = request_schema(request["dimensions"])
    if hasattr(client, "count_prompt_tokens"):
        try:
            record["exact_prompt_tokens"] = _count(client, request["prompt"], schema)
        except Exception as error:               # a failed count is recorded; the request is not sent blind
            record["status"] = f"not_sent: token count failed ({type(error).__name__}: {error})"
            return None, record
        if record["exact_prompt_tokens"] is not None and record["exact_prompt_tokens"] > INPUT_LIMIT:
            record["status"] = f"not_sent: {record['exact_prompt_tokens']} prompt tokens > limit {INPUT_LIMIT}"
            return None, record
    try:
        output = pe._generate(client, request["prompt"], schema, PROMPT_VERSION, REQUEST_OPTIONS)
    except Exception as error:
        record["status"] = f"error: {type(error).__name__}: {error}"
        return None, record
    stats = getattr(client, "last_stats", None) or {}
    record.update({k: stats.get(k) for k in ("prompt_eval_count", "eval_count", "done_reason")})
    record["fingerprint"] = getattr(client, "last_fingerprint", None)
    record["output_source"] = getattr(client, "last_source", None)
    exact, prompt_tokens = record["exact_prompt_tokens"], stats.get("prompt_eval_count")
    if exact is not None and prompt_tokens is not None and prompt_tokens != exact:
        record["status"] = f"discarded: prompt_eval_count {prompt_tokens} != counted {exact} (truncated?)"
        return None, record
    if stats.get("done_reason") not in (None, "stop"):
        record["status"] = f"discarded: done_reason {stats.get('done_reason')!r} (output cut off)"
        return None, record
    record["status"] = "ok"
    return output, record


def _count(client, prompt: str, schema: dict) -> Optional[int]:
    import business_analysis as ba
    return ba._call_with_optional(client.count_prompt_tokens, prompt, schema, REQUEST_OPTIONS,
                                  prompt_version=PROMPT_VERSION)


# --- document ---------------------------------------------------------------------------------------------------

def drop_repeats(accepted: List[dict]) -> Tuple[List[dict], List[dict]]:
    """Document-level fa-v3 rule: an identical statement, or a strengths / weaknesses / risks item whose numbers were
    all stated by an earlier accepted item, adds nothing and is rejected."""
    kept, rejected, seen, earlier = [], [], set(), []
    for item in accepted:
        key = " ".join(item["statement"].lower().split())
        numbers = {n["text"] + (n["unit"] or "") for n in numbers_in(item["statement"]) if not n["year"]}
        reason = None
        if item["kind"] != "unknown" and key in seen:
            reason = "identical statement already accepted in this document"
        elif item["kind"] != "unknown" and item["dimension"] in _REPEAT_DIMENSIONS and numbers                 and any(numbers <= other for other in earlier):
            reason = "repeats numbers already stated by an earlier item of this document"
        if reason:
            rejected.append({"item": item, "reason": reason, "group": item.get("group")})
            continue
        kept.append(item)
        if item["kind"] != "unknown":
            seen.add(key)
            earlier.append(numbers)
    return kept, rejected


def extra_facts(db_path, ticker: str, years: List[int]) -> List[dict]:
    """Facts that are not in the company report: parent-attributable profit / ROE of financial institutions in the
    years parent_metrics.py marks VERIFIED, and USABLE official bank figures from bank_quality_metrics (read-only)."""
    import sqlite3
    from contextlib import closing
    import parent_metrics
    out = []
    if ticker in config.FINANCIAL_INSTITUTION_TICKERS:
        by_year = parent_metrics.compute(db_path, ticker)
        for year in years:
            m = by_year.get(year)
            if parent_metrics.screen_class(m) != "VERIFIED" or m["status"] == "VERIFIED_NO_NCI":
                continue                      # no NCI: parent profit / ROE equal the total-profit facts already in the sheet
            base = {"year": year, "source": "parent_metrics.py (D4, VERIFIED)", "caveats": [m.get("note") or "cơ sở vốn chủ đã xác minh"]}
            out.append(dict(base, metric="net_profit_parent", label="Lợi nhuận của cổ đông công ty mẹ", value=m["parent_profit"],
                            format="amount", groups=[0]))
            if m.get("parent_profit_prior") and m["parent_profit_prior"] > 0:
                out.append(dict(base, metric="net_profit_parent_growth", label="Tăng trưởng lợi nhuận của cổ đông công ty mẹ",
                                value=(m["parent_profit"] - m["parent_profit_prior"]) / m["parent_profit_prior"],
                                format="growth", groups=[0]))
            out.append(dict(base, metric="roe_parent", label="ROE của cổ đông công ty mẹ (lợi nhuận mẹ / vốn chủ mẹ bình quân)",
                            value=m["roe_parent"] / 100, format="pct", groups=[2]))
    try:
        with closing(sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)) as conn:
            rows = conn.execute("SELECT metric, fiscal_year, basis, value, source_url, page, unit FROM bank_quality_metrics "
                                "WHERE ticker=? ORDER BY metric, basis", (ticker,)).fetchall()
    except sqlite3.OperationalError:
        rows = []
    labels = {"npl_ratio": ("Tỷ lệ nợ xấu (NPL)", "pct2"), "car": ("Hệ số an toàn vốn (CAR)", "pct2"),
              "nim": ("NIM", "pct2"), "casa_ratio": ("CASA", "pct2")}
    scope = {"consolidated": "hợp nhất", "separate": "riêng lẻ"}
    for metric, year, basis, value, url, page, unit in rows:
        if metric in labels and unit == "%" and basis in scope and 0 <= value <= 100:     # a ratio is divided by 100 only when it is a percentage
            label, fmt = labels[metric]
            out.append({"metric": metric, "label": f"{label} {scope.get(basis, basis)} cuối năm {year}, theo tài liệu của ngân hàng",
                        "year": int(year), "value": value / 100, "format": fmt, "groups": [2],
                        "source": f"bank_quality_metrics (trang {page})", "caveats": ["định nghĩa theo tài liệu nguồn của từng ngân hàng"]})
    return out


def analyse(report: dict, sector: Optional[dict], client=None, extra: Optional[List[dict]] = None,
            context: Optional[dict] = None) -> dict:
    """The complete analysis document of one company. client=None: deterministic part only (no model)."""
    explanation = fe.explain(report, sector)
    sheet = build_fact_sheet(report, sector, explanation, extra)
    if context is not None:
        sheet["context"] = context                  # next to facts / findings / gaps: ids and the sheet hash are untouched
    requests = plan_requests(sheet)
    accepted, rejected, records = [], [], []
    if client is not None and (report.get("meta") or {}).get("status") == "ok":
        for request in requests:
            output, record = _send(client, request)
            records.append(record)
            if output is None:
                continue
            ok, bad = validate_output(output, sheet, request["dimensions"])
            record.update(accepted=len(ok), rejected=len(bad))
            accepted += [dict(a, group=request["group"]) for a in ok]
            rejected += [dict(b, group=request["group"]) for b in bad]
    accepted, repeated = drop_repeats(accepted)
    rejected += repeated
    for number, item in enumerate(accepted, 1):
        item["item_id"] = f"A{number:02d}"
    model = None
    if client is not None:
        model = {"method": getattr(client, "method", None), "model": getattr(client, "model", None),
                 "model_digest": getattr(client, "model_digest", None),
                 "ollama_version": getattr(client, "ollama_version", None),
                 "audit_log": getattr(client, "audit_log", None)}
    return {"schema": DOCUMENT_SCHEMA, "ticker": sheet["ticker"],
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "versions": {"pipeline": PIPELINE_VERSION, "prompt": PROMPT_VERSION, "validator": VALIDATOR_VERSION,
                         "explain": fe.GENERATOR, "sector_metrics": (sector or {}).get("version"),
                         "company_report_schema": (report.get("meta") or {}).get("schema_version"),
                         "fact_sheet_sha256": sheet["sha256"]},
            "model": model, "report_status": (report.get("meta") or {}).get("status"),
            "company_type": sheet["company_type"], "sector": sheet["sector"], "fiscal_year": sheet["fiscal_year"],
            "years": sheet["years"], "limitations": sheet["limitations"] + [
                "Mục do AI viết (ai_items) đã qua kiểm tra tự động số liệu / năm / chiều / chỉ số được nhắc, nhưng lập "
                "luận nối các dữ kiện chưa được người duyệt: trạng thái needs_human_review, không phải khuyến nghị đầu tư."],
            "dimensions": _dimensions(sheet, accepted),
            "fact_sheet": {k: sheet[k] for k in ("facts", "findings", "gaps", "context", "findings_en") if k in sheet},
            "ai": {"accepted": accepted, "rejected": rejected, "requests": records,
                   "prompts_sha256": [hashlib.sha256(r["prompt"].encode("utf-8")).hexdigest() for r in requests]},
            "review": {"status": "needs_human_review" if accepted else "no_ai_items", "items": len(accepted)},
            "publishable": False}


def _dimensions(sheet: dict, accepted: List[dict]) -> dict:
    skip = NOT_APPLICABLE.get(sheet["company_type"], {})
    result = {}
    for dimension in DIMENSIONS:
        if dimension in skip:
            result[dimension] = {"status": "not_applicable", "reason": skip[dimension], "findings": [], "ai_items": []}
            continue
        findings = [e["id"] for e in sheet["findings"].values() if dimension in e["dimensions"]]
        if dimension in SYNTHESIS_DIMENSIONS:
            wanted = {"strengths": ("positive",), "weaknesses": ("negative", "watch"), "risks": ("negative", "watch")}
            topics = SYNTHESIS_TOPICS[dimension]
            findings = [e["id"] for e in sheet["findings"].values()
                        if e["signal"] in wanted[dimension] and (topics is None or e.get("topic") in topics)]
        ai_items = [a["item_id"] for a in accepted if a["dimension"] == dimension]
        status = "ai_and_deterministic" if ai_items and findings else (
            "ai_only" if ai_items else ("deterministic_only" if findings else "not_evaluable"))
        result[dimension] = {"status": status, "findings": findings, "ai_items": ai_items}
    return result


def review_packet(document: dict) -> dict:
    """review_ledger packet: one item per accepted AI item, with the cited data as its evidence."""
    sheet = document["fact_sheet"]
    items = []
    for number, item in enumerate(document["ai"]["accepted"], 1):
        evidence = []
        for i in item["evidence_ids"]:
            source = sheet["facts"].get(i) or sheet["findings"].get(i) or sheet["gaps"].get(i) or {}
            quote = (f"{source['label']} {source['year']}: {source['display']}" if i in sheet["facts"]
                     else source.get("text"))
            evidence.append({"evidence_id": i, "source_quote": quote})
        items.append({"number": number, "ticker": document["ticker"], "classification": item["kind"],
                      "area": f"financial:{item['dimension']}", "claim": item["statement"],
                      "premises": [{"text": item["reasoning"], "evidence_ids": item["evidence_ids"]}] if item["reasoning"] else [],
                      "evidence": evidence, "confidence": item["confidence"], "human_verdict": None})
    return {"packet": "financial-analysis-review-1", "ticker": document["ticker"],
            "fact_sheet_sha256": document["versions"]["fact_sheet_sha256"], "items": items}


DIMENSION_TITLES = {"growth": "Tăng trưởng", "trends": "Xu hướng nhiều năm", "profitability": "Khả năng sinh lời",
                    "liquidity_leverage": "Thanh khoản và đòn bẩy", "cash_flow_quality": "Chất lượng dòng tiền",
                    "earnings_quality": "Chất lượng lợi nhuận", "capital_efficiency": "Hiệu quả sử dụng vốn",
                    "strengths": "Điểm mạnh", "weaknesses": "Điểm yếu", "risks": "Rủi ro tài chính"}
KIND_LABELS = {"observation": "Dữ kiện", "interpretation": "Diễn giải của AI", "unknown": "Không đánh giá được"}
CONFIDENCE_LABELS = {"high": "cao", "medium": "trung bình", "low": "thấp", "not_applicable": "-"}


def render_markdown(document: dict) -> str:
    """Reader view: per dimension the rule-based findings (no model) and the accepted AI items with their cited data,
    confidence and review status. Rejected items are counted, not shown."""
    sheet = document["fact_sheet"]
    lines = [f"# Phân tích tài chính {document['ticker']} - năm tài chính {document['fiscal_year']}", "",
             f"Loại hình: {document['sector'] or document['company_type']}. Các năm dữ liệu: "
             f"{', '.join(map(str, document['years']))}. Tạo lúc {document['generated_at']} "
             f"({document['versions']['pipeline']}, prompt {document['versions']['prompt']}, validator "
             f"{document['versions']['validator']}).", "",
             "> Trạng thái: **CHƯA ĐƯỢC NGƯỜI DUYỆT**. Không phải khuyến nghị đầu tư.", ""]
    accepted = {a["item_id"]: a for a in document["ai"]["accepted"]}
    for dimension, info in document["dimensions"].items():
        lines += [f"## {DIMENSION_TITLES[dimension]}", ""]
        if info["status"] == "not_applicable":
            lines += [f"Không áp dụng: {info['reason']}.", ""]
            continue
        if info["status"] == "not_evaluable":
            lines += ["Không đủ dữ liệu để đánh giá (xem phần Dữ liệu thiếu).", ""]
            continue
        for finding_id in info["findings"]:
            finding = sheet["findings"][finding_id]
            lines.append(f"- **[{finding_id} · quy tắc {finding['rule']}]** {finding['text']}")
        for item_id in info["ai_items"]:
            item = accepted[item_id]
            sources = ", ".join(item["evidence_ids"])
            lines.append(f"- *[{item_id} · {KIND_LABELS[item['kind']]} · tin cậy "
                         f"{CONFIDENCE_LABELS[item['confidence']['level']]} · nguồn {sources}]* {item['statement']}")
            if item["reasoning"] and item["kind"] == "interpretation":
                lines.append(f"  - Lập luận: {item['reasoning']}")
        lines.append("")
    lines += ["## Dữ liệu thiếu hoặc không đánh giá được", ""]
    lines += [f"- {g['id']}: {g['text']}" for g in sheet["gaps"].values()]
    lines += ["", "## Giới hạn", ""] + [f"- {text}" for text in document["limitations"]]
    lines += ["", f"Mục AI bị validator loại: {len(document['ai']['rejected'])} (giữ trong tài liệu JSON, không hiển thị)."]
    return "\n".join(lines) + "\n"


def write_document(document: dict, out_dir) -> Path:
    """Write-once: reports/analysis/<TICKER>/<UTC timestamp>_<fact sheet sha8>.json; an existing file is refused."""
    stamp = document["generated_at"].replace(":", "").replace("-", "").replace("+0000", "Z")
    folder = Path(out_dir) / document["ticker"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stamp}_{document['versions']['fact_sheet_sha256'][:8]}.json"
    with open(path, "x", encoding="utf-8") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=1, default=str)
    return path


def compare(a: dict, b: dict) -> dict:
    """Stability between two runs on the SAME fact sheet: identical statements and per-dimension overlap."""
    def statements(doc, dim=None):
        return {x["statement"] for x in doc["ai"]["accepted"] if dim is None or x["dimension"] == dim}
    same_facts = a["versions"]["fact_sheet_sha256"] == b["versions"]["fact_sheet_sha256"]
    result = {"same_fact_sheet": same_facts, "accepted": [len(a["ai"]["accepted"]), len(b["ai"]["accepted"])],
              "rejected": [len(a["ai"]["rejected"]), len(b["ai"]["rejected"])],
              "identical_statements": len(statements(a) & statements(b)), "by_dimension": {}}
    for dim in DIMENSIONS:
        sa, sb = statements(a, dim), statements(b, dim)
        ids_a = {tuple(sorted(x["evidence_ids"])) for x in a["ai"]["accepted"] if x["dimension"] == dim}
        ids_b = {tuple(sorted(x["evidence_ids"])) for x in b["ai"]["accepted"] if x["dimension"] == dim}
        union = ids_a | ids_b
        result["by_dimension"][dim] = {"items": [len(sa), len(sb)], "identical": len(sa & sb),
                                       "evidence_set_overlap": round(len(ids_a & ids_b) / len(union), 3) if union else None}
    return result


class ClaudeFileClient:
    """Claude Code as the only model: answers are JSON files written by Claude for the exported requests
    (<dir>/<sha256(prompt)[:16]>.json). Same validator as any client; a missing answer file is an error record."""
    method = "claude-code-file"
    model = "claude-code (file interface)"
    model_digest = ollama_version = audit_log = None

    def __init__(self, directory):
        self.directory = Path(directory)
        self.last_fingerprint = self.last_fingerprint_version = self.last_source = self.last_stats = None

    def generate_json(self, prompt: str, schema: dict, prompt_version: str = "", options: Optional[dict] = None) -> dict:
        self.last_fingerprint = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        self.last_source = "claude_file"
        return json.loads((self.directory / f"{self.last_fingerprint[:16]}.json").read_text(encoding="utf-8"))


def export_requests(ticker: str, db_path, directory, foundation_db=None, readiness=None) -> List[Path]:
    """Write one request file per model request (prompt + schema); the answer goes to the file named in 'answer_file'."""
    import company_report
    import sector_metrics
    report = company_report.build_company_report(ticker, db_path)
    sector = sector_metrics.compute(db_path, ticker)
    extra = extra_facts(db_path, ticker.upper(), [int(y) for y in (report.get("meta") or {}).get("years_reported") or []])
    sheet = build_fact_sheet(report, sector, fe.explain(report, sector), extra)
    if foundation_db is not None:
        sheet["context"] = fact_context.build(ticker, db_path, foundation_db, readiness)
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for request in plan_requests(sheet):
        key = hashlib.sha256(request["prompt"].encode("utf-8")).hexdigest()[:16]
        path = out / f"{sheet['ticker']}_g{request['group']}.request.json"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"ticker": sheet["ticker"], "group": request["group"], "dimensions": list(request["dimensions"]),
                       "answer_file": f"{key}.json", "schema": request_schema(request["dimensions"]),
                       "prompt": request["prompt"]}, handle, ensure_ascii=False, indent=1)
        paths.append(path)
    return paths


def analyse_ticker(ticker: str, db_path, client=None, foundation_db=None, readiness=None) -> dict:
    """foundation_db given: the fact sheet carries `context` (fact_context.py) and the model prompt gets its data-status block;
    items citing an INVALID year are rejected. Without it nothing changes (same prompts as before)."""
    import company_report
    import sector_metrics
    report = company_report.build_company_report(ticker, db_path)
    extra = extra_facts(db_path, ticker.upper(), [int(y) for y in (report.get("meta") or {}).get("years_reported") or []])
    context = fact_context.build(ticker, db_path, foundation_db, readiness) if foundation_db is not None else None
    return analyse(report, sector_metrics.compute(db_path, ticker), client, extra, context)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AI financial analysis (reads --db; writes only --out-dir).")
    parser.add_argument("tickers", nargs="*")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--audit-log", help="JSONL audit log of every model request (required for a live run)")
    parser.add_argument("--replay", help="serve model outputs from this audit log instead of calling Ollama")
    parser.add_argument("--facts-only", action="store_true", help="fact sheet and prompts only, no model, no file")
    parser.add_argument("--packet", action="store_true", help="also write a review_ledger packet next to the document")
    parser.add_argument("--export-requests", metavar="DIR", help="write the model requests as files for Claude Code")
    parser.add_argument("--answers", metavar="DIR", help="serve model outputs from answer files written by Claude Code")
    parser.add_argument("--compare", nargs=2, metavar=("A", "B"))
    parser.add_argument("--foundation", help="foundation store: adds the `context` block to the fact sheet")
    args = parser.parse_args(argv)
    if args.compare:
        docs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.compare]
        print(json.dumps(compare(*docs), ensure_ascii=False, indent=1))
        return 0
    if not args.tickers:
        parser.error("tickers required")
    client = None
    if args.export_requests:
        for ticker in (t.strip().upper() for t in args.tickers):
            for path in export_requests(ticker, args.db, args.export_requests, args.foundation):
                print(path)
        return 0
    if args.answers:
        client = ClaudeFileClient(args.answers)
    elif not args.facts_only:
        import profile_extraction as pe
        if args.replay:
            client = pe.ReplayClient(args.replay)
        else:
            if not pe.LOCAL_LLM_ENABLED:
                parser.error(pe.LOCAL_LLM_REMOVED + " (use --facts-only or --replay <audit log>)")
            if not args.audit_log:
                parser.error("--audit-log is required for a live model run (reproducibility)")
            client = pe.OllamaClient(audit_log=args.audit_log)
            if not client.available():
                print("Ollama / model not available", file=sys.stderr)
                return 2
    for ticker in (t.strip().upper() for t in args.tickers):
        document = analyse_ticker(ticker, args.db, client, args.foundation)
        if args.facts_only:
            explanation = fe.explain_ticker(ticker, args.db)
            print(json.dumps({"fact_sheet": document["fact_sheet"], "dimensions": document["dimensions"],
                              "explain_findings": len(explanation["findings"])}, ensure_ascii=False, indent=1,
                             default=str))
            continue
        path = write_document(document, args.out_dir)
        with open(path.with_suffix(".md"), "x", encoding="utf-8") as handle:
            handle.write(render_markdown(document))
        if args.packet and document["ai"]["accepted"]:
            packet_path = path.with_name(path.stem + "_packet.json")
            with open(packet_path, "x", encoding="utf-8") as handle:
                json.dump(review_packet(document), handle, ensure_ascii=False, indent=1)
        print(f"{ticker}: {len(document['ai']['accepted'])} accepted, {len(document['ai']['rejected'])} rejected -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
