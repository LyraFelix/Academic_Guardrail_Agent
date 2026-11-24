"""Common IEEE citation boundaries in text manuscripts and text-layer PDFs."""
import pytest

from academic_guardrail.core.parser import DocumentParser
from academic_guardrail.core.text_extraction import read_document
from academic_guardrail.core.identifiers import extract_doi


@pytest.mark.parametrize(("opening", "closing"), [('“', '”'), ('"', '"')])
def test_quoted_article_title_separates_authors_year_and_doi(opening, closing):
    entry = (f"[1] S. Brown, J.-P. Martin, and A. de Vries, {opening}The 2019 trial. A follow-up,{closing} "
             "Proc. Measurement Workshop, 2020b, doi: 10.1234/2022.followup. "
             "[Online]. Available: https://example.org/2021/paper")
    draft = f"The result held (Brown et al., 2020b).\nReferences\n{entry}"
    parsed = DocumentParser().parse("draft.md", source_bytes=draft.encode())
    citation, = parsed.citations
    assert citation.authors == ["S. Brown", "J.-P. Martin", "A. de Vries"]
    assert (citation.title, citation.year, citation.doi) == (
        "The 2019 trial. A follow-up", 2020, "10.1234/2022.followup")
    assert parsed.occurrences[0].citation_id == citation.id
    assert citation.raw_text == entry


def test_preprint_number_title_and_online_date_do_not_set_publication_year():
    draft = ('Evidence [1].\nReferences\n[1] J. Roy, "Results for 2017?", '
             'arXiv:2004.01234v2, 2022. [Online]. Available: https://example.org/2021')
    parsed = DocumentParser().parse("draft.md", source_bytes=draft.encode())
    citation, = parsed.citations
    assert citation.year == 2022 and citation.title == "Results for 2017?"


def test_quotation_inside_an_unquoted_title_does_not_replace_the_title():
    draft = ('Evidence [1].\nReferences\n[1] Brown. A comparison of labels, "yes" and "no". '
             'Journal of Experiments. 2022.')
    parsed = DocumentParser().parse("draft.md", source_bytes=draft.encode())
    assert parsed.citations[0].title == 'A comparison of labels, "yes" and "no"'


def test_title_punctuation_and_identifier_in_title_are_not_publication_metadata():
    draft = ('Evidence [1].\nReferences\n[1] T. Chan, "Dataset 10.1234/example.2017?", '
             'Journal of Archives, 2024. doi: 10.1234/study.')
    citation, = DocumentParser().parse("draft.md", source_bytes=draft.encode()).citations
    assert citation.title == "Dataset 10.1234/example.2017?"
    assert (citation.year, citation.doi) == (2024, "10.1234/study")


def test_legacy_sici_identifier_is_complete_and_stops_before_html():
    doi = "10.1002/(SICI)1097-0258(19981130)17:22<2635::AID-SIM954>3.0.CO;2-C"
    assert extract_doi(f'<a href="https://doi.org/{doi}">Read paper</a>') == doi
    assert extract_doi("10.1234/plain</span>") == "10.1234/plain"


@pytest.mark.parametrize("dash", ["-", " – ", "—\n"])
def test_ranges_across_brackets_share_an_exact_source_span(dash):
    marker = f"[3]{dash}[5]"
    text = (f"An earlier study [1].\n\nThe series {marker} tested this.\nReferences\n"
            "[1] Doe. Earlier study. 2018.\n[3] Ng. First study. 2020.\n[5] May. Last study. 2024.")
    parsed = DocumentParser().parse("draft.md", source_bytes=text.encode())
    assert [c.citation_id for c in parsed.occurrences] == ["cit_1", "cit_3", "cit_4", "cit_5"]
    for claim in parsed.occurrences[1:]:
        assert text[claim.location.char_start:claim.location.char_end] == claim.marker == marker
        assert claim.claim_sentence == f"The series {marker} tested this."
    assert parsed.occurrences[2].citation_confirmation.reason == "NO_MATCH"


@pytest.mark.parametrize("marker", ["[3]–[1]", "[1]–[1001]", "[1-1000,1001]"])
def test_invalid_ranges_do_not_create_partial_occurrences(marker):
    parsed = DocumentParser().parse("draft.md", source_bytes=f"A study {marker}.".encode())
    assert not parsed.occurrences
    assert any(d.code == "INVALID_CITATION_RANGE" for d in parsed.diagnostics)


def test_distinct_paragraphs_are_not_joined_into_a_range():
    draft = "Old finding [1].\n\n[3]\n\n- [5] shows another finding."
    parsed = DocumentParser().parse("draft.md", source_bytes=draft.encode())
    assert [c.marker for c in parsed.occurrences] == ["[1]", "[3]", "[5]"]


def test_ieee_pdf_headings_and_author_year_preserve_claims(tmp_path, make_text_pdf):
    path = tmp_path / "article.pdf"
    make_text_pdf(path, ["I. BACKGROUND\nStudies [1]-[2] agree.\n"
                         "A. Group Behavior in Multi-Stage\nSystems\n"
                         "Roy (2020) agrees.\nb) Earlier Work: A later study [2] agrees.\n"
                         "In May 2020 we ran a second study.\n"
                         "References\n[1] J. Roy, \"First article,\" Proc. Workshop, 2020.\n"
                         "[2] K. Wu, \"Second article,\" Proc. Workshop, 2024."])
    parsed = DocumentParser().parse(str(path))
    assert [c.claim_sentence for c in parsed.occurrences] == [
        "Studies [1]-[2] agree.", "Studies [1]-[2] agree.", "Roy (2020) agrees.", "A later study [2] agrees."]
    assert [c.citation_id for c in parsed.occurrences] == ["cit_1", "cit_2", "cit_1", "cit_2"]
    text = read_document(str(path)).text
    assert all(c.location.page == 1 and text[c.location.char_start:c.location.char_end] == c.marker
               for c in parsed.occurrences)
