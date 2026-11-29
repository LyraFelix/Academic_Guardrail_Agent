"""Index user-supplied papers, resolve identity, and retain traceable body passages."""

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Optional

from academic_guardrail.core.exceptions import ParserError
from academic_guardrail.core.identifiers import frontmatter_dois
from academic_guardrail.core.models import Citation, PaperRecord, ParseDiagnostic
from academic_guardrail.core.paper_sections import appendix_range, first_bibliography, printed_title
from academic_guardrail.core.passages import build_passages
from academic_guardrail.core.ref_resolver import ReferenceResolver
from academic_guardrail.core.text_extraction import read_document

ABSTRACT = re.compile(r"(?im)^[ \t]*(?:abstract\b|摘要)[ \t]*[:：]?[ \t]*\n?")
SECTION = re.compile(r"(?im)^[ \t]*(?:\d+[.)]?\s+)?(?:introduction|methods|results|discussion|引言|方法|结果|讨论)\b")
# PDF line wrapping can place an ordinary word such as "results" at line start.
# Unnumbered headings must occupy the whole line. Numbered headings may have
# subtitles, such as "1. Introduction and Motivating Work".
SECTION_NAMES = r"(?:introduction|methods|results|discussion|引言|方法|结果|讨论)"
ABSTRACT_SECTION_END = re.compile(
    rf"(?im)^[ \t]*(?:\d+(?:\.\d+)*[.)]?[ \t]+{SECTION_NAMES}\b[^\n]*"
    rf"|{SECTION_NAMES}[ \t]*[:：]?[ \t]*)$"
)


def _text_identity(body, lines, first_break, abstract_marker, section):
    """Read plain-text and Word front matter when no printed PDF layout is available."""
    title = lines[0].group().strip().lstrip("# ")
    title = re.sub(r"^(?:title|题名|标题)\s*[:：]\s*", "", title, flags=re.I)

    header_end = min([1500, len(body), *([first_break.start()] if first_break else []), *([abstract_marker.start()] if abstract_marker else []),
                      *([section.start()] if section else [])])
    header = body[:header_end]
    # Only the front matter is eligible. A DOI in references or a retrieved
    # passage cannot identify the containing article.
    doi_region_end = min([1500, len(body), *([abstract_marker.start()] if abstract_marker else []),
                          *([section.start()] if section else [])])
    # A labeled DOI can follow a blank line within front matter. Restrict
    # this extension to identifier lines, not prose that cites another DOI.
    dois = frontmatter_dois(body[:doi_region_end].splitlines(), {lines[0].group().strip()})
    # A study period in the title need not be the publication year.
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", header[lines[0].end():])
    year = int(year_match.group()) if year_match else None
    authors = []
    if len(lines) > 1 and lines[1].start() < header_end:
        author_line = lines[1].group().strip()
        author_line = re.sub(r"^(?:authors?|作者)\s*[:：]\s*", "", author_line, flags=re.I)
        if len(author_line) < 150 and not re.search(r"abstract|摘要|doi|university|大学|^(?:year|年份)\s*[:：]|^\d{4}$", author_line, re.I):
            authors = [value.strip() for value in re.split(r"[,;，；]", author_line) if value.strip()]
    return title, authors, year, dois


def _title_identity(title):
    """Allow typographic differences, preserving words, numbers and meaningful symbols."""
    text = unicodedata.normalize("NFKC", title or "").casefold()
    # A punctuation-only comparison would collapse -5 into 5 or 1.2 into 12.
    text = re.sub(r"(?<!\w)-(?=\d)", "−", text)
    return "".join(re.findall(r"(?<=\d)[.,:/–-](?=\d)|[^\W_]|[+%±×÷=<>¬−]", text))


def _full_name_parts(name):
    """Compare two explicitly spelled name parts, allowing reversed display order."""
    parts = name.replace(",", " ").split()
    if len(parts) != 2 or any(len(p) < 2 or not p.isalpha() or not p[0].isupper() for p in parts):
        return None
    return sorted(unicodedata.normalize("NFC", part).casefold() for part in parts)


