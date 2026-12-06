# jsonl-doctor

**面向 LLM 训练与评测数据的只读 CI 门禁。**

[English](README.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)](pyproject.toml)

jsonl-doctor 在 JSON Lines 数据集进入训练或评测管线之前对其进行检查：逐行合法性、规格一致性（带自动规格推断）、精确与近似重复、基准污染、凭证形状密钥——最后收成一个 PASS / WARN / FAIL 门禁判定，退出码对 CI 友好。

本工具的三个根本属性：

- **零依赖。** 只用 Python 标准库。没有需要 pip 安装的东西，没有需要搭建的环境：拷贝目录即可运行。
- **严格只读。** 工具永不修改、修复或重写你的数据。它只给出判定与证据；如何处置由你的管线决定。
- **一道门禁，一份凭证。** 规格推断与可复核的机器可读 manifest（在扫描过程中对实际读到的字节计算的文件哈希、规格指纹、实际生效策略指纹）收进同一道门禁，一次通过的运行事后可以逐字节重新验证。

## 三十秒红 → 绿

一份混入了评测题的训练文件：

```console
$ ./jsonl-doctor contaminate examples/train.jsonl --benchmark examples/eval.jsonl --train-field question --eval-field question
Dataset: examples/train.jsonl (3 records, 0 skipped)
Benchmarks: examples/eval.jsonl (3 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 1
  dataset line 1 ~ examples/eval.jsonl line 1: similarity 1.00
Normalized matches: 0
Fragment matches: 1
  dataset line 2 ~ examples/eval.jsonl line 2: coverage 0.91
Near matches (warning only): 0
Contaminated dataset lines: 2  Warning-only lines: 0
Verdict: FAIL
```

删掉被污染的记录，同一条命令变绿：

```console
$ ./jsonl-doctor contaminate examples/train-clean.jsonl --benchmark examples/eval.jsonl --train-field question --eval-field question
Dataset: examples/train-clean.jsonl (2 records, 0 skipped)
Benchmarks: examples/eval.jsonl (3 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 0
Normalized matches: 0
Fragment matches: 0
Near matches (warning only): 0
Contaminated dataset lines: 0  Warning-only lines: 0
Verdict: PASS
```

## 目录

