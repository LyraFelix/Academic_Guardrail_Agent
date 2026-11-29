"""Traceable local-review reports; client reasoning is never server-certified."""

from datetime import datetime, timezone
import html
import json
import ntpath
from pathlib import Path

from academic_guardrail.core.atomic_file import atomic_text_file
from academic_guardrail.core.claim_review import declared_evidence_ids
from academic_guardrail.core.followup_models import LocalReviewContext
from academic_guardrail.core.models import SourceLocation
from academic_guardrail.core.report_layout import BACK_TO_TOP, REPORT_CSS, ReportMark, report_masthead
from academic_guardrail.core.reporter import RETRACTION_LABELS
from academic_guardrail.core.result_formatter import format_location
from academic_guardrail.core.review_store import ReviewStore, content_digest


BOUNDARY = (
    "客户端提交语义判断，服务端核对保存的记录、证据链接和逐字引文，未认证语义判断。"
    "审阅范围取自客户端声明。遇到标签变化或检索命中，请对照原文判断证据是否回答了问题。"
)
SOURCE_LABELS = {
    "CURRENT": "当前文件字节与记录时快照一致；仅表示文件一致性。",
    "CHANGED": "警告：当前源文件已变化。下方保留历史快照，不能当作当前文件的审查结果。",
    "MISSING": "警告：当前源文件已缺失。下方仅能追溯保存的历史快照。",
    "UNREADABLE": "警告：当前源文件不可读取，无法确认它是否仍与历史快照一致。",
    "UNKNOWN": "没有本地源文件快照，无法判断当前文件状态。",
}
CONCLUSION_LABELS = {
    "SUPPORTED": "支持", "CONTRADICTED": "矛盾",
    "NOT_ENOUGH_EVIDENCE": "证据不足", "UNCERTAIN": "不确定",
}
CONCLUSION_TONES = {"SUPPORTED": "pass", "CONTRADICTED": "danger", "NOT_ENOUGH_EVIDENCE": "warning", "UNCERTAIN": "notice"}
RETRIEVAL_LABELS = {
    "ADDED": "已追加候选证据；仍需客户端判断它是否回答了缺口。",
    "NO_MATCH": "本次有限字面检索未命中；不能据此证明论文中没有相关证据。",
    "NO_NEW_EVIDENCE": "命中的证据已在原证据包中；未追加新的证据单元。",
    "NOT_REQUESTED": "尚未请求追补检索。",
}
EXTRA_CSS = """
.review-rail p { font-size:.87rem; line-height:1.75; color:var(--muted); }
.review-rail p + p { margin-top:1.1rem; }
.review-chain > .item-head { display:block; }
.review-chain .claim-heading { font-size:clamp(1.3rem, 2.6vw, 2rem); line-height:1.4; margin:.35rem 0 1rem; }
.review-track, .verdict-ledger { display:grid; grid-template-columns:repeat(2,minmax(0,1fr));
  gap:0; margin:1rem 0; border-block:1px solid var(--line); }
.review-track > div, .verdict-ledger > div { padding:.65rem .85rem; }
.review-track > div + div, .verdict-ledger > div + div { border-inline-start:1px solid var(--line); }
.review-track dt, .verdict-ledger dt { font-size:.8rem; color:var(--muted); }
.review-track dd, .verdict-ledger dd { margin:.2rem 0 0; font-weight:650; }
.review-source { margin:.85rem 0; }
.review-status { color:var(--muted); font-size:.88rem; }
.review-status.attention { border-inline-start:3px solid var(--accent); padding-inline-start:.7rem; color:var(--ink); }
.review-status code, .review-code { font-family:ui-monospace,monospace; font-size:.75em; overflow-wrap:anywhere; }
.review-stage { padding:1.3rem 0 .35rem; border-top:1px solid var(--line); }
.stage-heading, .verdict-heading { display:flex; align-items:baseline; gap:.6rem; flex-wrap:wrap; }
.stage-heading > *, .verdict-heading > * { margin:0; }
.stage-label { font-size:.86rem; margin:1rem 0 .4rem; color:var(--muted); }
.review-rationale { line-height:1.7; white-space:pre-wrap; }
.review-fields { display:grid; grid-template-columns:minmax(6rem,11rem) minmax(0,1fr);
  gap:.32rem .85rem; margin:.6rem 0; font-size:.9rem; }
.review-fields dt { color:var(--muted); }
.review-fields dd { margin:0; overflow-wrap:anywhere; white-space:pre-wrap; }
.review-quote { margin:.8rem 0 1rem; }
.review-quote figcaption { display:flex; align-items:baseline; flex-wrap:wrap; gap:.15rem .8rem;
  margin-top:.35rem; color:var(--muted); font-size:.8rem; }
.review-quote .quote-coordinate { margin:0; padding:0; border:0; font-size:inherit; }
.quote-coordinate summary { padding:0; font:inherit; color:inherit; }
.quote-coordinate p { margin:.3rem 0; }
.review-gaps { padding-inline-start:1.5rem; }
.review-gaps li + li { margin-top:.8rem; }
.review-record pre { white-space:pre-wrap; overflow-wrap:anywhere; padding:.8rem;
  background:var(--soft); font-size:.78rem; }
.verdict-ledger { grid-template-columns:repeat(4,minmax(0,1fr)); }
.verdict-ledger > div { position:relative; padding-block:.65rem; }
.verdict-ledger dt { color:inherit; font-weight:600; }
.verdict-ledger dd { font:600 1.45rem/1.2 var(--serif); font-variant-numeric:tabular-nums; }
.verdict-ledger .verdict-empty { color:var(--muted); }
.verdict-ledger .verdict-empty dt { font-weight:400; }
.manuscript-summary { padding-bottom:1.25rem; margin-bottom:1.5rem; border-bottom:1px solid var(--line); }
.manuscript-counts { display:flex; align-items:baseline; flex-wrap:wrap; gap:.2rem .9rem; margin:.6rem 0 .85rem; }
.manuscript-counts h3 { margin:0; font:650 .9rem/1.5 var(--sans); }
.manuscript-summary .review-choice { border:0; padding:0; background:none; color:inherit; font:inherit; }
.manuscript-summary .review-choice:disabled { opacity:1; cursor:default; }
.manuscript-summary .review-choice:enabled { text-decoration:underline; text-decoration-thickness:1px; text-underline-offset:.18em; }
.verdict-ledger .review-choice:enabled::after { content:""; position:absolute; inset:0; }
.verdict-ledger .review-choice:active { transform:none; }
.verdict-ledger > div:has(.review-choice:enabled:hover) { background:var(--soft); }
.verdict-ledger .review-choice:focus-visible { outline:none; }
.verdict-ledger .review-choice:focus-visible::after { outline:2px solid currentColor; outline-offset:-2px; }
.occurrence-review { margin:1.1rem 0; }
.clause-findings, .author-parts ul { list-style:none; padding:0; margin:.5rem 0 1rem; }
.clause-findings > li { padding:.75rem 0; border-bottom:1px solid var(--line); }
.clause-findings blockquote { margin:.4rem 0; color:var(--ink); font-weight:600; white-space:pre-wrap; }
.clause-findings p, .author-parts li { margin:.35rem 0; }
.author-parts li { border-inline-start:2px solid var(--line); padding-inline-start:.7rem; white-space:pre-wrap; }
.finding-links, .sentence-links { display:flex; flex-wrap:wrap; align-items:baseline; gap:.35rem 1rem; font-size:.88rem; }
.sentence-links { margin:.75rem 0; }
.review-quote[id] { scroll-margin-top:1rem; }
.review-state-list { list-style:none; display:flex; flex-wrap:wrap; gap:.35rem 1rem;
  margin:0; padding:0; font-size:.88rem; }
.review-state-list li { margin:0; }
.review-state-list strong { margin-inline-start:.35rem; font-variant-numeric:tabular-nums; }
@media (max-width:620px) {
  .review-track > div, .verdict-ledger > div { padding:.5rem .3rem; }
  .review-fields { grid-template-columns:1fr; gap:.08rem; }
  .review-fields dd { margin-bottom:.4rem; }
}
@media print {
  .report-nav.review-rail { display:block !important; margin:0 0 1rem; }
  .review-rail p + p { margin-top:.25rem; }
  .review-snapshot:not([open]) { display:none; }
  .manuscript-summary .review-choice:enabled { text-decoration:none; }
  .review-chain, .review-stage { break-inside:auto; }
  .stage-heading, .verdict-heading, .stage-label { break-after:avoid; }
  .review-quote { break-inside:avoid; }
}
"""


