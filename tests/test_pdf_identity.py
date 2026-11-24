"""A publisher header, a PDF property, and a citation in the body are not paper identities."""
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from academic_guardrail.core.models import Citation
from academic_guardrail.core.ref_store import LocalRefStore


TITLE = "Measuring drought variability across continental forest plots"


def paper(path, lines, properties=None):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    operations = []
    for index, (size, text) in enumerate(lines):
        literal = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        operations.append(f"BT /F1 {size} Tf 1 0 0 1 50 {740-22*index} Tm ({literal}) Tj ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(operations).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    if properties:
        writer.add_metadata(properties)
    writer.write(str(path))
    return path


def test_publisher_header_and_wrapped_title_are_separate_from_byline(tmp_path):
    path = paper(tmp_path / "unrelated_filename.pdf", [
        (9, "Proceedings of the Coastal Research Conference 2024, pages 21-36"),
        (9, "Copyright 2024"), (16, "Measuring drought variability"),
        (16, "across continental forest plots"), (12, "Ada Palmer1, Ken Ford2"),
        (10, "Department of Biology"), (11, "Abstract"),
        (10, "We compare with a different study, doi: 10.1234/other.")],
        {"/Title": "A stale title copied from a template", "/Author": "Wrong Person"})
    store = LocalRefStore(str(tmp_path))
    record, = store.records
    assert record.title == TITLE
    assert record.authors == ["Ada Palmer", "Ken Ford"]
    assert record.year == 2024 and record.doi is None
    match = store.find_match(Citation(id="body", raw_text=TITLE, title=TITLE, authors=["A. Palmer"], year=2024))
    assert match and match["filepath"] == str(path)
    assert store.find_match(Citation(id="wrong", raw_text=TITLE, title=TITLE, authors=["T. Zheng"])) is None
    assert store.find_match(Citation(id="wrong_year", raw_text=TITLE, title=TITLE, year=2019)) is None


def test_title_with_year_and_discussion_of_prior_doi_are_not_publication_metadata(tmp_path):
    paper(tmp_path / "study.pdf", [(16, "Drought since 1932 in orchard soils"),
          (12, "Alice Palmer"), (10, "Our previous work reported gradients (doi:10.1234/prior)."),
          (10, "Abstract"), (10, "A comparison of new measurements.")])
    record, = LocalRefStore(str(tmp_path)).records
    assert record.doi is None and record.year is None


def test_doi_conflicts_and_duplicate_same_title_files_stay_unresolved(tmp_path):
    lines = [(15, TITLE), (11, "Ada Palmer"), (9, "DOI: 10.1234/method"),
             (10, "Abstract"), (10, "We measured moisture recovery.")]
    paper(tmp_path / "one.pdf", lines)
    paper(tmp_path / "two.pdf", lines)
    store = LocalRefStore(str(tmp_path))
    assert store.select_candidate(Citation(id="missing", raw_text=TITLE, title=TITLE, doi="10.1234/other")) is None
    wrong_title = "Isotope detection in remote ice sheets"
    assert store.select_candidate(Citation(id="misprint", raw_text=wrong_title, title=wrong_title,
                                          doi="10.1234/method")) is None
    for doi in (None, "10.1234/method"):
        ambiguous = store.select_candidate(Citation(id="twins", raw_text=TITLE, title=TITLE, doi=doi))
        assert ambiguous["is_uncertain"] and len(ambiguous["ambiguous_candidates"]) == 2


def test_same_title_pdf_property_requires_visible_byline_and_not_a_cited_doi(tmp_path):
    paper(tmp_path / "indexed.pdf", [(16, TITLE), (11, "Rina Palmer Jo Ford Kim Norris Ana Gold"),
          (10, "Related DOI: 10.1234/not-this-paper"), (10, "Abstract"), (10, "A different article.")],
          {"/Title": TITLE, "/Author": "Rina Palmer; Jo Ford; Kim Norris; Ana Gold"})
    record, = LocalRefStore(str(tmp_path)).records
    assert record.authors == ["Rina Palmer", "Jo Ford", "Kim Norris", "Ana Gold"]
    assert not record.doi_candidates


def test_stale_properties_cannot_turn_citations_into_the_local_paper(tmp_path):
    paper(tmp_path / "something.pdf", [(15, "Waves in coastal lagoons"), (12, "Dora Reed"),
          (10, "Abstract"), (12, TITLE), (10, "DOI: 10.1234/not-this-paper")],
          {"/Title": TITLE, "/Author": "Ada Palmer", "/DOI": "10.1234/not-this-paper"})
    store = LocalRefStore(str(tmp_path))
    record, = store.records
    assert record.title == "Waves in coastal lagoons" and record.authors == ["Dora Reed"]
    assert store.find_match(Citation(id="stale", raw_text=TITLE, title=TITLE,
                                     doi="10.1234/not-this-paper")) is None


def test_large_journal_masthead_is_not_the_title(tmp_path):
    paper(tmp_path / "issue.pdf", [(26, "International Journal of Forestry"),
          (9, "Volume 8, 2024"), (16, TITLE), (11, "Ada Palmer"),
          (10, "Abstract"), (12, "This paper measures moisture.")])
    record, = LocalRefStore(str(tmp_path)).records
    assert record.title == TITLE and record.year == 2024


@pytest.mark.parametrize("metadata", [
    f"{TITLE} | DOI: 10.1234/ours",
    f"{TITLE}\nAda Palmer, Jo Ford. DOI: 10.1234/ours",
    f"{TITLE}\nJournal of Forestry, 2024, doi:10.1234/ours",
])
def test_inline_metadata_doi_is_distinct_from_one_mentioned_in_prose(tmp_path, metadata):
    path = tmp_path / "paper.md"
    path.write_text(metadata + "\nWe cite a dataset (DOI: 10.1234/dataset).\n\nIntroduction\nBody.")
    store = LocalRefStore(str(tmp_path))
    record, = store.records
    assert record.doi == "10.1234/ours" and record.doi_candidates == ["10.1234/ours"]
    assert store.find_match(Citation(id="cited", raw_text="DOI", doi="10.1234/dataset")) is None


def test_related_doi_without_own_identifier_is_not_assigned_to_a_text_file(tmp_path):
    path = tmp_path / "report.txt"
    path.write_text(f"{TITLE}\nAda Palmer\nRelated DOI: 10.1234/underlying\n\nAbstract\nOur results.")
    assert LocalRefStore(str(tmp_path)).records[0].doi is None


@pytest.mark.parametrize(("cited", "different"), [
    ("Longitudinal cardiovascular risk in adults", "Longitudinal cardiovascular risk in children"),
    ("Dynamics of groundwater recovery Part I", "Dynamics of groundwater recovery Part II"),
    ("C++ models in adaptive routing", "C models in adaptive routing"),
    ("Measuring diffusion at 1.2 kelvin", "Measuring diffusion at 12 kelvin"),
    ("Measuring diffusion at -5 degrees", "Measuring diffusion at 5 degrees"),
])
def test_related_title_from_same_authors_and_year_needs_confirmation(tmp_path, cited, different):
    def write(name, title):
        paper(tmp_path / name, [(16, title), (12, "Ada Palmer"), (10, "2024"), (10, "Abstract"),
                                (10, "A study describing trends.")])
    write("distractor.pdf", different)
    target = Citation(id="ref", raw_text=cited, title=cited, authors=["A. Palmer"], year=2024)
    store = LocalRefStore(str(tmp_path))
    candidate = store.select_candidate(target)
    assert candidate and candidate["is_uncertain"] and candidate["ambiguous_candidates"]
    assert store.find_match(target) is None
    write("correct.pdf", cited)
    assert LocalRefStore(str(tmp_path)).find_match(target)["filename"] == "correct.pdf"


def test_one_shared_name_does_not_establish_the_same_first_author(tmp_path):
    paper(tmp_path / "names.pdf", [(16, TITLE), (12, "John Jones, Erin Miles"),
          (10, "2024"), (10, "Abstract"), (10, "We measured moisture recovery.")])
    store = LocalRefStore(str(tmp_path))
    def target(first):
        return Citation(id="x", raw_text=TITLE, title=TITLE, authors=[first, "Erin Miles"], year=2024)
    assert store.find_match(target("John Smith")) is None
    assert store.find_match(target("Mary Jones")) is None
    assert store.find_match(target("Jones John"))["filename"] == "names.pdf"
    assert store.find_match(target("J. Jones"))["filename"] == "names.pdf"
