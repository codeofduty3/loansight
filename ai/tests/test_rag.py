"""Guidance index build (issue A4): guides from corpus.yaml, rag/{corpus_version}/, content-hash cache."""

from __future__ import annotations

import json

import httpx
import numpy as np
import pandas as pd
import pytest
import yaml

from loansight_ai.config import Settings
from loansight_ai.rag import ingest as ingest_module
from loansight_ai.rag.index import GuidanceIndex
from loansight_ai.rag.ingest import chunk_words, ingest, parse_glossary, rag_refresh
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
    assert (first["changed"], first["embedded"], first["reused"]) == (True, first["chunks"], 0)
    assert (second["changed"], second["embedded"], second["reused"]) == (False, 0, first["chunks"])
    assert second["corpus_version"] == first["corpus_version"]
    pointer = json.loads((tmp_path / "rag" / "current.json").read_text())
    assert pointer == {k: v for k, v in first.items() if k not in ("changed", "embedded", "reused")}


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
    assert (second["embedded"], second["reused"]) == (1, first["chunks"] - 1)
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


class FakeSite:
    """Stands in for the guide sites: serves PAGES by section ID and counts downloads."""

    def __init__(self, pages: dict[str, str]):
        self.pages = dict(pages)
        self.fail: set[str] = set()
        self.downloads = 0

    def get(self, url, **kwargs):
        self.downloads += 1
        sid = url.rstrip("/").split("/")[-2].upper()
        req = httpx.Request("GET", url)
        if sid in self.fail:
            return httpx.Response(503, request=req)
        return httpx.Response(200, text=self.pages[sid], request=req)


@pytest.fixture
def site(monkeypatch):
    fake = FakeSite(PAGES)
    monkeypatch.setattr(ingest_module.httpx, "get", fake.get)
    monkeypatch.setattr(ingest_module.time, "sleep", lambda s: None)
    return fake


def refresh(tmp_path, corpus, embedder) -> dict:
    settings = Settings(rag_dir=tmp_path / "rag", embedding_model="hash")
    return rag_refresh(settings, embedder, corpus_file=corpus)


def test_rag_refresh_downloads_every_page_and_reembeds_nothing_when_unchanged(tmp_path, corpus, site):
    emb = CountingEmbedder()
    first = refresh(tmp_path, corpus, emb)
    second = refresh(tmp_path, corpus, emb)
    assert site.downloads == 2 * len(PAGES)  # each run reads the sites again, not the cached pages
    assert first["changed"] is True
    assert (second["changed"], second["embedded"]) == (False, 0)
    assert emb.embedded == [first["chunks"]]
    json.dumps([first, second])  # the DAG can pass the summary on


def test_rag_refresh_picks_up_a_changed_page(tmp_path, corpus, site):
    emb = CountingEmbedder()
    first = refresh(tmp_path, corpus, emb)
    site.pages["D2-3.2-02"] = page(
        "D2-3.2-02", "Repayment Plan", {"Overview of the plan": words("plan", 100)}
    )
    second = refresh(tmp_path, corpus, emb)
    assert second["changed"] is True
    assert second["corpus_version"] != first["corpus_version"]
    assert (second["embedded"], second["reused"]) == (1, first["chunks"] - 1)
    assert GuidanceIndex.load(tmp_path / "rag", HashEmbedder()).corpus_version == second["corpus_version"]


def test_rag_refresh_keeps_the_index_when_a_page_cannot_be_fetched(tmp_path, corpus, site):
    first = refresh(tmp_path, corpus, CountingEmbedder())
    site.fail.add("D2-3.2-01")
    with pytest.raises(RuntimeError, match="could not fetch"):
        refresh(tmp_path, corpus, CountingEmbedder())
    assert (
        json.loads((tmp_path / "rag" / "current.json").read_text())["corpus_version"]
        == first["corpus_version"]
    )


# ------------------------------------------------------------------------------ glossary (PDF)
HEADER = (
    "Single-Family Loan Performance Dataset and Credit Risk Transfer - Glossary and File Layout\n"
    "Field\nPosition Field Name Description Enumerations\nType Max Length"
)


def row(pos: str, name: str, desc: str) -> str:
    """One line of the column layout: position, Field Name cell, Description cell."""
    return f"{'':6}{pos:<4}{name:<28}{desc}"


# What pypdf returns for a two-page glossary: (reading order, column layout) per page. Field 2's name cell
# wraps below its number and its enumeration "3 = ..." must not start field 3; field 3's number stands alone
# in reading order and its name wraps above. Each page ends with the footer that carries the edition date.
GLOSSARY_PAGES = [
    (
        f"{HEADER}\n1 Loan Identifier A unique identifier for the mortgage loan. √ √ √ ALPHA-NUMERIC X(12)\n"
        "2 Current Loan Delinquency Status The number of months the obligor is delinquent.\n00 = Current\n"
        "3 = Three months √ √ √ ALPHA-NUMERIC X(2)\n© 2026 Fannie Mae Page 1 of 2 11/9/2026",
        "\n".join(
            [
                row("1", "Loan Identifier", "A unique identifier for the mortgage loan."),
                row("2", "Current Loan Delinquency", "The number of months the obligor is delinquent."),
                row("", "Status", "3 = Three months"),
            ]
        ),
    ),
    (
        f"{HEADER}\n3\nMetropolitan Statistical Area\n(MSA)\nThe numeric MSA code for the property. "
        "√ √ √ ALPHA-NUMERIC X(5) © 2026 Fannie Mae Page 2 of 2 11/9/2026",
        "\n".join(
            [
                row("", "Metropolitan Statistical", "The numeric MSA code"),
                row("3", "Area (MSA)", "for the property."),
            ]
        ),
    ),
]
GLOSSARY = {
    "doc": "Loan Performance Glossary",
    "id": "GLOSSARY",
    "url": "https://glossary.example/display",
    "file": "glossary.pdf",
    "topics": {2: ["delinquency"]},
}


