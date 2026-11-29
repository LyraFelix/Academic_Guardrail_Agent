"""Join saved client judgments to their original manuscript occurrences and render one HTML."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from academic_guardrail.core.followup_models import LocalSource
from academic_guardrail.core.followup_report import (
    BOUNDARY, CONCLUSION_LABELS, CONCLUSION_TONES, SOURCE_LABELS, conclusion_tag, load_review_chains, new_html_path,
    quote_source_link, render_review_stage, review_quotes_html, write_new_html,
)
from academic_guardrail.core.local_evidence import snapshot_bytes, source_status
from academic_guardrail.core.models import Citation, CitationConfirmation, DocumentAuditReport
from academic_guardrail.core.reporter import ReportGenerator
from academic_guardrail.core.result_formatter import format_citation_confirmation
from academic_guardrail.core.review_store import ReviewStore


STATE_LABELS = {"PENDING": "等待客户端判断", "NEEDS_CONFIRMATION": "待确认引用",
                "BLOCKED": "暂缺可用证据或来源", "MULTIPLE_REVIEWS": "有多条独立判断，未指定采用哪条"}
FOLLOWUP_LABELS = {"NO_SAVED_RESULT": "已保存补查请求，尚无检索结果", "FAILED": "补查执行失败",
                   "PENDING_REVIEW": "补查证据包已准备，等待客户端判断", "REVIEWED": "已保存补查后的判断",
                   "HISTORICAL": "该补查属于历史快照"}
FINDING_LABELS = {"SUPPORTS": ("支持", "pass"), "CONTRADICTS": ("矛盾", "danger"),
                  "NOT_ADDRESSED": ("证据不足", "warning"), "UNCLEAR": ("不确定", "notice")}


def _citation_label(citation_id: str, marker: str | None) -> str:
    key = citation_id.removeprefix("cit_")
    return f"[{key}]" if key.isascii() and key.isdecimal() else marker or citation_id


def _sentence_links(report: DocumentAuditReport) -> dict[str, str]:
    """Group distinct physical sentences even when a draft repeats their text verbatim."""
    groups = defaultdict(list)
    for index, result in enumerate(report.results, 1):
        claim = result.claim
        if claim is None or claim.location is None or not claim.marker:
            continue
        start = claim.sentence_start
        if start is None and claim.claim_sentence.count(claim.marker) == 1:
            # Older packets recorded only the marker's manuscript coordinates.
            start = claim.location.char_start - claim.claim_sentence.index(claim.marker)
        position = ("sentence", start) if start is not None else ("marker", claim.location.char_start, claim.location.char_end)
        key = (claim.location.file_path, claim.claim_sentence, position)
        label = _citation_label(claim.citation_id, claim.marker)
        groups[key].append((claim.occurrence_id, index, label))
    navigation = {}
    for peers in groups.values():
        if len(peers) < 2:
            continue
        for occurrence_id, _, _ in peers:
            links = "".join(f"<a href='#record-{index}' data-record-link=''>文献 {escape(label)} · 记录 {index:02d}</a>"
                            for other_id, index, label in peers if other_id != occurrence_id)
            navigation[occurrence_id] = f"<nav class='sentence-links' aria-label='同句其他引用'><span>同句其他引用</span>{links}</nav>"
    return navigation


def _clause_findings_html(record: dict, source_path: str | None, *, show_tones: bool) -> str:
    judgment = record["judgment"]
    quotes_by_id = {}
    for quote in record["quotes"]:
        quotes_by_id.setdefault(quote["evidence_id"], quote)
    items = ["<ol class='clause-findings'>"]
    for finding in judgment["findings"]:
        relation = finding["relation"]
        label, tone = FINDING_LABELS[relation]
        badge = f"<span class='tag' data-tone='{tone if show_tones else 'neutral'}'>{label}</span>"
        items.append(f"<li data-relation='{relation}'>{badge}<blockquote>{escape(finding['claim_part'])}</blockquote>"
                     f"<p>{escape(finding['reason'])}</p>")
        if finding["evidence_ids"]:
            links = []
            for evidence_id in finding["evidence_ids"]:
                anchor = f"quote-{record['review_id']}-{evidence_id}"
                links.append(f"<a class='finding-quote' href='#{escape(anchor)}'>{escape(evidence_id)}</a>")
                links.append(quote_source_link(source_path, quotes_by_id[evidence_id].get("location")))
            items.append(f"<div class='finding-links'><span>证据</span>{''.join(links)}</div>")
        items.append("</li>")
    items.append("</ol>")
    if judgment.get("author_parts"):
        author_items = "".join(f"<li>{escape(part)}</li>" for part in judgment["author_parts"])
        items.append(f"<div class='author-parts'><h5>稿件作者自述或推论</h5><ul>{author_items}</ul></div>")
    return "".join(items)


def _bind_chains(manuscript: dict, report: DocumentAuditReport, chains: list[dict]) -> dict:
    """Require the exact initial packet even when both the claim text and paper repeat."""
    occurrences = {r.claim.occurrence_id: r for r in report.results if r.claim}
    if set(occurrences) != set(manuscript["packets"]) or len(occurrences) != report.total_occurrences:
        raise ValueError("Manuscript report and saved occurrence list differ")
    by_occurrence = {key: [] for key in occurrences}
    for chain in chains:
        before = chain["before"]
        packet, context = before["packet"], before["context"]
        binding = (packet.reference or {}).get("manuscript_occurrence") or {}
        key = binding.get("occurrence_id")
        if key not in occurrences or context is None:
            raise ValueError("Review is not bound to an occurrence in this manuscript")
        row, result = manuscript["packets"][key], occurrences[key]
        expected = {field: manuscript[field] for field in ("manuscript_id", "document_path", "manuscript_sha256")}
        if "clause_review_version" in manuscript:
            expected["clause_review_version"] = manuscript["clause_review_version"]
        expected.update(occurrence_id=key, citation_id=result.citation.id, root_packet_id=row["packet_id"])
        if (binding != expected or packet.packet_id != row["packet_id"] or row["state"] != "PENDING"
                or before["record"]["packet_sha256"] != row["packet_sha256"]
                or packet.claim != result.claim.claim_sentence.strip() or context.citation != result.citation
                or context.source.model_dump(mode="json") != manuscript["sources"].get(row["source_path"])
                or context.refs_root != manuscript["refs_dir"] or context.initial_scope != manuscript["initial_scope"]):
            raise ValueError("Review packet, occurrence or cited paper differs from the manuscript snapshot")
        by_occurrence[key].append(chain)
    return by_occurrence


def _restore_legacy_confirmation(row: dict, citation: Citation) -> dict:
    """Older queues grouped unresolved bibliography keys and unavailable papers under BLOCKED."""
    if row["state"] != "BLOCKED" or row["packet_id"] or citation.parse_status == "PARSED":
        return row
    if citation.parse_status == "AMBIGUOUS":
        confirmation = CitationConfirmation(reason="AMBIGUOUS", candidate_citation_ids=[citation.id])
    else:
        confirmation = CitationConfirmation(reason="NO_MATCH")
    return {**row, "state": "NEEDS_CONFIRMATION", "citation_confirmation": confirmation.model_dump(),
            "reason": format_citation_confirmation(row["marker"], confirmation)}


def _resolve_row(original: dict, chains: list[dict], selected_id: str | None, paper_status: str,
                 manuscript_status: str) -> dict:
    row = {**original, "source_status": paper_status, "review_id": None, "conclusion": None,
           "historical_review_id": None, "historical_conclusion": None}
    records = {stage["record"]["review_id"]: stage["record"]
               for chain in chains for stage in (chain["before"], chain["after"]) if stage}
    row["review_ids"] = list(records)
    if selected_id is not None and selected_id not in records:
        raise ValueError(f"Selected review does not belong to manuscript occurrence {row['occurrence_id']}")
    if selected_id is None and len(chains) == 1:
        # A child has a verified parent link. Independent judgments have no supersession order.
        final_stage = chains[0]["after"] or chains[0]["before"]
        selected_id = final_stage["record"]["review_id"]
    # A saved record always describes the original bytes. Select a current
    # conclusion only when both the draft and this occurrence's paper still match.
    files_current = manuscript_status == paper_status == "CURRENT"
    if not files_current and row["state"] == "PENDING":
        row.update(state="HISTORICAL" if records else "BLOCKED",
                   reason=f"稿件快照 · {manuscript_status}，原文快照 · {paper_status}。请用当前文件重新准备审查。")
        if selected_id:
            row.update(historical_review_id=selected_id, historical_conclusion=records[selected_id]["judgment"]["conclusion"])
    elif selected_id:
        judgment = records[selected_id]["judgment"]
        row.update(state="REVIEWED", reason="", review_id=selected_id, conclusion=judgment["conclusion"],
                   findings=judgment.get("findings", []), author_parts=judgment.get("author_parts", []))
    elif chains:
        row.update(state="MULTIPLE_REVIEWS", reason="Use the optional review_ids map to select a saved judgment.")
    return row


def _followup_progress(store: ReviewStore, row: dict, chains: list[dict]) -> dict | None:
    if not row["packet_id"]:
        return None
    attempt = store.followup_attempt(row["packet_id"])
    if attempt is None:
        return None
    parents = {chain["before"]["record"]["review_id"]: chain["before"] for chain in chains}
    before = parents.get(attempt["review_id"])
    if before is None:
        # A new parent and request can both arrive after export listed the review IDs.
        newer = store.load_review(attempt["review_id"])
        if newer["packet_id"] == row["packet_id"] and newer["review_sha256"] == attempt["review_sha256"]:
            return None
    if before is None or before["record"]["review_sha256"] != attempt["review_sha256"]:
        raise ValueError("Follow-up request does not belong to this occurrence's saved judgment")
    if attempt["status"] not in {"FAILED", "NO_SAVED_RESULT"}:
        # Validate an unreviewed child too, so a client can safely resume from its returned packet ID.
        child = store.load_packet(attempt["packet_id"])
        context = store.load_context(child.packet_id)
        if (context is None or context.round != 1 or context.packet_sha256 != attempt["packet_sha256"]
                or context.parent_review_id != attempt["review_id"] or context.parent_review_sha256 != attempt["review_sha256"]
                or context.source != before["context"].source or context.retrieval_status != attempt["status"]
                or child.reference.get("manuscript_occurrence") != before["packet"].reference.get("manuscript_occurrence")):
            raise ValueError("Follow-up packet does not match the saved manuscript request")
        reviewed = any(chain["after"] and chain["after"]["packet"].packet_id == child.packet_id for chain in chains)
        attempt = {**attempt, "retrieval_status": attempt["status"], "status": "REVIEWED" if reviewed else "PENDING_REVIEW"}
    if row["state"] == "HISTORICAL":
        return {**attempt, "recorded_status": attempt["status"], "status": "HISTORICAL"}
    return attempt


def _occurrence_html(row: dict, chains: list[dict], source: dict, sentence_links: str) -> str:
    state = row["state"]
    outcome = row["conclusion"] or state
    parts = [f"<section class='occurrence-review' data-occurrence-id='{escape(row['occurrence_id'])}' "
             f"data-review-outcome='{escape(outcome)}'>"]
    citation = "文献 " + escape(_citation_label(row["citation_id"], row["marker"]))
    if sentence_links:
        parts.append(sentence_links)
    chosen_id = row["review_id"] or row["historical_review_id"]
    if state == "HISTORICAL":
        parts.append(f"<h4>{citation} · 历史判断 · 当前版本待重审</h4>")
    elif chosen_id is None:
        parts.append(f"<div class='verdict-heading'><h4>{citation} · {STATE_LABELS[state]}</h4>"
                     f"<code class='review-code'>{escape(state)}</code></div>")
    if row["reason"]:
        reason = ("可通过 review_ids 指定这处引用要采用的判断。" if state == "MULTIPLE_REVIEWS" else row["reason"])
        parts.append(f"<p>{escape(reason)}</p>")
    if chosen_id:
        chosen = next(stage["record"] for chain in chains for stage in (chain["before"], chain["after"])
                      if stage and stage["record"]["review_id"] == chosen_id)
        judgment = chosen["judgment"]
        conclusion = judgment["conclusion"]
        has_findings = bool(judgment.get("findings"))
        source_specific = row.get("clause_review_version") == 1 and has_findings
        heading = "保存时的分句判断" if state == "HISTORICAL" else "引用分句判断"
        if not has_findings:
            heading = "保存的判断 · 分句范围未记录"
        elif not source_specific:
            heading = "旧记录分句 · 逐篇归属未记录"
        quotes_heading = "历史原文的逐字引文与坐标" if state == "HISTORICAL" else "逐字引文与坐标"
        show_tones = state == "REVIEWED" and source_specific
        verdict = conclusion_tag(conclusion) if show_tones else f"<span class='tag'>{escape(CONCLUSION_LABELS[conclusion])}</span>"
        parts.append(f"<div class='verdict-heading'><h4>{citation} · {heading}</h4>{verdict}"
                     f"<code class='review-code'>{escape(conclusion)}</code></div>")
        current_path = row["source_path"] if row["source_status"] == "CURRENT" else None
        if has_findings:
            parts.append(_clause_findings_html(chosen, current_path, show_tones=show_tones))
        else:
            parts.append("<p class='review-status'>这条旧记录没有标出该文献对应的稿件分句，原句仅供对照。</p>")
        parts.append(f"<p class='review-status'>提交方 · {escape(judgment.get('client_model') or '未注明')}</p>")
        if not show_tones or all(finding["reason"] != judgment["rationale"] for finding in judgment["findings"]):
            parts.append(f"<p class='review-rationale'>{escape(judgment['rationale'])}</p>")
        parts.extend([f"<h5 class='stage-label'>{quotes_heading}</h5>",
                      review_quotes_html(chosen, anchor_evidence=True, source_path=current_path)])
    if row["followup"]:
        progress = row["followup"]
        parts.append(f"<p><strong>本地追补</strong> · {FOLLOWUP_LABELS[progress['status']]} "
                     f"<code class='review-code'>{escape(progress['status'])}</code></p>")
        if progress.get("recorded_status"):
            parts.append(f"<p>保存时的补查进度 · {FOLLOWUP_LABELS[progress['recorded_status']]}</p>")
        if progress.get("error"):
            parts.append(f"<p>{escape(progress['error'])}</p>")
        parts.append("<details><summary>本地补查记录</summary><dl class='review-fields'>"
                     f"<dt>初次审查记录</dt><dd><code>{escape(progress['review_id'])}</code></dd>")
        if progress.get("packet_id"):
            parts.append(f"<dt>补查证据包</dt><dd><code>{escape(progress['packet_id'])}</code></dd>"
                         f"<dt>SHA-256</dt><dd><code>{escape(progress['packet_sha256'])}</code></dd>")
        parts.append("</dl></details>")
    if row["source_path"]:
        status = row["source_status"]
        if status != "CURRENT":
            parts.append(f"<p class='review-status attention'>{escape(SOURCE_LABELS.get(status, ''))}</p>")
        parts.append(f"<details><summary>本地原文快照 · <code>{escape(status)}</code></summary><dl class='review-fields'>"
                     f"<dt>文件状态</dt><dd>{escape(SOURCE_LABELS.get(status, ''))}</dd>"
                     f"<dt>文件路径</dt><dd><code>{escape(row['source_path'])}</code></dd>"
                     f"<dt>SHA-256</dt><dd><code>{escape(source.get('sha256', '未取得'))}</code></dd></dl></details>")
    if chains:
        parts.append("<details><summary>已保存的判断、缺失证据与补查过程</summary>")
    for index, chain in enumerate(chains, 1):
        if len(chains) > 1:
            parts.append(f"<h4>已保存的审查链 {index}</h4>")
        parts.append(render_review_stage(chain["before"], "初次审查", include_snapshot=False, heading_level=5))
        if chain["after"]:
            parts.append(render_review_stage(chain["after"], "追补后审查", include_snapshot=False, heading_level=5))
    if chains:
        parts.append("</details>")
    return "\n".join(parts) + "</section>"


def _review_choice(key: str, label: str, count: int, *, include_label: bool = False) -> str:
    content = f"{escape(label)}<strong>{count}</strong>" if include_label else str(count)
    return (f'<button type="button" class="review-choice" data-review-choice="{escape(key)}" '
            f'aria-label="查看标为{escape(label)}的引用，共 {count} 处" disabled>{content}</button>')


def _review_summary_html(manuscript: dict, manuscript_status: str, counts: Counter, current: dict,
                         followups: Counter, checked_at: str) -> str:
    verdicts = []
    for key, label in CONCLUSION_LABELS.items():
        count = current[key]
        tone = f"data-tone='{CONCLUSION_TONES[key]}'" if count else "class='verdict-empty'"
        value = _review_choice(key, label, count) if count else "0"
        verdicts.append(f"<div {tone}><dt>{label}</dt><dd>{value}</dd></div>")
    state_labels = {"PENDING": "等待判断", "NEEDS_CONFIRMATION": "待确认引用", "BLOCKED": "来源或证据受阻",
                    "HISTORICAL": "历史判断待重审", "MULTIPLE_REVIEWS": "多条判断待选择"}
    outstanding = "".join(f"<li>{_review_choice(state, label, counts[state], include_label=True)}</li>"
                          for state, label in state_labels.items() if counts[state])
    pending = (f"<div class='manuscript-counts'><h3>待处理位置</h3><ul class='review-state-list'>{outstanding}</ul></div>"
               if outstanding else "")
    progress = "".join(f"<li>{label}<strong>{followups[state]}</strong></li>"
                       for state, label in FOLLOWUP_LABELS.items() if followups[state])
    followup_summary = (f"<div class='manuscript-counts'><h3>本地补查进度</h3><ul class='review-state-list'>{progress}</ul></div>"
                        if progress else "")
    warning = (f"<p class='review-status attention'><strong>稿件版本</strong> · {escape(SOURCE_LABELS[manuscript_status])}</p>"
               if manuscript_status != "CURRENT" else "")
    scope_note = ("每篇文献的判断对应卡片所列分句。" if manuscript.get("clause_review_version") == 1
                  else "本稿沿用旧记录的判断计数，逐篇分句归属未记录。")
    return (f"<section class='manuscript-summary' aria-labelledby='current-verdicts'><h2 id='current-verdicts'>"
            f"当前有效判断</h2><dl class='verdict-ledger'>{''.join(verdicts)}</dl>{pending}{followup_summary}{warning}"
            f"<p class='muted'>每处正文引用单独计数。{scope_note}稿件和原文均按导出时的文件核对。</p>"
            f"<details><summary>整稿客户端语义审查范围与稿件快照</summary><p>{BOUNDARY}</p><dl class='review-fields'>"
            f"<dt>稿件状态</dt><dd>{escape(manuscript_status)} · {escape(SOURCE_LABELS[manuscript_status])}</dd>"
            f"<dt>稿件路径</dt><dd><code>{escape(manuscript['document_path'])}</code></dd>"
            f"<dt>SHA-256</dt><dd><code>{escape(manuscript['manuscript_sha256'])}</code></dd>"
            f"<dt>初始证据范围</dt><dd>{escape(manuscript['initial_scope'])}</dd>"
            f"<dt>文件检查时间（UTC）</dt><dd>{escape(checked_at)}</dd></dl></details></section>")


def save_manuscript_report(store: ReviewStore, manuscript_id: str, output_path: str,
                           review_ids: dict[str, str] | None = None) -> dict:
    destination = new_html_path(output_path)
    manuscript = store.load_manuscript(manuscript_id)
    report = DocumentAuditReport.model_validate(manuscript["report"])
    resolved = destination.resolve()
    inputs = [manuscript["document_path"], *manuscript["sources"]]
    if any(resolved == Path(path).resolve() for path in inputs):
        raise ValueError("Report output must not be a source path")
    selected = review_ids or {}
    if set(selected) - set(manuscript["packets"]):
        raise ValueError("A selected occurrence does not belong to this manuscript")
    manuscript_status = snapshot_bytes(manuscript["document_path"], manuscript["manuscript_sha256"])[1]
    source_states = {(path, source["sha256"]): source_status(LocalSource.model_validate(source))
                     for path, source in manuscript["sources"].items()}
    chains = load_review_chains(store, store.manuscript_review_ids(manuscript_id),
                                manuscript_id=manuscript_id, source_states=source_states)
    by_occurrence = _bind_chains(manuscript, report, chains)
    rows, sections = [], {}
    sentence_links = _sentence_links(report)
    for result in report.results:
        if result.claim is None:
            continue
        key = result.claim.occurrence_id
        original = _restore_legacy_confirmation(manuscript["packets"][key], result.citation)
        source = manuscript["sources"].get(original["source_path"], {})
        paper_status = source_states.get((original["source_path"], source.get("sha256")), "UNKNOWN")
        row = _resolve_row(original, by_occurrence[key], selected.get(key), paper_status, manuscript_status)
        row["clause_review_version"] = manuscript.get("clause_review_version")
        row["followup"] = _followup_progress(store, row, by_occurrence[key])
        rows.append(row)
        sections[key] = _occurrence_html(row, by_occurrence[key], source, sentence_links.get(key, ""))

    counts = Counter(row["state"] for row in rows)
    current = Counter(row["conclusion"] for row in rows if row["state"] == "REVIEWED")
    conclusion_counts = {key: current[key] for key in CONCLUSION_LABELS}
    followups = Counter(row["followup"]["status"] for row in rows if row["followup"])
    checked_at = datetime.now(timezone.utc).isoformat()
    summary = _review_summary_html(manuscript, manuscript_status, counts, conclusion_counts, followups, checked_at)
    metrics = (("正文引用", len(rows)), ("当前有效判断", counts["REVIEWED"]), ("待处理位置", len(rows) - counts["REVIEWED"]))
    state_names = {"PENDING": "待判断", "BLOCKED": "来源受阻", "HISTORICAL": "待重审",
                   "NEEDS_CONFIRMATION": "待确认", "MULTIPLE_REVIEWS": "待选择"}
    statuses, previews = {}, {}
    for row in rows:
        if row["state"] == "REVIEWED":
            if row["clause_review_version"] == 1 and row["findings"]:
                status = "分句" + CONCLUSION_LABELS[row["conclusion"]], CONCLUSION_TONES[row["conclusion"]]
                previews[row["occurrence_id"]] = " / ".join(finding["claim_part"] for finding in row["findings"])
            else:
                status = ("逐篇归属未记录" if row["findings"] else "分句范围未记录"), "neutral"
        else:
            status = state_names[row["state"]], "neutral"
        statuses[row["occurrence_id"]] = status
    document = ReportGenerator().generate_html(report, review_summary_html=summary, occurrence_html=sections,
                                               review_metrics=metrics, review_statuses=statuses, review_previews=previews)
    write_new_html(destination, document)
    return {"output_path": str(resolved), "manuscript_id": manuscript_id, "manuscript_sha256": manuscript["manuscript_sha256"],
            "clause_review_version": manuscript.get("clause_review_version"),
            "manuscript_status": manuscript_status, "total_occurrences": len(rows), "reviewed_count": counts["REVIEWED"],
            "historical_count": counts["HISTORICAL"], "needs_confirmation_count": counts["NEEDS_CONFIRMATION"],
            "current_conclusion_counts": conclusion_counts,
            "pending_count": counts["PENDING"], "blocked_count": counts["BLOCKED"], "multiple_review_count": counts["MULTIPLE_REVIEWS"],
            "pending_followup_count": followups["PENDING_REVIEW"],
            "occurrences": rows, "semantic_judgment_verified": False}
