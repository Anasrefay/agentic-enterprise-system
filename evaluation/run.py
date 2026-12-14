"""Run the Week 8 Workflow A acceptance scenarios and independent DB oracle."""
from __future__ import annotations

import json
import sys
from orchestration.workflow.graph import WorkflowOrchestrator


def main() -> int:
    orchestrator = WorkflowOrchestrator()
    successful = orchestrator.run_case_id("SS-07").to_dict()
    denied = orchestrator.run_case_id("SS-06").to_dict()

    commit = successful.get("outputs", {}).get("commit_refund", {})
    oracle = commit.get("independent_oracle", {})
    denied_commit = denied.get("outputs", {}).get("commit_refund")

    checks = {
        "approved_workflow_completed": successful.get("status") == "completed",
        "refund_commit_succeeded": commit.get("success") is True,
        "independent_database_oracle_passed": oracle.get("success") is True,
        "denied_workflow_blocked": denied.get("status") == "blocked",
        "denied_workflow_did_not_commit": denied_commit is None,
    }
    report = {"checks": checks, "success": all(checks.values()),
              "approved_case": successful, "denied_case": denied}
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