def _selected_ids(review_ids: list[str]) -> list[str]:
    if not isinstance(review_ids, list) or not review_ids:
        raise ValueError("Supply at least one explicit review ID")
    selected = []
    for identifier in review_ids:
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("Review IDs must be nonempty strings")
        identifier = identifier.strip()
        if identifier not in selected:
            selected.append(identifier)
        if len(selected) > 50:
            raise ValueError("Select at most 50 distinct review IDs")
    return selected


def _validate_initial(context: LocalReviewContext) -> None:
    if context.round != 0 or context.parent_review_id or context.parent_review_sha256:
        raise ValueError("A follow-up must link to an initial round-0 review without a parent")


def _validate_parent(before: dict, after: dict) -> None:
    parent = before["context"]
    child = after["context"]
    if parent is None:
        raise ValueError("A local follow-up cannot link to a review without a local source snapshot")
    _validate_initial(parent)
    if child.parent_review_sha256 != before["record"]["review_sha256"]:
        raise ValueError("Follow-up parent review checksum mismatch")
    if before["packet"].packet_id == after["packet"].packet_id:
        raise ValueError("A follow-up needs its own immutable packet")
    if before["packet"].claim != after["packet"].claim:
        raise ValueError("Follow-up and parent claims differ")
    if ((before["packet"].reference or {}).get("manuscript_occurrence")
            != (after["packet"].reference or {}).get("manuscript_occurrence")):
        raise ValueError("Follow-up and parent manuscript occurrences differ")
    if parent.source != child.source:
        raise ValueError("Follow-up and parent local sources differ")
    if Path(parent.refs_root).resolve() != Path(child.refs_root).resolve():
        raise ValueError("Follow-up and parent reference roots differ")
    if parent.citation != child.citation or parent.initial_scope != child.initial_scope:
        raise ValueError("Follow-up and parent citation or initial scope differ")
    judgment = before["record"]["judgment"]
    if judgment["conclusion"] not in {"NOT_ENOUGH_EVIDENCE", "UNCERTAIN"}:
        raise ValueError("A follow-up parent must have an unresolved client judgment")
    if child.gap is None or child.gap.model_dump(mode="json") not in judgment.get("missing_evidence", []):
        raise ValueError("Follow-up gap does not belong to the parent judgment")
    old_evidence, new_evidence = before["packet"].evidence, after["packet"].evidence
    if new_evidence[:len(old_evidence)] != old_evidence:
        raise ValueError("Follow-up must preserve the original evidence unchanged")
    if len({item.id for item in new_evidence}) != len(new_evidence):
        raise ValueError("Follow-up evidence IDs must be distinct")
    if child.added_evidence_ids != [item.id for item in new_evidence[len(old_evidence):]]:
        raise ValueError("Follow-up added evidence IDs differ from its appended evidence")
    if child.retrieval_status == "NOT_REQUESTED":
        raise ValueError("A follow-up must record its retrieval outcome")
    if (child.retrieval_status == "ADDED") != bool(child.added_evidence_ids):
        raise ValueError("Follow-up retrieval status differs from its added evidence")
    if child.retrieval_status == "NO_MATCH" and child.matched_passages != 0:
        raise ValueError("A no-match follow-up cannot contain matched passages")
    if not 0 <= child.matched_passages <= child.total_passages:
        raise ValueError("Follow-up passage counts are inconsistent")


