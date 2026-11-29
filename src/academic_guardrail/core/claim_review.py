"""Give the client complete evidence; validate links without certifying reasoning."""

import re

from academic_guardrail.core.claim_checks.text import sentence_units
from academic_guardrail.core.models import EvidencePassage, VerificationResult, VerificationStatus
from academic_guardrail.core.passages import locate_excerpt
from academic_guardrail.core.review_models import ClientJudgment, ReviewEvidence, ReviewPacket
from academic_guardrail.core.text_similarity import UniversalLexicalMatcher
from academic_guardrail.providers.claim_eval import ClaimEvaluator

from academic_guardrail.core.review_instructions import REVIEW_INSTRUCTIONS


def build_review_packet(claim: str, passages: list[EvidencePassage],
                        reference: VerificationResult | None = None) -> ReviewPacket:
    """Freeze only identity-eligible sources; preserve each full sentence's span."""
    blocking = []
    if reference and reference.status != VerificationStatus.VALID:
        blocking.append(f"REFERENCE_{reference.status.value}")
        passages = []
    if sum(len(p.text) for p in passages) > 240_000:
        raise ValueError("Reference text exceeds 240000 characters; provide a bounded source section")
    evidence = []
    for passage in passages:
        for unit in sentence_units(passage.text, split_semicolons=False):
            if len(unit.text) > 16_000:
                raise ValueError("One source sentence exceeds 16000 characters; inspect text extraction")
            evidence.append(ReviewEvidence(id=f"e{len(evidence) + 1}", text=unit.text,
                                          source_kind=passage.source_kind,
                                          location=locate_excerpt(passage, unit.text, offset=unit.start)))
    if not evidence:
        blocking.append("NO_EVIDENCE")
    ranked = sorted(evidence, key=lambda item: UniversalLexicalMatcher.compute_lexical_similarity(claim, item.text), reverse=True)
    return ReviewPacket(
        claim=claim, reference_status=reference.status.value if reference else "PROVIDED_TEXT_NOT_IDENTITY_VERIFIED",
        reference=reference.model_dump(mode="json") if reference else None,
        blocking_reasons=blocking, evidence=evidence,
        recommended_evidence_ids=[item.id for item in ranked[:5]],
        rule_assessment=ClaimEvaluator(use_embeddings=False).assess_passages(
            claim, [passage for passage in passages if passage.source_kind != "LOCAL_TITLE"]),
        instructions=REVIEW_INSTRUCTIONS,
    )


def evidence_page(packet: ReviewPacket, offset: int = 0, limit: int = 24) -> dict:
    if offset < 0 or offset > len(packet.evidence) or not 1 <= limit <= 50:
        raise ValueError("Invalid evidence page; offset must be in range and limit between 1 and 50")
    selected, characters = [], 0
    for item in packet.evidence[offset:offset + limit]:
        if selected and characters + len(item.text) > 24_000:
            break
        selected.append(item.model_dump(mode="json"))
        characters += len(item.text)
    following = offset + len(selected)
    page = {"packet_id": packet.packet_id, "total_evidence": len(packet.evidence),
            "offset": offset, "evidence": selected,
            "next_offset": following if following < len(packet.evidence) else None}
    binding = (packet.reference or {}).get("manuscript_occurrence") or {}
    if "clause_review_version" in binding:
        page.update(clause_review_version=binding["clause_review_version"], citation_id=binding["citation_id"])
    return page


def packet_response(packet: ReviewPacket, digest: str) -> dict:
    """The same compact, paginated view is used by initial and follow-up tools."""
    findings = {(finding.code, finding.severity): {
        "code": finding.code, "severity": finding.severity, "message": finding.message,
    } for finding in packet.rule_assessment.findings}
    return {**evidence_page(packet), "packet_sha256": digest,
            "claim": packet.claim, "reference_status": packet.reference_status,
            "reference": packet.reference, "blocking_reasons": packet.blocking_reasons,
            "recommended_evidence_ids": packet.recommended_evidence_ids,
            "rule_summary": {"state": packet.rule_assessment.state,
                             "primary_excerpt": packet.rule_assessment.evidence_text,
                             "findings": list(findings.values())},
            "instructions": packet.instructions}


def declared_evidence_ids(declarations: list[str], available: set[str]) -> set[str]:
    """Resolve explicit IDs and inclusive ranges against this packet only."""
    reviewed = set()
    for declaration in declarations:
        match = re.fullmatch(r"(e[1-9][0-9]*)[-–](e[1-9][0-9]*)", declaration)
        if match:
            first, last = match.groups()
            if first not in available or last not in available:
                raise ValueError("Unknown endpoint in reviewed evidence range")
            start, end = int(first[1:]), int(last[1:])
            if end < start or end - start + 1 > len(available):
                raise ValueError("Invalid reviewed evidence range for this packet")
            declared = (f"e{number}" for number in range(start, end + 1))
        else:
            declared = (declaration,)
        for evidence_id in declared:
            if evidence_id not in available or evidence_id in reviewed:
                raise ValueError("Duplicate or unknown reviewed evidence IDs")
            reviewed.add(evidence_id)
    return reviewed


