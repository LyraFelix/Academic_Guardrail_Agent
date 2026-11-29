# CLI and MCP reference

[Project home](../README.md) · [中文](interface_reference_CN.md)

Run commands from the repository root after installing the package.

## Rebuild the public example

```bash
python -m scripts.build_pages_demo --output scratch/pages/index.html
```

The Pages workflow builds the report from the [example draft](examples/manuscript_review.md) and [SimCLR excerpt](examples/manuscript_refs/simclr.txt). It replays the two saved example judgments through MCP, gives the files portable names, and publishes the generated HTML. Source offsets remain relative to the bundled excerpt. For page coordinates from the original PDF, supply `--simclr-pdf` to `scripts.validate_manuscript_review`.

## Online and offline operation

Default operation queries OpenAlex, Crossref and/or Semantic Scholar. Supplying `--refs-dir` adds local references but does not disable online queries.

```bash
academic-guardrail audit manuscript.docx --refs-dir references -o report.html
academic-guardrail audit manuscript.docx --refs-dir references --offline -o report.html
academic-guardrail verify "Attention Is All You Need" --detail detailed
```

For CLI reports, choose an `.html` or `.md` destination outside your reference folder. Use a new filename for each draft version.

`--offline` skips online provider construction and embedding model initialization/download. It consults the local retraction database and supplied reference files only. HTML reports use inline CSS/JavaScript and system fonts; opening/filtering them requires no CDN. Following a DOI link still opens an external website.

The bundled retraction database contains **three historical examples**, not the full Retraction Watch database. `RETRACTION_DB_PATH` may point to a local SQLite database with the same schema. No complete database download/synchronization is implemented. An unknown DOI remains unverified offline.

Optional `python -m pip install -e ".[full]"` enables sentence-transformers. In online mode, first use may download a model. Otherwise lexical rules are used. Both approaches provide review hints rather than entailment proofs.

## Result contract

| Field | Meaning |
| --- | --- |
| `status` | Reference/claim outcome: valid, unverified, retracted or mismatch |
| `risk_level` | Alert level within the check's scope |
| `evidence_status` | Online/local match, ambiguity, unavailable provider or other acquisition state |
| `retraction_status` | `CONFIRMED`, `SUSPECTED`, `NO_RECORD`, `NOT_CHECKED` |
| `sources` | Source, kind, identifier, description and source retraction flag |
| `verification_scope` | `REFERENCE_METADATA`, `TEXT_RETRIEVAL` or `RULE_BASED_REVIEW` |
| `alignment_state` | `TEXT_ALIGNED`, `POTENTIAL_CONFLICT`, `REVIEW_REQUIRED`, `INSUFFICIENT_EVIDENCE` |
| `semantic_findings` | Rule code, explanation, exact claim/evidence text, source and available coordinates |
| `claim_alignment_score` | Retrieval similarity, never a truth probability |

Identity is resolved before retraction facts are assigned to a citation. An ambiguous candidate does not establish that the cited paper is retracted. Title keywords are only suspected signals. Explicit retraction evidence for the same DOI is retained when merging providers.

`PASS` is limited to metadata checks. Claim checks receive at least `NOTICE`, including `TEXT_ALIGNED`; wording agreement does not establish scientific correctness. `NO_RECORD` is limited to consulted sources, never an assertion of normal status. Failures are kept distinct from empty results. Local matching uses extracted metadata; a title appearing in another paper's bibliography is not identity evidence.

## MCP

One MCP server exposes twelve tools and two workflow prompts.