- [问题所在](#问题所在)
- [功能](#功能)
- [安装](#安装)
- [用法](#用法)
  - [check —— 每行都是合法 JSON 吗？](#check--每行都是合法-json-吗)
  - [schema —— 记录符合规格吗？](#schema--记录符合规格吗)
  - [schema --infer —— 从数据生成规格](#schema---infer--从数据生成规格)
  - [dupes —— 精确与近似重复](#dupes--精确与近似重复)
  - [contaminate —— 基准是否混进了训练数据？](#contaminate--基准是否混进了训练数据)
  - [secrets —— 凭证形状](#secrets--凭证形状)
  - [stats —— 结构概览](#stats--结构概览)
  - [report —— 一趟式门禁，附 manifest](#report--一趟式门禁附-manifest)
- [与同类工具对比](#与同类工具对比)
- [内存画像](#内存画像)
- [工作原理](#工作原理)
- [退出码](#退出码)
- [局限](#局限)
- [路线图](#路线图)
- [贡献](#贡献)
- [许可证](#许可证)

## 问题所在

JSON Lines（`.jsonl`）是 LLM 微调集、评测基准与提示/回复日志的事实格式。它也脆弱得出人意料，问题往往在造成伤害之后才被看见：

- 一行被截断或少一个括号，会让加载器崩溃——或者更糟，悄悄丢掉记录。
- 字段随时间漂移：某个生产者开始把 `id` 发成字符串，或者某个必填字段在部分记录里悄悄消失。
- 重复与近似重复的样本在训练集与测试集之间泄漏，抬高评测分数。
- 基准题目混进训练数据——有时是原样复制，有时是轻微改写，有时是整段嵌进更长的样本里。
- 凭证被提交进数据集，并长期留在里面。

通用 JSON 工具校验的是*语法*。jsonl-doctor 校验的是*数据集*，并且全程不碰数据本身。

## 功能

| 命令 | 作用 |
| --- | --- |
| `check` | 逐行按 JSON 解析；报告坏行的行号与解析器错误信息，以及总行数 / 空行 / 合法 / 坏行计数。 |
| `schema` | 按一份小 JSON 规格（必填字段＋逐字段类型）校验记录；逐条报告违规及其行号。 |
| `schema --infer` | 从数据本身**生成**规格：字段名、归结类型、必填字段与逐字段出现率。把生成的规格喂回 `schema` 即可锁定标准。 |
| `dupes` | 查精确重复（键序无关）与近似重复（64 位 SimHash 指纹＋分带候选生成）。`--field` 只对某个字段的文本打指纹（支持 `messages[*].content` 这类路径）；`--tokenize` 选择词切分 / 字符 bigram / 自动。 |
| `contaminate` | 把数据集与基准文件按四层证据比对——原样精确、归一化精确、片段（字符 n-gram 覆盖率）、SimHash 近似——双侧字段路径、逐对行号证据，前三层硬失败。 |
| `secrets` | 只扫高置信凭证形状（私钥头、AWS access key ID、GitHub token、OpenAI 风格 key、`api_key = ...` 赋值）。只报规则名、行号与字段——永不报原值。 |
| `stats` | 报告文件大小、行数、顶层字段频次与行长分布（最小 / 最大 / 平均）。 |
| `report` | 在**一趟流式扫描**中跑完 check＋schema＋dupes＋stats，末尾给分项与总裁定 PASS / WARN / FAIL。`--manifest` 额外写一份可复核的 JSON 凭证。 |

每条命令都支持 `--json` 机器可读输出，并使用[退出码](#退出码)一节描述的统一退出码。

## 安装

无第三方依赖——只需要 Python 3.9+ 标准库。

```bash
# 方式一：克隆后直接跑
git clone https://github.com/jsonl-doctor/jsonl-doctor.git
cd jsonl-doctor
./jsonl-doctor --help

# 方式二：模块入口，效果相同
python3 -m jsonl_doctor --help

# 方式三：安装控制台脚本
pip install .
jsonl-doctor --help
```

## 用法

以下示例针对 `examples/` 与 `tests/fixtures/` 中的文件运行。所示输出均为程序真实输出。

### check —— 每行都是合法 JSON 吗？

```console
$ ./jsonl-doctor check examples/sample.jsonl
File: examples/sample.jsonl
Total lines: 11  Blank: 1  Valid: 8  Bad: 2
  line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: Unterminated string starting at: line 1 column 19 (char 18)
Result: FAIL
```

### schema —— 记录符合规格吗？

规格是一份小 JSON 文件（`examples/schema.json`）：

```json
{"required": ["id", "text", "label"],
 "types": {"id": "int", "text": "str", "label": "str"}}
```

```console
$ ./jsonl-doctor schema examples/sample.jsonl --spec examples/schema.json
File: examples/sample.jsonl
Records checked: 8  Skipped (non-object): 0
Violations: 4
  line 6: invalid JSON: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: invalid JSON: Unterminated string starting at: line 1 column 19 (char 18)
  line 8, field 'text': missing required field
  line 9, field 'id': expected int, got str
Result: FAIL
```

支持的类型名：`str`、`int`、`float`、`number`、`bool`、`list`、`dict`、`null`、`any`。（JSON 布尔值永远不会被当作 `int` 接受。）

### schema --infer —— 从数据生成规格

还没有规格？推断一份。输出是一份可直接使用的规格，外加逐字段统计：

```console
$ ./jsonl-doctor schema examples/sample.jsonl --infer
{
  "required": [
    "id",
    "label"
  ],
  "types": {
    "id": "any",
    "text": "str",
    "label": "str"
  },
  "field_stats": {
    "id": {
      "type": "any",
      "present_in": 8,
      "occurrence_rate": 1.0
    },
    "text": {
      "type": "str",
      "present_in": 7,
      "occurrence_rate": 0.875
    },
    "label": {
      "type": "str",
      "present_in": 8,
      "occurrence_rate": 1.0
    }
  },
  "records_seen": 8
}
```

注意推断如何诚实地暴露数据自身的问题：`id` 归结为 `any`，因为有一条记录的 id 是字符串；`text` 的出现率是 0.875，因为有一条记录缺了这个字段。用 `--out spec.json` 保存推断出的规格，审阅后用 `schema --spec spec.json` 把未来的数据按这个标准卡住。

### dupes —— 精确与近似重复

```console
$ ./jsonl-doctor dupes examples/sample.jsonl
File: examples/sample.jsonl
Records scanned: 10
Exact duplicate groups: 1
  lines 2, 5 (2 copies)
Near-duplicate pairs: 3
  lines 1 & 4: similarity 0.95
  lines 2 & 11: similarity 0.91
  lines 5 & 11: similarity 0.91
Result: FAIL
```

精确重复在规范化 JSON 上比对，键的顺序藏不住它们。近似重复使用 SimHash（见[工作原理](#工作原理)）；用 `--threshold` 调灵敏度（默认 `0.9`）。

只对单个字段打指纹，而不是整条记录——两条只差 `id` 的记录会被正确识别为所载文本的重复：

```console
$ ./jsonl-doctor dupes examples/sample.jsonl --field text
File: examples/sample.jsonl
Field: text (fingerprinting this field's text only)
Records scanned: 7
Skipped lines: 3 (field missing or not a string)
Exact duplicate groups: 2
  lines 1, 4 (2 copies)
  lines 2, 5 (2 copies)
Near-duplicate pairs: 0
Result: FAIL
```

`--field` 接受字段路径，因此 `messages[*].content` 会对每条消息的 content 打指纹。路径取不到字符串的行会被跳过并计数，永不被悄悄当作已检查。

分词是自动的：字符以 CJK 为主的文本会改用字符 bigram 而不是词切分来打指纹，使中文或日文记录能被有意义地比较：

```console
$ ./jsonl-doctor dupes tests/fixtures/cjk-emoji.jsonl --threshold 0.8
File: tests/fixtures/cjk-emoji.jsonl
Records scanned: 3
Exact duplicate groups: 0
Near-duplicate pairs: 1
  lines 1 & 2: similarity 0.86
Result: FAIL
```

需要固定行为时用 `--tokenize word|char|auto` 覆盖。

### contaminate —— 基准是否混进了训练数据？

`contaminate` 把一个数据集与一个或多个基准文件比对，按四层独立的证据报告：

1. **精确（exact）**——被比对的文本逐字节相同（有字段路径时指抽出的字符串；无字段路径时指原始行）。
2. **归一化（normalized）**——归一化后相同：Unicode 大小写折叠、去除标点、空白折叠（无字段路径时指 JSON 规范化之后，因此键序与间距差异落入此层）。
3. **片段（fragment）**——字符 n-gram 覆盖率：基准文本的字符 `--ngram`（默认 8）克重中至少 `--fragment-threshold`（默认 0.8）出现在数据集文本中。这一层只为一件事存在：抓出被整段嵌进长得多的训练样本里的短基准题——此时整文相似度会被稀释到任何合理阈值以下。短于 `--min-fragment` 字符（默认 24）的基准文本不由这一层判定。
4. **近似（near）**——SimHash 相似度达到 `--threshold`（默认 0.9）。近似命中**只是警告**；加 `--strict` 才让它也触发门禁失败。前三层是硬证据，单独即可让门禁失败。

两侧都接受字段路径（`--train-field`、`--eval-field`），包括 `messages[*].content` 这类列表通配。路径取不到字符串的记录在两侧都会被跳过并计数。

`tests/fixtures/` 中的验收 fixtures（训练文件对评测文件、双方都按 `question` 字段比对）确切展示了每一层能抓到什么、抓不到什么：

| 情形 | 行 | 结果 |
| --- | --- | --- |
| 基准题原样复制 | 数据集 1 ~ 评测 1 | **exact**，相似度 1.00 |
| 轻微编辑（改一个词） | 数据集 2 ~ 评测 2 | **fragment** 覆盖率 0.93，且 **near** 相似度 0.92 |
| 基准题整段嵌进长训练段落 | 数据集 5 ~ 评测 5 | **fragment** 覆盖率 1.00；near 层*不*触发——整文相似度被周围文本稀释 |
| 深度改写（同一问题、改述成陈述句且用词大半不同） | 数据集 3 对 评测 3 | 任何一层都**抓不到**——这是有据可查的局限，不是沉默的缺口 |
| 同指令模板、不相关内容 | 数据集 4 对 评测 4 | 正确地**未被标记**（共享模板只占文本一小部分，覆盖率保持低位） |
| 不相关记录 | 数据集 6 | 未被标记 |

```console
$ ./jsonl-doctor contaminate tests/fixtures/contam-train.jsonl --benchmark tests/fixtures/contam-eval.jsonl --train-field question --eval-field question
Dataset: tests/fixtures/contam-train.jsonl (6 records, 0 skipped)
Benchmarks: tests/fixtures/contam-eval.jsonl (5 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 1
  dataset line 1 ~ tests/fixtures/contam-eval.jsonl line 1: similarity 1.00
Normalized matches: 0
Fragment matches: 2
  dataset line 2 ~ tests/fixtures/contam-eval.jsonl line 2: coverage 0.93
  dataset line 5 ~ tests/fixtures/contam-eval.jsonl line 5: coverage 1.00
Near matches (warning only): 1
  dataset line 2 ~ tests/fixtures/contam-eval.jsonl line 2: similarity 0.92
Contaminated dataset lines: 3  Warning-only lines: 0
Verdict: FAIL
```

若任何输入无法读完，或某个候选集超过其安全上限，裁定为 `INCOMPLETE` 且退出码为 2——未完成的扫描永不被报告为「未发现污染」。

### secrets —— 凭证形状

```console
$ ./jsonl-doctor secrets examples/secrets.jsonl
File: examples/secrets.jsonl
Lines scanned: 7
Findings: 5
  aws_access_key: 1
  generic_credential_assignment: 1
  github_token: 1
  openai_key: 1
  private_key_header: 1
  line 2, field 'config': openai_key
  line 3, field 'note': aws_access_key
  line 4, field 'token': github_token
  line 5, field 'key_material': private_key_header
  line 6, field 'db': generic_credential_assignment
Result: FAIL
```

范围刻意收窄——只认能以高置信识别的凭证形状：

- 私钥头（`-----BEGIN ... PRIVATE KEY-----`）、
- AWS access key ID（`AKIA...` / `ASIA...`）、
- GitHub token（`ghp_...`、`github_pat_...` 等）、
- OpenAI 风格 key（`sk-...`、`sk-proj-...`）、
- 通用赋值（`api_key = ...`、`password: ...` 等）。

报告只含规则名、行号、顶层字段与计数——**永不包含被命中的原值，连打码后的也不给**——因此报告可以安全地贴进 issue 跟踪系统。这是模式扫描器，不是 PII 引擎：电子邮箱、电话号码、IBAN 与卡号*不在*扫描范围内（见[路线图](#路线图)），干净结果只意味着「未发现这些凭证形状」，永不意味着「此文件不含任何敏感内容」。

### stats —— 结构概览

```console
$ ./jsonl-doctor stats examples/sample.jsonl
File: examples/sample.jsonl
Size: 1138 bytes
Lines: 11 total, 1 blank, 8 parsed, 2 bad
Field frequency (top-level keys):
  id: 8
  label: 8
  text: 7
Line length (chars): min 32, max 158, avg 112.7
Result: FAIL
```

### report —— 一趟式门禁，附 manifest

一条命令、一趟流式扫描、末尾一份裁定：

```console
$ ./jsonl-doctor report examples/sample.jsonl --spec examples/schema.json
File: examples/sample.jsonl  (1138 bytes)
[check]  11 lines: 8 valid, 2 bad, 1 blank
           line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
           line 7: Unterminated string starting at: line 1 column 19 (char 18)
[schema] 8 records checked, 4 violations
           line 6: invalid JSON: Expecting ',' delimiter: line 1 column 78 (char 77)
           line 7: Unterminated string starting at: line 1 column 19 (char 18)
           line 8, field 'text': missing required field
           line 9, field 'id': expected int, got str
[dupes]  10 records: 1 exact groups, 3 near-duplicate pairs
           exact: lines 2, 5 (2 copies)
           near: lines 1 & 4, similarity 0.95
           near: lines 2 & 11, similarity 0.91
           near: lines 5 & 11, similarity 0.91
[stats]  fields: id x8, label x8, text x7
           line length (chars): min 32, max 158, avg 112.7
Verdict:
  check   FAIL
  schema  FAIL
  dupes   FAIL
  stats   PASS
  OVERALL FAIL
```

裁定规则：坏行、规格违规或精确重复产生 **FAIL**；只有近似重复时产生 **WARN**；其余 **PASS**。退出码随裁定走（FAIL → 1；加 `--strict` 让 WARN 也使运行失败）。`--spec` 可选——不给时 schema 分项报告 SKIPPED。

加 `--manifest FILE` 还会写一份机器可读凭证。文件哈希在扫描**过程中**对扫描实际读到的字节累积计算——事后不会重新打开文件：

```json
{
  "manifest_version": 1,
  "tool": "jsonl-doctor",
  "tool_version": "0.2.0",
  "generated_at": "2026-12-06T17:00:54Z",
  "file": {
    "path": "examples/sample.jsonl",
    "sha256": "86844cdbcf669b23e1c48ec0769c8a9c3e90abf6ea2e87515f6a09c0e14e1eb3",
    "bytes": 1138
  },
  "spec": {
    "path": "examples/schema.json",
    "sha256": "6a9535e4edfc8afd85cfd76adbd31a91c6278b1dfa95bd03026b6cdb60efe168"
  },
  "policy": {
    "command": "report",
    "threshold": 0.9,
    "tokenize": "auto",
    "strict": false,
    "spec_sha256": "6a9535e4edfc8afd85cfd76adbd31a91c6278b1dfa95bd03026b6cdb60efe168"
  },
  "policy_sha256": "e052ae0e43b8619f2a9665a58c2d9c07f86fd5326af2be537f8ff8dafa3be06e",
  "counts": {
    "total_lines": 11,
    "valid_lines": 8,
    "bad_lines": 2,
    "records": 10,
    "schema_violations": 4
  },
  "sections": {
    "check": "FAIL",
    "schema": "FAIL",
    "dupes": "FAIL",
    "stats": "PASS"
  },
  "verdict": "FAIL",
  "complete": true
}
```

可复现性已经验证：同一命令在相同输入上运行两次，得到相同的 `file.sha256`、相同的裁定与相同的 `policy_sha256`（只有 `generated_at` 不同）；输入改动一个字节，`file.sha256` 即变化。这项核查的完整记录随项目的测试证据一同发布。

## 与同类工具对比

截至 2026 年 12 月，尽量平实地陈述——本工具*有意*比下面的框架做得少：

| 工具 | 它是什么 | jsonl-doctor 的差异 |
| --- | --- | --- |
| **datasets-lint** | 最接近的轻量竞品——「训练数据界的 ruff」：MinHash/LSH 近重复、污染、PII、schema 检查、0/1/2 退出码、SARIF 输出、GitHub Action。 | 它需要 pip 安装且带依赖，并提供会重写数据的 `--fix` 模式。jsonl-doctor 零依赖（拷贝目录即可运行）且严格只读：只给判定，永不编辑数据集。 |
| **jq** | JSON 查询与变换语言；`jq empty` 可兼作语法检查。 | jq 回答的是「能不能解析」。它没有规格推断、去重、污染或凭证检查，也没有数据集级裁定。 |
| **jsonlkit** | Node 版 JSONL CLI：按 7 种微调格式校验、fix 命令、精确去重（整记录 SHA-1 或按 key）、stats。 | 其去重没有近似重复层；schema 推断在其官网上标注为「Planned for v0.2」，尚未交付；没有污染或凭证扫描；各项检查是分开的命令，没有合并的门禁裁定或 manifest。 |
| **Data-Juicer** | 阿里的数据加工框架：200+ 算子以 YAML 配方组合，产出加工后的数据集，可上 Ray 集群。 | 它是加工框架，不是只读门禁。其污染过滤器（v1.6.3 于 2026-11-24 新增）是*删除*行，而不是报告逐对证据；且为检查一个文件而装它的依赖栈很重。 |
| **Presidio** | 微软的 PII 检测与脱敏引擎——供集成进自有代码的 SDK，NER 模型经 spaCy/transformers。 | 它是集成库，不是独立的只读文件门禁：运行它的代码要你自己写、自己托管。jsonl-doctor 的凭证扫描只是模式匹配、范围窄得多——但在任何有 Python 的地方零安装即可运行。 |
| **Great Expectations / Pandera** | 面向 DataFrame 与 SQL 的组织级数据质量框架：期望套件、检查点、生成的文档。 | 它们校验的是表格，不是 JSONL 记录流，且需要项目搭建与配置。jsonl-doctor 是一条命令对一个文件，且带有它们不提供的 LLM 数据专属检查（近重复、污染、凭证）。 |

诚实地说清这个楔子：需要*加工*数据，用框架。需要*判定*一个文件——在 CI 里、在笔记本上、在隔离网络的房间里，零安装步骤、带一份事后可复核的凭证——这才是本工具要做的事。

## 内存画像

不作笼统宣称：每个检查项的内存行为各不相同。

| 检查 | 内存中保留什么 |
| --- | --- |
| `check`、`schema`、`secrets` | 一次一行，外加计数器与发现列表。相对文件大小基本恒定。 |
| `stats` | 一次一行，外加每行一个整数（为行长分布保留）与字段计数器。随行数缓慢增长。 |
| `dupes`、`report` | 去重索引：每条记录一个规范化形式哈希与一个 64 位指纹，外加分带桶。随**记录条数**线性增长（每条一个小常数），不随文件字节数增长。 |
| `contaminate` | 两侧的单元指纹，外加基准侧的字符 n-gram 倒排索引。随被比对文本的数量增长。 |

两条边界在所有命令上都成立：整行被读入内存逐行处理，因此一行 N 字节在处理期间约占 N 字节（没有强制的单行上限）；候选集有硬上限——超限会把扫描标记为 `INCOMPLETE`（退出码 2），而不是悄悄截断证据。

## 工作原理

**SimHash 近似重复检测。** 每条记录的文本被切分（词切分，或 `auto` 模式下对 CJK 为主的文本用字符 bigram）。每个词元用 MD5 哈希到 64 位——刻意*不*用 Python 内置 `hash()`，其每进程随机盐会让指纹在不同运行间漂移；测试套件验证了输出在不同 `PYTHONHASHSEED` 下稳定。对每个比特位，词元按其哈希位投 +权重 / −权重（权重为词频）；64 个累加器的符号成为指纹的每一位（Charikar 的 SimHash）。相似度为 `1 − 汉明距离 / 64`。

**分带候选生成。** 两两全比是 O(n²)。指纹被切成至少 *k+1* 个带，其中 *k* 是阈值允许的最大汉明距离：距离在 *k* 以内的两个指纹最多在 *k* 个带上不同，因此至少有一个带完全相同——分带返回的候选集必然是暴力扫描会接受的配对的超集，随后每个候选再用精确相似度验证。分带改变的是成本，不是结果；测试套件在小样本上断言其与暴力结果等价。

**规格推断。** 一趟扫描记录每个顶层字段出现在多少条对象记录中、其值取哪些 JSON 类型。在每条记录中都出现的字段成为 `required`；值只有 `int` 与 `float` 的字段归结为 `number`；类型混杂的字段归结为 `any`。

**污染各层。** 精确与归一化精确层是对被比对文本的哈希查找。片段层对基准文本（归一化后）的字符 n-gram 建倒排索引，逐对报告基准文本的 n-gram 中出现在数据集文本里的比例——是覆盖率数字，不是相似度分数。近似层复用 SimHash 分带机制做跨文件比对。

**凭证扫描。** 五个规则族（见 [secrets](#secrets--凭证形状)）逐行匹配。当一行能解析为 JSON 对象时，命中被归因到顶层字段。被命中的原值只在进程内部用于归因与重叠抑制，永不写入结果。

**Manifest。** `report` 扫描期间，每读一行原始字节就更新一次 SHA-256；manifest 携带该哈希、实际读到的字节数、规格文件的 SHA-256（对加载规格时读到的字节计算）、实际生效策略（阈值、分词、严格模式、规格指纹）的 SHA-256 指纹、工具与 manifest 版本、分项裁定与 `complete` 标志。

## 退出码

所有命令一套规则：

| 代码 | 含义 |
| --- | --- |
| 0 | 扫描完成且通过。（`report` / `contaminate`：裁定 PASS，或 WARN 且未加 `--strict`。） |
| 1 | 门禁失败：发现问题（坏行、违规、重复、污染证据、凭证形状）。 |
| 2 | 用法、配置或 I/O 错误——**或扫描未完成**。未完成的扫描永不以 0 或 1 退出。指定的字段（`contaminate --train-field` / `--eval-field`、`dupes --field`）在某一侧提取不到任何可用值时同样算未完成：字段名写错会被明确报告，绝不当作通过。 |

## 局限

平实陈述，有证据的地方给出证据：

- **深度改写逃得过污染检测。** 用大半不同的词改述的基准题，任何一层都抓不到（`tests/fixtures/` 中 fixture 第 3 组演示了这一点）。抓这类需要 embedding 或模型判定，那会破坏零依赖规则；我们选择了规则。
- **近似层是概率性的。** 阈值附近的 SimHash 相似度是近似值；阈值移动时边界配对可能翻转。精确、归一化与片段证据是确定性的。
- **片段层忽略很短的基准文本**（短于 `--min-fragment` 字符，默认 24）：文本太短，覆盖率没有意义。
- **凭证扫描只有模式匹配。** 混淆、拆分或编码过的密钥对它不可见；新 key 格式在规则存在之前会被漏掉；通用 PII（邮箱、电话、IBAN、卡号）完全不在范围内。
- **JSON 重复键：** 解析器保留最后一个值（`json.loads` 的标准行为），所有检查看到的都是这个值。先出现的值不会被报告。
- **非对象行**（数组、标量）对 `check` 是合法 JSON，被 `schema` 计为违规，被规格推断忽略，被 `dupes` 与 `contaminate` 按原始/规范化文本比对。
- **文件按 UTF-8 解码。** 字节序标记（BOM）可容忍；其他编码会大声失败（退出码 2），而不是被猜测。
- **整行被完整读入内存**（见[内存画像](#内存画像)）；没有单行大小上限。

## 路线图

- ~~近似重复的分带（LSH 式）候选生成~~ —— 已随 0.2.0 发布。
- ~~基准污染检查~~ —— 已随 0.2.0 发布。
- ~~凭证形状扫描~~ —— 已随 0.2.0 发布（范围收窄，见 [secrets](#secrets--凭证形状)）。
- ~~机器可读运行 manifest~~ —— 已随 0.2.0 发布。
- `dupes` 命令的跨文件近似重复检测（目前只比单个文件内部；跨文件的基准情形由 `contaminate` 覆盖）。
- `stats` 中的 token 预算粗估（基于字符/词的逐字段近似，明确标注为估算）。
- 从标准输入读取（`-`），便于在 shell 管线中使用。
- 通用 PII 检测（邮箱、电话、IBAN、卡号）：今天刻意**不**放进 `secrets` 命令——那里的纯模式检测会产生虚假的安全感；只有带校验和验证与诚实的精确率说明时才会落地。
- schema 文件的更多约束（字符串模式、数值范围）。

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。测试套件只用标准库即可运行：

```bash
python3 -m unittest discover -s tests -v
```

## 许可证

MIT —— 见 [LICENSE](LICENSE)。
