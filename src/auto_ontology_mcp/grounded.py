"""Grounded combined answers: structured SQL metrics + knowledge document citations + governance metadata.

Answers bilingual (Korean and English) revenue and promotion questions in a single structured
response containing numbers, period, calculation basis (delivery vs billing), SQL, applied joins,
term approval status, document source locations, unresolved disputes, and follow-up checks.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .errors import OntologyError

if TYPE_CHECKING:  # pragma: no cover
    from .service import OntologyService

PROMO_URI = "demo://docs/promotion-policy-2024"

PROMOTION_POLICY_DOC = """# 2024 Retail Promotion Policy (프로모션 정책)

Fictional demo document for auto-ontology-mcp; it describes promotion rules alongside the retail database.

## Eligibility and Discount Rules
Seasonal promotions in 2024 apply a 10% to 20% campaign discount to eligible orders placed between 2024-01-01 and 2024-12-31.
프로모션 할인은 2024년 1월 1일부터 12월 31일까지의 적격 주문에 적용됩니다.

## Regional Revenue Basis (배송지 vs 청구지 기준)
Regional revenue and promotion attribution default to delivery state (customers.delivery_city_id).
Finance monthly close reports may alternatively request billing state (customers.billing_city_id); always state which basis was used.

## Open Finance-Sales Dispute (미해결 이견)
Sales counts clearance-tagged items toward seasonal promotion attribution (15% cap), while Finance excludes clearance items from promotion attribution (0% promo credit). This dispute remains open pending Q4 policy sign-off.
"""


def seed_promotion_knowledge(svc: "OntologyService") -> dict[str, Any]:
    """Seed the 2024 promotion policy document, concepts, and an open clearance-attribution dispute."""
    k = svc.knowledge
    k.ds()
    passages_out = k.save_passages(
        [
            {
                "heading": "Eligibility and Discount Rules",
                "text": "Seasonal promotions in 2024 apply a 10% to 20% campaign discount to eligible orders placed between 2024-01-01 and 2024-12-31.",
                "terms": ["Promotion Policy 2024"],
            },
            {
                "heading": "Regional Revenue Basis (배송지 vs 청구지 기준)",
                "text": "Regional revenue and promotion attribution default to delivery state (customers.delivery_city_id); billing state (customers.billing_city_id) is the finance alternative.",
                "terms": ["Promotion Policy 2024", "Revenue Basis"],
            },
            {
                "heading": "Open Finance-Sales Dispute (미해결 이견)",
                "text": "Sales counts clearance-tagged items toward seasonal promotion attribution (15% cap), while Finance excludes clearance items (0% promo credit).",
                "terms": ["Promotion Policy 2024", "Clearance Attribution Dispute"],
            },
        ],
        source={
            "title": "2024 Retail Promotion Policy",
            "kind": "policy",
            "author": "Revenue Operations",
            "published_on": "2024-03-01",
            "uri": PROMO_URI,
            "summary": "2024 promotion eligibility, regional revenue basis (delivery vs billing), and open clearance dispute.",
            "original_text": PROMOTION_POLICY_DOC,
            "authority": "primary",
        },
    )
    sid = passages_out["source_id"]
    k.save_concept(
        "Promotion Policy 2024",
        "Rules governing 2024 seasonal promotion discounts, regional basis, and clearance attribution.",
        synonyms=["프로모션", "프로모션 정책", "할인 정책", "promotion"],
        source=sid,
        locator="Eligibility and Discount Rules",
    )
    k.save_concept(
        "Revenue Basis",
        "Whether regional sales are grouped by delivery state (delivery_city_id) or billing state (billing_city_id).",
        synonyms=["매출 기준", "배송지 기준", "청구지 기준", "revenue basis"],
        source=sid,
        locator="Regional Revenue Basis (배송지 vs 청구지 기준)",
    )
    k.define_entity(
        "PromotionRule",
        [
            {"name": "rule_code", "type": "text", "required": True},
            {"name": "scope", "type": "text"},
            {"name": "promo_credit_pct", "type": "integer"},
        ],
        "Structured promotion attribution rule.",
        table="promotion_rules",
        keys=["rule_code"],
    )
    k.add_records(
        "PromotionRule",
        [{"rule_code": "CLEARANCE-ATTRIBUTION", "scope": "clearance items", "promo_credit_pct": 0}],
        source=sid,
        on_conflict="update",
    )
    # Introduce an open dispute from Sales so grounded answers surface unresolved disputes.
    conflict_res = k.add_records(
        "PromotionRule",
        [{"rule_code": "CLEARANCE-ATTRIBUTION", "scope": "clearance items", "promo_credit_pct": 15}],
        source={"title": "Sales Q3 Promo Memo", "kind": "memo", "uri": "demo://docs/sales-promo-memo", "authority": "secondary"},
        on_conflict="flag",
    )
    return {
        "source_id": sid,
        "passages": len(passages_out.get("passages", [])),
        "open_conflicts": len(conflict_res.get("conflict_ids", [])),
    }


def _detect_language(question: str) -> str:
    return "ko" if re.search(r"[\uac00-\ud7a3]", question or "") else "en"


def _detect_period(question: str, explicit_period: str | None) -> str:
    if explicit_period:
        return explicit_period
    q = question or ""
    m_ym = re.search(r"(20\d{2})[-./](\d{1,2})", q)
    if m_ym:
        return f"{m_ym.group(1)}-{int(m_ym.group(2)):02d}"
    m_ko = re.search(r"(20\d{2})\s*년\s*(\d{1,2})\s*월", q)
    if m_ko:
        return f"{m_ko.group(1)}-{int(m_ko.group(2)):02d}"
    m_y = re.search(r"(20\d{2})", q)
    if m_y:
        return m_y.group(1)
    return "2024"


def _detect_basis(question: str, explicit_basis: str | None) -> str:
    if explicit_basis:
        b = explicit_basis.strip().lower()
        if b in ("billing", "청구지"):
            return "billing"
        return "delivery"
    q = (question or "").lower()
    if "billing" in q or "청구지" in q:
        return "billing"
    return "delivery"


def _default_retail_sql(period: str, basis: str) -> str:
    city_col = "billing_city_id" if basis == "billing" else "delivery_city_id"
    if len(period) == 7:
        date_filter = f"substr(o.order_date, 1, 7) = '{period}'"
    else:
        date_filter = f"substr(o.order_date, 1, 4) = '{period}'"
    return (
        "SELECT ROUND(SUM(ol.line_total), 2) AS total_revenue, "
        "COUNT(DISTINCT o.order_id) AS order_count, "
        "ROUND(AVG(ol.discount_pct), 4) AS avg_discount_pct "
        "FROM order_lines ol "
        "JOIN orders o ON ol.order_id = o.order_id "
        "JOIN customers c ON o.customer_id = c.customer_id "
        f"JOIN cities ci ON c.{city_col} = ci.city_id "
        f"WHERE {date_filter}"
    )


def build_grounded_answer(
    svc: "OntologyService",
    question: str,
    *,
    datasource: str = "demo",
    sql: str | None = None,
    policy: str = "report",
    basis: str | None = None,
    period: str | None = None,
    knowledge_datasource: str = "knowledge",
) -> dict[str, Any]:
    """Answer a bilingual structured + unstructured question with full metrics, SQL, joins, approvals, citations, and disputes."""
    if not (question or "").strip():
        raise OntologyError("question is required.")
    lang = _detect_language(question)
    eff_period = _detect_period(question, period)
    eff_basis = _detect_basis(question, basis)
    city_col = "customers.billing_city_id" if eff_basis == "billing" else "customers.delivery_city_id"
    alt_col = "customers.delivery_city_id" if eff_basis == "billing" else "customers.billing_city_id"

    eff_sql = sql.strip() if (sql and sql.strip()) else _default_retail_sql(eff_period, eff_basis)
    sql_res = svc.run_sql(eff_sql, question=question, datasource=datasource, policy=policy)

    # Search knowledge store for promotion/policy citations (supporting both Korean & English terms).
    citations: list[dict[str, Any]] = []
    seen_citations: set[tuple[Any, Any]] = set()
    search_queries = [question]
    q_lower = question.lower()
    if any(tok in q_lower for tok in ("프로모션", "할인", "매출", "promotion", "discount", "clearance", "revenue")):
        search_queries.extend(["promotion", "clearance", "delivery_city_id"])
    if svc.knowledge.ds(create=False) is not None and svc.knowledge.path.exists():
        for sq in search_queries:
            try:
                hits = svc.knowledge.search_text(sq, kinds=["passage"], limit=5).get("hits", [])
            except Exception:  # noqa: BLE001
                hits = []
            for h in hits:
                key = (h.get("source"), h.get("heading"))
                if key in seen_citations:
                    continue
                seen_citations.add(key)
                citations.append({
                    "source_title": h.get("source") or h.get("title"),
                    "heading": h.get("heading"),
                    "locator": h.get("locator") or h.get("heading"),
                    "link": h.get("link"),
                    "snippet": h.get("snippet") or h.get("text"),
                })

    # Collect open disputes from the knowledge store.
    disputes_res = svc.knowledge.list_conflicts(status="open", limit=20)
    unresolved_disputes = [
        {
            "conflict_id": c["id"],
            "entity": c["entity"],
            "fields": c["fields"],
            "existing_values": c["existing"]["values"],
            "incoming_values": c["incoming"]["values"],
            "existing_source": c["existing"].get("source_title"),
            "incoming_source": c["incoming"].get("source_title"),
        }
        for c in disputes_res.get("conflicts", [])
    ]

    # Collect term approval statuses (both from SQL grounding and matched knowledge concepts).
    term_approvals = list(sql_res.get("term_review_status", []))
    ds_obj = svc.ds(datasource)
    if not term_approvals:
        for t in svc.store.terms(ds_obj["id"]):
            term_approvals.append({"term": t["name"], "status": t.get("status", "draft")})

    follow_up_checks = list(sql_res.get("verification_questions", []))
    if eff_basis == "delivery":
        follow_up_checks.append(
            "배송지 기준(delivery_city_id)으로 집계했습니다. 청구지 기준(billing_city_id) 비교가 필요한지 확인하세요."
            if lang == "ko"
            else "Aggregated by delivery state (customers.delivery_city_id); confirm if billing state (customers.billing_city_id) is needed."
        )
    else:
        follow_up_checks.append(
            "청구지 기준(billing_city_id)으로 집계했습니다. 배송지 기준(delivery_city_id) 비교가 필요한지 확인하세요."
            if lang == "ko"
            else "Aggregated by billing state (customers.billing_city_id); confirm if delivery state (customers.delivery_city_id) is needed."
        )
    if unresolved_disputes:
        follow_up_checks.append(
            f"미해결 이견 {len(unresolved_disputes)}건(프로모션/클리어런스 귀속 기준 등)을 보고서 확정 전에 검토하세요."
            if lang == "ko"
            else f"Review {len(unresolved_disputes)} unresolved dispute(s) before finalizing the report."
        )

    metrics = {
        "columns": sql_res.get("columns", []),
        "rows": sql_res.get("rows", []),
        "row_count": sql_res.get("row_count", 0),
        "blocked": sql_res.get("blocked", False),
        "errors": sql_res.get("errors", []),
    }
    row_preview = dict(zip(metrics["columns"], metrics["rows"][0])) if metrics["rows"] else {}
    if lang == "ko":
        summary = (
            f"기간 {eff_period}, 계산 기준 {eff_basis}({city_col}) 결과: {row_preview}. "
            f"근거 문서 {len(citations)}건, 미해결 이견 {len(unresolved_disputes)}건을 함께 확인했습니다."
        )
    else:
        summary = (
            f"Period {eff_period}, basis {eff_basis} ({city_col}) metrics: {row_preview}. "
            f"Attached {len(citations)} document citation(s) and {len(unresolved_disputes)} unresolved dispute(s)."
        )

    return {
        "question": question,
        "language": lang,
        "policy": policy,
        "blocked": sql_res.get("blocked", False),
        "period": eff_period,
        "calculation_basis": {
            "basis": eff_basis,
            "join_column": city_col,
            "alternative_column": alt_col,
        },
        "metrics": metrics,
        "sql": eff_sql,
        "joins": sql_res.get("applied_joins", []),
        "term_approvals": term_approvals,
        "document_citations": citations,
        "unresolved_disputes": unresolved_disputes,
        "follow_up_checks": follow_up_checks,
        "answer_summary": summary,
    }
