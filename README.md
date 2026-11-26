# Academic Guardrail Agent

**English** · [简体中文](README_CN.md)

Check what a paper actually says about a claim in your draft. Academic Guardrail gives your MCP client the source passages, checks the quotes it returns, and puts each citation, judgment and source location in one HTML report.

[**Open the example report ↗**](https://lyrafelix.github.io/Academic_Guardrail_Agent/) · [Run it locally](#quickstart) · [Connect your MCP client](#review-your-own-draft)

<a href="https://lyrafelix.github.io/Academic_Guardrail_Agent/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/simclr-cover-dark.png">
    <img src="docs/assets/simclr-cover-light.png" alt="SimCLR citation review. The draft gives a batch size of 256. The paper gives 4096. The report maps four citation occurrences.">
  </picture>
</a>

## One paper, two judgments

The example draft cites SimCLR twice. One sentence gives a default batch size of **256**. The other says training lasted **100 epochs**. Page 3 of the paper gives a batch size of **4096** for **100 epochs**. The first citation needs a correction. The second can stay. Each has its own record, even though they share a bibliography entry. [Inspect the disputed sentence](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-1) · [Read the original paper, p. 3](https://proceedings.mlr.press/v119/chen20j/chen20j.pdf#page=3)

The other two records show what happens when evidence is missing. One reference has a confirmed retraction notice. The other has no local source. The public report uses the bundled excerpt and two scripted judgments, with zero model calls. Its interface is in Chinese. [Example draft](docs/examples/manuscript_review.md) · [Source excerpt](docs/examples/manuscript_refs/simclr.txt) · [Retraction notice](https://doi.org/10.1038/nature13598)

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

> Review each citation in draft.docx against the papers in references/. Show me the exact passage and where to find it. Flag missing papers and retractions. Save the report to draft_review.html.

Your client makes the semantic judgments. The server checks quoted text against the saved evidence and records source coordinates. Replacing a paper moves judgments tied to the old copy into the report’s history. The workflow uses local source retrieval by default. The client model runs wherever you configured it. [Manuscript walkthrough (中文)](docs/manuscript_review_guide.md) · [CLI, MCP and Docker reference](docs/interface_reference.md)

## Coverage and evaluation

- **Document coverage.** The manuscript workflow handles numbered citations and common author–year forms. Scanned PDFs need OCR before review. Complex layouts can affect text order.
- **Retractions.** The bundled offline database contains three historical examples. Online checks query bibliographic providers. A missing record leaves the retraction status unconfirmed.
- **Measured trade-off.** On 90 authored claims from 15 papers, targeted follow-up used 26.11% fewer input tokens than one full-text call and recovered 40 of 45 contradictions. Full-text reading recovered 45 of 45. [Comparison and limitations](docs/expanded_local_followup_results.md)

## Documentation

| I want to… | Start here |
| --- | --- |
| Understand a result or configure a client | [Interface reference](docs/interface_reference.md) · [SDK and stdio setup](docs/mcp_sdk_migration_guide.md) |
| Follow a quote back to its source | [Manuscript workflow](docs/manuscript_review_guide.md) · [Local follow-up](docs/local_followup_guide.md) |
| Reproduce the evidence checks | [Retrieval regression](docs/manuscript_retrieval_results.md) · [Benchmark instructions](benchmarks/README.md) |
| Work on the code | [Code walkthrough (中文)](docs/learning_guide.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE) |