def validate_client_judgment(packet: ReviewPacket, judgment: ClientJudgment) -> dict:
    """Check the declared coverage and literal quotes, not semantic correctness."""
    indexed = {item.id: item for item in packet.evidence}
    reviewed = declared_evidence_ids(judgment.reviewed_evidence_ids, set(indexed))
    if judgment.conclusion != "UNCERTAIN" and reviewed != set(indexed):
        raise ValueError("Resolved judgments must declare every packet evidence ID as considered; read remaining pages first")
    decisive = judgment.conclusion in {"SUPPORTED", "CONTRADICTED"}
    if decisive and (packet.blocking_reasons or not judgment.quotes):
        raise ValueError("Support/contradiction requires available identity-eligible evidence and at least one quote")
    quotes = []
    for quote in judgment.quotes:
        item = indexed.get(quote.evidence_id)
        if item is None or item.id not in reviewed:
            raise ValueError("Quote refers to unknown or unreviewed evidence")
        if quote.quote not in item.text:
            raise ValueError(f"Quote is not an exact substring of {item.id}")
        passage = EvidencePassage(text=item.text, source_kind=item.source_kind, location=item.location)
        location = locate_excerpt(passage, quote.quote)
        quotes.append({**quote.model_dump(), "source_kind": item.source_kind,
                       "location": location.model_dump() if location else None})
    _validate_findings(packet, judgment)
    for gap in judgment.missing_evidence:
        if gap.claim_part not in packet.claim:
            raise ValueError("Missing-evidence claim_part must be an exact substring of the original claim")
        terms = [term.strip() for term in gap.search_terms]
        if any(not term or len(term) > 100 or not any(char.isalnum() for char in term) for term in terms):
            raise ValueError("Search terms must contain between 1 and 100 characters")
        if len({term.casefold() for term in terms}) != len(terms):
            raise ValueError("Missing-evidence search terms must be distinct")
    revision = judgment.suggested_revision
    if revision is not None:
        ids = set(revision.evidence_ids)
        quoted = {quote.evidence_id for quote in judgment.quotes}
        if packet.blocking_reasons or reviewed != set(indexed):
            raise ValueError("A revision needs eligible evidence and complete declared review")
        if len(ids) != len(revision.evidence_ids) or not ids <= quoted:
            raise ValueError("Revision evidence IDs must be distinct, reviewed and quoted")
    return {"packet_id": packet.packet_id, "judgment_origin": "CLIENT_MODEL",
            "judgment": judgment.model_dump(mode="json"), "quotes": quotes,
            "validation_status": "EVIDENCE_LINKS_VALID", "semantic_judgment_verified": False,
            "suggested_revision_semantically_verified": False,
            "findings_semantically_verified": False,
            "coverage_basis": "client_declared_evidence_ids_not_observed_cognition",
            "reference_status": packet.reference_status,
            "scope": "provided_source_text_only", "blocking_reasons": packet.blocking_reasons}


def _validate_findings(packet: ReviewPacket, judgment: ClientJudgment) -> None:
    """Reject inconsistent declarations; do not infer relations from the text."""
    parts = [finding.claim_part for finding in judgment.findings]
    binding = (packet.reference or {}).get("manuscript_occurrence") or {}
    source_specific = binding.get("clause_review_version") == 1
    if source_specific and not parts:
        raise ValueError("Manuscript findings must identify at least one exact claim_part attributed to this citation")
    if len(set(judgment.author_parts)) != len(judgment.author_parts):
        raise ValueError("Each author_parts entry must be distinct")
    for author_part in judgment.author_parts:
        start = packet.claim.find(author_part)
        if start == -1 or packet.claim.rfind(author_part) != start:
            raise ValueError("Each author_parts entry must identify one exact substring of the original claim; include more context")
        end = start + len(author_part)
        for part in parts:
            # A source substring starting before the author text may still overlap it.
            source_start = packet.claim.find(part, max(0, start - len(part) + 1))
            if 0 <= source_start < end:
                raise ValueError("author_parts must be separate from the text attributed to this citation's findings")
    if not parts:  # Single claims and earlier manuscript packets accept the original schema.
        return
    if len(set(parts)) != len(parts):
        raise ValueError("Use one finding per claim_part; represent conflicting observations as UNCLEAR")
    quoted = {quote.evidence_id for quote in judgment.quotes}
    for finding in judgment.findings:
        part = finding.claim_part
        start = packet.claim.find(part)
        if start < 0:
            raise ValueError("Each finding claim_part must be an exact substring of the original claim")
        if source_specific:
            marker_only = part.startswith("[") and re.fullmatch(r"[\[\]\d\s,，;；–—−-]+", part)
            if marker_only or not any(char.isalnum() for char in part):
                raise ValueError("A manuscript finding must include the cited claim text, beyond punctuation or a citation marker")
            if packet.claim.rfind(part) != start:
                raise ValueError("The finding claim_part occurs more than once in the sentence; include more context")
        ids = set(finding.evidence_ids)
        if len(ids) != len(finding.evidence_ids) or not ids <= quoted:
            raise ValueError("Each finding needs distinct, reviewed and quoted evidence IDs")
        if finding.relation in {"SUPPORTS", "CONTRADICTS"} and not ids:
            raise ValueError("A positive or opposing finding needs quoted evidence")
    relations = {finding.relation for finding in judgment.findings}
    conclusion = judgment.conclusion
    if conclusion == "UNCERTAIN":
        return  # Ambiguity/conflict can remain unresolved; no forced label.
    if conclusion == "CONTRADICTED":
        valid = "CONTRADICTS" in relations
    elif conclusion == "SUPPORTED":
        valid = relations == {"SUPPORTS"}
    else:
        valid = "NOT_ADDRESSED" in relations and "CONTRADICTS" not in relations
    if not valid:
        raise ValueError("Conclusion conflicts with the declared claim findings; review the evidence and findings")
