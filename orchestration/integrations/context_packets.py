"""Build role-scoped M3 context packets from completed workflow dependencies."""
from knowledge.adapters import to_fact_record
from knowledge.ledger import FactLedger
from knowledge.packets import Role, build_packet

_ROLE_MAP = {
    "support": Role.SUPPORT,
    "policy": Role.SUPPORT,
    "refundspecialist": Role.FINANCE,
    "refundexecutor": Role.FINANCE,
    "finance": Role.FINANCE,
    "sales": Role.SALES,
    "operations": Role.OPERATIONS,
}


def build_node_context_packet(node, state):
    """Build a tenant-isolated packet from completed direct dependencies."""
    tenant_id = state.request.context.get("tenant_id") or state.request.tenant_id
    ledger = FactLedger()
    dependency_sources = []
    for dep_id in node.depends_on:
        result = state.results.get(dep_id)
        if result is None:
            continue
        for fact in result.facts:
            record = to_fact_record(fact, dep_id, tenant_id)
            try:
                ledger.add(record)
            except ValueError:
                # Do not silently reinterpret invalid provenance or dependencies.
                continue
            dependency_sources.append(fact.source)
    role = _ROLE_MAP.get(node.role.lower(), Role.SUPPORT)
    return build_packet(
        ledger, role, tenant_id,
        dependency_refs=tuple(dict.fromkeys(dependency_sources)),
        constraints=tuple(str(x) for x in node.preconditions),
        approvals=(node.node_id,) if node.requires_approval else (),
    )
