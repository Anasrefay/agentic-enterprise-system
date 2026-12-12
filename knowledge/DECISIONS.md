# Knowledge decisions

The gold-query set contains 50 queries: 46 answerable queries and 4 no-answer queries. This document records both the earlier hashing evaluation and the MiniLM evaluation run on 2026-12-12. The MiniLM results below were printed by `python3 experiments/eval_retrieval.py -v`; that run did not use `--markdown`, so it did not overwrite `experiments/retrieval_results.md`.

## 1. Search engine: custom BM25 and numpy, not Qdrant or Docling
The corpus is 15 markdown files with 90 sections. Scoring every section in memory is exact and fast at this size. Qdrant would add a service to run and a dependency for every teammate without improving results. Docling is for PDFs, and the corpus has none. The parser splits on numbered headings, so every chunk is one policy section with its own evidence ID.
Revisit if the corpus grows to thousands of sections or if scanned PDFs are added.

## 2. Embedder
`sentence-transformers/all-MiniLM-L6-v2` is the default. If it cannot load, `dense.py` falls back to a hashing embedder and prints a warning. The evaluation script also supports an explicit offline run with `--offline`, which uses hashing. Always record the printed `embedder:` line with the metrics so results from different embedders are not mixed.

On 2026-12-12, MiniLM loaded successfully and was evaluated with:

```
python3 experiments/eval_retrieval.py -v
```

The output confirmed `embedder: sentence-transformers/all-MiniLM-L6-v2`. The Hugging Face unauthenticated-request warning did not prevent the model from loading or the evaluation from completing. The earlier hashing results and the new MiniLM results are compared in section 3.

## 3. Modes
`retrieve()` defaults to `mode="lexical"`. Callers who want hybrid must pass `mode="hybrid"`. Hybrid uses reciprocal rank fusion with k=60.

The table separates the earlier hashing evaluation from the MiniLM evaluation. Lexical retrieval does not use embeddings, so its results stayed the same.

| embedder | mode | hit@1 | hit@3 | MRR | distractor first | ineligible in top 3 | no-answer empty |
|---|---|---:|---:|---:|---:|---:|---:|
| Hashing | lexical | 29/46 | 39/46 | 0.750 | 1 | 0 | 1/4 |
| Hashing | dense | 32/46 | 41/46 | 0.793 | 0 | 0 | 0/4 |
| Hashing | hybrid | 30/46 | 43/46 | 0.783 | 0 | 0 | 0/4 |
| MiniLM | lexical | 29/46 | 39/46 | 0.750 | 1 | 0 | 1/4 |
| MiniLM | dense | 37/46 | 41/46 | 0.858 | 0 | 0 | 0/4 |
| MiniLM | hybrid | 31/46 | 44/46 | 0.810 | 0 | 0 | 0/4 |

With MiniLM, dense hit@1 increased by 5 queries (32 to 37) and MRR increased from 0.793 to 0.858; hit@3 stayed at 41/46. Hybrid hit@1 increased by 1 query (30 to 31), hit@3 increased by 1 query (43 to 44), and MRR increased from 0.783 to 0.810. On this evaluation set, MiniLM improved dense ranking quality, while hybrid returned the correct section within the top three for the most answerable queries (44/46).

These are measured results on this gold-query set, not proof that MiniLM will outperform hashing on every query set. Keep the embedder name alongside any future metrics.

## 4. Reranker: not added
A reranker is added only if it improves validation results enough to pay for its cost. It has not been measured. With MiniLM, hybrid currently has hit@1 of 31/46 and hit@3 of 44/46. Run the same evaluation with a cross-encoder on top of hybrid and keep it only if hit@1 rises clearly without a drop in the other columns.

## 5. Known weak spots
- Conflict queries remain difficult. In the MiniLM verbose output, several conflict queries still did not rank the expected section first (for example, hybrid q13 had no correct-section rank, while q16, q41, and q42 ranked at 3, 3, and 2). Official text and wrong summary text use similar words, so wording alone does not separate them. The current run did not print a grouped conflict hit@1 rate, so do not reuse the earlier hashing rate as a MiniLM metric.
- `customer-returns-guide:1.0:5` ranks first for q43 in lexical mode. The summary weight of 0.3 in `retrieve.py` is not enough there. `test_summary_documents_are_ranked_first_only_on_known_queries` lists q43 as the only allowed case, so a new case fails the test.
- No-answer queries still return results instead of an empty list in most cases. In the MiniLM run, lexical returned an empty list for 1/4 no-answer queries, while dense and hybrid returned an empty list for 0/4. The contract promises an empty list. Fix with a minimum score or a rule that a result must match the query terms in its title or text. Not done yet.
- Searching with a tool's error message is unreliable now that the corpus has an exchange policy. "No returnable items remaining." finds exchange-policy sections before refund-policy section 2. The reason-code table in `reason_codes.py` is the supported way to find the section for a rejection.

## 6. Which version is current
For each document and tenant, the version with the latest `effective_from` among those active on `as_of` wins. Open with M1 (contract section 11, item 8).

## 7. Tenants
A request sees its own tenant and `default`. The corpus has one tenant document (`pickup_policy_t1.md`, tenant T1). Queries q47 and q48 use it, and q49 checks that the default tenant does not see it. What tenant means for M4's data is still open.

## 8. Numbers in documents
Documents added in this sprint describe rules without new numeric limits. Numbers that code enforces stay in `business_rules` (M4) and in the refund policy, so each number has one place.

## 9. Test floors
`test_retrieve.py` and `test_lexical.py` check minimum hit counts. They were raised from the 18-query values to values just below the 46-query measurements. When the corpus or queries change, re-measure and update them.
