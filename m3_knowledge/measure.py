import json
import os
import sys
from pathlib import Path

import tiktoken

os.environ["LLM_MODE"] = "offline"

from m2_routing.router import Router
from m3_knowledge.ledger import ROLE_VIEW
from m6_evaluation.cases import CASES
from m6_evaluation.evaluate import run_case

MEASUREMENT_FILE = Path(__file__).with_name("context_token_measurement.json")
CASE_IDS = ("refund-approved", "quote-small-discount", "replenish-usb-hub")
TOKENIZER = tiktoken.get_encoding("cl100k_base")


def tokens(text):
    return len(TOKENIZER.encode(text))


def ledger_sizes(ledger):
    active = {k: v[-1].value for k, v in sorted(ledger.entries.items()) if v[-1].status == "active"}
    return {
        "full_ledger": tokens(ledger.model_dump_json()),
        "all_active_facts": tokens(json.dumps(active, default=str)),
        **{f"packet_{role}": tokens(json.dumps(ledger.packet(role), default=str)) for role in ROLE_VIEW},
    }


def packet_sizes():
    cases = {c["id"]: c for c in CASES}
    return {cid: ledger_sizes(run_case(cases[cid], Router())[1]["ledger"]) for cid in CASE_IDS}


def main():
    result = {
        "tokenizer": "tiktoken:cl100k_base",
        "context_tokens": packet_sizes(),
    }
    print(json.dumps(result, indent=2))
    if "--save" in sys.argv:
        MEASUREMENT_FILE.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
