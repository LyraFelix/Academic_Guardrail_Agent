"""Plain text presentation shared by CLI and MCP; no decision logic lives here."""

from academic_guardrail.core.models import (
    Citation, CitationConfirmation, DocumentAuditReport, SourceLocation, VerificationResult,
)
from academic_guardrail.core.ref_resolver import ReferenceResolver


def citation_from_text(text: str) -> Citation:
    """Accept a complete DOI/DOI URL or treat input as a title query."""
    value = text.strip()
    doi = ReferenceResolver.normalize_doi(value)
    return Citation(id="single", raw_text=value, doi=doi, title=None if doi else value)


def format_location(location: SourceLocation | None) -> str:
    if location is None:
        return "未提供可定位坐标"
    parts = [location.file_path]
    if location.page is not None:
        parts.append(f"第 {location.page} 页")
    if location.line is not None:
        parts.append(f"提取文本第 {location.line} 行")
    parts.append(f"字符 [{location.char_start}, {location.char_end})")
    return " · ".join(parts)


def format_counts(report: DocumentAuditReport) -> str:
    return (f"文献条目: {report.total_references}；正文引用次数: {report.total_occurrences}；"
            f"核查结果: {report.total_citations}（分组标记按每篇文献计一次，未引用条目仅核验元数据）")


def format_diagnostic(diagnostic) -> str:
    location = f" · {format_location(diagnostic.location)}" if diagnostic.location else ""
    return f"{diagnostic.code}: {diagnostic.message}{location}"


def format_citation_confirmation(marker: str, confirmation: CitationConfirmation) -> str:
    if confirmation.reason == "UNPARSED":
        return f"引用待确认：请核对 {marker} 的作者写法及对应的书目条目。"
    if confirmation.reason == "NO_MATCH":
        return f"引用待确认：{marker} 未能对应到书目条目。请核对正文标记和参考文献表。"
    candidates = "、".join(confirmation.candidate_citation_ids)
    detail = f"（{candidates}）" if candidates else ""
    return f"引用待确认：{marker} 无法唯一对应到书目条目{detail}。请确认这处引用指向哪篇文献。"


def format_result(result: VerificationResult, detail: str = "compact") -> str:
    lines = [
        f"[{result.risk_level.value}/{result.status.value}] {result.message}",
        f"标题: {result.verified_title or result.citation.title or '未核实'}",
        f"DOI: {result.verified_doi or result.citation.doi or '未提供'}",
        f"证据状态: {result.evidence_status.value if result.evidence_status else '未指定'}",
        f"撤稿状态: {result.retraction_status.value}",
        f"核验范围: {result.verification_scope}",
        f"文本检索: {result.retrieval_status}",
    ]
    if result.failure_reason:
        lines.append(f"查询异常: {result.failure_reason}")
    if result.retraction_info:
        lines.append(f"撤稿说明: {result.retraction_info}")
    for source in result.sources:
        lines.append(f"数据源: {source.source} [{source.kind}] {source.identifier or ''} {source.detail or ''}")
    if result.claim:
        lines.append(f"引用位置: {result.claim.occurrence_id or '未编号'} · {format_location(result.claim.location)}")
        lines.append(f"正文断言: {result.claim.claim_sentence}")
    if result.alignment_state:
        lines.append(f"语义复核状态: {result.alignment_state}")
    for item in result.semantic_findings:
        lines.append(f"语义提示 [{item.code}/{item.severity}]: {item.message}")
        lines.append(f"触发断言: {item.claim_text}")
        lines.append(f"触发原文: {item.evidence_text}")
        lines.append(f"原文位置: {item.evidence_source or '未标注来源'} · {format_location(item.evidence_location)}")
    if result.evidence_text:
        text = result.evidence_text
        if detail == "compact" and len(text) > 200:
            text = text[:200] + "…（已截断，detailed 可查看完整片段）"
        lines.append(f"证据原文 [{result.evidence_granularity or 'TEXT'}]: {text}")
        lines.append(f"文本来源: {result.text_source or '未标注'} · {format_location(result.evidence_location)}")
    if detail in {"detailed", "debug"}:
        if result.reference_confidence is not None:
            lines.append(f"Reference Confidence: {result.reference_confidence:.2f}（匹配分数，非正确率）")
        if result.claim_alignment_score is not None:
            lines.append(f"Claim Alignment Score（检索相似度，非真实性概率）: {result.claim_alignment_score:.2f} ({result.alignment_engine})")
        lines.append(f"Alignment State: {result.alignment_state or 'NOT_EVALUATED'}")
        if result.resolution_metadata:
            lines.append(f"消歧打分分解: {result.resolution_metadata}")
        if result.ambiguous_candidates:
            lines.append(f"歧义候选: {result.ambiguous_candidates}")
    if detail == "debug":
        lines.append(f"调试元数据: {result.model_dump(mode='json')}")
    return "\n".join(lines)
