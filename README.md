# Academic Guardrail Agent

**English** · [简体中文](README_CN.md)

See which part of a sentence each cited paper supports. Academic Guardrail is an MCP server for Word, Markdown and text-layer PDF drafts. Your client reads the reference papers and judges each cited clause. The server checks its quotes and links each finding to the source in an offline HTML report.

[**Open the citation map ↗**](https://lyrafelix.github.io/Academic_Guardrail_Agent/) · [Inspect a finding](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-1) · [Run it locally](#quickstart)

<a href="https://lyrafelix.github.io/Academic_Guardrail_Agent/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/simclr-cover-dark.png">
    <img src="docs/assets/simclr-cover-light.png" alt="SimCLR citation review beside a four-citation map. Correct the default batch size from 256 to 4096 and keep the supported 100 epochs.">
  </picture>
</a>

## One citation, two findings

> SimCLR uses a default batch size of 256 for 100 epochs [1].

| Words in the draft | What the paper establishes |
| --- | --- |
| **default batch size of 256** | **Contradicted.** The default run used a batch size of **4096**. |
| **100 epochs** | **Supported.** The paper gives this duration for the same run. |

Open record 1 and select an evidence ID to see the exact quote. The source link opens the excerpt used in the review. A second citation to SimCLR mentions only the duration and has its own supported judgment. [Inspect record 1](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-1) · [Compare record 2](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-2) · [Read the paper, p. 3](https://proceedings.mlr.press/v119/chen20j/chen20j.pdf#page=3)

When several papers share a sentence, you can move between their records to see the words attributed to each one. The report can also show which inference or result belongs to the manuscript authors. [Guide to reading compound sentences](docs/manuscript_review_guide.md#同一句引用多篇文献时怎样读)

The public demo replays two scripted judgments on a bundled excerpt with zero model calls. Two more records show a confirmed retraction and a missing reference file. The report interface is in Chinese. [Example draft](docs/examples/manuscript_review.md) · [Reviewed excerpt](https://lyrafelix.github.io/Academic_Guardrail_Agent/references/simclr.txt) · [Retraction notice](https://doi.org/10.1038/nature13598)

## Quickstart

From a Python 3.10+ environment, clone the repository and run the offline example.

```bash
git clone https://github.com/LyraFelix/Academic_Guardrail_Agent.git
cd Academic_Guardrail_Agent
python -m pip install .
python -m scripts.validate_manuscript_review --output scratch/manuscript_demo
```

Open `scratch/manuscript_demo/md/report.html` in your browser. The Word version is in `scratch/manuscript_demo/docx/report.html`. Choose a fresh output directory for each run. Both reports are self-contained and work offline.

To try the Python CLI on the bundled draft, run a metadata, retraction and wording check.

```bash
academic-guardrail audit docs/examples/sample_manuscript.md --offline -o audit.html
```

## Review your own draft

Use a Word, Markdown or text-layer PDF draft with a numbered bibliography and a folder of reference papers. For clients that accept `mcpServers`, add the installed executable to the client configuration.

```json
{
  "mcpServers": {
    "academic-guardrail": { "command": "academic-guardrail-mcp" }
  }
}
```

Open the `review_manuscript_workflow` prompt in your client, or ask it directly.

> Review each citation in draft.docx against the papers in references/. For each paper, show which words in my draft it supports or contradicts and the exact source passage. Mark my own inferences separately. Flag missing papers and retractions. Save the report to draft_review.html.

Your client makes the semantic judgments. The server checks quoted text against the saved evidence and records source coordinates. Replacing a paper moves judgments tied to the old copy into the report’s history. The workflow uses local source retrieval by default. The client model runs wherever you configured it. [Manuscript walkthrough (中文)](docs/manuscript_review_guide.md) · [CLI, MCP and Docker reference](docs/interface_reference.md)

## Coverage and evaluation

- **Document coverage.** The manuscript workflow handles numbered citations and common author–year forms. On text-layer PDFs it can use citation links to distinguish references from code indices. Clearly marked appendices after the bibliography can supply evidence. Scanned PDFs need OCR, and complex layouts can affect text order.
- **Retractions.** The bundled offline database contains three historical examples. Online checks query bibliographic providers. A missing record leaves the retraction status unconfirmed.
- **Earlier retrieval evaluation.** On 90 authored claims from 15 papers, targeted follow-up used 26.11% fewer input tokens than one full-text call and recovered 40 of 45 contradictions. Full-text reading recovered 45 of 45. This evaluation predates the current appendix and lexical retrieval changes. [Comparison and limitations](docs/expanded_local_followup_results.md)

## Documentation

| I want to… | Start here |
| --- | --- |
| Understand a result or configure a client | [Interface reference](docs/interface_reference.md) · [SDK and stdio setup](docs/mcp_sdk_migration_guide.md) |
| Follow a quote back to its source | [Manuscript workflow](docs/manuscript_review_guide.md) · [Local follow-up](docs/local_followup_guide.md) |
| Reproduce the evidence checks | [Retrieval regression](docs/manuscript_retrieval_results.md) · [Benchmark instructions](benchmarks/README.md) |
| Work on the code | [Code walkthrough (中文)](docs/learning_guide.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE) |
