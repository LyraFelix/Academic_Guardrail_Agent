"""Recognize common author–year mentions and resolve them only against the draft's bibliography."""

from dataclasses import dataclass
import re
import unicodedata

from academic_guardrail.core.bibliography import literal_text
from academic_guardrail.core.identifiers import DOI_REGEX
from academic_guardrail.core.ieee import quoted_article
from academic_guardrail.core.models import Citation, CitationConfirmation


# Name and year components shared by both citation styles.
PARTICLES = {"da", "de", "del", "della", "der", "di", "la", "van", "von"}
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"}
PARTICLE = "(?:" + "|".join(sorted(PARTICLES)) + ")"
LETTER = r"[^\W\d_\u3400-\u9fff]"
LATIN_NAME = rf"(?:{PARTICLE}\s+){{0,3}}[A-ZÀ-ÖØ-Þ]{LETTER}*(?:[-'’]{LETTER}+)*"
NAME = rf"(?:{LATIN_NAME}|[\u3400-\u9fff]{{2,4}}?)"
AUTHORS = (rf"(?P<first>{NAME})(?:(?P<others>\s+(?i:et\s+al)\.?|\s*等)|"
           rf"(?:\s+(?i:and)\s+|\s*[&和与]\s*)(?P<second>{NAME}))?")
YEAR = r"(?:1[5-9]|20)[0-9]{2}[a-z]?"
YEAR_LABEL = re.compile(rf"(?<![A-Za-z0-9])({YEAR})(?![A-Za-z0-9])")

# Parenthetical citations: split the parenthesis into works, then parse each work's names and years.
PARENTHESES = re.compile(r"[(（](?P<inside>[^()（）]{1,500})[)）]")
YEAR_GROUP = rf"(?P<years>{YEAR}(?:\s*[,，]\s*{YEAR})*)"
LOCATOR = r"(?:\s*[,，]\s*(?i:pp?\.|pages?|chap\.|ch\.|sec\.)\s*[\d–—-]+)?"
PREFIX = r"(?:(?i:see(?: also)?|cf\.|e\.g\.)[,，]?\s+)?"
ITEM = re.compile(rf"{PREFIX}{AUTHORS}(?:\s*[,，]\s*|\s+){YEAR_GROUP}{LOCATOR}")

# Narrative citations: a year in parentheses follows the authors in the surrounding sentence.
NARRATIVE = re.compile(rf"(?<![\w'’-]){AUTHORS}[ \t]*$")
BARE_YEARS = re.compile(rf"\s*{YEAR_GROUP}{LOCATOR}\s*")

# These longer names are recognizable citations, but matching only the last name could choose the wrong paper.
INITIALS = r"(?:[A-Z]\.[ \t]*)+"
INITIALLED_NAME = rf"{INITIALS}{NAME}"
EXPLICIT_LIST = rf"{NAME}(?:\s*[,，]\s*{NAME})+\s*[,，]?\s*(?:and|&)\s+{NAME}"
ORGANIZATION = (r"(?:Department|Ministry|Council|Committee|Institute|Agency|Organization|Association|Group|"
                r"Fund|Bank|Foundation|University|College|Laboratory|Bureau|Society|Authority|Cent(?:er|re))")
ORG_WORD = re.compile(rf"\b{ORGANIZATION}\b", re.I)
ORG_NAME = (rf"(?:{INITIALS})?(?:{LATIN_NAME}[ \t]+){{0,4}}{ORGANIZATION}(?:[ \t]+(?:of|for|on|the|{LATIN_NAME}))+"
            rf"|(?:{LATIN_NAME}[ \t]+){{1,5}}{ORGANIZATION}")