def test_glossary_splits_into_one_entry_per_field():
    date, fields = parse_glossary(GLOSSARY_PAGES)
    assert date == "11/09/2026"
    assert fields == [
        (
            1,
            1,
            "Loan Identifier",
            "Loan Identifier A unique identifier for the mortgage loan. ALPHA-NUMERIC X(12)",
        ),
        (
            2,
            1,
            "Current Loan Delinquency Status",
            "Current Loan Delinquency Status The number of months the obligor is delinquent. 00 = Current "
            "3 = Three months ALPHA-NUMERIC X(2)",
        ),
        (
            3,
            2,
            "Metropolitan Statistical Area (MSA)",
            "Metropolitan Statistical Area (MSA) The numeric MSA code for the property. ALPHA-NUMERIC X(5)",
        ),
    ]
    # Without the column layout, the name is the text before the description starts.
    _, fields = parse_glossary([(plain, "") for plain, _ in GLOSSARY_PAGES])
    assert [f[2] for f in fields] == [
        "Loan Identifier",
        "Current Loan Delinquency Status",
        "Metropolitan Statistical Area (MSA)",
    ]


def test_glossary_is_indexed_by_field_and_cited_by_page(tmp_path, corpus, monkeypatch):
    c = yaml.safe_load(corpus.read_text())
    c["sources"].append(GLOSSARY)
    corpus.write_text(yaml.safe_dump(c))
    (tmp_path / "rag" / "raw" / "glossary.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(ingest_module, "read_pdf_pages", lambda path: GLOSSARY_PAGES)
    emb = CountingEmbedder()
    first = run(tmp_path, corpus, emb)
    chunks = pd.read_parquet(tmp_path / "rag" / first["corpus_version"] / "chunks.parquet")
    g = chunks[chunks.doc == "Loan Performance Glossary"].set_index("chunk_id")
    assert list(g.index) == ["GLOSSARY-1#0", "GLOSSARY-2#0", "GLOSSARY-3#0"]
    assert list(g.section_id) == ["Field 1", "Field 2", "Field 3"]
    assert g.title["GLOSSARY-2#0"] == "Current Loan Delinquency Status"
    assert g.url["GLOSSARY-3#0"] == "https://glossary.example/display#page=2"
    assert list(g.page) == [1, 1, 2]
    assert chunks[chunks.doc != "Loan Performance Glossary"].page.isna().all()
    assert [list(t) for t in g.topics] == [[], ["delinquency"], []]
    assert set(g.effective_date) == {"11/09/2026"}
    assert g.text["GLOSSARY-1#0"].startswith("Loan Performance Glossary field 1: Loan Identifier")

    hits = GuidanceIndex.load(tmp_path / "rag", HashEmbedder()).search(
        "months delinquent", topics=["delinquency"]
    )
    assert [(h.section_id, h.page) for h in hits] == [("Field 2", 1)]
    second = run(tmp_path, corpus, emb)
    assert (second["changed"], second["embedded"]) == (False, 0)

    # A new edition moves every field one page on without changing its text: a new version with the new
    # pages, and no passage embedded again.
    monkeypatch.setattr(ingest_module, "read_pdf_pages", lambda path: [("", ""), *GLOSSARY_PAGES])
    third = run(tmp_path, corpus, emb)
    assert (third["changed"], third["embedded"]) == (True, 0)
    moved = pd.read_parquet(tmp_path / "rag" / third["corpus_version"] / "chunks.parquet")
    assert list(moved[moved.doc == "Loan Performance Glossary"].page) == [2, 2, 3]


def test_missing_glossary_file_stops_the_build(tmp_path, corpus):
    c = yaml.safe_load(corpus.read_text())
    c["sources"].append(GLOSSARY)
    corpus.write_text(yaml.safe_dump(c))
    with pytest.raises(FileNotFoundError, match="save the PDF there"):
        run(tmp_path, corpus, CountingEmbedder())
    assert not (tmp_path / "rag" / "current.json").exists()


def test_title_parses_ids_with_a_hyphen_after_the_letter():
    # Servicing Guide Part B and C titles start "B-8.1-01," (no digit after the first letter).
    from loansight_ai.rag.ingest import TITLE_RE

    for raw, id_, title, date in [
        (
            "B-8.1-01,  Conventional Mortgage Insurance Servicer Responsibilities (11/17/2021)",
            "B-8.1-01",
            "Conventional Mortgage Insurance Servicer Responsibilities",
            "11/17/2021",
        ),
        (
            "C-2.1-02, Notifying the Borrower Regarding Interest Rate (08/13/2025)",
            "C-2.1-02",
            "Notifying the Borrower Regarding Interest Rate",
            "08/13/2025",
        ),
        (
            "D2-2-03, Sending a Payment Reminder Notice (08/13/2025)",
            "D2-2-03",
            "Sending a Payment Reminder Notice",
            "08/13/2025",
        ),
    ]:
        m = TITLE_RE.match(raw)
        assert m
        assert m.group("id") == id_
        assert m.group("title") == title
        assert m.group("date") == date