class LocalRefStore:
    """No full-text or filename hit may stand in for the paper's own identity."""

    def __init__(self, refs_dir: Optional[str] = None, excluded_paths=()):
        self.refs_dir = refs_dir
        self.records: list[PaperRecord] = []
        self.diagnostics: list[ParseDiagnostic] = []
        self.resolver = ReferenceResolver()
        if refs_dir:
            root = Path(refs_dir).resolve()
            if not root.is_dir():
                self.diagnostics.append(ParseDiagnostic(code="LOCAL_DIRECTORY_UNREADABLE", message=f"参考文献目录不存在或不是文件夹：{refs_dir}"))
                return
            excluded = {Path(path).resolve() for path in excluded_paths}
            for path in sorted(root.rglob("*")):
                if path.is_file() and path.suffix.lower() in {".txt", ".md", ".docx", ".pdf"} and path.resolve() not in excluded:
                    if not path.resolve().is_relative_to(root):
                        self.diagnostics.append(ParseDiagnostic(
                            code="LOCAL_FILE_OUTSIDE_ROOT", message=f"参考文献路径指向目录以外：{path}"))
                        continue
                    record = self.extract_paper_record(str(path))
                    if record:
                        self.records.append(record)

    def extract_paper_record(self, path: str, *, source_bytes: bytes | None = None) -> Optional[PaperRecord]:
        """Use the same identity/body parser for indexing and a pinned-file lookup."""
        selected_path = Path(path)
        return self._extract_paper_record(path, selected_path.name, selected_path.suffix.lower(),
                                          source_bytes=source_bytes)

    def _extract_paper_record(self, path: str, filename: str, ext: str,
                              *, source_bytes: bytes | None = None) -> Optional[PaperRecord]:
        try:
            raw_bytes = Path(path).read_bytes() if source_bytes is None else source_bytes
            document = read_document(path, source_bytes=raw_bytes, with_pdf_identity=ext == ".pdf")
        except (ParserError, OSError) as exc:
            self.diagnostics.append(ParseDiagnostic(code="LOCAL_FILE_UNREADABLE", message=str(exc)))
            return None
        self.diagnostics.extend(document.diagnostics)
        text = document.text
        if not text.strip():
            self.diagnostics.append(ParseDiagnostic(code="LOCAL_FILE_EMPTY", message=f"文件没有可提取文本：{path}"))
            return None
        bibliography = first_bibliography(text)
        body_end = bibliography.start() if bibliography else len(text)
        body = text[:body_end]
        lines = list(re.finditer(r"(?m)^.*\S.*$", body))
        if not lines:
            return None
        abstract_marker = ABSTRACT.search(body)
        section = SECTION.search(body)
        first_break = re.search(r"\n[ \t]*\n", body)
        if document.pdf_identity is not None:
            identity = document.pdf_identity
            title, authors, year, dois = identity.title, identity.authors, identity.year, identity.dois
        else:
            title, authors, year, dois = _text_identity(body, lines, first_break, abstract_marker, section)
        doi = next(iter(dois)) if len(dois) == 1 else None
        if len(dois) > 1:
            self.diagnostics.append(ParseDiagnostic(code="AMBIGUOUS_LOCAL_DOI", message=f"文件首页元数据包含多个 DOI，未选择其一：{path}"))
        abstract, abstract_location = "", None
        if abstract_marker:
            tail = body[abstract_marker.end():]
            stop = re.search(r"\n\s*\n", tail)
            next_section = ABSTRACT_SECTION_END.search(tail)
            finish = min([len(tail), *([stop.start()] if stop else []),
                          *([next_section.start()] if next_section else [])])
            abstract = tail[:finish].strip()
            if abstract:
                start = abstract_marker.end() + len(tail[:finish]) - len(tail[:finish].lstrip())
                abstract_location = document.location(start, start + len(abstract))
        # Keep the real abstract distinct from the full body; no first-500-char
        # fallback can masquerade as an abstract.
        text_start = abstract_marker.end() if abstract_marker else (section.start() if section else first_break.end() if first_break else lines[0].end())
        passages = build_passages(document, text_start, body_end)
        appendix = appendix_range(document, bibliography)
        if appendix:
            passages.extend(build_passages(document, *appendix))
        return PaperRecord(filename=filename, filepath=document.file_path, title=title,
                           authors=authors, year=year,
                           doi=doi, doi_candidates=sorted(dois), abstract=abstract,
                           abstract_location=abstract_location, title_passage=printed_title(document, title, text_start),
                           fulltext=text,
                           source_sha256=hashlib.sha256(raw_bytes).hexdigest(),
                           passages=passages)

    def select_candidate(self, citation: Citation) -> Optional[dict]:
        """Unlike find_match, this keeps ambiguity visible to the service."""
        target_doi = self.resolver.normalize_doi(citation.doi)
        exact, same_titles, similar_titles = [], [], []
        target_title = _title_identity(citation.title)
        for record in self.records:
            own_doi = self.resolver.normalize_doi(record.doi)
            if target_doi and own_doi is None and not record.doi_candidates:
                # A known target DOI cannot be replaced by a title-only guess.
                continue
            if target_doi and record.doi_candidates and target_doi not in record.doi_candidates:
                continue
            if target_doi and own_doi and target_doi != own_doi:
                continue
            candidate = record.model_dump()
            candidate["source"] = record.filepath
            if target_doi and own_doi == target_doi:
                # A supplied title that strongly disagrees is a metadata conflict.
                if self.resolver.doi_title_conflict(citation.title, record.title):
                    continue
                exact.append(candidate)
                continue
            # Known author/year conflicts cannot vanish through score renormalization.
            if citation.authors and record.authors:
                # A shared given name or coauthor cannot override two different,
                # fully spelled first authors. Leave initials to the existing matcher.
                cited_first = _full_name_parts(citation.authors[0])
                local_first = _full_name_parts(record.authors[0])
                if cited_first and local_first and cited_first != local_first:
                    continue
                if self.resolver._calc_author_score(citation, candidate) == 0:
                    continue
            if citation.year and record.year and abs(citation.year - record.year) > 1:
                continue
            if target_title and target_title == _title_identity(record.title):
                same_titles.append(candidate)
            else:
                similar_titles.append(candidate)
        if exact:
            best = exact[0]
            best.update(match_score=1.0, match_confidence="HIGH", resolution_metadata={"resolver": "local_exact_doi"})
            if len(exact) > 1:
                best.update(is_uncertain=True, match_confidence="UNCERTAIN", ambiguous_candidates=[
                    {"title": item["title"], "doi": item["doi"], "source": item["filepath"], "score": 1.0} for item in exact])
            return best
        # Related papers can have the same authors and year, sometimes differing
        # only in a population or a part number. Fuzzy matches are suggestions.
        best = self.resolver.select_best_candidate(citation, same_titles or similar_titles, deduplicate=False)
        if best and not same_titles and not best.get("is_uncertain"):
            best.update(is_uncertain=True, match_confidence="UNCERTAIN", ambiguous_candidates=[{
                "title": best["title"], "doi": best.get("doi"), "source": best["filepath"], "score": best["match_score"]}])
            best["resolution_metadata"]["reason"] = "LOCAL_TITLE_DIFFERS"
        if best and len(best.get("doi_candidates", [])) > 1:
            best.update(is_uncertain=True, match_confidence="UNCERTAIN", ambiguous_candidates=[
                {"title": best["title"], "doi": doi, "source": best["filepath"], "score": best["match_score"]}
                for doi in best["doi_candidates"]])
        return best

    def find_match(self, citation: Citation) -> Optional[dict]:
        match = self.select_candidate(citation)
        return match if match and not match.get("is_uncertain") else None

    def find_abstract_for_citation(self, title: str, raw_text: str):
        """Compatibility adapter. New service code uses the structured passages."""
        match = self.find_match(Citation(id="local", title=title or raw_text, raw_text=raw_text))
        if not match:
            return None
        return (match.get("abstract") or match.get("fulltext") or "").strip(), match["filename"], match["match_score"]
