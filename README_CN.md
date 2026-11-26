# Academic Guardrail Agent

[English](README.md) · **简体中文**

核对初稿中的每一处引用，看看论文原文究竟怎么说。Academic Guardrail 把原文交给你的 MCP 客户端，逐字核对它引用的证据，再把稿件原句、判断和出处放进同一份 HTML 报告。

[**打开示例报告 ↗**](https://lyrafelix.github.io/Academic_Guardrail_Agent/) · [在本地运行](#在本地运行) · [接入自己的稿件](#接入自己的稿件)

<a href="https://lyrafelix.github.io/Academic_Guardrail_Agent/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/simclr-cover-dark.png">
    <img src="docs/assets/simclr-cover-light.png" alt="SimCLR 引用核查示例。初稿写的批量是 256，论文给出的数值是 4096。右侧星图对应稿内四处引用。">
  </picture>
</a>

## 同一篇论文，两处引用该怎么改？

示例初稿两次引用 SimCLR。一处写默认训练批量是 **256**，另一处写训练持续 **100 轮**。翻到论文第 3 页，默认批量是 **4096**，训练轮数确实是 **100**。作者只需改第一句。报告给两处引用各留一条记录，读者可以直接点到有争议的那一句。[查看这处矛盾](https://lyrafelix.github.io/Academic_Guardrail_Agent/#record-1) · [对照论文第 3 页](https://proceedings.mlr.press/v119/chen20j/chen20j.pdf#page=3)

其余两条记录展示了原文缺失时的处理。一篇有出版方确认的撤稿通知，另一篇缺少本地参考文件。公开演示使用仓库自带的原文摘录，回放两条预先写好的判断，模型调用为零。[示例初稿](docs/examples/manuscript_review.md) · [原文摘录](docs/examples/manuscript_refs/simclr.txt) · [出版方撤稿通知](https://doi.org/10.1038/nature13598)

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

> 核对 draft.docx 里的每处引用，参考论文在 references/。把稿件原句、逐字引文和原文位置放在一起，标出缺少原文及已撤稿的条目，把报告保存为 draft_review.html。

客户端负责判断原文是否支持论断。服务端对照保存的证据逐字核验引文，记录出处。换掉一篇参考论文后，关联旧文件的判断会进入报告的历史记录。整稿流程默认在本地检索原文，客户端模型的运行位置取决于你的配置。[整稿使用导读](docs/manuscript_review_guide.md) · [CLI、MCP 与 Docker 接口参考](docs/interface_reference_CN.md)

## 适用范围与实测

- **文档解析。** 整稿流程能识别编号引用和常见的作者年份格式。扫描版 PDF 需要先做 OCR，复杂排版可能影响文本顺序。
- **撤稿核查。** 离线库内置三个历史示例，在线模式可以查询文献服务。查不到记录时，撤稿状态仍待核实。
- **取证取舍。** 在基于 15 篇论文编写的 90 条论断上，定向补查比单次阅读全文少用 26.11% 的输入 token，找回 45 条矛盾中的 40 条。单次阅读全文找回了全部 45 条。[对照结果与适用范围](docs/expanded_local_followup_results.md)

## 文档导航

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 配置客户端、看懂返回字段 | [接口参考](docs/interface_reference_CN.md) · [SDK 与 stdio 配置](docs/mcp_sdk_migration_guide.md) |
| 从一处引用查到原文 | [整稿审读导读](docs/manuscript_review_guide.md) · [单篇文献补查](docs/local_followup_guide.md) |
| 复现证据检查 | [检索回归结果](docs/manuscript_retrieval_results.md) · [评测运行说明](benchmarks/README.md) |
| 阅读或修改源码 | [代码导读](docs/learning_guide.md) · [贡献指南](CONTRIBUTING.md) · [MIT 许可证](LICENSE) |
