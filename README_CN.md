# Academic Guardrail Agent

[English](README.md) · **简体中文**

一句话引用了好几篇论文，每篇究竟支持哪几个字？Academic Guardrail 是一个 MCP 服务，可审查 Word、Markdown 和带文本层的 PDF 稿件。客户端阅读参考文献、逐分句判断，服务端逐字核对引句，把每项判断和出处连到同一份离线 HTML 报告里。

[**打开引用星图 ↗**](https://lyrafelix.github.io/Academic_Guardrail_Agent/) · [查看分句判断](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-1) · [在本地运行](#在本地运行)

<a href="https://lyrafelix.github.io/Academic_Guardrail_Agent/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/simclr-cover-dark.png">
    <img src="docs/assets/simclr-cover-light.png" alt="SimCLR 分句审查与四处引用的星图。默认批量应从 256 改为 4096，训练 100 轮有原文支持。">
  </picture>
</a>

## 一处引用，两项判断

> SimCLR uses a default batch size of 256 for 100 epochs [1].

| 稿件中的原话 | 对照原文后的判断 |
| --- | --- |
| **default batch size of 256** | **矛盾。** 默认训练批量为 **4096**，这里需要改。 |
| **100 epochs** | **支持。** 论文给同一次训练设置了 **100 轮**，这里可以保留。 |

打开记录 1，点击分句旁的证据编号，就能看到逐字引文，再点“打开原文”可读到本次核查用的摘录。记录 2 也引用 SimCLR，仅陈述训练轮数，因此有独立的“支持”判断。[打开记录 1](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-1) · [对照记录 2](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-2) · [查看论文第 3 页](https://proceedings.mlr.press/v119/chen20j/chen20j.pdf#page=3)

如果一句话引用多篇论文，点“同句其他引用”可以查看另一篇具体对应的稿件片段。作者自己的推论或实验结果也可以单独标出。[如何读复合句](docs/manuscript_review_guide.md#同一句引用多篇文献时怎样读)

公开示例使用仓库自带的原文摘录，回放两条预设判断，模型调用为零。另外两条记录分别展示已确认撤稿和缺少本地原文的情况。[示例初稿](docs/examples/manuscript_review.md) · [本次核查的原文摘录](https://lyrafelix.github.io/Academic_Guardrail_Agent/references/simclr.txt) · [出版方撤稿通知](https://doi.org/10.1038/nature13598)

## 在本地运行

在 Python 3.10 或更高版本的环境里，克隆仓库并运行离线示例。

```bash
git clone https://github.com/LyraFelix/Academic_Guardrail_Agent.git
cd Academic_Guardrail_Agent
python -m pip install .
python -m scripts.validate_manuscript_review --output scratch/manuscript_demo
```

用浏览器打开 `scratch/manuscript_demo/md/report.html`。Word 示例的报告在 `scratch/manuscript_demo/docx/report.html`。两份 HTML 都可以离线使用。每次重跑示例，请换一个新的输出目录。

也可以直接用命令行在仓库示例上核查书目信息、撤稿记录和措辞差异。

```bash
academic-guardrail audit docs/examples/sample_manuscript.md --offline -o audit.html
```

## 接入自己的稿件

准备一份带编号参考文献表的 Word、Markdown 或文本层 PDF 初稿，再把参考论文放进一个目录。如果你的 MCP 客户端使用 `mcpServers` 配置，可以这样添加已安装的服务。

```json
{
  "mcpServers": {
    "academic-guardrail": { "command": "academic-guardrail-mcp" }
  }
}
```

在客户端打开 `review_manuscript_workflow`，也可以直接提出要求。

> 核对 draft.docx 里的每处引用，参考论文在 references/。逐篇标出它支持或反驳的稿件片段，附上对应的逐字引文，单列我自己的推论。标出缺少原文及已撤稿的条目，把报告保存为 draft_review.html。

客户端负责判断原文是否支持论断。服务端对照保存的证据逐字核验引文，记录出处。换掉一篇参考论文后，关联旧文件的判断会进入报告的历史记录。整稿流程默认在本地检索原文，客户端模型的运行位置取决于你的配置。[整稿使用导读](docs/manuscript_review_guide.md) · [CLI、MCP 与 Docker 接口参考](docs/interface_reference_CN.md)

## 适用范围与实测

- **文档解析。** 整稿流程能识别编号引用和常见的作者年份格式。带文本层的 PDF 可利用引文链接区分参考文献和代码下标。参考文献表之后有明确标题的附录也可用于取证。扫描稿需要先做 OCR，复杂排版可能影响文本顺序。
- **撤稿核查。** 离线库内置三个历史示例，在线模式可以查询文献服务。查不到记录时，撤稿状态仍待核实。
- **此前的检索评测。** 在基于 15 篇论文编写的 90 条论断上，定向补查比单次阅读全文少用 26.11% 的输入 token，找回 45 条矛盾中的 40 条。单次阅读全文找回了全部 45 条。该评测早于本次附录解析与词法检索更新。[对照结果与适用范围](docs/expanded_local_followup_results.md)

## 文档导航

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 配置客户端、看懂返回字段 | [接口参考](docs/interface_reference_CN.md) · [SDK 与 stdio 配置](docs/mcp_sdk_migration_guide.md) |
| 从一处引用查到原文 | [整稿审读导读](docs/manuscript_review_guide.md) · [单篇文献补查](docs/local_followup_guide.md) |
| 复现证据检查 | [检索回归结果](docs/manuscript_retrieval_results.md) · [评测运行说明](benchmarks/README.md) |
| 阅读或修改源码 | [代码导读](docs/learning_guide.md) · [贡献指南](CONTRIBUTING.md) · [MIT 许可证](LICENSE) |
