"""Guidance index build (issue A4): guides from corpus.yaml, rag/{corpus_version}/, content-hash cache."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
import yaml

from loansight_ai.rag.index import GuidanceIndex
from loansight_ai.rag.ingest import chunk_words, ingest
from tests.fakes import HashEmbedder

CORPUS = {
    "sources": [
        {
            "doc": "Selling Guide",
            "base_url": "https://selling-guide.example",
            "sections": [{"id": "B3-6-02", "path": "/sel/b3-6-02/dti", "topics": ["dti"]}],
        },
        {
            "doc": "Servicing Guide",
            "base_url": "https://servicing-guide.example",
            "sections": [
                {
                    "id": "D2-3.2-01",
                    "path": "/svc/d2-3.2-01/forbearance",
                    "topics": ["forbearance", "workout"],
                },
                {"id": "D2-3.2-02", "path": "/svc/d2-3.2-02/repayment", "topics": ["workout"]},
            ],
        },
    ]
}


def page(section_id: str, title: str, parts: dict[str, str]) -> str:
    body = "".join(f"<h2>{h}</h2><p>{t}</p>" for h, t in parts.items())
    return f'<html><h1>{section_id}, {title} (04/08/2026)</h1><div id="topic_content">{body}</div></html>'


def words(prefix: str, n: int) -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


PAGES = {
    "B3-6-02": page("B3-6-02", "Debt-to-Income Ratios", {"Maximum DTI": words("dti", 300)}),
    "D2-3.2-01": page(
        "D2-3.2-01",
        "Forbearance Plan",
        {"Eligibility": words("elig", 150), "Terms": words("terms", 150)},
    ),
    "D2-3.2-02": page("D2-3.2-02", "Repayment Plan", {"Overview of the plan": words("repay", 100)}),
}


class CountingEmbedder(HashEmbedder):
    """Records how many passages each run embeds."""

    def __init__(self):
        self.embedded: list[int] = []

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        self.embedded.append(len(texts))
        return super().embed_passages(texts)


@pytest.fixture
def corpus(tmp_path):
    """A corpus.yaml over two guides, with each page already in the HTML cache (no network)."""
    f = tmp_path / "corpus.yaml"
    f.write_text(yaml.safe_dump(CORPUS))
    raw = tmp_path / "rag" / "raw"
    raw.mkdir(parents=True)
    for sid, html in PAGES.items():
        (raw / f"{sid}.html").write_text(html)
    return f


def run(tmp_path, corpus, embedder) -> dict:
    return ingest(tmp_path / "rag", embedder, "hash", corpus_file=corpus)


def test_chunks_are_220_words_with_40_overlap():
    pieces = chunk_words(words("w", 500))
    assert [len(p.split()) for p in pieces] == [220, 220, 140]
    assert pieces[0].split()[-40:] == pieces[1].split()[:40]
    assert chunk_words(words("w", 220)) == [words("w", 220)]
    assert chunk_words("") == []


def test_index_holds_both_guides_in_a_folder_named_for_its_version(tmp_path, corpus):
    ptr = run(tmp_path, corpus, CountingEmbedder())
    assert ptr["dir"] == ptr["corpus_version"]
    assert ptr["sections"] == 3
    d = tmp_path / "rag" / ptr["corpus_version"]
    chunks = pd.read_parquet(d / "chunks.parquet")
    assert np.load(d / "embeddings.npy").shape[0] == len(chunks) == ptr["chunks"]
    by_section = chunks.drop_duplicates("section_id").set_index("section_id")
    assert by_section.doc.to_dict() == {
        "B3-6-02": "Selling Guide",
        "D2-3.2-01": "Servicing Guide",
        "D2-3.2-02": "Servicing Guide",
    }
    assert by_section.url["D2-3.2-01"] == "https://servicing-guide.example/svc/d2-3.2-01/forbearance"
    assert list(by_section.topics["D2-3.2-01"]) == ["forbearance", "workout"]
    assert by_section.effective_date["D2-3.2-01"] == "04/08/2026"

    hits = GuidanceIndex.load(tmp_path / "rag", HashEmbedder()).search(
        "forbearance terms", topics=["forbearance"]
    )
    assert {h.doc for h in hits} == {"Servicing Guide"}


def test_second_run_with_no_source_changes_reembeds_nothing(tmp_path, corpus):
    """The issue's Done-when test."""
    emb = CountingEmbedder()
    first = run(tmp_path, corpus, emb)
    assert emb.embedded == [first["chunks"]]
    second = run(tmp_path, corpus, emb)
    assert emb.embedded == [first["chunks"]]  # no embedding call at all
    assert second == first
    assert json.loads((tmp_path / "rag" / "current.json").read_text()) == first


def test_only_changed_passages_are_reembedded(tmp_path, corpus):
    emb = CountingEmbedder()
    first = run(tmp_path, corpus, emb)
    # One subsection of one page changes; the other pages and subsections keep their text.
    changed = page(
        "D2-3.2-01", "Forbearance Plan", {"Eligibility": words("elig", 150), "Terms": words("new", 150)}
    )
    (tmp_path / "rag" / "raw" / "D2-3.2-01.html").write_text(changed)
    second = run(tmp_path, corpus, emb)

    assert second["corpus_version"] != first["corpus_version"]
    assert emb.embedded == [first["chunks"], 1]  # only the "Terms" passage
    assert (tmp_path / "rag" / first["corpus_version"]).is_dir()  # the old version stays until cleaned up
    new = GuidanceIndex.load(tmp_path / "rag", HashEmbedder())
    assert new.corpus_version == second["corpus_version"]
    assert new.chunks.text.str.contains("new0").any()
    assert not new.chunks.text.str.contains("terms0").any()


def test_section_ids_must_be_unique_across_guides(tmp_path, corpus):
    dup = yaml.safe_load(corpus.read_text())
    dup["sources"][1]["sections"][0]["id"] = "B3-6-02"
    corpus.write_text(yaml.safe_dump(dup))
    with pytest.raises(ValueError, match="unique"):
        run(tmp_path, corpus, CountingEmbedder())
