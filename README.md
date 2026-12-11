# agentic-enterprise-system

A Multi-Agent AI System for Intelligent Business Operations, Decision-Making, and Controlled Execution.

## Routing supervision

`experiments/supervision/` contains the versioned supervision dataset and
feature pipeline for learned routing: candidate configurations are run on
scenario-family-grouped cases, outcomes are labelled with validated success,
cost and duration (including failures), and only decision-time state is used as
features. See `experiments/supervision/README.md` and the CLI in
`experiments/routing_supervision.py`. The implementation report is
`docs/routing-supervision-implementation.md`.

