"""Manuscript-only PDF hints bound to offsets in the ordinary pypdf text."""

from dataclasses import dataclass, field
from math import hypot
import re

from academic_guardrail.core.pdf_unicode import decode_pdf_unicode


SINGLE_NUMBER = re.compile(r"\[[ \t]*(\d+)[ \t]*\]")
_CODE_TOKEN = re.compile(r"\s*[A-Za-z_]\w*(?P<index>\[\d+\])\s*")
_MONO_FONT = re.compile(r"courier|mono|nimbusmon|cmtt|lmtt|consolas|inconsolata", re.I)
_CAPTION = re.compile(r"(?:Fig(?:ure)?\.?|图)\s*\d+[a-z]?\s*[.:：．]", re.I)


@dataclass
class PDFCitationLayout:
    linked: set[int] = field(default_factory=set)
    code_indices: set[int] = field(default_factory=set)
    figures: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class _Run:
    start: int
    text: str
    size: float
    mono: bool


def _citation_rectangles(page):
    """Ignore URL links, section links and explicit page destinations."""
    annotations = page.get("/Annots")
    if not annotations:
        return
    entries = annotations.get_object()
    if not isinstance(entries, list):
        return
    for ref in entries:
        annotation = ref.get_object()
        if not hasattr(annotation, "get") or annotation.get("/Subtype") != "/Link":
            continue
        action = annotation.get("/A")
        destination = annotation.get("/Dest")
        if action:
            action = action.get_object()
            if not hasattr(action, "get") or action.get("/S") != "/GoTo":
                continue
            destination = action.get("/D")
        destination = destination.get_object() if destination is not None else None
        if isinstance(destination, bytes):
            destination = destination.decode("ascii", errors="replace")
        coords = annotation.get("/Rect")
        coords = coords.get_object() if coords is not None else None
        if not isinstance(destination, str) or not destination.lstrip("/").startswith("cite."):
            continue
        if isinstance(coords, list) and len(coords) == 4 and all(isinstance(v, (float, int)) for v in coords):
            x0, y0, x1, y1 = map(float, coords)
            yield min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _widths(font):
    """Use the PDF's simple-font advances; fall back to approximate advances for unembedded fonts."""
    if font and "/Widths" in font:
        first = int(font.get("/FirstChar", 0))
        return {chr(first + i): float(v) / 1000 for i, v in enumerate(font["/Widths"])
                if 0 <= first + i <= 0x10ffff and isinstance(v, (float, int))}
    # Recent pypdf releases ship the Adobe standard-font metrics used by
    # their own extractor. Older releases still work with the printed runs.
    if font:
        try:
            from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS
        except ImportError:
            return {}
        base = str(font.get("/BaseFont", "")).lstrip("/")
        if base in CORE_FONT_METRICS:
            return {char: width / 1000 for char, width in CORE_FONT_METRICS[base].character_widths.items()}
    return {}


def _interrupted_figures(runs, forms):
    """Only splice a drawn figure and its labelled, smaller caption between two parts of a sentence."""
    for first, after in forms:
        previous = next((r for r in reversed(runs[:first]) if r.text.strip()), None)
        i = next((n for n in range(after, len(runs)) if runs[n].text.strip()), len(runs))
        if previous is None or i == len(runs) or not _CAPTION.match(runs[i].text.lstrip()):
            continue
        if previous.text.rstrip().endswith((".", "!", "?", ":", "。", "！", "？")):
            continue
        caption_size = runs[i].size
        if not (0 < caption_size < previous.size * .94):
            continue
        resume = next((r for r in runs[i + 1:] if r.text.strip() and r.size > caption_size * 1.06), None)
        if resume and abs(resume.size - previous.size) <= .05 * previous.size and resume.text.lstrip()[0].islower():
            yield previous.start + len(previous.text), resume.start


