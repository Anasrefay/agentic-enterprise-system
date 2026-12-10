# Knowledge decisions

Numbers below come from `experiments/retrieval_results.md` (50 gold queries, hashing embedder, offline).

## 1. Search engine: custom BM25 and numpy, not Qdrant or Docling
The corpus is 15 markdown files with 90 sections. Scoring every section in memory is exact and fast at this size. Qdrant would add a service to run and a dependency for every teammate without improving results. Docling is for PDFs, and the corpus has none. The parser splits on numbered headings, so every chunk is one policy section with its own evidence ID.
Revisit if the corpus grows to thousands of sections or if scanned PDFs are added.

## 2. Embedder
`sentence-transformers/all-MiniLM-L6-v2` is the default. If it cannot load, `dense.py` falls back to a hashing embedder and prints a warning. The results file names the embedder used. All numbers in this repo so far were measured with the hashing embedder. Measure with MiniLM on a machine that has it before comparing modes for the final report:

```
python3 experiments/eval_retrieval.py -v
```

## 3. Modes
`retrieve()` defaults to `mode="lexical"`. Callers who want hybrid must pass `mode="hybrid"`. Hybrid uses reciprocal rank fusion with k=60.

| mode | hit@1 | hit@3 | MRR |
|---|---|---|---|
| lexical | 29/46 | 39/46 | 0.750 |
| dense | 32/46 | 41/46 | 0.793 |
| hybrid | 30/46 | 43/46 | 0.783 |

Hybrid has the best hit@3, so it is the better choice when the caller reads three results. The difference in hit@1 between modes is small on 46 queries and should not be treated as a ranking.

## 4. Reranker: not added
A reranker is added only if it improves validation results enough to pay for its cost. It has not been measured, because the cross-encoder was not available where these results were produced. The gap it would have to close is hit@1 (30 of 46 for hybrid) while hit@3 is already 43 of 46. Run the same evaluation with a cross-encoder on top of hybrid and keep it only if hit@1 rises clearly without a drop in the other columns.

## 5. Known weak spots
- Conflict queries are the weakest group (hybrid hit@1: 2 of 9). Official text and wrong summary text use similar words, so wording alone does not separate them.
- `customer-returns-guide:1.0:5` ranks first for q43 in lexical mode. The summary weight of 0.3 in `retrieve.py` is not enough there. `test_summary_documents_are_ranked_first_only_on_known_queries` lists q43 as the only allowed case, so a new case fails the test.
- No-answer queries return results instead of an empty list (lexical 1 of 4 empty, dense and hybrid 0 of 4). The contract promises an empty list. Fix with a minimum score or a rule that a result must match the query terms in its title or text. Not done yet.
- Searching with a tool's error message is unreliable now that the corpus has an exchange policy. "No returnable items remaining." finds exchange-policy sections before refund-policy section 2. The reason-code table in `reason_codes.py` is the supported way to find the section for a rejection.

## 6. Which version is current
For each document and tenant, the version with the latest `effective_from` among those active on `as_of` wins. Open with M1 (contract section 11, item 8).

## 7. Tenants
A request sees its own tenant and `default`. The corpus has one tenant document (`pickup_policy_t1.md`, tenant T1). Queries q47 and q48 use it, and q49 checks that the default tenant does not see it. What tenant means for M4's data is still open.

## 8. Numbers in documents
Documents added in this sprint describe rules without new numeric limits. Numbers that code enforces stay in `business_rules` (M4) and in the refund policy, so each number has one place.

## 9. Test floors
`test_retrieve.py` and `test_lexical.py` check minimum hit counts. They were raised from the 18-query values to values just below the 46-query measurements. When the corpus or queries change, re-measure and update them.
