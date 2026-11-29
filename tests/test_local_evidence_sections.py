"""Source excerpts must stay in the paper's own prose and retain its original coordinates."""
from academic_guardrail.core.ref_store import LocalRefStore
from academic_guardrail.core.local_evidence import snapshot_for_record
from academic_guardrail.core.local_review import save_initial_packet
from academic_guardrail.core.models import Citation, VerificationResult
from academic_guardrail.core.paper_sections import printed_title
from academic_guardrail.core.review_store import ReviewStore
from academic_guardrail.core.text_extraction import read_document


def test_post_reference_appendix_preserves_text_and_excludes_both_bibliographies(tmp_path):
    path = tmp_path / "paper.txt"
    path.write_text("Matched Study\nJ. Ward\n\nAbstract\nOriginal finding.\n\n"
                    "References: see the appendix for the equipment list.\n"
                    "References\n[1] Kim. Bibliography-only phrase. 2018.\n"
                    "Appendix A is cited by the next bibliographic entry.\n"
                    "[2] Wu. Another bibliography-only phrase. 2020.\n"
                    "Appendix A: Equipment List\nThe appendix instrument ran at 12 volts.\n"
                    "Supplementary References\n[1] Doe. Secondary bibliography. 2021.", encoding="utf8")
    paper = LocalRefStore(str(tmp_path)).records[0]
    extracted = "\n".join(p.text for p in paper.passages)
    assert "References: see the appendix" in extracted
    assert "The appendix instrument ran at 12 volts." in extracted
    assert "bibliography-only" not in extracted.lower() and "Secondary bibliography" not in extracted
    assert all(paper.fulltext[p.location.char_start:p.location.char_end] == p.text for p in paper.passages)


def test_lettered_appendix_after_bibliography_requires_section_evidence(tmp_path, make_text_pdf):
    path = tmp_path / "paper.pdf"
    make_text_pdf(path, ["Equipment for Trials\nMaria Ward\nAbstract\nMeasured values.\nReferences\n"
                         "A. Smith. Measured Data. 2002.\nA. Section Name\nThis is still a cited work.",
                         "Equipment for Trials\nA. Additional Instruments\nThe measured voltage was 12 volts.\n"
                         "B. Additional Measurements\nSecond procedure."])
    paper = LocalRefStore(str(tmp_path)).records[0]
    chunks = paper.passages
    assert any(p.location.page == 2 and "12 volts" in p.text for p in chunks)
    assert all("still a cited work" not in p.text and "Measured Data" not in p.text for p in chunks)
    assert all(paper.fulltext[p.location.char_start:p.location.char_end] == p.text for p in chunks)


def test_letter_first_named_appendix_below_running_header(tmp_path, make_text_pdf):
    header = "Measurements of Sample Stability"
    make_text_pdf(tmp_path / "sample.pdf", [
        f"{header}\nMaria Ward\nAbstract\nObserved voltage was stable.\nReferences\n"
        "[1] Hart. Further measurements. 2010. See\nA. Appendix\nfor the original data.",
        f"{header}\n[2] Wu. Additional bibliography-only entry. 2020.",
        f"{header}\nA. Appendix\nA.1. Experimental Settings\n"
        "The voltage was capped at 12 volts.\nSupplementary References\n"
        "[1] Doe. Secondary bibliography-only entry. 2021.",
    ])
    paper, = LocalRefStore(str(tmp_path)).records
    text = "\n".join(p.text for p in paper.passages)
    assert "A.1. Experimental Settings" in text
    assert any("capped at 12 volts" in p.text and p.location.page == 3 for p in paper.passages)
    assert all(term not in text for term in ("Hart.", "original data", "bibliography-only"))
    assert all(paper.fulltext[p.location.char_start:p.location.char_end] == p.text for p in paper.passages)


def test_a_reference_to_an_appendix_cannot_start_an_appendix(tmp_path, make_text_pdf):
    make_text_pdf(tmp_path / "study.pdf", ["Study Text\nA. Ward\nAbstract\nResults.\nReferences\n"
                                         "Appendix A describes a catalog of other works.\n"
                                         "Appendix B. Consistent with past results, the data favor option A\n"
                                         "A. Kim. Another Paper. 2013."])
    record = LocalRefStore(str(tmp_path)).records[0]
    assert all("catalog" not in p.text and "past results" not in p.text and "Another Paper" not in p.text
               for p in record.passages)


def test_printed_title_is_its_own_positioned_unit_only_in_full_text(tmp_path, make_text_pdf):
    title = "Calibration under Different Conditions"
    make_text_pdf(tmp_path / "sample.pdf", [f"{title}\nMaria Ward\nAbstract\nObserved voltage was 12 volts."])
    paper = LocalRefStore(str(tmp_path)).records[0]
    assert paper.title == title
    source = snapshot_for_record(paper, str(tmp_path))
    ref = VerificationResult(citation=Citation(id="cit_1", raw_text=title, title=title),
                             status="VALID", risk_level="PASS", message="Matched.")
    store = ReviewStore(tmp_path / "reviews")
    args = (store, "The study compares different conditions.", ref, paper, source, str(tmp_path))
    legacy = paper.model_copy(update={"title_passage": None})
    old_full = save_initial_packet(store, args[1], ref, legacy, source, str(tmp_path), "full_text")
    abstract = save_initial_packet(*args, "abstract")
    full = save_initial_packet(*args, "full_text")
    assert all(unit.source_kind != "LOCAL_TITLE" for unit in abstract.evidence)
    assert all(title not in passage.text for passage in paper.passages)
    unit = full.evidence[-1]
    assert unit.source_kind == "LOCAL_TITLE" and unit.location.page == 1
    assert paper.fulltext[unit.location.char_start:unit.location.char_end] == unit.text == title
    assert store.load_packet(abstract.packet_id) == abstract
    assert store.load_packet(old_full.packet_id) == old_full
    assert old_full.evidence == full.evidence[:-1]
    assert old_full.rule_assessment == full.rule_assessment


def test_title_requires_a_unique_printed_span_before_the_body(tmp_path, make_text_pdf):
    path = make_text_pdf(tmp_path / "opaque.pdf", [
        "Temperature under\nDifferent Conditions\nConference Bulletin\nConference Bulletin\n"
        "Maria Ward\nAbstract\nRepeated in Body\nResults followed."
    ])
    document = read_document(str(path), with_pdf_identity=True)
    boundary = document.text.index("Abstract")
    passage = printed_title(document, "Temperature under Different Conditions", boundary)
    assert passage.text == "Temperature under\nDifferent Conditions"
    assert document.text[passage.location.char_start:passage.location.char_end] == passage.text
    for title in ("Conference Bulletin", "Repeated in Body", "Only in PDF Metadata"):
        assert printed_title(document, title, boundary) is None
