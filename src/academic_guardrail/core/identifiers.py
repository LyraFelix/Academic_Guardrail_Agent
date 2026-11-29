"""DOI extraction shared by bibliography and local-paper readers."""

import re
from urllib.parse import unquote, urlsplit

# Legacy SICI identifiers contain a page and article ID in angle brackets. Keep
# that field for SICI only so an ordinary DOI still stops before an HTML tag.
DOI_SUFFIX = r"[-._;()/:A-Za-z0-9]+"
SICI_SUFFIX = rf"\(SICI\){DOI_SUFFIX}<[A-Za-z0-9.-]+::[A-Za-z0-9.-]+>{DOI_SUFFIX}"
DOI_REGEX = re.compile(rf"10\.\d{{4,9}}/(?:{SICI_SUFFIX}|{DOI_SUFFIX})", re.ASCII | re.I)


def normalize_doi(value: str | None) -> str | None:
    """Recognize a complete DOI or resolver URL; keep URI escaping out of the identifier."""
    if not isinstance(value, str):
        return None
    candidate = re.sub(r"^doi\s*[:：]\s*", "", value.strip(), flags=re.I)
    if re.match(r"^https?://(?:dx\.)?doi\.org/", candidate, re.I):
        candidate = unquote(urlsplit(candidate).path[1:])
    if re.fullmatch(r"10\.[0-9]{4,9}/\S+", candidate):
        return candidate.lower()
    return None


def clean_doi(value: str) -> str:
    """Remove sentence punctuation and unmatched closing parentheses only."""
    value = value.rstrip(".,;:!?")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1].rstrip(".,;:!?")
    return value


def extract_doi(text: str):
    match = DOI_REGEX.search(text)
    return clean_doi(match.group()) if match else None


DOI_LABEL = re.compile(r"\bdoi\s*[:：]?\s*(?=10\.)|https?://(?:dx\.)?doi\.org/", re.I)
BYLINE = re.compile(r"(?:[A-Z][\w’'.-]*\s+){1,4}[A-Z][\w’'.-]*")
PUBLICATION = re.compile(r"^(?:(?:international\s+)?journal of\b|proceedings of\b|vol(?:ume|\.)\s*\d|(?:19|20)\d\d\b)", re.I)


def frontmatter_dois(lines, title_lines=()):
    """Accept an identifier field on its own, or alongside a title, byline or publication field."""
    own, related = set(), set()
    for line in lines:
        line = line.strip()
        label = DOI_LABEL.search(line)
        prefix = line[:label.start()].strip(" \t|,;:.–—-") if label else ""
        target = related if prefix.lower() == "related" else own
        names = re.split(r"\s*(?:,|;|\band\b|&)\s*", prefix)
        if (prefix and target is own and line not in title_lines and not PUBLICATION.match(prefix)
                and not all(BYLINE.fullmatch(name) for name in names)):
            continue
        if label or DOI_REGEX.match(line):
            value = line[label.end():] if label else line
            target.update(clean_doi(match.group()).lower() for match in DOI_REGEX.finditer(value))
        elif (line not in title_lines and line.endswith((".", "。")) and
              len(re.findall(r"\b[a-z]{2,}\b", line)) >= 2 and not PUBLICATION.match(line)):
            break
    # A second, explicitly related ID is evidence of ambiguity, not an alternate
    # identity. A related ID with no primary ID identifies no local paper.
    return own | related if own else set()
