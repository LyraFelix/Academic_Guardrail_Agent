"""Self-contained reports. Imported data is escaped at the output boundary."""

import html
from base64 import b64encode
from hashlib import sha256
from importlib.resources import files
import ntpath
import re
import stat
from pathlib import Path
from urllib.parse import quote

from academic_guardrail.core.models import DocumentAuditReport, RiskLevel
from academic_guardrail.core.report_layout import BACK_TO_TOP, REPORT_CSS, ReportMark, report_masthead
from academic_guardrail.core.atomic_file import atomic_text_file
from academic_guardrail.core.result_formatter import format_counts, format_diagnostic, format_location

SCOPE = (
    "PASS 仅用于未触发风险的元数据核查；正文语义检查至少标为 NOTICE，需要人工阅读。"
    "TEXT_ALIGNED 仅表示已检查的文字相符，相似度不是真实性概率。"
    "这些结果不代表论文或断言的科学正确性。"
    "未发现撤稿记录不等于确认从未撤稿；请结合来源、检索范围与人工阅读判断。"
)
EMPTY = "未提取到引用；当前没有可核查条目，不代表文档已通过审查。"
MARKDOWN_TITLE = "# 🛡️ 学术论文引用与断言审查报告 (Academic Guardrail Report)"
STATIC_HTML_PREFIX = "<!DOCTYPE html>\n<!-- Academic Guardrail static audit report -->"
RETRACTION_LABELS = {
    "CONFIRMED": "已确认撤稿", "SUSPECTED": "疑似撤稿，需复核",
    "NO_RECORD": "本次查询未发现撤稿记录", "NOT_CHECKED": "未完成撤稿检查",
}

# Reports are single files, including when generated from an installed wheel.
CSS = REPORT_CSS
SCRIPT = files(__package__).joinpath("report_filters.js").read_text(encoding="utf-8")
SCRIPT_HASH = b64encode(sha256(SCRIPT.encode("utf-8")).digest()).decode("ascii")
RISK_LABELS = {"pass": "通过", "notice": "提示", "warning": "警告", "danger": "高风险"}


def _text(value):
    """Enums and missing values have stable display forms."""
    return str(getattr(value, "value", value)) if value is not None else "未提供"


def _escape(value):
    return html.escape(_text(value), quote=True)


def _markdown(value):
    """Neutralize raw HTML and Markdown syntax in imported data."""
    text = re.sub(r"([\\`*{}\[\]()#+!|>~-])", r"\\\1", _escape(value)).replace("\n", " ")
    # Intraword underscores (citation IDs) and periods need no escaping.
    return re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", text)


def _source_text(source):
    # Also accept dictionaries from earlier serialized source records.
    get = source.get if isinstance(source, dict) else lambda key: getattr(source, key, None)
    retracted = get("is_retracted")
    finding = "未提供" if retracted is None else ("是" if retracted else "否")
    return " | ".join(_text(get(key)) for key in ("source", "kind", "identifier", "detail")) + f" | 撤稿标记: {finding}"


def _retraction(result):
    status = _text(getattr(result, "retraction_status", "NOT_CHECKED"))
    return f"{status} · {RETRACTION_LABELS.get(status, '未知状态')}"


def _doi_html(doi):
    if not doi:
        return "无 DOI 记录"
    if str(doi).startswith("cnki.local"):
        return f"本地文献标识：{_escape(doi)}"
    # Fixed origin and encoded path: imported identifiers never become markup.
    target = "https://doi.org/" + quote(str(doi), safe="/")
    return f'<a href="{_escape(target)}" target="_blank" rel="noopener noreferrer">{_escape(doi)}</a>'