| Tool | Purpose |
| --- | --- |
| `verify_single_citation` | Check one reference's identity, metadata and retraction evidence |
| `check_paper_retraction` | Query retraction evidence by DOI, reusing single-reference verification |
| `audit_document_claims` | Audit a document, return findings and save an HTML report |
| `generate_audit_html_report` | A convenience entry point whose main output is the HTML report |
| `prepare_claim_review` | Resolve a reference or accept supplied text; save an evidence packet for the client |
| `read_claim_evidence` | Read remaining evidence pages from the same saved snapshot |
| `record_claim_review` | Check snapshot digest, evidence IDs and exact quotes; save the client's judgment |
| `prepare_local_claim_review` | Match one local paper and freeze its real abstract or full text |
| `follow_up_local_claim` | Search that same paper once for a gap recorded by the client; preserve earlier evidence |
| `generate_claim_review_report` | Export selected saved judgments and their before/after evidence to HTML |
| `prepare_manuscript_review` | Bind each occurrence in a Markdown, Word or text-layer PDF draft to its local source and evidence packet |
| `generate_manuscript_review_report` | Combine the draft, saved judgments, exact quotes and unresolved occurrences in one HTML report |

Configure an MCP client to launch the installed executable:

```json
{"mcpServers": {"academic-guardrail": {"command": "academic-guardrail-mcp"}}}
```

If a desktop client cannot find the command, run `python -c "import sys; print(sys.executable)"` in the environment where you installed the project. Set `command` to the printed absolute path and `args` to `["-m", "academic_guardrail.mcp_server"]`.

For Docker stdio, build the image from the repository root. Mount the draft, references and report folder under `/work`, then use container paths in tool arguments. The named volume preserves review IDs between launches.

```sh
docker build -t academic-guardrail:local .
docker run --rm -i -v D:/papers:/work -v academic_guardrail_reviews:/state -e ACADEMIC_GUARDRAIL_REVIEW_DIR=/state academic-guardrail:local
```

The manuscript workflow defaults to offline source retrieval. The client's model runs wherever you configured it. The CLI and the standard document audit provide rule-based checks. In an MCP client, `audit_document_claims` with `client_review: true` starts the manuscript review queue. Set `offline: true` on this entry point for local sources only.

Use the `review_claim_workflow` prompt or ask the client to prepare evidence, read every page, compare subject/relation/numbers/scope/counterevidence, and record its conclusion. Pass the returned `packet_sha256` as `expected_packet_sha256` when recording. A local `REVIEW_REQUIRED` result is a hint for the client to continue, not a final handoff to the user. See the [client workflow and code guide](client_review_guide.md).

For a local paper the client can record a missing fact, search that paper once, then reconsider the claim with both sets of evidence. The HTML shows the query, quotes, locations and file status. See the [local follow-up guide](local_followup_guide.md).

Client conclusions are `SUPPORTED`, `CONTRADICTED`, `NOT_ENOUGH_EVIDENCE` or `UNCERTAIN`. `EVIDENCE_LINKS_VALID` describes the quote and ID checks. Each time you export a manuscript report, the server checks the draft and source files against their saved snapshots. Replacing a paper moves its saved judgments into history. Editing the draft moves all of that draft's saved judgments into history. The original quotes and locations remain available there. Prepare the revised files to review them again.

## Read and test

See the [Chinese code reading guide](learning_guide.md) and [phase-one design](plans/phase_one.md).

The [phase-two guide](phase_two_guide.md) explains separate bibliography entries and body occurrences, source coordinates, and format boundaries. Repeated citations share one metadata lookup but retain separate results. Reports distinguish reference counts, occurrence counts (one per cited key), result rows, parsing diagnostics and text retrieval status.

```bash
academic-guardrail audit docs/examples/phase_two_manuscript.md --refs-dir docs/examples/phase_two_refs --offline -o phase_two_report.html
```

This synthetic fixture has one bibliography entry and three occurrences, including an unresolved `[2]`. Local evidence is retrieved from body passages with file/page/character positions. Abstract and full-text sources remain explicit.

```bash
python -m pytest tests -q
```

Tests isolate caches, block real HTTP and disable embedding models. They validate software behavior, not live provider availability or LLM benchmark accuracy.

Phase four provides a [reproducible evaluation workflow](../benchmarks/README.md) and [Chinese evaluation guide](phase_four_guide.md). Inputs, gold labels and predictions are separate; runs record data/code hashes and support scoring replay. All cited SciFact pairs are retained for native-state, conflict-alert and excerpt diagnostics. Development regressions are reported separately. Original scripts are archived under `benchmarks/legacy/`; historical LLM accuracy remains unverified.

