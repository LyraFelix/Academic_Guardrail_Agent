"""PDF text layers can contain UTF-16 code units instead of Unicode scalars."""

from types import SimpleNamespace

from academic_guardrail.core.pdf_extractor import PDFTextExtractor
from academic_guardrail.core.text_extraction import read_document


class TextPage:
    def __init__(self, text):
        self.text = text

    def extract_text(self, visitor_text=None):
        if visitor_text:
            identity_matrix = (1, 0, 0, 1, 0, 0)
            visitor_text(self.text, identity_matrix, identity_matrix, {}, 12)
        return self.text


def test_pdf_unicode_is_repaired_before_identity_and_location_calculations(monkeypatch):
    raw_title = "Testing \ud835\udc00, 中文 and e\u0301"
    title = "Testing \U0001d400, 中文 and e\u0301"
    raw_pages = [raw_title + "\nAbstract\n", "one\ud835 two\udc00 three\ufffd", "Quoted \U0001d400 here."]
    expected_pages = [title + "\nAbstract\n", "one\ufffd two\ufffd three\ufffd", raw_pages[2]]
    reader = SimpleNamespace(pages=[TextPage(p) for p in raw_pages], metadata={"/Title": raw_title})
    monkeypatch.setattr("pypdf.PdfReader", lambda _: reader)

    assert PDFTextExtractor.extract_pages("paper.pdf", source_bytes=b"test") == expected_pages
    document = read_document("paper.pdf", source_bytes=b"test", with_pdf_identity=True)
    assert document.pdf_identity.title == title
    assert document.text.encode("utf-8").decode("utf-8") == "\n\n".join(expected_pages)
    damaged, = document.diagnostics
    assert damaged.code == "INVALID_PDF_UNICODE"
    assert damaged.location.page == 2 and "2" in damaged.message
    assert document.text[damaged.location.char_start:damaged.location.char_end] == expected_pages[1]
    quote = document.location(document.text.index("Quoted"), len(document.text))
    assert quote.page == 3 and document.text[quote.char_start:quote.char_end] == expected_pages[2]


def test_incomplete_math_font_mapping_leaves_a_visible_placeholder(tmp_path, make_text_pdf):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject

    base = make_text_pdf(tmp_path / "base.pdf", ["A B"])
    writer = PdfWriter(clone_from=str(base))
    font = writer.pages[0]["/Resources"]["/Font"]["/F1"]
    cmap = DecodedStreamObject()
    cmap.set_data(b"1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
                  b"2 beginbfchar\n<41> <D835DC00>\n<42> <D835>\nendbfchar\n")
    font[NameObject("/ToUnicode")] = writer._add_object(cmap)
    source = tmp_path / "math.pdf"
    writer.write(str(source))

    document = read_document(str(source))
    assert document.text.strip() == "\U0001d400 \ufffd"
    diagnostic, = document.diagnostics
    assert diagnostic.code == "INVALID_PDF_UNICODE" and diagnostic.location.page == 1
