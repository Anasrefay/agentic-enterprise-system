# Retrieval results

Gold queries: 50 (see `knowledge/gold_queries.yaml`).
Embedder: `hashing-char-ngrams`.
Rebuild with `python3 experiments/eval_retrieval.py --offline --markdown`.

## Overall

| mode | hit@1 | hit@3 | MRR | distractor first | ineligible in top 3 | no-answer empty |
|---|---|---|---|---|---|---|
| lexical | 29/46 | 39/46 | 0.750 | 1 | 0 | 3/4 |
| dense | 32/46 | 41/46 | 0.793 | 0 | 0 | 3/4 |
| hybrid | 30/46 | 43/46 | 0.783 | 0 | 0 | 3/4 |

## Holdout queries

18 queries written before the no-answer cutoff was applied (see `knowledge/holdout_queries.yaml`).

| mode | hit@1 | hit@3 | MRR | distractor first | ineligible in top 3 | no-answer empty |
|---|---|---|---|---|---|---|
| lexical | 1/8 | 5/8 | 0.358 | 0 | 0 | 8/10 |
| dense | 2/8 | 3/8 | 0.344 | 0 | 0 | 8/10 |
| hybrid | 2/8 | 4/8 | 0.354 | 0 | 0 | 8/10 |

## By query type

| query type | queries | lexical hit@1 / hit@3 | dense hit@1 / hit@3 | hybrid hit@1 / hit@3 |
|---|---|---|---|---|
| conflict | 9 | 2/9 / 4/9 | 3/9 / 7/9 | 2/9 / 7/9 |
| direct | 22 | 18/22 / 22/22 | 19/22 / 21/22 | 19/22 / 22/22 |
| glossary | 5 | 4/5 / 5/5 | 4/5 / 4/5 | 5/5 / 5/5 |
| no_answer | 4 | empty 3/4 | empty 3/4 | empty 3/4 |
| superseded | 8 | 3/8 / 6/8 | 4/8 / 7/8 | 2/8 / 7/8 |
| tenant | 2 | 2/2 / 2/2 | 2/2 / 2/2 | 2/2 / 2/2 |

## Queries where the correct section was not ranked first

- lexical: q04 (rank 2), q05 (rank 3), q11 (rank none), q12 (rank 4), q13 (rank none), q16 (rank 4), q29 (rank 2), q33 (rank 3), q36 (rank 3), q37 (rank 3), q38 (rank 2), q39 (rank 2), q40 (rank 5), q41 (rank 5), q42 (rank 2), q43 (rank 4), q44 (rank 2)
- dense: q01 (rank 2), q04 (rank 2), q09 (rank none), q11 (rank 3), q12 (rank 3), q13 (rank none), q16 (rank 2), q18 (rank 4), q23 (rank 4), q38 (rank 2), q39 (rank 3), q40 (rank 2), q41 (rank 2), q42 (rank none)
- hybrid: q04 (rank 2), q05 (rank 2), q09 (rank 2), q11 (rank 5), q12 (rank 3), q13 (rank none), q16 (rank 3), q29 (rank 2), q36 (rank 2), q37 (rank 2), q38 (rank 2), q39 (rank 2), q40 (rank 3), q41 (rank 3), q42 (rank none), q43 (rank 2)