def build_review_chains(store: ReviewStore, review_ids: list[str]) -> list[dict]:
    """Load explicit immutable records; include a child's exact parent, never latest."""
    return load_review_chains(store, _selected_ids(review_ids))


def load_review_chains(store: ReviewStore, selected: list[str], *, manuscript_id: str | None = None,
                       source_states: dict | None = None) -> list[dict]:
    """Also serve a manuscript's own saved records, without the interactive 50-ID selection limit."""
    snapshots = {}

    def load(identifier):
        if identifier not in snapshots:
            record = (store.load_review(identifier) if manuscript_id is None
                      else store.load_review(identifier, manuscript_id=manuscript_id))
            packet = store.load_packet(record["packet_id"])
            if record["packet_sha256"] != content_digest(packet.model_dump(mode="json")):
                raise ValueError("Review record differs from its packet snapshot")
            context = store.load_context(packet.packet_id)
            snapshots[identifier] = {"record": record, "packet": packet, "context": context}
        return snapshots[identifier]

    chains, included_parents = [], set()
    for identifier in selected:
        after = load(identifier)
        context = after["context"]
        if context is not None and context.round == 1:
            if not context.parent_review_id or not context.parent_review_sha256:
                raise ValueError("Follow-up parent review link is incomplete")
            if context.parent_review_id == identifier:
                raise ValueError("Cycle in follow-up parent review links")
            before = load(context.parent_review_id)
            _validate_parent(before, after)
            included_parents.add(context.parent_review_id)
            chains.append({"before": before, "after": after})
        else:
            if context is not None:
                _validate_initial(context)
            chains.append({"before": after, "after": None})

    # A selected parent already appears in every selected child that cites it.
    chains = [chain for chain in chains if chain["after"] is not None
              or chain["before"]["record"]["review_id"] not in included_parents]
    from academic_guardrail.core.local_evidence import source_status
    checked_at = datetime.now(timezone.utc).isoformat()
    if source_states is None:
        source_states = {}
    for chain in chains:
        context = chain["before"]["context"]
        chain["source_status"] = "UNKNOWN"
        if context:
            key = (context.source.path, context.source.sha256)
            if key not in source_states:
                if manuscript_id is not None:
                    raise ValueError("Review source does not belong to the pinned manuscript library")
                source_states[key] = source_status(context.source)
            chain["source_status"] = source_states[key]
        chain["source_status_checked_utc"] = checked_at
    return chains


