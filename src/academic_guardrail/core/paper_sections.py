"""Find printed boundaries between a paper's own text and its bibliographies."""
import re
from bisect import bisect_right

from academic_guardrail.core.ieee import is_title_line
from academic_guardrail.core.models import EvidencePassage
from academic_guardrail.core.text_extraction import ExtractedText


BIBLIOGRAPHY = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]*|(?:\d+|[IVXLCDM]+)[.)]?[ \t]+)?"
    r"(?:(?:(?:supplementary|additional)[ \t]+)?references|bibliography|参考文献)[ \t]*[:：]?[ \t]*$")
NUMBERED_ENTRY = re.compile(r"(?im)^[ \t]*\[\d+\][ \t]+[^\n]*(?:\.\s+|10\.\d{4,9}/|\[[JMDCRNPS]\])")
APPENDIX = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]+)?(?:(?i:appendix|appendices)(?:[ \t]+(?:[A-Z]|\d+))?|附录[ \t]*[A-Z\d]?)"
    r"(?:[ \t]*(?P<separator>[.:：–—-])[ \t]+(?P<title>[A-Z\u3400-\u9fff][^.!?;\n]{0,100}))?[ \t]*$")
LETTERED_SECTION = re.compile(r"(?m)^([AB])\.[ \t]+([^\n]{3,100})$")
LETTER_FIRST_APPENDIX = re.compile(
    r"(?m)^[ \t]*(?P<letter>[A-Z])\.[ \t]+(?i:appendix|appendices|附录)[ \t]*$")
APPENDIX_SUBSECTION = re.compile(
    r"\s*([A-Z])\.1\.?[ \t]+([^\n]{1,100})[ \t]*(?:\n|$)")


def first_bibliography(text: str) -> re.Match | None:
    # A genuine heading is stronger than a wrapped body citation beginning a PDF line.
    return BIBLIOGRAPHY.search(text) or NUMBERED_ENTRY.search(text)


def _starts_pdf_page(document: ExtractedText, offset: int) -> bool:
    """The first appendix may follow a page header repeated elsewhere in the PDF."""
    page = bisect_right(document.page_starts, offset) - 1
    start = document.page_starts[page]
    prefix = document.text[start:offset].strip()
    if not prefix:
        return True
    if "\n" in prefix or len(prefix) > 200:
        return False
    return any(document.text.startswith(prefix + "\n", other) for other in document.page_starts if other != start)


def appendix_range(document: ExtractedText, bibliography: re.Match | None) -> tuple[int, int] | None:
    """Resume at a labelled appendix. Stop again if the supplement has its own references."""
    if bibliography is None:
        return None
    text = document.text
    # In wrapped prose "Appendix B. Consistent with prior results, ..." the period
    # ends the preceding sentence. Accept a dot only before a printed section title.
    named = next((match for match in APPENDIX.finditer(text, bibliography.end())
                  if match["separator"] != "." or is_title_line(match["title"])), None)
    start = named.start() if named else None
    for match in LETTER_FIRST_APPENDIX.finditer(text, bibliography.end(), start or len(text)):
        # A bibliography may wrap a reference to "A. Appendix" onto its own line.
        # A page-top heading (after a running header) or its matching first
        # subsection distinguishes a new section from that prose.
        child = APPENDIX_SUBSECTION.match(text, match.end())
        if ((document.page_starts and _starts_pdf_page(document, match.start()))
                or (child and child[1] == match["letter"] and is_title_line(child[2]))):
            start = match.start()
            break
    if document.page_starts:
        # Some PDFs print only "A. <title>" and "B. <title>". An initial in a reference
        # must not reopen the bibliography. Require the page boundary and the section pair.
        sections = [m for m in LETTERED_SECTION.finditer(text, bibliography.end(), start or len(text))
                    if len(m[2].split()) >= 2 and is_title_line(m[2])]
        for a, b in zip(sections, sections[1:]):
            if a[1] == "A" and b[1] == "B" and _starts_pdf_page(document, a.start()):
                start = a.start()
                break
    if start is None:
        return None
    next_references = BIBLIOGRAPHY.search(text, start)
    return start, next_references.start() if next_references else len(text)


def printed_title(document: ExtractedText, title: str, body_start: int) -> EvidencePassage | None:
    """Locate a unique printed PDF title in the first-page front matter, preserving its raw span."""
    if not document.pdf_identity or not document.page_starts or not title.strip():
        return None
    end = min(body_start, document.page_starts[1]) if len(document.page_starts) > 1 else body_start
    # Require a separator between words, allowing one physical line wrap.
    word_gap = r"(?:[ \t]+|[ \t]*\n[ \t]*)"
    title_pattern = word_gap.join(re.escape(word) for word in title.split())
    matches = list(re.finditer(r"^[ \t]*(" + title_pattern + r")[ \t]*$", document.text[:end], re.I | re.M))
    if len(matches) != 1:
        return None
    start, stop = matches[0].span(1)
    return EvidencePassage(text=document.text[start:stop], source_kind="LOCAL_TITLE",
                           location=document.location(start, stop))
