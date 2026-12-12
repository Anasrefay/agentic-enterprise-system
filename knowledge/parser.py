import re
from pathlib import Path

import yaml

from knowledge.evidence import DEFAULT_TENANT_ID, Evidence

CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
SECTION = re.compile(r"^## (\d+)\.[ \t]*(.+)$", re.M)


def parse_document(path) -> list[Evidence]:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    front = FRONT_MATTER.match(text)
    if front is None:
        raise ValueError(f"{path.name}: front matter is missing")
    meta = yaml.safe_load(front.group(1))
    body = text[front.end():]
    headings = list(SECTION.finditer(body))
    if not headings:
        raise ValueError(f"{path.name}: no numbered sections found")
    numbers = [heading.group(1) for heading in headings]
    if len(set(numbers)) != len(numbers):
        raise ValueError(f"{path.name}: duplicate section numbers")
    version = str(meta["version"])
    items = []
    for i, heading in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
        section_id = heading.group(1)
        items.append(
            Evidence(
                evidence_id=f"{meta['doc_id']}:{version}:{section_id}",
                tenant_id=meta.get("tenant_id") or DEFAULT_TENANT_ID,
                doc_id=meta["doc_id"],
                section_id=section_id,
                text=body[heading.end():end].strip(),
                source=path.name,
                authority=meta["authority"],
                version=version,
                effective_from=meta["effective_from"],
                effective_to=meta.get("effective_to"),
                metadata={
                    "title": heading.group(2).strip(),
                    "doc_title": meta["title"],
                    "coverage": meta.get("coverage", {}).get(section_id, []),
                },

            )
        )
    return items


def load_corpus(directory=CORPUS_DIR) -> list[Evidence]:
    items = []
    for path in sorted(Path(directory).glob("*.md")):
        items.extend(parse_document(path))
    ids = [item.evidence_id for item in items]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate evidence ids in corpus")
    return items