def inspect_citation_layout(page, original, page_start, layout):
    """Do not replace the canonical extraction. Drop unalignable visitor hints on this page."""
    rects = list(_citation_rectangles(page))
    runs, forms, open_forms, candidates = [], [], [], []
    # Locate the centre of the printed digits, even if a change of font or
    # text operator splits the number from its brackets.
    digit_centres = {}
    for m in SINGLE_NUMBER.finditer(original):
        count = len(m[1])
        centre = m.start(1) + (count - 1) // 2
        digit_centres[page_start + centre] = (page_start + m.start(), .5 if count % 2 else 1.0)
    font_widths = {}
    offset = page_start
    previous_origin = None
    previous_end = None
    word_gaps = []

    def visit(text, cm, tm, font, size):
        nonlocal offset, previous_origin, previous_end
        if not text:
            return
        text, _ = decode_pdf_unicode(text)
        # Transform from text space to unrotated page space, where /Rect is defined.
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        ax, ay = size * (tm[0] * cm[0] + tm[1] * cm[2]), size * (tm[0] * cm[1] + tm[1] * cm[3])
        bx, by = size * (tm[2] * cm[0] + tm[3] * cm[2]), size * (tm[2] * cm[1] + tm[3] * cm[3])
        descriptor = font.get("/FontDescriptor") if font else None
        flags = descriptor.get_object().get("/Flags", 0) if descriptor else 0
        fixed_pitch = isinstance(flags, int) and flags & 1
        mono = bool(fixed_pitch or (font and _MONO_FONT.search(str(font.get("/BaseFont", "")))))
        runs.append(_Run(offset, text, hypot(bx, by), mono))
        if rects:
            origin = x, y
            # Consecutive Tf/Tj operators may share the original text matrix
            # even though preceding text has advanced the pen on that line.
            if origin == previous_origin and previous_end is not None:
                x, y = previous_end
            if id(font) not in font_widths:
                font_widths[id(font)] = _widths(font)
            widths = font_widths[id(font)]
            advance = 0.0
            gaps = iter(word_gaps) if len(word_gaps) == text.count(" ") else iter(())
            for i, char in enumerate(text):
                fallback = .25 if char in " il.,:;'|!" else .5
                width = widths.get(char, .6 if mono else fallback)
                if char == " ":
                    width = next(gaps, width)
                centre = digit_centres.get(offset + i)
                if centre:
                    start, fraction = centre
                    middle = advance + width * fraction
                    candidates.append((start, x + ax * middle + bx * .30, y + ay * middle + by * .30,
                                       ax, ay, bx, by))
                advance += width
            word_gaps.clear()
            previous_origin = origin
            previous_end = None if text.endswith(("\n", "\r")) else (x + ax * advance, y + ay * advance)
        offset += len(text)

    def before(op, operands, cm, tm):
        if op == b"Do":
            open_forms.append(len(runs))
        elif rects and op == b"TJ" and operands:
            # TeX draws a justified space as a negative TJ displacement. An
            # inferred space in pypdf's text has precisely that advance when
            # the counts agree. Small kerning adjustments are not word gaps.
            word_gaps.extend(-v / 1000 for v in operands[0] if isinstance(v, (float, int)) and v <= -150)

    def after(op, operands, cm, tm):
        if op == b"Do" and open_forms:
            first = open_forms.pop()
            if not open_forms:
                forms.append((first, len(runs)))

    page.extract_text(visitor_text=visit, visitor_operand_before=before, visitor_operand_after=after)
    if "".join(r.text for r in runs) != original:
        return
    visible = [r for r in runs if r.text.strip()]
    for i, run in enumerate(visible):
        # A lone token in an otherwise monospaced manuscript is still prose.
        neighbours = visible[max(0, i - 1):i] + visible[i + 1:i + 2]
        if run.mono and any(not other.mono for other in neighbours):
            token = _CODE_TOKEN.fullmatch(run.text)
            if token:
                layout.code_indices.add(run.start + token.start("index"))
    layout.figures.extend(_interrupted_figures(runs, forms))
    for x0, y0, x1, y1 in rects:
        nearby = []
        for start, x, y, ax, ay, bx, by in candidates:
            # Font kerning and justified spaces can shift our estimate along
            # the baseline. The much tighter perpendicular tolerance keeps
            # neighbouring rows apart. Dropped links still get text parsing.
            tx, ty = abs(ax) * 1.5 + abs(bx) * .12, abs(ay) * 1.5 + abs(by) * .12
            if x0 - tx <= x <= x1 + tx and y0 - ty <= y <= y1 + ty:
                nearby.append((hypot(x - (x0 + x1) / 2, y - (y0 + y1) / 2), start))
        nearby.sort()
        if nearby and (len(nearby) == 1 or nearby[1][0] - nearby[0][0] > 1):
            layout.linked.add(nearby[0][1])
