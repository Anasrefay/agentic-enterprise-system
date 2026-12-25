"""M4 - The four business specialists: support, sales, operations, finance.

Each plan action is one small function. A specialist:
  * reads business data with M4 tools and policy evidence with M3 retrieval,
  * returns facts for the shared ledger (M3),
  * optionally asks an LLM for text through an `LLMTask` (routed by M2),
  * for a write step, only PREPARES the exact action. The write itself is
    executed later by M5 `guarded_write`, after approval. Specialists never
    commit anything themselves.
"""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from sqlalchemy.orm import Session

from common.contracts import Fact, Request
from m2_routing.router import LLMTask
from m3_knowledge.retrieval import retrieve
from m4_business import tools
from m4_business.database import SANDBOX_TODAY


@dataclass
class Context:
    """Everything a specialist may read. It must not modify any of it."""

    session: Session
    request: Request
    entities: dict[str, Any]
    outputs: dict[str, dict]  # earlier step outputs, keyed by action name
    packet: dict[str, Any]  # role-specific facts from the M3 ledger


@dataclass
class Work:
    """What a specialist returns to the orchestrator."""

    status: str = "success"  # success | blocked | failed
    output: dict = field(default_factory=dict)
    facts: list[Fact] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    reason: str | None = None
    tenant_id: str | None = None  # tenant of the record touched (checked by M5)
    llm_task: LLMTask | None = None
    write_action: dict | None = None  # exact action for M5 guarded_write


def _evidence(ctx: Context, query: str, k: int = 1):
    found = retrieve(query, ctx.request.tenant_id, SANDBOX_TODAY, k=k)
    return found, [e.evidence_id for e in found]


def _cites_only(allowed: list[str]) -> Callable[[dict], str | None]:
    def check(out: dict) -> str | None:
        cited = out.get("cited_evidence") or []
        cited = [cited] if isinstance(cited, str) else cited
        if not cited or not set(cited) <= set(allowed):
            return f"citations {cited} are not a non-empty subset of {allowed}"
        return None
    return check


# ================================================================ support
def answer_policy_question(ctx: Context) -> Work:
    found, ids = _evidence(ctx, ctx.request.text, k=2)
    if not found:
        return Work(output={"answer": "No active policy covers this question.", "cited_evidence": []})
    best = found[0]
    return Work(
        output={"evidence": [{"id": e.evidence_id, "title": e.title} for e in found]},
        facts=[Fact(key="policy.cited", value=ids, source=ids[0])], evidence_ids=ids,
        llm_task=LLMTask(
            instruction=f"Answer the staff question using only the evidence. Question: {ctx.request.text}",
            context={e.evidence_id: e.text for e in found},
            required_keys=["answer", "cited_evidence"], check=_cites_only(ids),
            expected={"answer": best.text.split("\n")[0], "cited_evidence": [best.evidence_id]},
            allowed_citations=ids,
        ),
    )

def resolve_order(ctx: Context) -> Work:
    order = tools.get_order(ctx.session, ctx.entities["order_id"])
    if order is None:
        return Work(status="failed", reason=f"order {ctx.entities['order_id']} not found")
    src = f"orders:{order['order_id']}"
    return Work(output={"order": order}, tenant_id=order["tenant_id"], facts=[
        Fact(key="order.status", value=order["status"], source=src),
        Fact(key="order.version", value=order["version"], source=src),
        Fact(key="order.customer_id", value=order["customer_id"], source=src),
        Fact(key="order.customer_name", value=order["customer_name"], source=src),
    ])

def reply_to_customer(ctx: Context) -> Work:
    """Final message to the customer about the committed outcome."""
    if "commit_refund" in ctx.outputs:
        done, prep = ctx.outputs["commit_refund"], ctx.outputs["prepare_refund"]
        customer_name = ctx.packet.get("order.customer_name", "Customer")
        facts = {"customer_name": customer_name, "order_id": prep["order_id"],
                 "amount": f"{prep['refund_amount']} {prep['currency']}"}
        expected = (f"Dear {customer_name}, your refund of {facts['amount']} for order "
                    f"{facts['order_id']} has been approved and processed "
                    f"(reference {done.get('result_ref') or done.get('refund_id')}).")
        must_mention = [prep["order_id"], prep["refund_amount"], customer_name]
    else:
        price = ctx.outputs["gather_quote_details"]["price"]
        facts = {"quote_id": ctx.outputs["create_quote"].get("result_ref")
                 or ctx.outputs["create_quote"].get("quote_id"), "total": price["total_amount"]}
        expected = (f"Your quote {facts['quote_id']} totals {price['total_amount']} EGP. "
                    "The stock is reserved for you.")
        must_mention = [price["total_amount"]]

    def check(out: dict) -> str | None:
        text = str(out["message"]).replace(",", "")
        missing = [m for m in must_mention if m not in text]
        return f"message does not mention {missing}" if missing else None

    return Work(llm_task=LLMTask(
        instruction="Write a short, polite message to the named customer about this outcome. "
                    "Use the exact customer_name provided. Never substitute a customer ID for the name.",
        context={**facts, **ctx.packet}, required_keys=["message"], check=check,
        expected={"message": expected}, template_fallback=True))