COMPLEX_NARRATIVE = re.compile(rf"(?<![\w'’-])(?:{EXPLICIT_LIST}|{ORG_NAME}|{INITIALLED_NAME})[ \t]*$")
UNPARSED_ITEM = re.compile(rf"{PREFIX}(?P<names>.+?)\s*[,，]\s*{YEAR}(?:\s*[,，]\s*(?:{YEAR}|[a-z]))*{LOCATOR}")
NAME_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
LABELS = {"figure", "fig", "table", "equation", "chapter", "section", "appendix", "year", "in",
          "from", "since", "during", "between", "baseline", "period", "model", "data", "cohort",
          "spring", "summer", "autumn", "winter", "图", "表", "年份", "时间", "期间"}


@dataclass(frozen=True)
class BodyMarker:
    """Each bibliography target has its own location and shares the enclosing marker's sentence."""
    start: int
    end: int
    citation_id: str
    group_span: tuple[int, int]
    confirmation: CitationConfirmation | None = None


def _name_key(text):
    return unicodedata.normalize("NFC", text.strip()).casefold().replace("’", "'")


def _family_name(author):
    # Numbered reference styles include 'Chen T', 'T. Chen', 'Jane Smith', and 'Smith, J.'.
    if "," in author:
        return _name_key(author.split(",", 1)[0])
    words = author.strip().split()
    while len(words) > 1 and re.fullmatch(r"(?:[A-Z]\.)+|[A-Z]{1,3}", words[-1]):
        words.pop()
    if not words:
        return ""
    # Keep compound institutions intact. 'World Bank' must not enter the index as the surname 'Bank'.
    # A personal author can still be listed as 'Bank M' or 'M. Bank'.
    if len(words) > 1 and ORG_WORD.search(" ".join(words)) and not re.fullmatch(INITIALS, " ".join(words[:-1])):
        return _name_key(" ".join(words))
    first = len(words) - 1
    while first and words[first - 1].casefold() in PARTICLES:
        first -= 1
    return _name_key(" ".join(words[first:]))


def publication_year(text: str, title: str | None) -> str | None:
    """Years mentioned in the work's title or DOI cannot establish its publication date."""
    reference = literal_text(text)
    article = quoted_article(reference)
    if article:
        # Only the publication field can date a quoted work. Stop before online access details.
        reference = re.split(r"\[online\]|\baccessed\b|\bavailable\s*:", article[2], flags=re.I)[0]
        reference = re.sub(r"\barXiv\s*:\s*\d{4}\.\d{4,5}(?:v\d+)?", "", reference, flags=re.I)
    elif title:
        # An explicit author date takes precedence over a later access/update year.
        before_title = reference.partition(title)[0]
        author_date = re.search(rf"\(({YEAR})\)\.\s*$", before_title)
        if author_date:
            return author_date.group(1)
        reference = reference.replace(title, "", 1)
    reference = DOI_REGEX.sub("", reference)
    labels = set(YEAR_LABEL.findall(reference))
    return labels.pop() if len(labels) == 1 else None


def _reference_index(citations):
    index = {}
    for ref in citations:
        year = publication_year(ref.raw_text, ref.title)
        if ref.authors and year:
            names, abbreviated = [], False
            for author in ref.authors:
                name, count = re.subn(r"(?:\bet\s+al\.?|等)\s*$", "", author.strip(), flags=re.I)
                if name.strip() and not re.fullmatch(r"(?:[A-Z]\.[ \t]*)+|[A-Z]", name.strip()):
                    names.append(_family_name(name))
                if count:
                    abbreviated = True
                    break
            if names:
                index.setdefault((names[0], year[:4]), []).append((ref, names, abbreviated, year))
    return index


def _resolve(index, authors, year, start, end, group_span):
    candidates = []
    for ref, names, abbreviated, label in index.get((_name_key(authors["first"]), year[:4]), []):
        if authors["others"] and len(names) < 2 and not abbreviated:
            continue
        if authors["second"] and (len(names) != 2 or abbreviated or _name_key(authors["second"]) != names[1]):
            continue
        if len(year) == 4 or label == year:
            candidates.append(ref)
    if len(candidates) == 1 and candidates[0].parse_status == "PARSED":
        return BodyMarker(start, end, candidates[0].id, group_span)
    issue = CitationConfirmation(reason="AMBIGUOUS" if candidates else "NO_MATCH",
                                 candidate_citation_ids=[ref.id for ref in candidates])
    return BodyMarker(start, end, f"cit_author_year_{start}_{end}", group_span, issue)


