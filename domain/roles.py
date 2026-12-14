"""Tool allowlists for the roles used by Workflow A."""

ROLE_TOOLS = {
    "Support": frozenset({"get_order", "check_return_policy"}),
    "Finance": frozenset({
        "get_order", "check_return_policy", "calculate_refund",
        "prepare_refund", "commit_refund",
    }),
}


def is_tool_allowed(role: str, tool_name: str) -> bool:
    return tool_name in ROLE_TOOLS.get(role, frozenset())
