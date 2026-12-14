# Retrieval results

Gold queries: 50 (see `knowledge/gold_queries.yaml`).
Embedder: `sentence-transformers/all-MiniLM-L6-v2`.
Rebuild with `python3 experiments/eval_retrieval.py --markdown` (add `--offline` for the hashing embedder).

## Overall

| mode | hit@1 | hit@3 | MRR | distractor first | ineligible in top 3 | no-answer empty |
|---|---|---|---|---|---|---|
| lexical | 29/46 | 39/46 | 0.750 | 1 | 0 | 3/4 |
| dense | 37/46 | 41/46 | 0.858 | 0 | 0 | 3/4 |
| hybrid | 31/46 | 44/46 | 0.810 | 0 | 0 | 3/4 |

## Holdout queries

18 queries written before the no-answer cutoff was applied (see `knowledge/holdout_queries.yaml`).

| mode | hit@1 | hit@3 | MRR | distractor first | ineligible in top 3 | no-answer empty |
|---|---|---|---|---|---|---|
| lexical | 1/8 | 5/8 | 0.358 | 0 | 0 | 8/10 |
| dense | 2/8 | 4/8 | 0.406 | 0 | 0 | 8/10 |
| hybrid | 2/8 | 6/8 | 0.500 | 0 | 0 | 8/10 |

## By query type

| query type | queries | lexical hit@1 / hit@3 | dense hit@1 / hit@3 | hybrid hit@1 / hit@3 |
|---|---|---|---|---|
| conflict | 9 | 2/9 / 4/9 | 5/9 / 7/9 | 5/9 / 8/9 |
| direct | 22 | 18/22 / 22/22 | 17/22 / 19/22 | 16/22 / 21/22 |
| glossary | 5 | 4/5 / 5/5 | 5/5 / 5/5 | 5/5 / 5/5 |
| no_answer | 4 | empty 3/4 | empty 3/4 | empty 3/4 |
| superseded | 8 | 3/8 / 6/8 | 8/8 / 8/8 | 3/8 / 8/8 |
| tenant | 2 | 2/2 / 2/2 | 2/2 / 2/2 | 2/2 / 2/2 |

## Queries where the correct section was not ranked first

- lexical: q04 (rank 2), q05 (rank 3), q11 (rank none), q12 (rank 4), q13 (rank none), q16 (rank 4), q29 (rank 2), q33 (rank 3), q36 (rank 3), q37 (rank 3), q38 (rank 2), q39 (rank 2), q40 (rank 5), q41 (rank 5), q42 (rank 2), q43 (rank 4), q44 (rank 2)
- dense: q03 (rank none), q06 (rank 2), q13 (rank 4), q14 (rank 2), q23 (rank none), q24 (rank none), q29 (rank 2), q41 (rank 2), q42 (rank 5)
- hybrid: q03 (rank 4), q05 (rank 2), q06 (rank 2), q11 (rank 3), q12 (rank 2), q13 (rank none), q16 (rank 3), q24 (rank 2), q29 (rank 2), q33 (rank 2), q36 (rank 2), q37 (rank 2), q38 (rank 2), q41 (rank 3), q42 (rank 2)
