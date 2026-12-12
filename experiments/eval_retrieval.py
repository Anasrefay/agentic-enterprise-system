import sys
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from knowledge.dense import HashingEmbedder, default_embedder
from knowledge.evidence import DEFAULT_TENANT_ID
from knowledge.retrieve import MODES, Retriever

GOLD = ROOT / "knowledge" / "gold_queries.yaml"
HOLDOUT = ROOT / "knowledge" / "holdout_queries.yaml"
RESULTS_FILE = ROOT / "experiments" / "retrieval_results.md"
MAX_RANK = 5
TOP_K = 3


def key(section):
    return (section["doc_id"], section["version"], section["section_id"])


def evaluate(retriever, queries, mode):
    rows = []
    for q in queries:
        tenant = q.get("tenant_id", DEFAULT_TENANT_ID)
        found = retriever.retrieve(q["query"], q["as_of"], tenant_id=tenant, k=MAX_RANK, mode=mode)
        keys = [(e.doc_id, e.version, e.section_id) for e in found]
        ineligible = sum(
            1 for e in found[:TOP_K]
            if not e.is_active_on(q["as_of"]) or e.tenant_id not in (tenant, DEFAULT_TENANT_ID)
        )
        row = {"id": q["id"], "type": q["type"], "returned": len(found), "ineligible": ineligible,
               "rank": None, "wrong_first": False, "answerable": q["expected"] is not None}
        if row["answerable"]:
            good = {key(s) for s in [q["expected"], *q.get("also_acceptable", [])]}
            bad = {key(s) for s in q.get("distractors", [])}
            row["rank"] = next((i + 1 for i, k in enumerate(keys) if k in good), None)
            row["wrong_first"] = bool(keys) and keys[0] in bad
        rows.append(row)
    return rows


def summarize(rows):
    answerable = [r for r in rows if r["answerable"]]
    no_answer = [r for r in rows if not r["answerable"]]
    total = len(answerable)
    return {
        "answerable": total,
        "hit1": sum(1 for r in answerable if r["rank"] == 1),
        "hit3": sum(1 for r in answerable if r["rank"] is not None and r["rank"] <= TOP_K),
        "mrr": sum(1 / r["rank"] for r in answerable if r["rank"]) / total if total else 0.0,
        "wrong_first": sum(1 for r in answerable if r["wrong_first"]),
        "ineligible": sum(r["ineligible"] for r in rows),
        "no_answer": len(no_answer),
        "empty": sum(1 for r in no_answer if r["returned"] == 0),
    }


def by_type(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["type"]].append(r)
    return {name: summarize(group) for name, group in groups.items()}


def overall_table(results):
    lines = [
        "| mode | hit@1 | hit@3 | MRR | distractor first | ineligible in top 3 | no-answer empty |",
        "|---|---|---|---|---|---|---|",
    ]
    for mode, s in results.items():
        lines.append(
            f"| {mode} | {s['hit1']}/{s['answerable']} | {s['hit3']}/{s['answerable']} | {s['mrr']:.3f} "
            f"| {s['wrong_first']} | {s['ineligible']} | {s['empty']}/{s['no_answer']} |"
        )
    return lines


def type_table(rows_by_mode):
    names = sorted({r["type"] for rows in rows_by_mode.values() for r in rows})
    lines = ["| query type | queries | " + " | ".join(f"{m} hit@1 / hit@3" for m in rows_by_mode) + " |",
             "|---|---|" + "---|" * len(rows_by_mode)]
    for name in names:
        cells, count = [], 0
        for rows in rows_by_mode.values():
            s = by_type(rows)[name]
            count = s["answerable"] + s["no_answer"]
            cells.append(f"{s['hit1']}/{s['answerable']} / {s['hit3']}/{s['answerable']}" if s["answerable"]
                         else f"empty {s['empty']}/{s['no_answer']}")
        lines.append(f"| {name} | {count} | " + " | ".join(cells) + " |")
    return lines


def misses(rows):
    return [r for r in rows if r["answerable"] and r["rank"] != 1]


def write_markdown(path, embedder_name, queries, rows_by_mode, results, holdout_queries, holdout_results):
    lines = [
        "# Retrieval results",
        "",
        f"Gold queries: {len(queries)} (see `knowledge/gold_queries.yaml`).",
        f"Embedder: `{embedder_name}`.",
        "Rebuild with `python3 experiments/eval_retrieval.py --markdown` (add `--offline` for the hashing embedder).",
        "",
        "## Overall",
        "",
        *overall_table(results),
        "",
        "## Holdout queries",
        "",
        f"{len(holdout_queries)} queries written before the no-answer cutoff was applied (see `knowledge/holdout_queries.yaml`).",
        "",
        *overall_table(holdout_results),
        "",
        "## By query type",
        "",
        *type_table(rows_by_mode),
        "",
        "## Queries where the correct section was not ranked first",
        "",
    ]
    for mode, rows in rows_by_mode.items():
        lines.append(f"- {mode}: " + (", ".join(f"{r['id']} (rank {r['rank'] or 'none'})" for r in misses(rows)) or "none"))
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    queries = yaml.safe_load(GOLD.read_text(encoding="utf-8"))["queries"]
    embedder = HashingEmbedder() if "--offline" in sys.argv else default_embedder()
    retriever = Retriever(embedder=embedder)
    rows_by_mode = {mode: evaluate(retriever, queries, mode) for mode in MODES}
    results = {mode: summarize(rows) for mode, rows in rows_by_mode.items()}
    holdout_queries = yaml.safe_load(HOLDOUT.read_text(encoding="utf-8"))["queries"]
    holdout_results = {mode: summarize(evaluate(retriever, holdout_queries, mode)) for mode in MODES}
    print(f"embedder: {embedder.name}")
    print("\n".join(overall_table(results)))
    print("\nholdout queries")
    print("\n".join(overall_table(holdout_results)))
    if "-v" in sys.argv:
        for mode, rows in rows_by_mode.items():
            for r in misses(rows):
                print(f"   {mode} {r['id']} ({r['type']}): rank {r['rank']}")
    if "--markdown" in sys.argv:
        write_markdown(RESULTS_FILE, embedder.name, queries, rows_by_mode, results, holdout_queries, holdout_results)
        print(f"written: {RESULTS_FILE}")


if __name__ == "__main__":
    main()