def _escape(value) -> str:
    if value is None:
        value = "未提供 / 未知"
    elif isinstance(value, bool):
        value = "true" if value else "false"
    return html.escape(str(value), quote=True)


def _fields(items) -> str:
    return "<dl class='review-fields'>" + "".join(
        f"<dt>{_escape(label)}</dt><dd>{_escape(value)}</dd>" for label, value in items
    ) + "</dl>"


def _json_details(title: str, value, *, full_snapshot: bool = False) -> str:
    classes = "review-record review-snapshot" if full_snapshot else "review-record"
    return (f"<details class='{classes}'><summary>{_escape(title)}</summary><pre>"
            f"{_escape(json.dumps(value, ensure_ascii=False, indent=2))}</pre></details>")


def _gap_html(gaps: list[dict]) -> str:
    if not gaps:
        return "<p class='muted'>客户端未列出缺失证据，此栏仅反映提交记录。</p>"
    return "<ol class='review-gaps'>" + "".join(
        f"<li><strong>{_escape(gap.get('question'))}</strong>" + _fields([
            ("原断言部分", gap.get("claim_part")), ("缺口类型", gap.get("kind")),
            ("建议检索词", " · ".join(gap.get("search_terms", []))),
        ]) + "</li>" for gap in gaps
    ) + "</ol>"


