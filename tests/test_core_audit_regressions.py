"""Regression cases for reference identity, provider failures and storage lifetimes."""

import asyncio
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from academic_guardrail.core import cache
from academic_guardrail.core.claim_checks.text import sentence_units
from academic_guardrail.core.exceptions import ProviderError
from academic_guardrail.core.models import Citation, ParsedDocument
from academic_guardrail.core.parser import DocumentParser
from academic_guardrail.core.ref_store import LocalRefStore
from academic_guardrail.core.result_formatter import citation_from_text
from academic_guardrail.core.review_store import ReviewStore
from academic_guardrail.core.service import AuditService
from academic_guardrail.providers.chinese_academic import ChineseAcademicProvider
from academic_guardrail.providers.http_client import AcademicHttpClient
from academic_guardrail.providers.retraction_db import OfflineRetractionDB


def test_single_reference_distinguishes_a_numbered_title_from_a_complete_doi_url():
    title = "10. Seasonal trends in coastal water"
    assert citation_from_text(title).title == title and citation_from_text(title).doi is None
    url = "https://doi.org/10.1000%2FSAMPLE%2B1?source=catalog#entry"
    assert citation_from_text(url).doi == "10.1000/sample+1"


@pytest.mark.parametrize("split", [False, True])
def test_sentence_splitting_preserves_abbreviations_punctuation_and_exact_offsets(split):
    text = "  Dr. Bell compares 2.5 vs. 3.0. Prof. Li cited Mrs. Davis; she agrees.\n\n例如！\nDrift. End."
    middle = ["Prof. Li cited Mrs. Davis;", "she agrees."] if split else ["Prof. Li cited Mrs. Davis; she agrees."]
    expected = ["Dr. Bell compares 2.5 vs. 3.0.", *middle, "例如！", "Drift.", "End."]
    units = sentence_units(text, split_semicolons=split)
    assert [(u.text, u.start, u.end) for u in units] == [(s, text.index(s), text.index(s) + len(s)) for s in expected]


@pytest.mark.asyncio
@pytest.mark.parametrize(("entry", "status"), [
    ("Smith. Seasonal migration of Arctic birds. 2024. DOI: 10.1038/nature12968.", "AMBIGUOUS"),
    ("DOI: 10.1038/nature12968.", "RETRACTED"),
    ("https://doi.org/10.1038/nature12968", "RETRACTED"),
])
async def test_identify_the_cited_work_before_assigning_a_retraction(tmp_path, entry, status):
    draft = tmp_path / "draft.md"
    draft.write_text(f"A citation [1].\n\nReferences\n[1] {entry}", encoding="utf-8")
    service = AuditService(offline=True)
    try:
        report = await service.audit_document(str(draft))
    finally:
        await service.close()
    result, = report.results
    assert result.evidence_status == status
    assert any(source.identifier == "10.1038/nature12968" and source.is_retracted for source in result.sources)
    if status == "AMBIGUOUS":
        assert result.status == "UNVERIFIED" and result.retraction_status == "NOT_CHECKED"
        assert result.retraction_info is None and result.verified_title is None
    else:
        assert result.citation.title is None and result.retraction_status == "CONFIRMED"


def test_configured_retraction_dois_ignore_case_without_shadowing_curated_rows(tmp_path):
    path = tmp_path / "curated.sqlite"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE retractions (doi TEXT PRIMARY KEY, title TEXT, journal TEXT, retraction_date TEXT, reason TEXT)")
        conn.executemany("INSERT INTO retractions VALUES (?, ?, ?, ?, ?)", [
            ("10.1038/NATURE12968", "Curated title", "Journal", "2014", "Curated reason"),
            ("10.1234/ABC", "Additional title", "Journal", "2020", "Additional reason"),
        ])
    db = OfflineRetractionDB(str(path))
    try:
        assert db.check_doi("10.1038/nature12968")["reason"] == "Curated reason"
        first = db.check_doi("10.1234/abc")
        assert first["doi"] == "10.1234/abc" and first["reason"] == "Additional reason"
        assert db.check_doi("10.1234/ABC") == first
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM retractions WHERE doi = ? COLLATE NOCASE", ("10.1038/nature12968",)).fetchone() == (1,)
    finally:
        db.close()


