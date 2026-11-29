# 用一份初稿和参考目录生成整稿报告

准备一份含编号参考文献表的 Markdown、Word 或文本层 PDF 初稿，将能取得的参考论文放进一个目录。正文可以混用编号和常见作者年份引用。客户端逐处判断，Academic Guardrail 核对引文和来源位置。作者可以在同一份 HTML 里看到哪些句子需要改，哪些引用还要确认书目，哪些旧判断需要重新审查。

## 先看完整例子

从源码安装后，在仓库根目录运行下列命令，输出目录选一个新的路径。

```bash
python -m scripts.validate_manuscript_review --output scratch/manuscript_demo
```

打开 `scratch/manuscript_demo/md/report.html` 或 `scratch/manuscript_demo/docx/report.html`。演示把同一份初稿分别作为 Markdown 和 Word 输入，走真实 MCP 通信。它使用两条预先写好的语义判断。脚本会读完证据分页，提交判断，并检查逐字引文是否等于原文件在相应坐标的文本。

Word 示例里，正文写有 `[1]`，参考文献表使用 Word 自带的单级十进制自动编号。服务端从列表定义读出显示的序号，保留原段落的字符位置。书目放在“参考文献”或“References”等标题后。遇到多级列表等无法确定编号的情况，打开报告中的解析提示，可把相应书目改成显式的 `[1]`、`[2]` 再检查。

| 初稿里的位置 | 报告中应看到的内容 |
| --- | --- |
| 第一处引用 [1]，默认批量是 256，训练 100 轮 | 反驳。默认批量是 4096，100 轮有依据。 |
| 第二处引用 [1]，默认训练 100 轮 | 支持。同一篇论文在这句话下有一条独立记录。 |
| 引用 [2]，2014 年的 Nature 论文 | 离线库给出已确认的撤稿记录。该行保留来源状态，语义取证受阻。 |
| 引用 [3]，演示用 pilot 文献 | 缺少能匹配的本地文件，报告列明原因。 |

在引用星图上点击记录 1，可以看到训练批量与训练轮数各自的判断，并从证据编号跳到原文摘录。[报告星图截图](examples/manuscript_atlas.png) · [分句卡片截图](examples/manuscript_example.png)

