"""Shared, self-contained presentation for audit and review reports."""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from importlib.resources import files
from math import cos, radians, sin, tau
from random import Random

# Geometry is in a 620 × 336 plane. Marks use the same projection as their orbit.
_WIDTH, _HEIGHT = 620, 336
_TILT = radians(-14)
_ORBITS = ((100, 45, 7), (157, 70, 11), (216, 96, 15), (278, 124, 19))
_PRIORITY = {"danger": 0, "warning": 1, "notice": 2, "pass": 3, "neutral": 4}


def _project(x: float, y: float) -> tuple[float, float]:
    return (50 + 100 * (x * cos(_TILT) - y * sin(_TILT)) / _WIDTH,
            50 + 100 * (x * sin(_TILT) + y * cos(_TILT)) / _HEIGHT)


def _dust_css() -> str:
    """Paint a deterministic background once. Only the separately rendered nodes are data."""
    rng = Random(4217)
    layers = []
    for layer, count in (("sky-field", 95), ("sky-disk", 370), ("sky-grain", 220)):
        positions = []
        for _ in range(count):
            if layer == "sky-field":
                x, y = rng.uniform(1, 99), rng.uniform(3, 97)
            else:
                radius = rng.random() ** .78
                angle = radius * 5.7 + rng.randrange(3) * tau / 3 + rng.gauss(0, .22)
                x, y = _project(268 * radius * cos(angle) + rng.gauss(0, 4),
                                97 * radius * sin(angle) + rng.gauss(0, 5))
            positions.append(f"{x:.2f}cqw {y:.2f}cqh")
        layers.append(f".{layer} {{ box-shadow: {','.join(positions)} }}")
    return "\n".join(layers)


REPORT_CSS = files(__package__).joinpath("report.css").read_text(encoding="utf-8") + _dust_css()

BACK_TO_TOP = (
    '<div class="back-to-top-rail"><a class="back-to-top" href="#report-top" draggable="false" '
    'aria-label="回到顶部" title="回到顶部"><span class="top-arrow" aria-hidden="true"></span></a></div>'
)


@dataclass(frozen=True)
class ReportMark:
    """One real record and its short display status. A missing target is read-only."""
    name: str
    status: str
    tone: str
    target: str = ""
    preview: str = ""


def _orbit_map(marks: Sequence[ReportMark], name: str) -> tuple[str, str]:
    if not marks:
        return "", ""
    slots = []
    rings = []
    for rx, ry, count in _ORBITS:
        rings.append(f'<i class="orbit" style="width:{200*rx/_WIDTH:.2f}%;height:{200*ry/_HEIGHT:.2f}%"></i>')
        for n in range(count):
            angle = tau * n / count + .14
            slots.append(_project(rx * cos(angle), ry * sin(angle)))

    # Keep representative statuses on three well-separated positions. The other
    # marks spread across the rings, including when a paper contains only a few.
    representatives = {}
    for i, mark in enumerate(marks):
        representatives.setdefault((mark.tone, mark.status), i)
    featured = sorted(representatives.values(), key=lambda i: _PRIORITY.get(marks[i].tone, 4))[:3]
    spotlight_slots = (20, 29, 40)[:len(featured)]
    layout = dict(zip(featured, spotlight_slots))
    unused = ((17 * i + 6) % len(slots) for i in range(len(slots)))
    available = (slot for slot in unused if slot not in spotlight_slots)
    remaining = (i for i in range(len(marks)) if i not in featured)
    layout.update(zip(remaining, available))

    points = []
    for i, slot in sorted(layout.items()):
        mark = marks[i]
        x, y = slots[slot]
        tone = mark.tone if mark.tone in _PRIORITY else "neutral"
        state = " featured" if i in featured else ""
        label = escape(f"{mark.name} · {mark.status}")
        attrs = (f'class="sky-node{state}" data-tone="{tone}" aria-label="{label}" '
                 f'style="left:{x:.2f}%;top:{y:.2f}%"')
        tag = "a" if mark.target else "span"
        if mark.target:
            attrs += f' href="#{escape(mark.target)}" data-sky-link'
        else:
            attrs += ' role="img"'
        preview = " ".join(mark.preview.split())
        readout = ""
        if preview:
            snippet = preview if len(preview) <= 170 else preview[:169].rstrip() + "…"
            attrs += f' aria-describedby="sky-preview-{i+1}"'
            readout = (f'<div class="sky-peek"><strong data-tone="{tone}">{label}</strong>'
                       f'<span id="sky-preview-{i+1}">{escape(snippet)}</span></div>')
        lead = " lead" if i == featured[0] else ""
        points.append(f'<div class="sky-entry{lead}"><{tag} {attrs}><i class="star-light" aria-hidden="true"></i>'
                      f'<span class="star-label" aria-hidden="true">{label}</span></{tag}>{readout}</div>')

    field = ('<div class="sky-backdrop" aria-hidden="true"><i class="sky-mist"></i>'
             '<i class="sky-field"></i><i class="sky-disk"></i><i class="sky-grain"></i>'
             + "".join(rings) + '<i class="sky-core"></i></div>')
    summary = f'{len(layout)} / {len(marks)}' if len(marks) > len(layout) else str(len(marks))
    interactive = any(m.target for m in marks)
    hint = "选择星点可查看记录" if interactive else "已保存审查链"
    legend = f'<figcaption><strong>{escape(name)}</strong><span>{summary} · {hint}</span></figcaption>'
    chart = (f'<figure class="sky-map" aria-label="{escape(name)}">' + legend + '<div class="orbit-stage">'
             + field + "".join(points) + '</div></figure>')
    jump = ""
    if marks[featured[0]].target:
        mark = marks[featured[0]]
        jump = (f'<a class="cover-jump" data-sky-link href="#{escape(mark.target)}">'
                f'查看{escape(mark.status)}记录<span aria-hidden="true">↓</span></a>')
    return chart, jump


def report_masthead(title: str, *, kind: str, subject: str = "", metrics: tuple = (),
                    action_html: str = "", marks: Sequence[ReportMark] = (),
                    map_name: str = "引用星图") -> str:
    """Render report data and navigation; action_html is supplied by the renderer."""
    totals = "".join(f'<div><dt>{escape(str(label))}</dt><dd>{escape(str(value))}</dd></div>'
                     for label, value in metrics)
    file_line = f'<p class="cover-subject">{escape(subject)}</p>' if subject else ""
    figures = f'<dl class="cover-metrics">{totals}</dl>' if totals else ""
    chart, jump = _orbit_map(marks, map_name)
    heading = escape(title)
    if title[:4] in {"论文引用", "稿件引用", "参考文献", "断言审查"} and len(title) > 4:
        heading = escape(title[:4]) + '<span>' + escape(title[4:]) + '</span>'
    return (
        '<header class="masthead" id="report-top" tabindex="-1"><div class="brand-bar">'
        '<span class="brand"><i class="brand-mark" aria-hidden="true"></i>Academic Guardrail</span>'
        '<div class="brand-actions"><label class="theme-option"><input type="checkbox" id="theme-toggle">'
        f'<span>浅色阅读</span></label>{action_html}</div></div>'
        '<div class="report-cover"><div class="cover-copy">'
        f'<p class="cover-kind">{escape(kind)}</p><h1>{heading}</h1>{file_line}'
        f'{figures}{jump}</div>{chart}</div></header>'
    )