def _looks_like_unparsed_citation(segment):
    """Flag an explicit author list or organization plus year; ordinary dated prose stays outside."""
    match = UNPARSED_ITEM.fullmatch(segment)
    if match is None:
        return False
    names = match["names"]
    if re.search(r"[^ \t\n\w.,，、;&'’\-]", names) or re.search(r"[\d_]", names):
        return False
    words = NAME_WORD.findall(names)
    if not words or _name_key(words[0]) in LABELS:
        return False
    connectors = PARTICLES | {"of", "for", "on", "the", "and", "et", "al"}
    return all(w[0].isupper() or w.lower() in connectors or re.fullmatch(r"[\u3400-\u9fff]+", w) for w in words)


def author_year_markers(body: str, citations: list[Citation]):
    index = _reference_index(citations)
    for group in PARENTHESES.finditer(body):
        inside = group["inside"]
        if not YEAR_LABEL.search(inside) or re.search(r"\n[ \t]*\n", inside):
            continue
        bare = BARE_YEARS.fullmatch(inside)
        if bare:
            # A year in parentheses is not a citation by itself. Look for a preceding name.
            beginning = max(0, group.start() - 160)
            complex_name = COMPLEX_NARRATIVE.search(body, beginning, group.start())
            if complex_name is not None:
                span = (complex_name.start(), group.end())
                yield BodyMarker(*span, f"cit_author_year_{span[0]}_{span[1]}", span,
                                 CitationConfirmation(reason="UNPARSED"))
                continue
            authors = NARRATIVE.search(body, beginning, group.start())
            if authors is None or _name_key(authors["first"]) in LABELS:
                continue
            surname = _name_key(authors["first"])
            if surname in MONTHS and not (authors["second"] or authors["others"]) and (surname, bare["years"][:4]) not in index:
                continue
            span = (authors.start("first"), group.end())
            for year in YEAR_LABEL.finditer(bare["years"]):
                year_start = group.start("inside") + bare.start("years") + year.start()
                start, end = span if bare["years"] == year.group() else (year_start, year_start + len(year.group()))
                yield _resolve(index, authors, year.group(), start, end, span)
            continue

        for part in re.finditer(r"[^;；]+", inside):
            segment = part.group().strip()
            start = group.start("inside") + part.start() + len(part.group()) - len(part.group().lstrip())
            single_item = part.span() == (0, len(inside))
            item = ITEM.fullmatch(segment)
            if item is None:
                if _looks_like_unparsed_citation(segment):
                    left, right = group.span() if single_item else (start, start + len(segment))
                    yield BodyMarker(left, right, f"cit_author_year_{left}_{right}", group.span(),
                                     CitationConfirmation(reason="UNPARSED"))
                continue
            if _name_key(item["first"]) in LABELS:
                continue
            # May is both a surname and a month. '(May 2020)' is a date; '(May, 2020)' can be reviewed.
            if _name_key(item["first"]) in MONTHS and not (item["second"] or item["others"]):
                separator = segment[item.end("first"):item.start("years")].strip()
                if item.start("first") == 0 and separator not in {",", "，"}:
                    continue
            for year in YEAR_LABEL.finditer(item["years"]):
                year_start = start + item.start("years") + year.start()
                if single_item and item["years"] == year.group():
                    left, right = group.span()
                elif item["years"] == year.group():
                    left, right = start, start + len(segment)
                else:
                    left, right = (start if year.start() == 0 else year_start), year_start + len(year.group())
                yield _resolve(index, item, year.group(), left, right, group.span())
