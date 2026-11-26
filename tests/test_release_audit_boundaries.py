"""Normal report exports and online metadata observations must preserve their sources."""
import os
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlparse

from click.testing import CliRunner
import pytest

from academic_guardrail.cli import main
from academic_guardrail.core.models import Citation
from academic_guardrail.core.reference_decision import decide_reference
from academic_guardrail.core.service import AuditService
from academic_guardrail.providers.chinese_academic import ChineseAcademicProvider
from academic_guardrail.providers.crossref import CrossrefProvider


@pytest.mark.parametrize("suffix", [".pdf", ".md"])
def test_cli_output_cannot_replace_reference_file(tmp_path, suffix):
    draft = tmp_path / "draft.md"
    draft.write_text("No citations yet.", encoding="utf-8")
    library = tmp_path / "refs"
    library.mkdir()
    source = library / ("my-paper" + suffix)
    source.write_bytes(b"Original reference.")

    result = CliRunner().invoke(main, ["audit", str(draft), "--offline", "-r", str(library), "-o", str(source)])
    assert source.read_bytes() == b"Original reference."
    assert result.exit_code != 0


def test_cli_refreshes_html_without_changing_hard_link_target(tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("No citations yet.", encoding="utf-8")
    previous = tmp_path / "previous.html"
    runner = CliRunner()
    assert runner.invoke(main, ["audit", str(draft), "--offline", "-o", str(previous)]).exit_code == 0
    archived = previous.read_bytes()
    output = tmp_path / "report.HTML"
    os.link(previous, output)
    draft.write_text("A changed claim [9].", encoding="utf-8")
    result = runner.invoke(main, ["audit", str(draft), "--offline", "-o", str(output)])
    assert result.exit_code == 0, result.output
    assert previous.read_bytes() == archived
    assert output.read_bytes() != archived and "<html" in output.read_text(encoding="utf-8").lower()


@pytest.mark.parametrize(("suffix", "text"), [
    (".md", "# Another manuscript\nDo not overwrite."),
    (".html", "<!DOCTYPE html>\n<html><title>Another page</title></html>"),
])
def test_cli_static_output_preserves_unrelated_existing_files(tmp_path, suffix, text):
    draft = tmp_path / "draft.md"
    draft.write_text("A draft.", encoding="utf-8")
    output = tmp_path / ("previous" + suffix)
    output.write_text(text, encoding="utf-8")
    result = CliRunner().invoke(main, ["audit", str(draft), "--offline", "-o", str(output)])
    assert result.exit_code != 0 and output.read_text(encoding="utf-8") == text
    assert "静态报告" in result.output


def test_cli_refreshes_its_markdown_report(tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("A draft.", encoding="utf-8")
    output = tmp_path / "report.md"
    runner = CliRunner()
    args = ["audit", str(draft), "--offline", "-o", str(output)]
    assert runner.invoke(main, args).exit_code == 0
    draft.write_text("A changed claim [9].", encoding="utf-8")
    assert runner.invoke(main, args).exit_code == 0
    assert "UNRESOLVED_CITATION" in output.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_mcp_static_output_protects_other_html_and_refreshes_previous_report(tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError
    from academic_guardrail.mcp_server import audit_document_claims, generate_audit_html_report

    draft = tmp_path / "draft.md"
    draft.write_text("A draft.", encoding="utf-8")
    unrelated = tmp_path / "unrelated.htm"
    unrelated.write_text("<html>Other page</html>", encoding="utf-8")
    with pytest.raises(ToolError, match="静态报告"):
        await generate_audit_html_report(str(draft), output_path=str(unrelated), offline=True)
    with pytest.raises(ToolError, match="静态报告"):
        await audit_document_claims(str(draft), output_html_path=str(unrelated), offline=True)
    assert unrelated.read_text(encoding="utf-8") == "<html>Other page</html>"
    report = tmp_path / "actual.htm"
    await generate_audit_html_report(str(draft), output_path=str(report), offline=True)
    draft.write_text("A changed claim [9].", encoding="utf-8")
    await audit_document_claims(str(draft), output_html_path=str(report), offline=True)
    assert "UNRESOLVED_CITATION" in report.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_premarker_html_refresh_preserves_manuscript_review_reports(tmp_path, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    from academic_guardrail import mcp_server

    monkeypatch.setenv("ACADEMIC_GUARDRAIL_REVIEW_DIR", str(tmp_path / "store"))
    refs = tmp_path / "refs"
    refs.mkdir()
    draft = tmp_path / "draft.md"
    draft.write_text("A draft.", encoding="utf-8")
    older = tmp_path / "old.html"
    marker = "<!-- Academic Guardrail static audit report -->\n"
    # Capture the actual pre-marker layout, independently of the current renderer.
    older.write_text('<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="UTF-8">\n'
                     '<title>引用核查报告 · draft.md</title></head><body>'
                     '<p class="muted">服务端 · 离线</p><p class="scope">核查范围</p></body></html>',
                     encoding="utf-8")
    await mcp_server.generate_audit_html_report(str(draft), output_path=str(older), offline=True)
    assert marker in older.read_text(encoding="utf-8")

    queue = await mcp_server.prepare_manuscript_review(str(draft), str(refs))
    reviewed = tmp_path / "reviewed.html"
    await mcp_server.generate_manuscript_review_report(queue["manuscript_id"], str(reviewed))
    original = reviewed.read_bytes()
    with pytest.raises(ToolError, match="静态报告"):
        await mcp_server.generate_audit_html_report(str(draft), output_path=str(reviewed), offline=True)
    assert reviewed.read_bytes() == original


@pytest.mark.parametrize(("direction", "kind", "expected"), [
    ("updated-by", "retraction", "CONFIRMED"),
    ("updated-by", "correction", "NO_RECORD"),
    ("updated-by", "erratum", "NO_RECORD"),
    ("update-to", "retraction", "NO_RECORD"),
])
@pytest.mark.asyncio
async def test_crossref_update_direction_and_type(direction, kind, expected):
    doi = "10.1234/original"
    notice = "10.1234/notice"
    client = Mock(get_json=AsyncMock(return_value={"message": {
        "title": ["A published study"], "DOI": doi, direction: [{"DOI": notice, "type": kind}],
    }}))
    record = await CrossrefProvider(client=client).get_by_doi(doi)
    result = decide_reference(Citation(id="r", raw_text=doi, doi=doi), {**record, "matched": True})
    assert result.retraction_status == expected
    if expected == "CONFIRMED":
        assert result.status == "RETRACTED"
        assert any(notice in s.detail and s.identifier == doi for s in result.sources)


@pytest.mark.asyncio
async def test_semantic_scholar_uses_published_paper_fields():
    client = Mock(get_json=AsyncMock(return_value={"data": [{"title": "A study"}]}), close=AsyncMock())
    provider = ChineseAcademicProvider(client=client)
    try:
        [candidate] = await provider._search_semantic_scholar_candidates("A study")
    finally:
        await provider.close()
    query = parse_qs(urlparse(client.get_json.await_args.args[0]).query)
    assert set(query["fields"][0].split(",")) == {"title", "authors", "year", "externalIds", "abstract", "venue"}
    assert candidate["retraction_status"] == "NOT_CHECKED"


@pytest.mark.asyncio
@pytest.mark.parametrize(("cited_title", "expected"), [
    ("Migratory routes of Arctic birds", "AMBIGUOUS"),
    ("Deep learning for satellite imagery", "ARTICLE_MATCHED"),
    (None, "ARTICLE_MATCHED"),
])
async def test_resolved_doi_must_also_fit_independent_manuscript_title(cited_title, expected, monkeypatch):
    doi = "10.1234/satellite"
    record = {"matched": True, "doi": doi, "title": "Deep learning for satellite imagery",
              "abstract": "Cloud detection improved.", "retraction_status": "NO_RECORD"}
    service = AuditService()
    monkeypatch.setattr(service, "_collect_evidence", AsyncMock(return_value=record))
    citation = Citation(id="r", raw_text=cited_title or doi, doi=doi, title=cited_title)
    try:
        packet = await service.prepare_client_review(citation, "The paper studied clouds.")
    finally:
        await service.close()
    assert packet.reference["evidence_status"] == expected
    if expected == "AMBIGUOUS":
        assert packet.evidence == []
        assert packet.reference["ambiguous_candidates"][0]["title"] == record["title"]
        assert "DOI" in packet.reference["message"]
    else:
        assert packet.evidence[0].text == record["abstract"]