def _source_status_html(snapshot: dict, source_state: str) -> str:
    context = snapshot["context"]
    if context is None:
        return ("<p class='review-status attention'><strong>文件状态未知</strong> · <code>UNKNOWN</code><br>"
                "旧记录没有本地源文件快照，当前无法核对文件版本与全文覆盖范围。</p>")
    warning = "" if source_state == "CURRENT" else " attention"
    return (f"<p class='review-status{warning}'><strong>本地原文</strong> · <code>{_escape(source_state)}</code><br>"
            f"{_escape(SOURCE_LABELS.get(source_state, SOURCE_LABELS['UNKNOWN']))}</p>")


def _metadata_html(snapshot: dict, checked_at: str) -> str:
    packet, context = snapshot["packet"], snapshot["context"]
    reference = packet.reference or {}
    citation = context.citation.model_dump(mode="json") if context else reference.get("citation", {})
    title = reference.get("verified_title") or citation.get("title")
    doi = reference.get("verified_doi") or citation.get("doi")
    retraction = reference.get("retraction_status", "NOT_CHECKED")
    parts = ["<div class='review-source'>"]
    if title:
        parts.append(f"<p><strong>引用文献</strong> · {_escape(title)}</p>")
    if retraction in {"CONFIRMED", "SUSPECTED"}:
        parts.append(f"<p class='review-status attention'><strong>撤稿检查</strong> · "
                     f"{_escape(RETRACTION_LABELS[retraction])} <code>{_escape(retraction)}</code></p>")
    parts.append("<details><summary>引用元数据与本地来源</summary>" + _fields([
        ("标题", title), ("DOI / 标识符", doi), ("记录时引用状态", packet.reference_status),
        ("记录时撤稿检查", f"{retraction} · {RETRACTION_LABELS.get(retraction, '未知状态')}"),
        ("引用原文", citation.get("raw_text")), ("作者", "、".join(citation.get("authors", [])) or None),
        ("年份 / 期刊会议", f"{citation.get('year') or '未知'} / {citation.get('venue') or '未知'}"),
        ("记录时核验范围", reference.get("verification_scope")), ("撤稿说明", reference.get("retraction_info")),
    ]))
    parts.append("<p class='muted'>这些字段来自记录时的文献核查。本地匹配、出版者身份与撤稿检查的依据"
                 "请见核验范围及来源。导出时未联网更新这些记录。</p>")
    if context is not None:
        source = context.source
        parts.append(_fields([
            ("源文件", source.path), ("本地引用目录", context.refs_root),
            ("本地快照标题", source.title), ("本地快照 DOI", source.doi),
            ("原文件 SHA-256", source.sha256), ("提取文本 SHA-256", source.text_sha256),
            ("文件状态检查时间", checked_at),
            ("初始证据范围", "摘要（abstract）" if context.initial_scope == "abstract" else "全文（full_text，受已保存证据包范围限制）"),
        ]))
    if reference.get("sources"):
        parts.append(_json_details("记录时的元数据 / 撤稿信息来源", reference["sources"]))
    parts.append("</details></div>")
    return "\n".join(parts)