def _can_refresh_static_report(path: Path) -> bool:
    """Keep drafts, third-party pages and client-reviewed reports intact."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISREG(info.st_mode):
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            header = stream.read(16384)
        if path.suffix.lower() == ".md":
            if header.startswith(MARKDOWN_TITLE + "\n**审计文件**: "):
                return True
        elif header.startswith(STATIC_HTML_PREFIX + "\n"):
            return True
        elif (header.startswith('<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="UTF-8">')
              and "<title>引用核查报告 · " in header[:1024]
              and re.search(r'<p class="muted">服务端 · [^<]*</p><p class="scope">', header)):
            # Prior to the HTML marker, static reports placed the rule scope
            # directly after the mode. Manuscript reports insert a review section.
            return True
    raise FileExistsError(f"目标已存在，无法识别为本项目的静态报告，请选择新的输出路径：{path}")


def write_static_report(destination: Path, content: str) -> None:
    with atomic_text_file(destination, replace_if=_can_refresh_static_report) as handle:
        handle.write(content)


class ReportGenerator:
    """Render service results without adding new verification conclusions."""

    def generate_markdown(self, report: DocumentAuditReport) -> str:
        lines = [MARKDOWN_TITLE,
                 f"**审计文件**: {_markdown(ntpath.basename(report.document_path))}",
                 f"**核查模式**: {'离线' if getattr(report, 'offline', False) else '在线（以实际来源为准）'}",
                 f"**核查计数**: {_markdown(format_counts(report))}",
                 f"**结果等级**: PASS: {report.passed_count} | "
                 f"NOTICE: {report.notice_count} | WARNING: {report.warning_count} | DANGER: {report.danger_count}",
                 "", SCOPE, ""]
        if not report.results:
            lines.append(EMPTY)
        for diagnostic in report.parse_diagnostics:
            lines.append(f"- **解析 / 文件提示**: {_markdown(format_diagnostic(diagnostic))}")
        for result in report.results:
            title = result.verified_title or result.citation.title or result.citation.raw_text
            lines.extend([f"## {_markdown(result.citation.id)} · {_markdown(title)}",
                          f"- **状态 / 风险**: {_markdown(result.status)} / {_markdown(result.risk_level)}",
                          f"- **原始引用**: {_markdown(result.citation.raw_text)}",
                          f"- **位置**: {_markdown(result.citation.location_info)}",
                          f"- **DOI / 标识符**: {_markdown(result.verified_doi or result.citation.doi)}",
                          f"- **撤稿检查**: {_markdown(_retraction(result))}",
                          f"- **说明**: {_markdown(result.message)}"])
            if result.claim:
                lines.append(f"- **引用位置**: {_markdown(result.claim.occurrence_id)} · {_markdown(format_location(result.claim.location))}")
                lines.append(f"- **正文断言**: {_markdown(result.claim.claim_sentence)}")
            if result.retraction_info:
                lines.append(f"- **撤稿说明**: {_markdown(result.retraction_info)}")
            lines.append(f"- **核查范围**: {_markdown(result.verification_scope)}")
            lines.append(f"- **证据状态**: {_markdown(result.evidence_status)}")
            lines.append(f"- **文本检索**: {_markdown(result.retrieval_status)}")
            if result.alignment_state:
                lines.append(f"- **语义复核状态**: {_markdown(result.alignment_state)}")
            for item in result.semantic_findings:
                lines.append(f"- **语义提示 [{_markdown(item.code)} / {_markdown(item.severity)}]**: {_markdown(item.message)}")
                lines.append(f"- **触发断言**: {_markdown(item.claim_text)}")
                lines.append(f"- **触发原文**: {_markdown(item.evidence_text)}")
                lines.append(f"- **原文位置**: {_markdown(item.evidence_source)} · {_markdown(format_location(item.evidence_location))}")
            if result.failure_reason:
                lines.append(f"- **查询异常**: {_markdown(result.failure_reason)}")
            if result.evidence_text:
                lines.append(f"- **证据片段**: {_markdown(result.evidence_text)}")
                lines.append(f"- **文本来源**: {_markdown(result.text_source)} · {_markdown(format_location(result.evidence_location))}")
            if result.abstract_tldr and result.abstract_tldr != result.evidence_text:
                lines.append(f"- **文献摘要（背景信息）**: {_markdown(result.abstract_tldr)}")
            for source in getattr(result, "sources", []) or []:
                lines.append(f"- **来源**: {_markdown(_source_text(source))}")
            lines.append("")
        return "\n".join(lines)

    def _card(self, result, index: int, client_review_html: str = ""):
        title = result.verified_title or result.citation.title or result.citation.raw_text
        risk = result.risk_level.name.lower()
        status_label = "规则及元数据核查状态" if client_review_html else "核查状态"
        fields = [("原始引用", result.citation.raw_text), ("条目位置", result.citation.location_info),
                  (status_label, result.status), ("撤稿检查", _retraction(result)), ("说明", result.message)]
        for label, attribute in (("证据状态", "evidence_status"), ("失败原因", "failure_reason"),
                                 ("撤稿说明", "retraction_info"), ("核查范围", "verification_scope"),
                                 ("元数据匹配分数", "reference_confidence"), ("检索相似度（非真实性概率）", "claim_alignment_score"),
                                 ("对齐状态", "alignment_state"), ("对齐引擎", "alignment_engine"), ("语义模式", "semantic_mode"),
                                 ("文本检索", "retrieval_status"), ("文本来源", "text_source")):
            value = getattr(result, attribute, None)
            if value is not None:
                fields.append((label, value))
        details = "".join(f"<dt>{label}</dt><dd>{_escape(value)}</dd>" for label, value in fields)
        metadata = f"<dl>{details}<dt>DOI / 标识符</dt><dd>{_doi_html(result.verified_doi or result.citation.doi)}</dd></dl>"
        parts = [f'<article class="citation-card" id="record-{index}" tabindex="-1" data-risk="{_escape(risk)}"><div class="item-head">',
                 f'<span class="item-kicker">记录 {index:02d} · 文献 · {_escape(result.citation.id)}</span>']
        if not client_review_html:
            parts.append(f'<span class="tag" data-tone="{_escape(risk)}">{RISK_LABELS[risk]} · {_escape(result.risk_level)}</span>')
        parts.append(f"</div><h3>{_escape(title)}</h3>")
        if not client_review_html and result.message:
            parts.append(f'<p class="record-message">{_escape(result.message)}</p>')
        if result.claim:
            claim_heading = "稿件原句（上下文）" if client_review_html else "正文断言"
            parts.append(f'<h4>{claim_heading}</h4><blockquote class="claim-quote">{_escape(result.claim.claim_sentence)}</blockquote>')
            parts.append(f'<details class="record-location"><summary>引用位置 · {_escape(result.claim.occurrence_id)}</summary>'
                         f'<p>{_escape(format_location(result.claim.location))}</p></details>')
        if _text(result.retraction_status) in {"CONFIRMED", "SUSPECTED"}:
            parts.append(f"<p class='retraction-alert'><strong>撤稿检查 · {_escape(_retraction(result))}</strong> "
                         f"{_doi_html(result.verified_doi or result.citation.doi)}</p>")
        if client_review_html:
            parts.extend([client_review_html, "<details class='rule-details'><summary>本地规则与文献元数据 · "
                          f"{_escape(result.risk_level)}</summary>", metadata])
        for item in result.semantic_findings:
            parts.append(f"<h4>语义提示 · {_escape(item.code)} / {_escape(item.severity)}</h4><p>{_escape(item.message)}</p>")
            parts.append(f"<p>触发断言</p><blockquote>{_escape(item.claim_text)}</blockquote>")
            parts.append(f"<p>触发原文</p><blockquote>{_escape(item.evidence_text)}</blockquote>")
            parts.append(f"<p>原文位置：{_escape(item.evidence_source)} · {_escape(format_location(item.evidence_location))}</p>")
        evidence = result.evidence_text
        if evidence:
            parts.append(f"<h4>证据片段 · {_escape(result.evidence_granularity)}</h4><blockquote>{_escape(evidence)}</blockquote>")
            parts.append(f"<p>证据位置：{_escape(format_location(result.evidence_location))}</p>")
        if not client_review_html:
            parts.extend(["<details class='rule-details'><summary>文献元数据与核查来源</summary>", metadata])
        if result.abstract_tldr and result.abstract_tldr != evidence:
            parts.append(f"<details><summary>文献摘要（背景信息）</summary><blockquote>{_escape(result.abstract_tldr)}</blockquote></details>")
        sources = getattr(result, "sources", []) or []
        parts.append("<h4>核查来源</h4><ul>" + ("".join(f"<li>{_escape(_source_text(source))}</li>" for source in sources)
                     or "<li>没有记录来源；不能据此补充核查结论。</li>") + "</ul>")
        if result.resolution_metadata:
            rows = "".join(f"<dt>{_escape(key)}</dt><dd>{_escape(value)}</dd>" for key, value in result.resolution_metadata.items())
            parts.append(f"<details><summary>匹配评分明细（用于辅助匹配）</summary><dl>{rows}</dl></details>")
        if result.ambiguous_candidates:
            rows = "".join("<li>" + " · ".join(_escape(candidate.get(key)) for key in ("title", "doi", "score", "source")) + "</li>"
                           for candidate in result.ambiguous_candidates)
            parts.append(f"<details><summary>待人工消歧的候选文献</summary><ul>{rows}</ul></details>")
        parts.append("</details>")
        return "\n".join(parts) + "</article>"

    def generate_html(self, report: DocumentAuditReport, *, review_summary_html: str = "",
                      occurrence_html: dict[str, str] | None = None, review_metrics: tuple = (),
                      review_statuses: dict[str, tuple[str, str]] | None = None,
                      review_previews: dict[str, str] | None = None) -> str:
        """Optional HTML fragments are escaped by the manuscript renderer before joining."""
        manuscript = occurrence_html is not None
        filename = ntpath.basename(report.document_path)
        mode = "离线" if getattr(report, "offline", False) else "在线"
        totals = (("文献条目", report.total_references), ("正文引用次数", report.total_occurrences),
                  ("核查结果", report.total_citations))
        title = "稿件引用审读报告" if manuscript else "参考文献核查报告"
        sections = occurrence_html or {}
        statuses = review_statuses or {}
        marks, cards = [], []
        for index, result in enumerate(report.results, 1):
            key = result.claim.occurrence_id if result.claim else None
            risk = result.risk_level.name.lower()
            if manuscript:
                label, tone = statuses.get(key, ("详见记录" if result.claim else "仅书目", "neutral"))
            else:
                label, tone = RISK_LABELS[risk], risk
            preview = result.claim.claim_sentence if result.claim else (result.verified_title or result.citation.raw_text)
            marks.append(ReportMark(f"{index:02d}", label, tone, f"record-{index}", (review_previews or {}).get(key, preview)))
            cards.append(self._card(result, index, sections.get(key, "")))
        cards_html = "\n".join(cards)
        masthead = report_masthead(
            title, kind=f"{'客户端审读' if manuscript else '元数据与规则核查'} · {mode}",
            subject=filename, metrics=review_metrics or totals, marks=marks, map_name="引用星图" if manuscript else "核查条目星图",
            action_html='<button type="button" id="print-report" title="打印当前筛选结果和已展开的详情" data-interactive hidden>打印报告</button>',
        )
        risk_totals = (("danger", report.danger_count), ("warning", report.warning_count),
                       ("notice", report.notice_count), ("pass", report.passed_count))
        distribution = '<dl class="risk-list">' + "".join(
            f'<div data-risk="{risk}"><dt><i class="risk-dot" aria-hidden="true"></i>{RISK_LABELS[risk]} · {risk.upper()}</dt>'
            f'<dd>{_escape(value)}</dd></div>' for risk, value in risk_totals
        ) + '</dl>'
        nav = []
        if review_summary_html:
            nav.append('<a href="#overview">审读概览</a>')
        nav.append('<a href="#results">引用核查明细</a>')
        if report.parse_diagnostics:
            nav.append('<a href="#diagnostics">解析与文件提示</a>')
        nav.append('<a href="#method">核查范围</a>')
        rail = ('<aside class="report-nav"><div class="rail-group"><p class="rail-title">报告目录</p>'
                '<nav aria-label="报告目录">' + "".join(nav) + '</nav></div>')
        if not manuscript:
            rail += '<div class="rail-group"><h2>规则风险分布</h2>' + distribution + '</div>'
        rail += '</aside>'

        review_styles = ""
        outcome_filter = ""
        if manuscript:
            from academic_guardrail.core.followup_report import CONCLUSION_LABELS, EXTRA_CSS
            review_styles = EXTRA_CSS
            labels = {**{k: f"当前 · {v}" for k, v in CONCLUSION_LABELS.items()},
                      "HISTORICAL": "历史判断 · 待重审", "NEEDS_CONFIRMATION": "待确认引用",
                      "PENDING": "待判断", "BLOCKED": "来源受阻",
                      "MULTIPLE_REVIEWS": "多条独立判断", "METADATA": "仅参考条目"}
            choices = "".join(f'<option value="{key}">{_escape(label)}</option>' for key, label in labels.items())
            outcome_filter = ('<label for="review-filter">客户端审查<select id="review-filter">'
                              '<option value="all">全部结果</option>' + choices + '</select></label>')
        options = '<option value="all">全部风险</option>' + "".join(
            f'<option value="{risk.name.lower()}">{RISK_LABELS[risk.name.lower()]} · {risk.value}</option>' for risk in RiskLevel
        )
        empty = f'<p class="empty">{EMPTY}</p>' if not report.results else ""
        diagnostics = ""
        if report.parse_diagnostics:
            items = "".join(f"<li>{_escape(format_diagnostic(item))}</li>" for item in report.parse_diagnostics)
            diagnostics = (f'<details class="diagnostics" id="diagnostics"><summary>解析 / 文件提示'
                           f' · {len(report.parse_diagnostics)} 条</summary><ul>{items}</ul></details>')
        overview = f'<div id="overview">{review_summary_html}</div>' if review_summary_html else ""
        risks_in_scope = '<details><summary>准备稿件时的文献元数据与规则计数</summary>' + distribution + '</details>' if manuscript else ""
        scope_mode = "仅使用本地数据，未执行在线检索或语义模型加载。" if mode == "离线" else "可用来源和查询结果列在每条引用的核查记录中。"
        html_prefix = "<!DOCTYPE html>" if manuscript else STATIC_HTML_PREFIX
        return f'''{html_prefix}
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{SCRIPT_HASH}'; base-uri 'none'; form-action 'none'">
<title>{title} · {_escape(filename)}</title><style>{CSS}{review_styles}</style></head>
<body><a href="#results" class="skip-link">跳到引用核查明细</a><main class="report-shell">
{masthead}<div class="report-grid">{rail}<div class="report-content">
{overview}<section id="results" aria-labelledby="results-heading">
<div class="section-heading"><h2 id="results-heading" tabindex="-1">引用核查明细</h2>
<span class="section-count" id="visible-count" role="status" aria-live="polite">共 {len(report.results)} 条</span></div>
<div class="controls" role="search" aria-label="筛选核查结果" data-interactive hidden>
<label class="search-box" for="search">搜索条目<input id="search" type="search" placeholder="标题、DOI、断言或来源"></label>
{outcome_filter}<label for="risk-filter">{'规则风险筛选' if manuscript else '风险筛选'}<select id="risk-filter">{options}</select></label>
<button type="button" class="quiet-button" id="reset-filters">重置筛选</button></div>
<noscript><p class="note">下方列出全部核查结果。启用 JavaScript 可按内容和状态筛选。</p></noscript>
{empty}<p id="no-matches" class="empty" hidden>没有符合筛选条件的引用。调整关键词或重置筛选可查看其他条目。</p>{cards_html}</section>
{diagnostics}<section class="scope-section" id="method"><h2>核查范围</h2>
<p class="scope">{mode} · {scope_mode}</p><p class="scope">{SCOPE}</p>
<p class="scope">{_escape(format_counts(report))}</p>{risks_in_scope}</section>
</div></div><footer class="report-footer">Academic Guardrail · 本地 HTML 报告。DOI 链接可打开出版来源。</footer>
{BACK_TO_TOP}</main><script>{SCRIPT}</script></body></html>'''