# ================================================================ operations
def check_refund_eligibility(ctx: Context) -> Work:
    result = tools.check_refund_eligibility(ctx.session, ctx.entities["order_id"])
    _, ids = _evidence(ctx, "refund return window calendar days delivered")
    if not result["eligible"]:
        return Work(status="blocked", reason=f"not eligible: {result['reason']}",
                    output=result, evidence_ids=ids)
    return Work(output=result, evidence_ids=ids, facts=[
        Fact(key="refund.eligible", value=True, source=f"orders:{ctx.entities['order_id']}")])


def check_stock(ctx: Context) -> Work:
    e = ctx.entities
    stock = tools.check_stock(ctx.session, ctx.request.tenant_id, e["product_id"], e["quantity"])
    if not stock["enough"]:
        return Work(status="blocked", output=stock,
                    reason=f"only {stock['available']} units of {e['product_id']} available")
    return Work(output=stock, facts=[
        Fact(key="stock.available", value=stock["available"], source=f"inventory:{e['product_id']}")])


def check_shortage(ctx: Context) -> Work:
    result = tools.check_shortage(ctx.session, ctx.request.tenant_id, ctx.entities["product_id"])
    if not result["shortage"]:
        return Work(status="blocked", output=result,
                    reason=f"reorder not needed: {result['available']} units available")
    return Work(output=result, facts=[Fact(key="stock.available", value=result["available"],
                                           source=f"inventory:{result['product_id']}")])


def create_purchase_proposal(ctx: Context) -> Work:
    spend, shortage = ctx.outputs["check_spend_limit"], ctx.outputs["check_shortage"]
    return Work(write_action={"tenant_id": ctx.request.tenant_id, "product_id": shortage["product_id"],
                              "quantity": shortage["proposed_quantity"],
                              "estimated_total": spend["estimated_total"]})


def summarize_purchase(ctx: Context) -> Work:
    shortage, demand = ctx.outputs["check_shortage"], ctx.outputs["recent_demand"]
    qty = str(shortage["proposed_quantity"])
    return Work(llm_task=LLMTask(
        instruction="Explain to the manager why this purchase was proposed (stock vs demand).",
        context={**shortage, **demand, **ctx.packet}, required_keys=["justification"],
        check=lambda out: None if qty in out["justification"] else f"quantity {qty} not mentioned",
        expected={"justification": f"Only {shortage['available']} units are available and "
                                   f"{demand['units_ordered_last_30_days']} were ordered in the last "
                                   f"30 days, so {qty} units were ordered to reach the target."}))


def prepare_restock_plan(ctx: Context) -> Work:
    tenant_id = ctx.request.tenant_id
    plan = tools.build_restock_plan(ctx.session, tenant_id)
    lines = plan.get("lines", [])
    approved_lines = [line for line in lines if line.get("status") == "approved"]
    deferred_lines = [line for line in lines if line.get("status") == "deferred"]
    _, evidence_ids = _evidence(ctx, "coverage_days deferred lines restock plan", k=1)

    facts = [
        Fact(key="plan.total_cost", value=plan["estimated_total"], source="restock_plan"),
        Fact(key="plan.spend_limit", value=plan["spend_limit"], source="restock_plan"),
        Fact(key="plan.coverage_days", value=plan["coverage_days"], source="restock_plan"),
        Fact(key="plan.approved_lines", value=len(approved_lines), source="restock_plan"),
        Fact(key="plan.deferred_lines", value=len(deferred_lines), source="restock_plan"),
    ]

    write_action = None
    if approved_lines:
        write_action = {
            "action": "create_restock_proposals",
            "tenant_id": tenant_id,
            "spend_limit": plan["spend_limit"],
            "estimated_total": plan["estimated_total"],
            "total_cost": plan["estimated_total"],
            "lines": [
                {
                    "product_id": line["product_id"],
                    "quantity": line["quantity"],
                    "estimated_total": line["estimated_total"],
                    "status": line["status"],
                }
                for line in approved_lines
            ],
        }

    return Work(
        output=plan,
        facts=facts,
        evidence_ids=evidence_ids,
        tenant_id=tenant_id,
        write_action=write_action,
    )