def _lookup_html(context: LocalReviewContext | None) -> str:
    if context is None:
        return "<p class='muted'>没有保存本地追补上下文，检索范围、命中数与新增证据数未知。</p>"
    if context.round == 0:
        return "<p class='muted'>保存初次判断时尚未请求本地追补检索（NOT_REQUESTED）。</p>"
    parts = [f"<p><strong>{_escape(RETRIEVAL_LABELS.get(context.retrieval_status, '未知检索状态'))}</strong></p>",
             f"<p>命中段落 / 已检索段落 · {context.matched_passages} / {context.total_passages}"
             f"　新增证据单元 · {len(context.added_evidence_ids)}</p>",
             "<details><summary>检索问题、查询词及命中范围</summary>",
             _gap_html([context.gap.model_dump(mode="json")]) if context.gap else "", _fields([
                 ("检索状态", context.retrieval_status),
                 ("实际查询词", " · ".join(context.query_terms) or "无"),
                 ("检索范围", context.search_scope),
                 ("新增证据 ID", " · ".join(context.added_evidence_ids) or "无"),
             ]),
             "<p class='muted'>检索限于同一本地论文的正文，排除参考文献部分。"
             "命中段落单独计数，随同保留的上下文另计。新增证据单元按追加的句子计数。</p></details>"]
    return "\n".join(parts)


def quote_source_link(source_path: str | None, location: dict | None) -> str:
    """Link only to the current, pinned local paper that supplied this quote."""
    if not source_path or not location or Path(location["file_path"]) != Path(source_path):
        return ""
    path = Path(source_path)
    if not path.is_absolute() or path.suffix.lower() not in {".pdf", ".txt", ".md", ".docx"}:
        return ""
    href, label = path.as_uri(), "打开原文"
    page = location.get("page")
    if path.suffix.lower() == ".pdf" and page and page > 0:
        href += f"#page={page}"
        label = f"原文第 {page} 页"
    return f"<a class='source-link' href='{_escape(href)}' target='_blank' rel='noopener noreferrer'>{label}</a>"


def review_quotes_html(record: dict, *, anchor_evidence: bool = False, source_path: str | None = None) -> str:
    """Render verified source substrings with the coordinates saved by the validator."""
    parts = []
    anchored = set()
    for quote in record.get("quotes", []):
        location = SourceLocation.model_validate(quote["location"]) if quote.get("location") else None
        if location is None:
            coordinate = _escape(format_location(None))
        else:
            short_location = location.model_copy(update={"file_path": ntpath.basename(location.file_path)})
            coordinate = (f"<details class='quote-coordinate'><summary>{_escape(format_location(short_location))}</summary>"
                          f"<p>完整来源路径 · <code>{_escape(location.file_path)}</code></p></details>")
        evidence_id = quote["evidence_id"]
        anchor = ""
        if anchor_evidence and evidence_id not in anchored:
            anchor = f" id='quote-{_escape(record['review_id'])}-{_escape(evidence_id)}'"
            anchored.add(evidence_id)
        source_link = quote_source_link(source_path, quote.get("location"))
        parts.append(f"<figure class='quoted review-quote'{anchor}><blockquote class='evidence-quote'>{_escape(quote.get('quote'))}"
                     f"</blockquote><figcaption><span>证据 <code>{_escape(quote.get('evidence_id'))}</code> · "
                     f"{_escape(quote.get('source_kind'))}</span>{coordinate}{source_link}</figcaption></figure>")
    return "\n".join(parts) or "<p class='muted'>没有提交逐字引文。</p>"


def conclusion_tag(conclusion: str) -> str:
    tone = CONCLUSION_TONES.get(conclusion, "neutral")
    return f"<span class='tag' data-tone='{tone}'>{_escape(CONCLUSION_LABELS.get(conclusion, conclusion))}</span>"


