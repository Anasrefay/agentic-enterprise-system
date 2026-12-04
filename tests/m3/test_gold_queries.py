"""Tests for knowledge/gold_queries.yaml and the corpus it points to (Member 3)."""

import re
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
import yaml

from knowledge.evidence import Authority

KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "knowledge"
CORPUS_DIR = KNOWLEDGE_DIR / "corpus"
GOLD_FILE = KNOWLEDGE_DIR / "gold_queries.yaml"
QUERY_TYPES = {"direct", "superseded", "conflict", "glossary", "no_answer"}


def _meta(text: str, name: str) -> str:
    match = re.search(rf"^{name}:[ \t]*(.*)$", text, re.M)
    assert match, f"metadata field '{name}' is missing"
    return match.group(1).strip().strip('"')


def _load_corpus() -> dict:
    docs = {}
    for path in sorted(CORPUS_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        end_raw = _meta(text, "effective_to")
        docs[(_meta(text, "doc_id"), _meta(text, "version"))] = {
            "path": path.name,
            "authority": _meta(text, "authority"),
            "start": date.fromisoformat(_meta(text, "effective_from")),
            "end": date.fromisoformat(end_raw) if end_raw else None,
            "sections": re.findall(r"^## (\d+)\.", text, re.M),
        }
    return docs


DOCS = _load_corpus()
SECTIONS = {
    (doc_id, version, n)
    for (doc_id, version), doc in DOCS.items()
    for n in doc["sections"]
}
QUERIES = yaml.safe_load(GOLD_FILE.read_text(encoding="utf-8"))["queries"]
QUERY_IDS = [q["id"] for q in QUERIES]
DOC_KEYS = sorted(DOCS)
DOC_IDS = [f"{doc_id}-v{version}" for doc_id, version in DOC_KEYS]


def _key(section: dict) -> tuple:
    return (section["doc_id"], section["version"], section["section_id"])


def _active_on(doc_id: str, version: str, day: date) -> bool:
    doc = DOCS[(doc_id, version)]
    return doc["start"] <= day and (doc["end"] is None or day <= doc["end"])


def test_all_corpus_files_are_loaded():
    # Two files with the same doc_id and version would overwrite each other.
    assert len(DOCS) == len(list(CORPUS_DIR.glob("*.md")))


@pytest.mark.parametrize("key", DOC_KEYS, ids=DOC_IDS)
def test_corpus_document_metadata(key):
    doc = DOCS[key]
    Authority(doc["authority"])  # raises ValueError for an unknown authority
    assert doc["end"] is None or doc["end"] >= doc["start"]
    assert doc["sections"], f"{doc['path']} has no '## N.' sections"
    expected_numbers = [str(i) for i in range(1, len(doc["sections"]) + 1)]
    assert doc["sections"] == expected_numbers


def test_gold_file_has_at_least_20_queries():
    assert len(QUERIES) >= 20


def test_query_ids_are_unique():
    assert len(QUERY_IDS) == len(set(QUERY_IDS))


def test_every_query_type_is_known_and_used():
    assert set(Counter(q["type"] for q in QUERIES)) == QUERY_TYPES


@pytest.mark.parametrize("q", QUERIES, ids=QUERY_IDS)
def test_expected_sections_exist_and_are_active(q):
    if q["expected"] is None:
        return
    for section in [q["expected"], *q.get("also_acceptable", [])]:
        assert _key(section) in SECTIONS, f"{q['id']}: {_key(section)} not in corpus"
        assert _active_on(section["doc_id"], section["version"], q["as_of"]), (
            f"{q['id']}: {_key(section)} is not active on {q['as_of']}"
        )


@pytest.mark.parametrize("q", QUERIES, ids=QUERY_IDS)
def test_no_answer_matches_expected(q):
    assert (q["expected"] is None) == (q["type"] == "no_answer")


@pytest.mark.parametrize("q", QUERIES, ids=QUERY_IDS)
def test_distractors_are_valid(q):
    distractors = q.get("distractors", [])
    acceptable = {
        _key(s) for s in [q["expected"], *q.get("also_acceptable", [])] if s
    }
    for section in distractors:
        assert _key(section) in SECTIONS, f"{q['id']}: distractor {_key(section)} missing"
        assert _key(section) not in acceptable, f"{q['id']}: distractor is also correct"
    if q["type"] == "conflict":
        assert distractors, f"{q['id']}: a conflict query needs at least one distractor"