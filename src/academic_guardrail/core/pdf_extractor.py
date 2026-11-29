"""Unified PDF text extraction utility using pypdf.

Single source-of-truth for PDF reading across all modules.
Both the document parser and the local reference store use this extractor
to avoid maintaining two separate PDF dependencies.
"""

import logging
from io import BytesIO
from typing import List

from academic_guardrail.core.pdf_citation_layout import PDFCitationLayout, inspect_citation_layout
from academic_guardrail.core.pdf_unicode import decode_pdf_unicode

logger = logging.getLogger(__name__)

try:
    import pypdf
    _HAS_PYPDF = True
except ImportError:
    _HAS_PYPDF = False
    logger.warning(
        "[academic_guardrail] pypdf is not installed. PDF parsing will be unavailable. "
        "Run: pip install pypdf"
    )


class PDFTextExtractor:
    """Extracts plain text from PDF files using pypdf.

    Usage::

        text = PDFTextExtractor.extract(path)
        if text is None:
            # pypdf not installed or file unreadable
            ...
    """

    @staticmethod
    def extract_pages(file_path: str, *, source_bytes: bytes | None = None) -> List[str]:
        """Keep every physical page, including pages with no extractable text."""
        pages, _ = PDFTextExtractor.read(file_path, source_bytes=source_bytes)
        return pages

    @staticmethod
    def read(file_path: str, *, source_bytes: bytes | None = None, with_identity=False,
             invalid_glyphs_by_page: dict[int, int] | None = None, citation_layout: PDFCitationLayout | None = None):
        """Read the first page's identity only when indexing a reference paper."""
        from academic_guardrail.core.pdf_identity import first_page_identity

        if not _HAS_PYPDF:
            raise RuntimeError(
                "pypdf is required for PDF parsing. "
                "Install it with: pip install pypdf"
            )
        reader = pypdf.PdfReader(BytesIO(source_bytes) if source_bytes is not None else file_path)
        pages, identity = [], None
        offset = 0
        for number, page in enumerate(reader.pages):
            if number == 0 and with_identity:
                text, identity = first_page_identity(page, reader.metadata)
            else:
                text = page.extract_text() or ""
            decoded, unresolved = decode_pdf_unicode(text)
            pages.append(decoded)
            if citation_layout is not None and "[" in decoded:
                try:
                    inspect_citation_layout(page, decoded, offset, citation_layout)
                except (AttributeError, KeyError, TypeError, ValueError, pypdf.errors.PdfReadError) as exc:
                    # Optional navigation/font data must not block an otherwise readable manuscript.
                    logger.debug("Skipped unusable citation layout on PDF page %s: %s", number + 1, exc)
            offset += len(decoded) + 2  # Same physical-page separator as read_document.
            if unresolved and invalid_glyphs_by_page is not None:
                invalid_glyphs_by_page[number + 1] = unresolved
        return pages, identity

    @staticmethod
    def extract(file_path: str, *, source_bytes: bytes | None = None) -> str:
        """Compatibility view. Page labels must never pollute paper metadata."""
        return "\n\n".join(PDFTextExtractor.extract_pages(file_path, source_bytes=source_bytes))