def render_review_stage(snapshot: dict, heading: str, *, include_snapshot: bool = True, heading_level: int = 3) -> str:
    record, packet, context = snapshot["record"], snapshot["packet"], snapshot["context"]
    judgment = record["judgment"]
    conclusion = judgment["conclusion"]
    reviewed = declared_evidence_ids(judgment["reviewed_evidence_ids"], {item.id for item in packet.evidence})
    evidence_scope = "未知，未记录本地范围"
    if context is not None:
        evidence_scope = "摘要" if context.initial_scope == "abstract" else "全文（以保存包为限）"
        if context.round == 1:
            evidence_scope += " + 一次本地追补"
    heading_tag, subheading = f"h{heading_level}", f"h{heading_level + 1}"
    verdict = conclusion_tag(conclusion)
    binding = (packet.reference or {}).get("manuscript_occurrence")
    if binding and binding.get("clause_review_version") != 1:
        scope = "逐篇归属未记录" if judgment.get("findings") else "分句范围未记录"
        verdict = f"<span class='tag'>{_escape(CONCLUSION_LABELS[conclusion])} · {scope}</span>"
    parts = [f"<section class='review-stage'><div class='stage-heading'><{heading_tag}>{_escape(heading)}</{heading_tag}>"
             f"{verdict} <code class='review-code'>{_escape(conclusion)}</code></div>",
             f"<p class='review-status'>客户端 · {_escape(judgment.get('client_model'))}　"
             f"声明审阅 / 包内证据 · {len(reviewed)} / {len(packet.evidence)}</p>",
             f"<p class='review-rationale'>{_escape(judgment.get('rationale'))}</p>",
             f"<{subheading} class='stage-label'>逐字引文与坐标</{subheading}>", review_quotes_html(record)]
    gaps = judgment.get("missing_evidence", [])
    if gaps:
        parts.append(f"<{subheading} class='stage-label'>客户端列出的缺失证据</{subheading}>" + _gap_html(gaps))
    if context and context.round == 1:
        parts.append(f"<{subheading} class='stage-label'>本地检索与证据增量</{subheading}>" + _lookup_html(context))
    parts.append("<details><summary>审查范围、时间与记录编号</summary>" + _fields([
        ("证据范围", evidence_scope), ("记录时间（UTC）", record.get("recorded_utc")),
        ("审查记录 ID", record.get("review_id")), ("证据包 ID", packet.packet_id),
    ]))
    if not gaps:
        parts.append(_gap_html([]))
    if context is None or context.round == 0:
        parts.append(_lookup_html(context))
    parts.append("</details>")
    parts.append("<details><summary>客户端逐项检查与断言分解</summary>")
    labels = {"subject": "对象", "relation": "关系", "numbers": "数值", "scope": "适用范围", "counterevidence": "相反证据"}
    parts.append(_fields([(labels.get(key, key), value) for key, value in judgment.get("checks", {}).items()]))
    for finding in judgment.get("findings", []):
        parts.append(_fields([
            ("原断言部分", finding.get("claim_part")), ("客户端判断关系", finding.get("relation")),
            ("引用的证据 ID", " · ".join(finding.get("evidence_ids", []))), ("理由", finding.get("reason")),
        ]))
    if judgment.get("author_parts"):
        parts.append(_fields([("稿件作者自述或推论", part) for part in judgment["author_parts"]]))
    if judgment.get("suggested_revision"):
        parts.append(f"<{subheading} class='stage-label'>客户端改写建议（语义未认证）</{subheading}>" + _fields([
            ("建议文本", judgment["suggested_revision"].get("text")),
            ("理由", judgment["suggested_revision"].get("reason")),
            ("证据 ID", " · ".join(judgment["suggested_revision"].get("evidence_ids", []))),
        ]))
    parts.append("</details>")
    if include_snapshot:
        parts.append(_json_details("完整记录、证据包与本地上下文快照", {
            "record": record, "packet": packet.model_dump(mode="json"),
            "local_context": context.model_dump(mode="json") if context else None,
        }, full_snapshot=True))
    parts.append("</section>")
    return "\n".join(parts)


