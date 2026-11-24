"""Check that an installed package contains the Python sources this benchmark records."""

import hashlib
from pathlib import Path

import academic_guardrail


def verify_imported_core():
    """Allow a matching wheel or source import, but never silently run stale core code."""
    expected = Path(__file__).resolve().parents[1] / "src" / "academic_guardrail"
    imported = Path(academic_guardrail.__file__).resolve().parent

    def normalized_hashes(directory):
        # Windows checkouts and wheels may differ only in CRLF versus LF. Keep
        # every other byte and require the complete .py inventory to match.
        return {path.relative_to(directory).as_posix():
                hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                for path in sorted(directory.rglob("*.py"))}

    expected_hashes, imported_hashes = normalized_hashes(expected), normalized_hashes(imported)
    if not expected_hashes or imported_hashes != expected_hashes:
        changed = sorted(name for name in set(expected_hashes) | set(imported_hashes)
                         if expected_hashes.get(name) != imported_hashes.get(name))
        raise ValueError("Imported core differs from checkout Python sources: " + ", ".join(changed[:5]))
    return {"path": str(imported), "matches_checkout": True,
            "normalization": "CRLF to LF; complete .py inventory", "normalized_sha256": imported_hashes}
