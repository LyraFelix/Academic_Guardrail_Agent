"""Boundaries for quoted IEEE article titles and explicitly labelled PDF sections."""
import re


QUOTED_ARTICLE = re.compile(r'^([^"“”]+?),\s*(?:“([^”]+)”|"([^"]+)")(.*)$')
SECTION_LINE = re.compile(r"(?m)^(?:[IVXLCDM]+|[A-Z])\.[ \t]+([^\n]+)\n")
RUN_IN_HEADING = re.compile(r"(?m)^[a-z]\)[ \t]+([^:\n]+):[ \t]*")
TITLE_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or",
               "the", "to", "under", "with", "without"}


def quoted_article(text: str) -> tuple[str, str, str] | None:
    """Read author, title and publication fields; a period in an initial or title is literal."""
    match = QUOTED_ARTICLE.fullmatch(text)
    if not match:
        return None
    authors, curly_title, straight_title, publication = match.groups()
    # In "Brown. A comparison of labels, \"yes\" and \"no\".", the first period has
    # already ended the author list. Preserve the ordinary unquoted-title parser.
    full_stops = re.findall(r"\b([^\W\d_]{2,})\.(?=\s|$)", authors)
    if any(word.casefold() not in {"al", "jr", "sr", "st", "inc", "ltd"} for word in full_stops):
        return None
    title = (curly_title or straight_title).rstrip(",").strip()
    if not title:
        return None
    # PDF/Word extraction can wrap hyphenated compounds, including "Self-\nrefine".
    title = re.sub(r"(?<=\w)-\s+(?=\w)", "-", title)
    return authors.strip(), title, publication


def is_title_line(line: str) -> bool:
    """Accept title-cased labels. A numbered sentence or citation must remain normal prose."""
    if re.search(r"[.!?;\[\]]", line):
        return False
    words = re.findall(r"[^\W\d_]+", line)
    return bool(words) and all(w[0].isupper() or w in TITLE_WORDS for w in words)


def pdf_heading_ends(body: str):
    """Set sentence boundaries after IEEE section labels, without modifying source text."""
    for match in SECTION_LINE.finditer(body):
        if not is_title_line(match[1]):
            continue
        end = match.end()
        # A short final fragment can wrap onto the next line of a narrow PDF column.
        next_end = body.find("\n", end)
        if next_end != -1:
            next_line = body[end:next_end].strip()
            if len(next_line.split()) <= 3 and is_title_line(next_line):
                end = next_end + 1
        yield end
    for match in RUN_IN_HEADING.finditer(body):
        if is_title_line(match[1]):
            yield match.end()