# ================================================================ finance
def prepare_refund(ctx: Context) -> Work:
    prep = tools.prepare_refund(ctx.session, ctx.entities["order_id"])
    if not prep["prepared"]:
        return Work(status="blocked", reason=prep["reason"], output=prep)
    found, ids = _evidence(ctx, "refund amount unit price returned quantity", k=1)
    amount, currency = prep["refund_amount"], prep["currency"]

    def check(out: dict) -> str | None:
        try:
            same_amount = Decimal(str(out["amount"]).replace(",", "")) == Decimal(amount)
        except InvalidOperation:
            same_amount = False
        if not same_amount or str(out["currency"]).upper() != currency:
            return f"amount {out['amount']} {out['currency']} != computed {amount} {currency}"
        return _cites_only(ids)(out)

    return Work(
        output=prep, tenant_id=prep["tenant_id"], evidence_ids=ids,
        facts=[Fact(key="refund.amount", value=amount, source=f"orders:{prep['order_id']}")],
        llm_task=LLMTask(
            instruction="Write the refund proposal for the approver: amount, currency and the policy reason.",
            context={"computed_refund": prep, "policy": {e.evidence_id: e.text for e in found},
                     **ctx.packet},
            required_keys=["amount", "currency", "justification", "cited_evidence"], check=check,
            expected={"amount": amount, "currency": currency, "cited_evidence": ids,
                      "justification": "Refund = unit price x returned quantity (refund policy section 4)."},
            allowed_citations=ids),
    )


def commit_refund(ctx: Context) -> Work:
    prep = ctx.outputs["prepare_refund"]
    keys = ("order_id", "tenant_id", "items", "refund_amount", "currency", "order_version",
            "policy_version")
    return Work(write_action={k: prep[k] for k in keys}, tenant_id=prep["tenant_id"])


def check_discount(ctx: Context) -> Work:
    price = ctx.outputs["gather_quote_details"]["price"]
    _, ids = _evidence(ctx, "discount above allowed limit needs approval finance quote")
    return Work(output={"discount_needs_approval": price["discount_needs_approval"],
                        "max_discount_percent": price["max_discount_percent"]},
                evidence_ids=ids, facts=[Fact(key="quote.discount_needs_approval",
                                              value=price["discount_needs_approval"],
                                              source="business_rules:max_discount_percent")])


def check_spend_limit(ctx: Context) -> Work:
    qty = ctx.outputs["check_shortage"]["proposed_quantity"]
    spend = tools.check_spend_limit(ctx.session, ctx.entities["product_id"], qty)
    if not spend["within_limit"]:
        return Work(status="blocked", output=spend,
                    reason=f"estimated {spend['estimated_total']} exceeds limit {spend['spend_limit']}")
    return Work(output=spend, facts=[Fact(key="spend.estimated_total", value=spend["estimated_total"],
                                          source="business_rules:purchase_spend_limit")])


# ================================================================ sales
def gather_quote_details(ctx: Context) -> Work:
    e = ctx.entities
    customer = tools.get_customer(ctx.session, e["customer_id"])
    product = tools.get_product(ctx.session, e["product_id"])
    if customer is None or product is None:
        return Work(status="failed", reason="unknown customer or product")
    if e["quantity"] <= 0:
        return Work(status="blocked", reason="quantity must be positive")
    price = tools.price_quote(ctx.session, e["product_id"], e["quantity"], e.get("discount_percent", 0))
    if not price["valid_discount"]:
        return Work(status="blocked", reason="discount must be between 0 and 100 percent")
    return Work(output={"customer": customer, "product": product, "price": price},
                tenant_id=customer["tenant_id"], facts=[
                    Fact(key="quote.total_amount", value=price["total_amount"],
                         source=f"products:{e['product_id']}"),
                    Fact(key="request.quantity", value=e["quantity"], source="request")])


def recent_demand(ctx: Context) -> Work:
    demand = tools.recent_demand(ctx.session, ctx.request.tenant_id, ctx.entities["product_id"])
    return Work(output=demand, facts=[Fact(key="demand.last_30_days",
                                           value=demand["units_ordered_last_30_days"],
                                           source=f"orders:product={ctx.entities['product_id']}")])


def create_quote(ctx: Context) -> Work:
    e, price = ctx.entities, ctx.outputs["gather_quote_details"]["price"]
    return Work(write_action={
        "tenant_id": ctx.request.tenant_id, "customer_id": e["customer_id"],
        "product_id": e["product_id"], "quantity": e["quantity"],
        "discount_percent": price["discount_percent"], "total_amount": price["total_amount"],
        "discount_needs_approval": price["discount_needs_approval"]})


ACTIONS: dict[str, Callable[[Context], Work]] = {
    f.__name__: f for f in (
        answer_policy_question, resolve_order, reply_to_customer, check_refund_eligibility,
        check_stock, check_shortage, create_purchase_proposal, prepare_restock_plan,
        summarize_purchase, prepare_refund, commit_refund, check_discount,
        check_spend_limit, gather_quote_details, recent_demand, create_quote)
}