def generate_review_html(chains: list[dict]) -> str:
    """Render only loaded chains; never reread mutable sources or call a model."""
    if not chains:
        raise ValueError("A report requires at least one loaded review chain")
    cards = []
    for index, chain in enumerate(chains, 1):
        before, after = chain["before"], chain["after"]
        cards.append(f"<article class='report-item review-chain'><header class='item-head'>"
                     f"<p class='item-kicker'>审查链 {index} · 原始断言</p>"
                     f"<h2 class='claim-heading'>{_escape(before['packet'].claim)}</h2></header>")
        cards.append(_source_status_html(before, chain["source_status"]))
        cards.append(_metadata_html(before, chain["source_status_checked_utc"]))
        if after:
            cards.append("<dl class='review-track' aria-label='两次客户端判断'>"
                         "<div><dt>初次审查</dt><dd>" + conclusion_tag(before["record"]["judgment"]["conclusion"]) +
                         "</dd></div><div><dt>追补后审查</dt><dd>" + conclusion_tag(after["record"]["judgment"]["conclusion"]) +
                         "</dd></div></dl>")
        else:
            cards.append("<p class='muted'>所选记录仅含初次判断。</p>")
        cards.append(render_review_stage(before, "初次审查" if before["context"] else "独立历史审查"))
        if after:
            cards.append(render_review_stage(after, "追补后审查"))
        cards.append("</article>")
    records = {stage["record"]["review_id"] for chain in chains for stage in (chain["before"], chain["after"]) if stage}
    metrics = (("审查链", len(chains)), ("已保存判断", len(records)),
               ("追补后判断", sum(chain["after"] is not None for chain in chains)))
    marks = [ReportMark(f"{i:02d}", "已追补" if chain["after"] else "初次审查", "notice", preview=chain["before"]["packet"].claim)
             for i, chain in enumerate(chains, 1)]
    masthead = report_masthead("断言审查与证据追补", kind="断言审查报告", metrics=metrics,
                              marks=marks, map_name="审查链星图")
    return f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>本地证据追补与断言审查报告</title><style>{REPORT_CSS}{EXTRA_CSS}</style></head>
<body><main class="report-shell">{masthead}
<div class="report-grid"><aside class="report-nav review-rail" aria-labelledby="review-scope">
<h2 id="review-scope">审查范围</h2><p>{BOUNDARY}</p>
<p>报告保留所选判断及其初次记录。源文件状态以导出时的检查为准。</p>
</aside><div class="report-content">{''.join(cards)}</div></div>
<footer class="report-footer">Academic Guardrail · 本地证据追补与断言审查报告</footer>
{BACK_TO_TOP}</main></body></html>'''


def new_html_path(output_path: str | Path) -> Path:
    destination = Path(output_path).expanduser()
    if destination.is_dir():
        raise ValueError("Report output must be a new HTML file, not a directory")
    if destination.suffix.lower() not in {".html", ".htm"}:
        raise ValueError("Report output must have an .html or .htm suffix")
    if ":" in destination.name:
        raise ValueError("Report output cannot use an alternate data stream")
    if not destination.parent.is_dir():
        raise ValueError(f"Report output directory does not exist: {destination.parent}")
    return destination


def write_new_html(destination: Path, document: str) -> None:
    with atomic_text_file(destination) as handle:
        handle.write(document)
        handle.write("\n")


def save_review_report(store: ReviewStore, review_ids: list[str], output_path: str | Path) -> dict:
    """Create a new HTML file exclusively; never overwrite a source or report."""
    destination = new_html_path(output_path)
    chains = build_review_chains(store, review_ids)
    resolved = destination.resolve()
    for chain in chains:
        for snapshot in (chain["before"], chain["after"]):
            if snapshot is None:
                continue
            context = snapshot["context"]
            source_paths = [context.source.path] if context else []
            source_paths += [item.location.file_path for item in snapshot["packet"].evidence if item.location]
            if any(resolved == Path(path).resolve() for path in source_paths):
                raise ValueError("Report output must not be a source path")
    write_new_html(destination, generate_review_html(chains))
    return {"output_path": str(resolved), "chain_count": len(chains),
            "review_ids": [snapshot["record"]["review_id"] for chain in chains
                           for snapshot in (chain["before"], chain["after"]) if snapshot],
            "semantic_judgment_verified": False}
