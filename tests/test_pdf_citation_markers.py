"""Exercise printed numeric markers and native annotations at real page coordinates."""

from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject,
)

from academic_guardrail.core.parser import DocumentParser
from academic_guardrail.core.text_extraction import read_document


def pdf_bytes(lines, links=(), figure_line=None, justified_line=None):
    """Fixed-width test font gives every printed glyph an exact six-point advance."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=620, height=800)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Courier")})
    resources = DictionaryObject({NameObject("/Font"): DictionaryObject({
        NameObject("/F1"): writer._add_object(font)})})
    page[NameObject("/Resources")] = resources
    lines = [*lines, (40, 150, "References"), (40, 130, "[1] Lee. First paper. 2020."),
             (40, 110, "[2] Wu. Second paper. 2021.")]
    drawing = []
    for index, (x, y, text) in enumerate(lines):
        size = 10
        if index == figure_line:
            # PDF drawing imported into the page as a Form XObject, followed by its caption.
            form = DecodedStreamObject()
            form.update({NameObject("/Type"): NameObject("/XObject"),
                         NameObject("/Subtype"): NameObject("/Form"),
                         NameObject("/BBox"): ArrayObject(map(FloatObject, (0, 0, 250, 30))),
                         NameObject("/Resources"): DictionaryObject({NameObject("/Font"): resources["/Font"]})})
            form.set_data(b"BT /F1 7 Tf 0 10 Td (BEFORE CALL) Tj ET")
            resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im1"): writer._add_object(form)})
            drawing.append(f"q 1 0 0 1 {x} {y + 20} cm /Im1 Do Q")
            size = 8
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if index == justified_line:
            words = " -1100 ".join(f"({word})" for word in escaped.split(" "))
            show = f"[{words}] TJ"
        else:
            show = f"({escaped}) Tj"
        drawing.append(f"BT /F1 {size} Tf 1 0 0 1 {x} {y} Tm {show} ET")
    contents = DecodedStreamObject()
    contents.set_data("\n".join(drawing).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(contents)
    annotations = ArrayObject()
    for line, column, dest, direct in links:
        x, y, text = lines[line]
        digit_x = x + 6 * (column + 1)
        if line == justified_line:
            digit_x += 5 * text[:column].count(" ")
        a = DictionaryObject({NameObject("/Subtype"): NameObject("/Link"),
                              NameObject("/Rect"): ArrayObject(map(FloatObject, (digit_x, y - 2, digit_x + 6, y + 8)))})
        if direct:
            a[NameObject("/Dest")] = NameObject("/" + dest)
        else:
            a[NameObject("/A")] = DictionaryObject(
                {NameObject("/S"): NameObject("/GoTo"), NameObject("/D"): TextStringObject(dest)})
        annotations.append(writer._add_object(a))
    page[NameObject("/Annots")] = writer._add_object(annotations)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_citation_link_selects_its_printed_marker_across_columns_and_within_one_line(tmp_path):
    left = "We read history[1]."
    right = "We read history[1]."
    repeated = "We read log[1]. We read log[1]."
    # Same number, same baseline and identical wording in both columns. Within
    # the next line, only the second otherwise code-like expression is linked.
    lines = [(40, 700, left), (330, 700, right), (40, 665, repeated),
             (40, 630, "An unlinked study[1] agrees."), (40, 600, "We read history[0].")]
    raw = pdf_bytes(lines, [(0, left.index("["), "section.1", False),
                            (1, right.index("["), "cite.lee", True),
                            (2, repeated.rindex("["), "cite.lee", False)])
    name = str(tmp_path / "mixed.pdf")
    text = read_document(name, source_bytes=raw).text
    parsed = DocumentParser().parse(name, source_bytes=raw)
    assert [r.location.char_start for r in parsed.occurrences] == [
        text.index(right, text.index(left) + len(left)) + right.index("["),
        text.index(repeated) + repeated.rindex("["),
        text.index("study[1]") + len("study"),
    ]
    assert [r.citation_id for r in parsed.occurrences] == ["cit_1"] * 3
    assert "UNRESOLVED_CITATION" not in {d.code for d in parsed.diagnostics}


def test_justified_text_uses_explicit_pdf_word_gaps_to_locate_the_link(tmp_path):
    line = "At the end of our test case we read log[1]."
    raw = pdf_bytes([(40, 700, line)], [(0, line.index("["), "cite.lee", False)], justified_line=0)
    parsed = DocumentParser().parse(str(tmp_path / "justified.pdf"), source_bytes=raw)
    claim, = parsed.occurrences
    assert claim.claim_sentence == line


def test_linked_digit_can_be_in_a_different_text_run_from_its_brackets(tmp_path):
    line = "We read log[1]."
    raw = pdf_bytes([(40, 700, line)], [(0, line.index("["), "cite.lee", False)])
    writer = PdfWriter(clone_from=PdfReader(BytesIO(raw)))
    stream = writer.pages[0]["/Contents"]
    stream.set_data(stream.get_data().replace(b"(We read log[1].) Tj",
                                              b"(We read log[) Tj /F1 10 Tf (1) Tj /F1 10 Tf (].) Tj"))
    out = BytesIO()
    writer.write(out)
    parsed = DocumentParser().parse(str(tmp_path / "separate-runs.pdf"), source_bytes=out.getvalue())
    assert [r.claim_sentence for r in parsed.occurrences] == [line]


def test_a_tight_citation_alone_on_a_line_in_a_monospaced_document_survives(tmp_path):
    raw = pdf_bytes([(40, 700, "Previous observations from"), (40, 685, "Smith[1]"),
                     (40, 670, "support this result.")])
    parsed = DocumentParser().parse(str(tmp_path / "typewriter.pdf"), source_bytes=raw)
    assert [r.citation_id for r in parsed.occurrences] == ["cit_1"]


def test_malformed_optional_link_geometry_does_not_block_readable_body_markers(tmp_path):
    line = "An unlinked finding [1]."
    raw = pdf_bytes([(40, 700, line)], [(0, line.index("["), "cite.lee", False)])
    writer = PdfWriter(clone_from=PdfReader(BytesIO(raw)))
    annotation = writer.pages[0]["/Annots"][0].get_object()
    annotation[NameObject("/Rect")] = NumberObject(12)
    out = BytesIO()
    writer.write(out)
    parsed = DocumentParser().parse(str(tmp_path / "damaged-link.pdf"), source_bytes=out.getvalue())
    assert [r.claim_sentence for r in parsed.occurrences] == [line]


@pytest.mark.parametrize("kind", ["txt", "pdf"])
def test_unlinked_indices_require_code_evidence_and_tight_prose_citations_survive(tmp_path, kind):
    text = ("We read history[1] before sampling. Smith[1] reports a change.\n"
            "The previous study[2] agrees. Values come from cache[0].name.\n"
            "This sentence has an unresolved source [0].")
    name = str(tmp_path / f"no-links.{kind}")
    if kind == "pdf":
        raw = pdf_bytes([(40, 700 - 20 * n, s) for n, s in enumerate(text.splitlines())])
    else:
        raw = (text + "\nReferences\n[1] Lee. First paper. 2020.\n[2] Wu. Second paper. 2021.").encode()
    parsed = DocumentParser().parse(name, source_bytes=raw)
    assert [o.citation_id for o in parsed.occurrences] == ["cit_1", "cit_2", "cit_0"]
    assert parsed.occurrences[0].claim_sentence == "Smith[1] reports a change."
    assert parsed.occurrences[-1].citation_confirmation.reason == "NO_MATCH"


def test_adjacent_citations_and_sentence_punctuation_survive_next_to_code_indices(tmp_path):
    body = ("Earlier work[1][2] agrees. We read matrix[0][1].value. "
            "Smith[1].The experiment gives another result.")
    raw = (body + "\nReferences\n[1] Lee. First paper. 2020.\n[2] Wu. Second paper. 2021.").encode()
    claims = DocumentParser().parse(str(tmp_path / "adjacent.txt"), source_bytes=raw).occurrences
    assert [r.location.char_start for r in claims] == [body.index("[1]"), body.index("[2]"), body.rindex("[1]")]
    assert not DocumentParser._line_contains_citation("We read matrix[0][1].value.", "1")
    assert DocumentParser._line_contains_citation("Earlier work[1][2] agrees.", "2")


def test_wrapped_author_names_and_spaced_math_ellipsis_keep_complete_prose(tmp_path, make_text_pdf):
    path = make_text_pdf(tmp_path / "context.pdf", [
        "Previous work ended. Wong et al. [1] (Alpha), Chen et\n"
        "al. [2] (Beta), and Lee examine the same outcome.\n"
        "An estimator [1] sums j in {1, . . . , K} for each run via (3):\n"
        "k = k + 1.\n"
        "References\n[1] Wong. First paper. 2020.\n[2] Chen. Second paper. 2022."])
    claims = DocumentParser().parse(str(path)).occurrences
    expected = "Wong et al. [1] (Alpha), Chen et\nal. [2] (Beta), and Lee examine the same outcome."
    assert [r.claim_sentence for r in claims] == [
        expected, expected, "An estimator [1] sums j in {1, . . . , K} for each run via (3):"]


def test_figure_and_caption_keep_their_own_citations_when_interrupting_body_sentence(tmp_path):
    raw = pdf_bytes([(40, 200, "A study[1] proposes a new"),
                     (330, 540, "Fig. 1. External evaluator adapted from Lee [2]."),
                     (330, 516, "reviewer, which improves the results [1].")], figure_line=1)
    name = str(tmp_path / "figure.pdf")
    source = read_document(name, source_bytes=raw).text
    assert "BEFORE CALL" in source and "Fig. 1." in source
    claims = DocumentParser().parse(name, source_bytes=raw).occurrences
    assert [r.citation_id for r in claims] == ["cit_1", "cit_2", "cit_1"]
    expected = "A study[1] proposes a new\nreviewer, which improves the results [1]."
    assert claims[0].claim_sentence == claims[-1].claim_sentence == expected
    assert "External evaluator adapted from Lee [2]." in claims[1].claim_sentence
    assert all(source[c.location.char_start:c.location.char_end] == c.marker for c in claims)
    assert claims[0].sentence_start == claims[-1].sentence_start == source.index("A study")
    assert claims[1].sentence_start == source.index("External evaluator")


def test_identical_claim_sentences_keep_distinct_absolute_starts(tmp_path, make_text_pdf):
    sentence = "A repeated finding [1]."
    path = make_text_pdf(tmp_path / "repeats.pdf", [sentence, sentence + "\nReferences\n[1] Lee. Trial. 2020."])
    source = read_document(str(path)).text
    first, second = DocumentParser().parse(str(path)).occurrences
    assert first.claim_sentence == second.claim_sentence == sentence
    assert (first.sentence_start, second.sentence_start) == (source.index(sentence), source.rindex(sentence))
