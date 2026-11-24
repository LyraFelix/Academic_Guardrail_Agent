"""Read a paper's visible first-page identity without changing its evidence text."""
from dataclasses import dataclass, field
from math import hypot
import re
import unicodedata

from academic_guardrail.core.identifiers import frontmatter_dois
from academic_guardrail.core.pdf_unicode import decode_pdf_unicode


BODY_START = re.compile(r"^(?:(?:[1I][.)]?\s+)?introduction\b|abstract\b|summary\b|references\b|摘要|引言|参考文献)", re.I)
PUBLISHER = re.compile(r"^(?:published (?:as|in)\b|proceedings of\b|findings of (?:the|acl)\b|arxiv\s*:|"
                       r"copyright\b|vol(?:ume|\.)\s*\d|©|https?://|doi\s*:|\d{4}$)|©", re.I)
AFFILIATION = re.compile(r"\b(?:department|university|institute|college|laboratory|school of|correspondence)\b|[@{}]|大学|学院", re.I)
DOI_LINE = re.compile(r"^(?:doi\s*[:：]?\s*|https?://(?:dx\.)?doi\.org/)?10\.\d{4,9}/", re.I)
YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


@dataclass
class PDFIdentity:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    dois: set[str] = field(default_factory=set)


@dataclass
class FrontLine:
    text: str = ""
    size: float = 0.0


def compact(text):
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


def _looks_like_name(name):
    if re.fullmatch(r"[\u3400-\u9fff]{2,6}", name):
        return True
    words = name.split()
    return (2 <= len(words) <= 6 and name[0].isupper() and not name.endswith(".")
            and all(re.fullmatch(r"[^\W\d_]+(?:[’'-][^\W\d_]+)*\.?", word) for word in words))


def _byline(lines):
    """Keep identifiable names immediately below the title, stopping at affiliations or prose."""
    names = []
    for line in lines:
        text = line.text.strip()
        if AFFILIATION.search(text) or not text or len(text) > 350:
            break
        # Superscript numbers, daggers and stars commonly separate authors or point to affiliations.
        parts = re.split(r"[,;，；]|\s+(?:and|&)\s+|[\d*†‡∗]+", text)
        row = [part.strip() for part in parts if part.strip()]
        if not row or not all(_looks_like_name(name) for name in row):
            break
        names.extend(row)
    return names


def first_page_identity(page, metadata):
    """Return pypdf's unchanged page text, plus title/byline from the same extraction pass."""
    lines = [FrontLine()]

    def visit(text, cm, tm, font, size):
        # Text and page transformations can scale nominal font sizes independently.
        vertical_x = tm[2] * cm[0] + tm[3] * cm[2]
        vertical_y = tm[2] * cm[1] + tm[3] * cm[3]
        points = size * hypot(vertical_x, vertical_y)
        for piece in text.splitlines(keepends=True):
            if len(lines) > 80:
                return
            line = lines[-1]
            line.text += piece.rstrip("\r\n")
            if any(char.isalpha() for char in piece):
                line.size = max(line.size, points)
            if piece.endswith(("\n", "\r")):
                lines.append(FrontLine())

    text = page.extract_text(visitor_text=visit) or ""
    front = []
    for line in lines:
        line.text, _ = decode_pdf_unicode(line.text.strip())
        if BODY_START.match(line.text):
            break
        if line.text:
            front.append(line)

    # In proceedings the footer can appear before the title in extraction order.
    # Restrict ranking to the opening lines so a large figure label cannot win.
    candidates = []
    for i, line in enumerate(front[:12]):
        publication_line = PUBLISHER.search(line.text) or AFFILIATION.search(line.text) or DOI_LINE.match(line.text)
        if publication_line or sum(c.isalpha() for c in line.text) < 2:
            continue
        # A journal masthead immediately above the issue line can be larger than the article title.
        if (i+1 < len(front) and re.search(r"\bjournal\b", line.text, re.I)
                and PUBLISHER.search(front[i+1].text)):
            continue
        candidates.append(i)
    if not candidates:
        return text, PDFIdentity()
    start = max(candidates, key=lambda i: front[i].size)
    end = start + 1
    # A uniform-font file has no typographic byline boundary. Retain its first title line.
    if any(0 < line.size < front[start].size * .95 for line in front[end:]):
        while end in candidates and end-start < 5 and abs(front[end].size - front[start].size) < .5:
            end += 1
    title = " ".join(line.text for line in front[start:end]).replace("- ", "-")
    embedded, _ = decode_pdf_unicode(str((metadata or {}).get("/Title", "")).strip())
    byline = front[end:end+5]
    authors = _byline(byline)
    if embedded and compact(embedded) == compact(title):
        title = embedded
        # Some PDF text layers merge adjacent authors. An explicit property can
        # restore the name boundaries if every name is visible below this title.
        author_text, _ = decode_pdf_unicode(str(metadata.get("/Author", "")))
        property_names = [s.strip() for s in re.split(r"[;,]", author_text) if s.strip()]
        visible = compact(" ".join(line.text for line in byline))
        if property_names and all(_looks_like_name(n) and compact(n) in visible for n in property_names):
            authors = property_names
    # Only publication lines can date the work. Title years and PDF creation dates often differ.
    date_lines = [line.text for i, line in enumerate(front) if not start <= i < end and
                  (PUBLISHER.search(line.text) or YEAR.fullmatch(line.text) or
                   re.search(r"\b(?:published|volume|vol\.|copyright)\b|\(\d{4}\)$", line.text, re.I))]
    years = {int(y) for line in date_lines for y in YEAR.findall(line) if not DOI_LINE.match(line)}
    # Require a labeled or standalone identifier line in front matter. DOIs in cited prose
    # cannot identify the containing paper, even when it has no separate abstract heading.
    dois = frontmatter_dois((line.text for line in front), {line.text for line in front[start:end]})
    return text, PDFIdentity(title, authors, years.pop() if len(years) == 1 else None, dois)
