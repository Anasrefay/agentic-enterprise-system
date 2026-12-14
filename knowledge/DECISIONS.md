# Knowledge decisions

Numbers below come from `experiments/eval_retrieval.py` (50 gold queries and 18 holdout queries). They were measured with both embedders; the tests and `--offline` runs use the hashing embedder so they stay the same on every machine.

## 1. Search engine: custom BM25 and numpy, not Qdrant or Docling
The corpus is 15 markdown files with 90 sections. Scoring every section in memory is exact and fast at this size. Qdrant would add a service to run and a dependency for every teammate without improving results. Docling is for PDFs, and the corpus has none. The parser splits on numbered headings, so every chunk is one policy section with its own evidence ID.
Revisit if the corpus grows to thousands of sections or if scanned PDFs are added.

## 2. Embedder
`sentence-transformers/all-MiniLM-L6-v2` is the default. If it cannot load, `dense.py` falls back to a hashing embedder and prints a warning. The results file names the embedder used. Run the evaluation with MiniLM for any number that goes into the report, and with `--offline` for the deterministic numbers the tests rely on:

```
python3 experiments/eval_retrieval.py -v
python3 experiments/eval_retrieval.py --offline -v
```

## 3. Modes
`retrieve()` defaults to `mode="lexical"`. Callers who want hybrid must pass `mode="hybrid"`. Hybrid uses reciprocal rank fusion with k=60.

Gold queries (46 answerable):

| mode | MiniLM hit@1 | MiniLM hit@3 | MiniLM MRR | offline hit@1 | offline hit@3 | offline MRR |
|---|---|---|---|---|---|---|
| lexical | 29/46 | 39/46 | 0.750 | 29/46 | 39/46 | 0.750 |
| dense | 37/46 | 41/46 | 0.858 | 32/46 | 41/46 | 0.793 |
| hybrid | 31/46 | 44/46 | 0.810 | 30/46 | 43/46 | 0.783 |

Holdout queries (8 answerable):

| mode | MiniLM hit@1 | MiniLM hit@3 | MiniLM MRR | offline hit@1 | offline hit@3 | offline MRR |
|---|---|---|---|---|---|---|
| lexical | 1/8 | 5/8 | 0.358 | 1/8 | 5/8 | 0.358 |
| dense | 2/8 | 4/8 | 0.406 | 2/8 | 3/8 | 0.344 |
| hybrid | 2/8 | 6/8 | 0.500 | 2/8 | 4/8 | 0.354 |

With MiniLM, dense has the best hit@1 and MRR on the gold queries, and hybrid has the best hit@3 on both sets. Lexical is the weakest on every column, so callers should pass `mode="hybrid"` when they read several results. Changing the default mode to hybrid is a decision for M1, because it makes every default call load the embedding model. The holdout set has only 8 answerable queries, so a difference of one or two queries between modes is not a ranking.

## 4. Reranker: not added yet, now worth trying
A reranker is added only if it improves validation results enough to pay for its cost. It has not been tried. The case for trying it is the gap between hit@1 and hit@3 with MiniLM: on the gold queries hybrid is 31 of 46 against 44 of 46, and on the holdout it is 2 of 8 against 6 of 8. The right section is usually in the top three but often not first. Run a cross-encoder over the top five of hybrid and keep it only if hit@1 rises clearly on both query sets without a drop in hit@3 or the no-answer columns.

## 5. Known weak spots
- Conflict queries are the weakest group (hybrid hit@1 with the offline embedder: 2 of 9). Official text and wrong summary text use similar words, so wording alone does not separate them.
- `customer-returns-guide:1.0:5` ranks first for q43 in lexical mode. The summary weight of 0.3 in `retrieve.py` is not enough there. `test_summary_documents_are_ranked_first_only_on_known_queries` lists q43 as the only allowed case, so a new case fails the test.
- No-answer queries are now handled by the coverage gate in section 10. It removes 3 of the 4 gold no-answer queries and 8 of the 10 holdout ones. q20 ("How many days does standard delivery take?") and holdout h05 and h06 still return results, because their words ("days", "delivery", "ship", "order") really do appear in the policies. Only a semantic check can reject them.
- Searching with a tool's error message is unreliable now that the corpus has an exchange policy. "No returnable items remaining." finds exchange-policy sections before refund-policy section 2. The reason-code table in `reason_codes.py` is the supported way to find the section for a rejection.

## 6. Which version is current
For each document and tenant, the version with the latest `effective_from` among those active on `as_of` wins. Open with M1 (contract section 11, item 8).

## 7. Tenants
A request sees its own tenant and `default`. The corpus has one tenant document (`pickup_policy_t1.md`, tenant T1). Queries q47 and q48 use it, and q49 checks that the default tenant does not see it. What tenant means for M4's data is still open.

## 8. Numbers in documents
Documents added in this sprint describe rules without new numeric limits. Numbers that code enforces stay in `business_rules` (M4) and in the refund policy, so each number has one place.

## 9. Test floors
`test_retrieve.py` and `test_lexical.py` check minimum hit counts. They were raised from the 18-query values to values just below the 46-query measurements. When the corpus or queries change, re-measure and update them.

## 10. No-answer gate
`retrieve()` returns an empty list when no eligible section covers enough of the question. `knowledge/coverage.py` computes, for each eligible section, the share of the question's content words that the section contains. Each word counts by its idf weight, so rare words matter more, and a word that is in no section counts as the rarest. Words match if they are equal or one is a prefix of the other (at least 4 letters), so "statuses" matches "status". If the best section scores below `MIN_COVERAGE` (0.30), the result is empty. Ranking of queries that pass is unchanged, and `Retriever(min_coverage=0)` switches the gate off.

The cutoff was chosen by one rule on the 50 gold queries before looking at anything else: the highest round value that loses no answerable gold query (0.30). `knowledge/holdout_queries.yaml` holds 18 queries (10 no-answer, 8 answerable) written before the gate was measured. Results at each cutoff:

| cutoff | gold no-answer empty | gold answerable lost | holdout no-answer empty | holdout answerable lost |
|---|---|---|---|---|
| 0.00 (off) | 0/4 | 0/46 | 0/10 | 0/8 |
| 0.15 | 1/4 | 0/46 | 1/10 | 0/8 |
| 0.20 | 1/4 | 0/46 | 4/10 | 1/8 |
| 0.25 | 1/4 | 0/46 | 7/10 | 1/8 |
| **0.30** | **3/4** | **0/46** | **8/10** | **2/8** |
| 0.35 | 3/4 | 1/46 | 8/10 | 3/8 |
| 0.40 | 4/4 | 2/46 | 8/10 | 4/8 |

The cost is visible on the holdout: two in-scope questions worded far from the policy text (h13 "while my parcel is still on its way", h17 "who has to agree to a large discount") are rejected. A question that uses none of the policy's words cannot be told apart from an off-topic one by word overlap. A semantic embedder or reranker is the way to recover those; re-run the table above with the real embedder before changing the cutoff.