仓库内的 `simclr.txt` 只收录节选。报告里 TXT 的行号和字符区间定位到这份节选。使用原始 PDF 可得到 PDF 页码。先把固定版本保存到本机，再运行下面的命令。两个版本的报告都会核验默认设置与训练数字的原句来自 PDF 第 3 页。[SimCLR v3 原文](https://arxiv.org/pdf/2002.05709v3#page=3) · [演示初稿](examples/manuscript_review.md)

```bash
python -m scripts.validate_manuscript_review --simclr-pdf path/to/simclr.pdf --output scratch/manuscript_pdf_demo
```

## 换上自己的初稿

如果初稿是带文本层的 PDF，可直接提交原文件。把参考论文单独放在一个目录，保留下载时的文件名即可。对 IEEE 风格的 `[8]–[10]`，报告为 8、9、10 各建一行，三行共用稿件中这段标记的位置。打开某行，先核对原稿页码和句子，再查该行绑定的论文、证据页码和逐字引文。双栏阅读顺序依赖 PDF 的文本层；扫描页和乱序文本需要对照原版版面。

没有 DOI 时，先看 PDF 首页可辨认的题名与署名，再与书目匹配。若两篇论文仅有版本号、研究对象或标题关键词的差别，查看待确认的候选并补齐正确文献。单独的卷首期刊名、下载文件名或正文中提到的其他 DOI 都不足以确认身份。

按 README 的 MCP 配置，在能访问稿件目录的客户端启动 `academic-guardrail-mcp`。选择 `review_manuscript_workflow`，传入 `file_path`、`refs_dir` 和新的 `output_path`。支持工具但没有提示菜单的客户端可直接使用这段请求：

> 请用 Academic Guardrail 审查我这份 draft.docx，参考文献在 references。用 prepare_manuscript_review 建立整稿审查。按每处引用分别读完证据，提交带逐字引文的判断，保留缺文献、歧义及撤稿条目。最后用 generate_manuscript_review_report 输出 draft_review.html，告诉我哪些句子要改、哪些引用还缺原文。

也可将已有 `audit_document_claims` 的 `client_review`、`offline` 均设为 `true`。返回的是同一种审查队列。普通 CLI 的 `audit` 命令仍可生成规则和元数据报告。模型由 MCP 客户端提供，离线参数控制服务端的检索。

全文证据包收录可定位的正文。书目之后有明确边界的附录可以继续取证，附录自己的参考文献表再次截断。PDF 首页可定位的独立题名会标为 `LOCAL_TITLE`，可用来核对论文或方法名称；定量结果仍要查正文或附录。缺少标题的附录、扫描页和复杂表格需要核对原版版面。字体映射损坏时，解析提示会给出受影响的页码；遇到带替代符号的公式，请回到 PDF 检查原字。

1. **固定稿件和来源。** `prepare_manuscript_review` 读取稿件字节，记录每处引用的 `occurrence_id`、句子和位置。假设书目中只有编号 [2] 符合 Chen 等人、2020 年，那么正文里的 [2] 和 (Chen et al., 2020) 都指向这篇论文，各自有独立的证据包。找不到书目、符合条件的书目有多条，或认得引用但无法可靠拆解署名时，该处标为“待确认引用”。如果书目已经确定，缺少本地原文则标为“来源受阻”。先查看队列里的 `parse_diagnostics`。目前这条工作流要求文末书目带编号，罕见引用格式仍可能漏识别。
2. **阅读、判断和保存。** 初稿的引用清单一次返回，每处引用的证据单独分页。对每一行 `PENDING`，把该行的 `packet_id` 传给 `read_claim_evidence`，从第 0 项开始读到 `next_offset` 为空。用 `record_claim_review` 提交结论、理由和引文，`expected_packet_sha256` 必须与阅读时相同。确实读完的连续编号可写成 `"reviewed_evidence_ids": ["e1-e91"]`。引文和逐项判断仍使用一个具体编号，例如 `e45`。服务端会拒绝越界、重复或重叠。支持、反驳和证据不足都要求声明全包。只读了一部分时可以记录 `UNCERTAIN`，列出实际读过的编号。
3. **按需要补查。** 对放不下或希望先读摘要的论文，可显式选择 `initial_scope="abstract"`。记录缺失的数字、条件或其他必要事实，调用 `follow_up_local_claim` 定向查同一篇论文，再读取新包并保存判断。两次判断都留在同一处引用下。[补查工作流](local_followup_guide.md)
4. **导出一份报告。** `generate_manuscript_review_report` 根据 `manuscript_id` 找到保存记录，重新核对稿件和来源文件的内容。单一补查链展示初判和终判。有多条独立判断时均保留，并标明尚未选择，可用 `review_ids` 对指定引用选择一条。换掉一篇 PDF 只影响引用它的旧判断。改动初稿后，旧稿上所有已保存的判断都移入“历史判断待重审”。历史卡片保留原句、旧理由、逐字引文和当时的坐标，当前结论的计数与筛选只收录仍有效的判断。

打开报告可按“矛盾”“证据不足”或“来源受阻”筛选。遇到有超链接的 PDF，解析器优先用能对齐正文标记的 `cite.` 链接识别引文，并结合字体和上下文区分代码下标。没有链接的引文也能按文本识别。

### 同一句引用多篇文献时怎样读

先读卡片里的稿件原句，再看这篇参考文献所对应的原稿片段。每个片段都有独立判断。点击支持或反驳旁的证据编号，可以核对该篇文献的逐字引文和页码。同一句的其他文献有各自的判断。作者自己的实验、比较或推论可以单独标出。

以演示中的 SimCLR 为例，一句话同时写了默认批量为 256、训练 100 轮。报告把批量对应到给出 4096 的反证，把 100 轮对应到训练时长的引文。即使整条引用标为矛盾，读者也可以定位需要改的那几个字。

新建的整稿证据包声明 `clause_review_version=1`。提交判断时，客户端为每篇文献填写 `findings`，其中的 `claim_part` 逐字取自稿句。支持和反驳都要给出该记录中已引用的 `evidence_ids`。同一句有作者自己的操作或推论时，可把原稿片段填入 `author_parts`。补查后也要按新包的证据编号重新绑定。分句归属和语义关系由客户端判断，服务端校验原字、编号和来源。历史记录仍可打开，缺少分句归属的旧判断会在卡片上注明。

若同一个短语在原句里出现两次，连同临近的主语、谓语或引用标记一起摘录，使读者能唯一定位。点击“同句其他引用”可以切到同一句里另一篇文献的记录。相同文字出现在稿件其他位置时，两处仍各自保留。

以下回归覆盖附录、同源补查、PDF 标记及每篇文献的分句归属，可在安装了测试依赖的仓库根目录运行。

```bash
python -m pytest -q tests/test_local_evidence_sections.py tests/test_local_evidence.py tests/test_passage_retrieval.py tests/test_pdf_citation_markers.py tests/test_claim_findings.py tests/test_manuscript_review.py
```

HTML 记录导出时的状态。换文件后，使用原 `manuscript_id` 重新导出到新路径，可查看哪些旧判断已转入历史。旧快照已经记录的缺号、重号引用，也会在重新导出时显示为待确认。要判断新版内容或找回旧解析器漏掉的引用，再调用 `prepare_manuscript_review`。

作者年份匹配允许用第一作者姓氏简称一篇合著论文。例如 `(Chen, 2020)` 会在编号书目中查找第一作者为 Chen、发表年份为 2020 的条目。符合的有两篇时，报告保留候选。正文明确写了两位作者或“等人”时，匹配还会检查这些署名信息。

## 用 Word 和 Markdown 检查改稿与换 PDF

在仓库根目录运行下面的命令。脚本用两种格式分别回放同一篇五处引用的初稿，实际通过 MCP 保存三条预设判断。打开输出目录中 `docx/` 或 `md/` 下的三个 HTML，可逐处核对这些变化。[示例初稿](examples/mixed_citation_review.md) · [验证脚本](../scripts/validate_manuscript_revisions.py)

```bash
python -m scripts.validate_manuscript_revisions --output scratch/manuscript_revisions
```

| 报告 | 当前支持 | 当前反驳 | 历史 | 待确认 |
| --- | ---: | ---: | ---: | ---: |
| `initial.html`，初次保存 | 2 | 1 | 0 | 2 |
| `changed_paper.html`，原路径的 PDF 从 25 个样本改为 40 个 | 1 | 1 | 1 | 2 |
| `changed_draft.html`，恢复原 PDF，只改初稿 | 0 | 0 | 3 | 2 |

Nguyen 2018 在书目中找不到，Lee 2021 则有两个候选。这两处在三份报告里都能查到原句和位置。换 PDF 后，历史卡片引用的仍是当时读到的“25 个样本”。这个演示验证的是绑定、保存和导出流程，语义判断由脚本预设。

## 连续编号的离线复验

在上轮 90 条补查流程最终回答中，客户端逐个列出了 4,907 个证据编号。把每条回答实际列出的编号改写成连续范围后，90 条回答共用 90 个范围。两种写法的逐字引文位置一致，都有 89 条通过。SimCLR 的一条回答只声明了 `e1-e90`，包内还有 `e91`，两种写法都被拒绝。这里统计的是声明条目数，客户端的 token 消耗需要单独测量。

有历史归档时可从仓库根目录重算。输出选一个新的文件名。[校验脚本](../scripts/replay_review_coverage.py)

```powershell
python -m scripts.replay_review_coverage --runs ../audit_guardrail_20261118_terra_max_evaluation/runs_02 --output scratch/range_replay.json
```

## 按代码走一次

| 想弄清的问题 | 从这里开始 |
| --- | --- |
| 一个连写的 IEEE 引用范围怎样变成多行？ | [ieee.py](../src/academic_guardrail/core/ieee.py) 识别书目与标题结构，[parser.py](../src/academic_guardrail/core/parser.py) 展开引用并保留原标记的位置。 |
| 为什么这篇 PDF 会被选中，或者需要我确认？ | [pdf_identity.py](../src/academic_guardrail/core/pdf_identity.py) 提取首页信息，[ref_resolver.py](../src/academic_guardrail/core/ref_resolver.py) 检查候选身份，[ref_store.py](../src/academic_guardrail/core/ref_store.py) 选择原文件。 |
| 为什么有的作者年份引用需要我确认？ | [author_year.py](../src/academic_guardrail/core/author_year.py) 对照编号书目的作者与发表年份，保留无法确定的标记。[manuscript_review.py](../src/academic_guardrail/core/manuscript_review.py) 将原因和候选条目写入队列。 |
| 同一篇文献被引两次，为什么有两个结果？ | [parser.py](../src/academic_guardrail/core/parser.py) 的 `_add_occurrence` 记录每处正文引用，[manuscript_review.py](../src/academic_guardrail/core/manuscript_review.py) 为每处可审查引用建立独立证据包。 |
| 怎样避免把别处的引文挂到这句话上？ | [review_store.py](../src/academic_guardrail/core/review_store.py) 在保存时检查稿件、原文和证据快照。[manuscript_report.py](../src/academic_guardrail/core/manuscript_report.py) 按稿件、引用位置和原始证据包重新校验关联。 |
| 搜索能识别断行，为什么还能回到原字？ | [search_view.py](../src/academic_guardrail/core/search_view.py) 保留从搜索文本到原文的坐标对应关系。[passage_ranking.py](../src/academic_guardrail/core/passage_ranking.py) 挑选候选原段，[passage_structure.py](../src/academic_guardrail/core/passage_structure.py) 查找关联小标题和表头。 |
| 连续编号是否会放过错误引文？ | [claim_review.py](../src/academic_guardrail/core/claim_review.py) 先在当前包里展开声明，再用具体编号和原文子串核对每条引文。结果通过表示引用位置可核对，语义判断仍来自客户端。 |
| 怎么复现这两份报告和离线评测？ | [示例 MCP 客户端](../scripts/validate_manuscript_review.py) 执行两种稿件格式。[90 条样本的检索回归](manuscript_retrieval_results.md) 记录历史输入、消融步骤和结果。 |
