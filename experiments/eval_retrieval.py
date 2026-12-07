import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from knowledge.dense import HashingEmbedder, default_embedder
from knowledge.retrieve import MODES, Retriever

GOLD = ROOT / "knowledge" / "gold_queries.yaml"


def key(section):
    return (section["doc_id"], section["version"], section["section_id"])


def evaluate(retriever, queries, mode, k=3):
    rows = []
    for q in queries:
        found = retriever.retrieve(q["query"], q["as_of"], k=k, mode=mode)
        keys = [(e.doc_id, e.version, e.section_id) for e in found]
        if q["expected"] is None:
            rows.append((q, None, len(found)))
            continue
        good = {key(s) for s in [q["expected"], *q.get("also_acceptable", [])]}
        bad = {key(s) for s in q.get("distractors", [])}
        rank = next((i + 1 for i, kk in enumerate(keys) if kk in good), None)
        wrong_first = bool(keys) and keys[0] in bad
        rows.append((q, rank, wrong_first))
    return rows


def summarize(rows):
    answerable = [r for r in rows if r[0]["expected"] is not None]
    no_answer = [r for r in rows if r[0]["expected"] is None]
    hit1 = sum(1 for _, rank, _ in answerable if rank == 1)
    hit3 = sum(1 for _, rank, _ in answerable if rank is not None)
    wrong = sum(1 for _, _, w in answerable if w)
    empty = sum(1 for _, _, n in no_answer if n == 0)
    return hit1, hit3, len(answerable), wrong, empty, len(no_answer)


def main():
    queries = yaml.safe_load(GOLD.read_text(encoding="utf-8"))["queries"]
    embedder = HashingEmbedder() if "--offline" in sys.argv else default_embedder()
    retriever = Retriever(embedder=embedder)
    print(f"embedder: {embedder.name}")
    print(f"{'mode':<9}{'hit@1':>8}{'hit@3':>8}{'distractor first':>18}{'no-answer empty':>17}")
    for mode in MODES:
        rows = evaluate(retriever, queries, mode)
        hit1, hit3, total, wrong, empty, no_total = summarize(rows)
        print(f"{mode:<9}{f'{hit1}/{total}':>8}{f'{hit3}/{total}':>8}{wrong:>18}{f'{empty}/{no_total}':>17}")
        if "-v" in sys.argv:
            for q, rank, _ in rows:
                if q["expected"] is not None and rank != 1:
                    print(f"   {q['id']} ({q['type']}): rank {rank}")


if __name__ == "__main__":
    main()