def test_read_only_curated_database_keeps_its_records_and_demo_coverage(tmp_path, monkeypatch):
    path = tmp_path / "readonly.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE retractions (doi TEXT PRIMARY KEY, title TEXT, journal TEXT, retraction_date TEXT, reason TEXT)")
        conn.execute("INSERT INTO retractions VALUES ('10.1234/LOCAL', 'Title', 'Journal', '2022', 'Record')")
    original_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda _path, **kwargs: original_connect(path.as_uri() + "?mode=ro", uri=True, **kwargs))
    db = OfflineRetractionDB(str(path))
    try:
        assert db.check_doi("10.1234/local")["reason"] == "Record"
        assert db.check_doi("10.1038/nature12968")["is_retracted"]
        assert db.check_doi("10.1234/absent") is None
    finally:
        db.close()
    with closing(original_connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM retractions").fetchone() == (1,)


@pytest.mark.parametrize(("kind", "loader"), [("packet", "load_packet"), ("manuscript", "load_manuscript"), ("review", "load_review")])
def test_damaged_saved_json_is_a_review_validation_error(tmp_path, kind, loader):
    identifier = "1" * 32
    (tmp_path / f"{identifier}.{kind}.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="(?i)format|record|snapshot|object"):
        getattr(ReviewStore(tmp_path), loader)(identifier)


def test_cache_closes_every_connection_before_returning(tmp_path, monkeypatch):
    original = sqlite3.connect
    opened = []

    def connect(*args, **kwargs):
        connection = original(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(cache.sqlite3, "connect", connect)
    stored = cache.SqliteCache(str(tmp_path / "cache.db"))
    stored.set("sample", 1)
    assert stored.get("sample") == 1
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def test_expired_read_cannot_delete_a_concurrent_refresh(tmp_path, monkeypatch):
    path = tmp_path / "cache.db"
    stored = cache.SqliteCache(str(path))
    stored.set("sample", "old", ttl_seconds=-1)
    now = cache.time.time()

    def refresh_after_read():
        # A second writer publishes between the reader's SELECT and expiry cleanup.
        with closing(sqlite3.connect(path)) as writer, writer:
            writer.execute("UPDATE api_cache SET value = ?, expires_at = ? WHERE key = ?", ('"fresh"', now + 60, "sample"))
        return now

    with monkeypatch.context() as context:
        context.setattr(cache.time, "time", refresh_after_read)
        stored.get("sample")
    assert stored.get("sample") == "fresh"


@pytest.mark.asyncio
async def test_failed_document_preparation_joins_siblings_before_close(monkeypatch):
    service = AuditService(offline=True)
    started, completed = asyncio.Event(), asyncio.Event()
    sleeping = None

    async def prepare(citation, _store):
        nonlocal sleeping
        if citation.id == "fail":
            await started.wait()
            raise ValueError("invalid reference response")
        sleeping = asyncio.current_task()
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            completed.set()

    monkeypatch.setattr(service, "_prepare_reference", prepare)
    parsed = ParsedDocument(citations=[Citation(id=key, raw_text=key) for key in ("fail", "wait")])
    try:
        with pytest.raises(ValueError, match="invalid reference"):
            await service.audit_parsed_document("draft.md", parsed, None)
        assert completed.is_set()
    finally:
        if sleeping and not sleeping.done():
            sleeping.cancel()
            await asyncio.gather(sleeping, return_exceptions=True)
        await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [httpx.Response(204, request=httpx.Request("GET", "https://example.invalid/work")),
                                      httpx.Response(200, content=b"null")])
async def test_empty_provider_response_is_an_error_instead_of_a_negative_lookup(response):
    async with AcademicHttpClient(max_retries=0) as client:
        client._client.get = AsyncMock(return_value=response)
        with pytest.raises(ProviderError):
            await client.get_json("https://example.invalid/work")


@pytest.mark.asyncio
async def test_missing_openalex_author_name_does_not_abort_title_verification():
    title = "Measured seasonal changes in coastal waters"
    client = Mock(close=AsyncMock(), get_json=AsyncMock(return_value={"results": [{
        "title": title, "authorships": [{"author": {"id": "A123", "display_name": None}}],
    }]}))
    provider = ChineseAcademicProvider(client=client)
    provider.crossref.search_by_title = AsyncMock(return_value=[])
    provider._search_semantic_scholar_candidates = AsyncMock(return_value=[])
    try:
        result = await provider.verify_citation(title, authors=["Jane Smith"])
        assert result["matched"] and result["title"] == title
    finally:
        await provider.close()


def test_title_starting_with_abstraction_does_not_create_a_false_abstract(tmp_path):
    source = tmp_path / "study.txt"
    source.write_text("Abstractions for image retrieval\nJane Smith\nDOI: 10.1234/sample\n\n"
                      "Abstract\nWe compare two encoders.\n\nIntroduction\nBody text.", encoding="utf-8")
    record, = LocalRefStore(str(tmp_path)).records
    assert record.doi == "10.1234/sample" and record.abstract == "We compare two encoders."


def test_unused_tex_macro_does_not_load_or_create_a_bibliography(tmp_path):
    (tmp_path / "unused.bib").write_text("@article{unused,title={An unused paper}}", encoding="utf-8")
    source = tmp_path / "draft.tex"
    source.write_text(r"\newcommand{\myrefs}{\bibliography{unused}}" + "\n"
                      + r"\newcommand{\myitem}{\bibitem{phantom} Smith. Phantom paper. 2020.}" + "\n"
                      + r"The draft contains no citations.", encoding="utf-8")
    parsed = DocumentParser().parse(str(source))
    assert parsed.citations == [] and parsed.occurrences == []
    assert "UNEXPANDED_LATEX" in {d.code for d in parsed.diagnostics}
