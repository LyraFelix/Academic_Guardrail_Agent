"""Decode UTF-16 code units exposed by some PDF font maps."""

import re


_SURROGATE = re.compile(r"[\ud800-\udfff]")


def decode_pdf_unicode(text: str) -> tuple[str, int]:
    """Return scalar text and the number of unresolved glyphs in this extraction."""
    if not _SURROGATE.search(text):
        return text, 0

    # A valid pair encodes one non-BMP character. A lone half contains too
    # little information to recover its glyph; leave a visible placeholder.
    decoded = text.encode("utf-16-le", errors="surrogatepass").decode("utf-16-le", errors="replace")
    return decoded, decoded.count("\ufffd") - text.count("\ufffd")