The [semantic coverage follow-up](semantic_coverage_results.md) reports the unresolved rule-only result and a small actual client/MCP pilot separately. Neither insufficient evidence nor a valid quote is counted as successful support/refutation. The pilot is not a general accuracy claim or a comparison against a bare model.

The [expanded client evaluation](client_evaluation_results.md) adds 60 public-train cases in separate discovery/validation partitions and explicitly records the interactive Codex client. It reports remaining errors rather than claiming a verified accuracy gain. Optional source-linked revision suggestions help draft narrower statements without changing the original claim's verdict.

The latest [same-evidence comparison](paired_review_results.md) uses 30 new cases and 90 independent Codex CLI judgments, requesting `gpt-6.1-sol` with high reasoning. Direct / guided direct / MCP agree with the official labels on 22/30, 21/30 and 21/30 cases; contradiction recall is 9/10, 8/10 and 8/10. This small experiment does **not** demonstrate a semantic gain from MCP. The [reading and reproduction guide](paired_review_guide.md) explains optional claim-part findings, the three controls and preserved raw evidence. The subsequent v2 protocol clarifies a common storage contract; its model performance is unmeasured.

The subsequent [local follow-up evaluation](local_followup_results.md) uses 15 authored claims from five real papers (9 development, 6 validation) and 45 independent client calls. Both local follow-up and direct reading of the parsed main text agree with the frozen reference labels on 15/15 cases: 10 correct concrete judgments and 5 remaining insufficient-evidence results, with no false concrete verdicts. Follow-up uses 28.08% fewer input tokens, including the shared initial judgment. This small, targeted sample shows a context reduction, not a semantic accuracy gain or a general 100% accuracy claim. The parser used in that evaluation stopped at References. The current parser resumes indexing at identifiable appendix headings. The [evaluation guide](local_followup_evaluation_guide.md) explains the shared budget, frozen evidence and reproduction boundaries.

The [expanded 90-case evaluation](expanded_local_followup_results.md) uses 15 different, version-pinned papers and `gpt-6.1-terra` / `max`, adding an independent **single-call full-text control**. Local follow-up uses 26.11% fewer input tokens and 19.48% fewer output tokens, but its raw contradiction recall is **40/45 versus 45/45**, with 22 NEI and one uncertain result. It produces 67 correct concrete answers, of which 66 pass output validation, versus 75 for full text. On the separate 60-case validation set, raw contradiction recall is 27/30 versus 30/30. This is a measured completeness/cost tradeoff, not an accuracy improvement. Reasoning output rises 29.15% against the single-call control. All 332 completed-study calls and eight calls from an aborted initial round remain in the 340-call expenditure ledger. Claims are source-grounded and authored, not natural user requests or human-expert gold; native autonomous MCP-client overhead and multi-claim batching are unmeasured.

The [phase-three guide](phase_three_guide.md) explains the separate numeric, negation, causal and scope rules. Each finding retains its triggering evidence. Run the synthetic four-category example or replay the real offline CLI/MCP interfaces:

```bash
academic-guardrail audit docs/examples/phase_three_manuscript.md --refs-dir docs/examples/phase_three_refs --offline -o phase_three_report.html
python scripts/validate_phase_three.py --output-dir phase_three_validation
```

The old five-element `evaluate_alignment()` tuple remains callable, but its state labels now use the review vocabulary above. New Python callers should use `assess()` or `assess_passages()` and named fields. Historical benchmark label mappings require migration before use.

## Limitations

Parsing covers common numbered references, repeated/grouped citations, literal BibTeX fields and common LaTeX citation commands. It does not expand arbitrary TeX macros, cover every author-year style or perform OCR. DOCX extraction covers body paragraphs and tables; complex PDF layout and cross-page sentence order remain limited. Local metadata extraction is heuristic. Matching scores are not calibrated probabilities. Bounded wording checks flag explicit quantities, negation and qualifiers; complex semantics need the client model's analysis, which can still be wrong. Missing sources and unresolved ambiguity need additional evidence or human input. Online and local retraction coverage may be incomplete or stale. No scientific truth or benchmark accuracy claim follows from the regression tests.
