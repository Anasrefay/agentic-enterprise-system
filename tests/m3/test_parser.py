import re
from datetime import date

import pytest
import yaml

from knowledge.evidence import Authority, Evidence
from knowledge.parser import CORPUS_DIR, load_corpus, parse_document

GOLD_FILE = CORPUS_DIR.parent / "gold_queries.yaml"

DOC = """---
doc_id: sample-doc
title: Sample
version: "1.0"
authority: guideline
effective_from: 2026-01-01
effective_to:
---

# Sample

Intro text.

## 1. First
Body one.

## 2. Second
Body two.
"""


def write(directory, name, content):
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def test_record_count_matches_sections_in_files():
    expected = sum(
        len(re.findall(r"^## \d+\.", path.read_text(encoding="utf-8"), re.M))
        for path in CORPUS_DIR.glob("*.md")
    )
    assert len(load_corpus()) == expected


def test_evidence_ids_are_unique():
    ids = [item.evidence_id for item in load_corpus()]
    assert len(ids) == len(set(ids))


def test_evidence_id_format():
    for item in load_corpus():
        assert item.evidence_id == f"{item.doc_id}:{item.version}:{item.section_id}"


def test_all_records_are_evidence():
    assert all(isinstance(item, Evidence) for item in load_corpus())


def test_section_text_has_no_heading():
    for item in load_corpus():
        assert not re.search(r"^## ", item.text, re.M)


def test_refund_policy_v2_return_window_section():
    item = {e.evidence_id: e for e in load_corpus()}["refund-policy:2.0:3"]
    assert item.authority is Authority.OFFICIAL
    assert item.tenant_id == "default"
    assert item.source == "refund_policy_v2.md"
    assert item.effective_from == date(2026, 1, 1)
    assert item.effective_to is None
    assert item.metadata["title"] == "Return window"
    assert "return_window_days" in item.text


def test_superseded_policy_has_end_date():
    item = {e.evidence_id: e for e in load_corpus()}["refund-policy:1.0:3"]
    assert item.version == "1.0"
    assert item.effective_to == date(2025, 12, 31)


def test_faq_authority_is_summary():
    item = {e.evidence_id: e for e in load_corpus()}["faq-summary:1.0:1"]
    assert item.authority is Authority.SUMMARY


def test_gold_query_sections_exist():
    ids = {item.evidence_id for item in load_corpus()}
    queries = yaml.safe_load(GOLD_FILE.read_text(encoding="utf-8"))["queries"]
    for q in queries:
        sections = [q["expected"], *q.get("also_acceptable", []), *q.get("distractors", [])]
        for s in sections:
            if s:
                assert f"{s['doc_id']}:{s['version']}:{s['section_id']}" in ids


def test_missing_front_matter_raises(tmp_path):
    path = write(tmp_path, "a.md", "## 1. First\nBody.\n")
    with pytest.raises(ValueError):
        parse_document(path)


def test_no_sections_raises(tmp_path):
    path = write(tmp_path, "a.md", DOC.split("## 1.")[0])
    with pytest.raises(ValueError):
        parse_document(path)


def test_duplicate_section_numbers_raise(tmp_path):
    path = write(tmp_path, "a.md", DOC.replace("## 2. Second", "## 1. Second"))
    with pytest.raises(ValueError):
        parse_document(path)


def test_default_tenant_when_missing(tmp_path):
    items = parse_document(write(tmp_path, "a.md", DOC))
    assert all(item.tenant_id == "default" for item in items)


def test_text_before_first_heading_is_ignored(tmp_path):
    items = parse_document(write(tmp_path, "a.md", DOC))
    assert all("Intro" not in item.text for item in items)


def test_section_titles_and_text(tmp_path):
    items = parse_document(write(tmp_path, "a.md", DOC))
    assert [item.evidence_id for item in items] == ["sample-doc:1.0:1", "sample-doc:1.0:2"]
    assert [item.metadata["title"] for item in items] == ["First", "Second"]
    assert [item.text for item in items] == ["Body one.", "Body two."]
    assert all(item.source == "a.md" for item in items)


def test_duplicate_ids_across_files_raise(tmp_path):
    write(tmp_path, "a.md", DOC)
    write(tmp_path, "b.md", DOC)
    with pytest.raises(ValueError):
        load_corpus(tmp_path)