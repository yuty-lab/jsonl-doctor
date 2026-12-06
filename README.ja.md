# jsonl-doctor

**LLM の学習・評価データのための、読み取り専用 CI ゲート。**

[English](README.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)](pyproject.toml)

jsonl-doctor は、JSON Lines データセットが学習・評価パイプラインに入る前に検査します：行単位の妥当性、スキーマ適合（自動スペック推論付き）、完全・近似重複、ベンチマーク汚染、認証情報の形状——最終的に PASS / WARN / FAIL の単一のゲート判定と、CI 向けの終了コードに集約されます。

このツールを定義する3つの性質：

- **依存ゼロ。** Python 標準ライブラリのみ。pip で入れるものはなく、構築する環境もありません：ディレクトリをコピーすれば動きます。
- **厳密に読み取り専用。** データを変更・修正・書き換えることは決してありません。判定と証拠を出すだけであり、その扱いはあなたのパイプラインの仕事です。
- **1つのゲートに、1つの受領証。** スキーマ推論と、再現可能な機械可読マニフェスト（スキャン中に実際に読んだバイト列から計算したファイルハッシュ、スペック指紋、有効ポリシーの指紋）が同じゲートに集約されるため、合格した実行は後からバイト単位で再検証できます。

## 30秒で赤 → 緑

評価項目が混入してしまった学習ファイル：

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

汚染されたレコードを取り除けば、同じコマンドが緑になります：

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

## 目次

- [問題](#問題)
- [機能](#機能)
- [インストール](#インストール)
- [使い方](#使い方)
  - [check —— 全行が有効な JSON か？](#check--全行が有効な-json-か)
  - [schema —— レコードはスペックに合うか？](#schema--レコードはスペックに合うか)
  - [schema --infer —— データからスペックを生成](#schema---infer--データからスペックを生成)
  - [dupes —— 完全重複と近似重複](#dupes--完全重複と近似重複)
  - [contaminate —— ベンチマークが学習データに入っていないか？](#contaminate--ベンチマークが学習データに入っていないか)
  - [secrets —— 認証情報の形状](#secrets--認証情報の形状)
  - [stats —— 構造の概要](#stats--構造の概要)
  - [report —— ワンパスのゲート、マニフェスト付き](#report--ワンパスのゲートマニフェスト付き)
- [同種ツールとの比較](#同種ツールとの比較)
- [メモリプロファイル](#メモリプロファイル)
- [仕組み](#仕組み)
- [終了コード](#終了コード)
- [制限事項](#制限事項)
- [ロードマップ](#ロードマップ)
- [コントリビューション](#コントリビューション)
- [ライセンス](#ライセンス)

## 問題

JSON Lines（`.jsonl`）は、LLM のファインチューニングセット、評価ベンチマーク、プロンプト/応答ログの事実上の標準形式です。同時に、被害が出るまで見えない形で壊れやすい形式でもあります：

- 切り詰められた行や欠けた括弧は、ローダーを落とすか——もっと悪いことに——レコードを静かに落とします。
- フィールドは時間とともに漂移します：あるプロデューサが `id` を文字列で出し始めたり、必須フィールドが一部のレコードから静かに消えたりします。
- 重複・近似重複した例が訓練スプリットとテストスプリットの間を行き来し、評価スコアを水増しします。
- ベンチマーク項目が学習データに入り込みます——そのままコピーされることも、軽く書き換えられることも、長いサンプルの中に丸ごと埋め込まれることもあります。
- 認証情報がデータセットにコミットされ、残り続けます。

汎用 JSON ツールが検証するのは*構文*です。jsonl-doctor が検証するのは*データセット*であり、データ自体には一切触れません。

## 機能

| コマンド | 内容 |
| --- | --- |
| `check` | 全行を JSON としてパースし、悪い行を行番号とパーサーのエラーメッセージ付きで報告。総行数 / 空行 / 有効 / 不良のカウントも出します。 |
| `schema` | 小さな JSON スペック（必須フィールド＋フィールドごとの型） against レコードを検証し、違反をすべて行番号付きで報告します。 |
| `schema --infer` | データ自体からスペックを**生成**：フィールド名、解決された型、必須フィールド、フィールドごとの出現率。生成したスペックを `schema` に戻せば標準として固定できます。 |
| `dupes` | 完全重複（キー順序に依存しない）と、64 ビット SimHash 指紋＋バンド分割による候補生成での近似重複を検出。`--field` は1フィールドのテキストだけを指紋化（`messages[*].content` のようなパス対応）；`--tokenize` は単語 / 文字バイグラム / 自動を選択します。 |
| `contaminate` | データセットとベンチマークファイルを4つの証拠レイヤーで比較——原形完全一致、正規化一致、フラグメント（文字 n-gram カバレッジ）、SimHash 近似——両側のフィールドパス、ペアごとの行番号証拠付きで、最初の3レイヤーはハード失敗になります。 |
| `secrets` | 高信頼の認証情報形状のみをスキャン（秘密鍵ヘッダ、AWS アクセスキー ID、GitHub トークン、OpenAI 形式のキー、`api_key = ...` 代入）。ルール名・行・フィールドのみを報告し、値そのものは決して出しません。 |
| `stats` | ファイルサイズ、行数、最上位フィールドの頻度、行長の分布（最小 / 最大 / 平均）を報告します。 |
| `report` | check＋schema＋dupes＋stats を**1回のストリーミングパス**で実行し、セクションごとと全体の PASS / WARN / FAIL 判定で締めます。`--manifest` で再現可能な JSON 受領証も書きます。 |

全コマンドが `--json` 機械可読出力に対応し、[終了コード](#終了コード)に記載の統一終了コードを使います。

## インストール

サードパーティ依存なし——Python 3.9+ の標準ライブラリのみです。

```bash
# 方法1：クローンからそのまま実行
git clone https://github.com/jsonl-doctor/jsonl-doctor.git
cd jsonl-doctor
./jsonl-doctor --help

# 方法2：モジュールエントリポイント（同じもの）
python3 -m jsonl_doctor --help

# 方法3：コンソールスクリプトとしてインストール
pip install .
jsonl-doctor --help
```

## 使い方

以下の例は `examples/` と `tests/fixtures/` のファイルに対して実行しています。表示される出力はすべて実際のプログラム出力です。

### check —— 全行が有効な JSON か？

```console
$ ./jsonl-doctor check examples/sample.jsonl
File: examples/sample.jsonl
Total lines: 11  Blank: 1  Valid: 8  Bad: 2
  line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: Unterminated string starting at: line 1 column 19 (char 18)
Result: FAIL
```

### schema —— レコードはスペックに合うか？

スペックは小さな JSON ファイルです（`examples/schema.json`）：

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

対応する型名：`str`、`int`、`float`、`number`、`bool`、`list`、`dict`、`null`、`any`。（JSON のブール値が `int` として受理されることは決してありません。）

### schema --infer —— データからスペックを生成

スペックがまだない？　推論しましょう。出力はそのまま使えるスペックに、フィールドごとの統計を加えたものです：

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

推論がデータ自身の問題を正直に表面化させる点に注目してください：`id` が `any` に解決されるのは、あるレコードの id が文字列だからであり、`text` の出現率が 0.875 なのは、あるレコードに欠けているからです。推論したスペックは `--out spec.json` で保存し、レビューしてから `schema --spec spec.json` で将来のデータをその標準に縛りましょう。

### dupes —— 完全重複と近似重複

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

完全重複は正規化された JSON 上で比較されるため、キー順序では隠せません。近似重複は SimHash を使います（[仕組み](#仕組み)参照）；感度は `--threshold`（デフォルト `0.9`）で調整します。

レコード全体ではなく、単一フィールドだけを指紋化することもできます——`id` だけが異なる2レコードは、そのテキストの重複として正しく認識されます：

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

`--field` はフィールドパスを受け付けるので、`messages[*].content` は全メッセージの content を指紋化します。パスから文字列が得られない行はスキップされ、カウントされます——静かに「検査済み」扱いされることはありません。

トークン化は自動です：文字の大半が CJK のテキストは、単語トークンではなく文字バイグラムで指紋化されるため、中国語や日本語のレコードも意味のある比較ができます：

```console
$ ./jsonl-doctor dupes tests/fixtures/cjk-emoji.jsonl --threshold 0.8
File: tests/fixtures/cjk-emoji.jsonl
Records scanned: 3
Exact duplicate groups: 0
Near-duplicate pairs: 1
  lines 1 & 2: similarity 0.86
Result: FAIL
```

挙動を固定したい場合は `--tokenize word|char|auto` で上書きしてください。

### contaminate —— ベンチマークが学習データに入っていないか？

`contaminate` はデータセットを1つ以上のベンチマークファイルと比較し、証拠を4つの独立したレイヤーで報告します：

1. **Exact（完全一致）**——比較対象テキストがバイト単位で同一（フィールドパス使用時：抽出された文字列；不使用時：元の行）。
2. **Normalized（正規化一致）**——正規化後に同一：Unicode のケースフォールディング、句読点の除去、空白の折りたたみ（フィールドパス不使用時：JSON 正規化後。キー順序や間隔の差異はこのレイヤーに入ります）。
3. **Fragment（フラグメント）**——文字 n-gram カバレッジ：ベンチマークテキストの文字 `--ngram`（デフォルト 8）グラムのうち、少なくとも `--fragment-threshold`（デフォルト 0.8）がデータセットテキスト内に現れること。このレイヤーの仕事は1つだけです：はるかに長い学習サンプルの中に丸ごと埋め込まれた短いベンチマーク項目を捕まえること。そこでは全文類似度はどんな妥当な閾値よりも低く希釈されます。`--min-fragment` 文字（デフォルト 24）より短いベンチマークテキストは、このレイヤーでは判定されません。
4. **Near（近似）**——SimHash 類似度が `--threshold`（デフォルト 0.9）以上。Near の一致は**警告のみ**であり、`--strict` を付けるとゲート失敗にもなります。レイヤー1〜3はハードな証拠であり、それだけでゲートを失敗させます。

両側ともフィールドパス（`--train-field`、`--eval-field`）を受け付け、`messages[*].content` のようなリストワイルドカードも使えます。パスから文字列が得られないレコードは、両側ともスキップされカウントされます。

`tests/fixtures/` の受け入れフィクスチャ（学習ファイルを評価ファイルと、`question` フィールドで比較）は、各レイヤーが何を捕まえ、何を捕まえないかを正確に示します：

| ケース | 行 | 結果 |
| --- | --- | --- |
| ベンチマーク項目の逐語コピー | データセット 1 ~ 評価 1 | **exact**、類似度 1.00 |
| 軽微な編集（1語変更） | データセット 2 ~ 評価 2 | **fragment** カバレッジ 0.93、かつ **near** 類似度 0.92 |
| 長い学習文の中に丸ごと埋め込まれたベンチマーク項目 | データセット 5 ~ 評価 5 | **fragment** カバレッジ 1.00；near レイヤーは発火*しません*——全文類似度が周囲のテキストに希釈されます |
| 深い書き換え（同じ質問を、語の大半を変えて言明文に言い換え） | データセット 3 対 評価 3 | どのレイヤーでも**捕捉されません**——沈黙の欠落ではなく、文書化された制限です |
| 同じ指示テンプレート、無関係な内容 | データセット 4 対 評価 4 | 正しく**フラグされません**（共有テンプレートはテキストのごく一部なので、カバレッジは低いままです） |
| 無関係なレコード | データセット 6 | フラグされません |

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

いずれかの入力を最後まで読めなかった場合、または候補集合が安全上限を超えた場合、判定は `INCOMPLETE` で終了コードは 2 になります——未完のスキャンが「汚染は見つかりませんでした」と報告されることは決してありません。

### secrets —— 認証情報の形状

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

範囲は意図的に狭くしてあります——高信頼で認識できる認証情報の形状だけです：

- 秘密鍵ヘッダ（`-----BEGIN ... PRIVATE KEY-----`）、
- AWS アクセスキー ID（`AKIA...` / `ASIA...`）、
- GitHub トークン（`ghp_...`、`github_pat_...` など）、
- OpenAI 形式のキー（`sk-...`、`sk-proj-...`）、
- 汎用代入（`api_key = ...`、`password: ...` など）。

報告に含まれるのはルール名、行番号、最上位フィールド、カウントのみ——**一致した値そのものは、マスクされた形でも決して含まれません**——そのため報告は課題トラッカーに安全に貼れます。これはパターンスキャナであり、PII エンジンではありません：メールアドレス、電話番号、IBAN、カード番号はスキャン対象*外*です（[ロードマップ](#ロードマップ)参照）。クリーンな結果が意味するのは「これらの認証情報形状は見つからなかった」だけであり、「このファイルに機微な内容は含まれていない」という意味では決してありません。

### stats —— 構造の概要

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

### report —— ワンパスのゲート、マニフェスト付き

1コマンド、1回のストリーミングパス、最後に判定：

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

判定ルール：不正な行、スキーマ違反、完全重複は **FAIL**；近似重複のみは **WARN**；それ以外は **PASS**。終了コードは判定に従います（FAIL → 1；`--strict` を付けると WARN でも実行が失敗します）。`--spec` は任意であり、省略するとスキーマセクションは SKIPPED と報告されます。

`--manifest FILE` を付けると、機械可読の受領証も書かれます。ファイルハッシュはスキャンの**過程で**、スキャンが実際に読んだバイト列に対して累積計算されます——後からファイルを開き直すことはしません：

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

再現性は検証済みです：同じコマンドを同じ入力で2回実行すると、同じ `file.sha256`、同じ判定、同じ `policy_sha256` が得られます（異なるのは `generated_at` のみ）；入力の1バイトを変更すると `file.sha256` が変わります。この確認の完全な記録は、プロジェクトのテスト証拠とともに公開されています。

## 同種ツールとの比較

2026年12月時点の情報に基づき、できるだけ率直に述べます——このツールは、意図的に下記のフレームワークより*少ない*ことしかしません：

| ツール | それが何か | jsonl-doctor との違い |
| --- | --- | --- |
| **datasets-lint** | 最も近い軽量な競合——「学習データのための ruff」：MinHash/LSH による近似重複、汚染、PII、スキーマチェック、0/1/2 の終了コード、SARIF 出力、GitHub Action。 | pip インストールと依存が必要であり、データを書き換える `--fix` モードを備えています。jsonl-doctor は依存ゼロ（ディレクトリをコピーすれば動く）で厳密に読み取り専用：判定を出すだけで、データセットを編集することは決してありません。 |
| **jq** | JSON のクエリ・変換言語；`jq empty` は構文チェックも兼ねます。 | jq が答えるのは「パースできるか？」だけです。スキーマ推論、重複排除、汚染・認証情報チェック、データセット単位の判定はありません。 |
| **jsonlkit** | Node 製の JSONL CLI：7種のファインチューニング形式に対する検証、fix コマンド、完全重複排除（レコード全体の SHA-1 またはキー単位）、stats。 | その重複排除に近似重複レイヤーはなく、スキーマ推論は公式サイトに「Planned for v0.2」と記載された未出荷の機能です。汚染・認証情報スキャンはなく、チェックは別々のコマンドで、統合されたゲート判定やマニフェストもありません。 |
| **Data-Juicer** | Alibaba のデータ処理フレームワーク：200以上の演算子を YAML レシピで組み合わせ、変換済みデータセットを生成し、Ray クラスタまで対応します。 | これは処理フレームワークであり、読み取り専用ゲートではありません。その汚染フィルタ（v1.6.3、2026-11-24 追加）はペアごとの証拠を報告するのではなく行を*削除*しますし、1ファイルをチェックするためだけに導入する依存スタックは重すぎます。 |
| **Presidio** | Microsoft の PII 検出・墨消しエンジン——自前のコードに統合するための SDK で、NER モデルは spaCy/transformers 経由です。 | 統合用ライブラリであり、単独で動く読み取り専用ファイルゲートではありません：実行するコードは自分で書き、自分でホストします。jsonl-doctor の認証情報スキャンはパターンのみで範囲はずっと狭い一方、Python がある場所ならどこでも、インストールなしで動きます。 |
| **Great Expectations / Pandera** | DataFrame と SQL のための組織規模のデータ品質フレームワーク：期待値スイート、チェックポイント、生成ドキュメント。 | 検証対象はテーブルであり、JSONL のレコードストリームではなく、プロジェクトのセットアップと設定が必要です。jsonl-doctor は1ファイルに1コマンドで、彼らが提供しない LLM データ固有のチェック（近似重複、汚染、認証情報）を備えます。 |

正直に述べた楔（くさび）はこうです：データの*加工*が必要なら、フレームワークを使ってください。ファイルの*判定*が必要なら——CI の中でも、ノート PC の上でも、外部ネットワークから隔離された部屋でも、インストール手順なしに、後から再検証できる受領証付きで——それこそが、このツールの仕事です。

## メモリプロファイル

一括りの主張はしません：メモリの挙動はチェックごとに異なります。

| チェック | メモリに保持されるもの |
| --- | --- |
| `check`、`schema`、`secrets` | 一度に1行分と、カウンタおよび検出リスト。ファイルサイズに対して実質的に一定です。 |
| `stats` | 一度に1行分と、行ごとに1つの整数（長さ分布のために保持）およびフィールドカウンタ。行数に応じて緩やかに増えます。 |
| `dupes`、`report` | 重複排除インデックス：レコードごとに正規化形式のハッシュ1つと64ビット指紋1つ、それにバンドのバケット。ファイルのバイト数ではなく**レコード数**に対して線形に増えます（レコードごとの定数は小さい）。 |
| `contaminate` | 両側のユニット指紋と、ベンチマーク側の文字 n-gram 逆引きインデックス。比較されるテキストの数に応じて増えます。 |

すべてのコマンドに共通する2つの境界：行全体が1行ずつメモリに読み込まれるため、N バイトの行は処理中におよそ N バイトを消費します（行ごとの上限は強制されません）；候補集合にはハードな上限があり、超えると証拠を静かに切り捨てるのではなく、スキャンは `INCOMPLETE` とマークされます（終了コード 2）。

## 仕組み

**SimHash による近似重複検出。** 各レコードのテキストはトークン化されます（単語トークン、または `auto` モードで CJK が大半のテキストには文字バイグラム）。各トークンは MD5 で64ビットにハッシュされます——Python 組み込みの `hash()` は、プロセスごとのランダムソルトのために実行ごとに指紋がずれてしまうので、意図的に使い*ません*；出力が `PYTHONHASHSEED` の値によらず安定することはテストスイートで検証されています。各ビット位置について、トークンはそのハッシュビットに応じて +重み / −重み を投票します（重みはトークン頻度）。64個のアキュムレータの符号が指紋の各ビットになります（Charikar の SimHash）。類似度は `1 − ハミング距離 / 64` です。

**バンド分割による候補生成。** 全ペア比較は O(n²) です。指紋は少なくとも *k+1* 個のバンドに分割されます。ここで *k* は閾値が許す最大ハミング距離です：距離 *k* 以内の2つの指紋は最大で *k* 個のバンドでしか異ならないため、少なくとも1つのバンドは同一になります——したがってバンド分割は、力任せのスキャンが受理するペアのスーパーセットを必ず返し、各候補はその後、正確な類似度で検証されます。バンド分割が変えるのはコストであり、結果ではありません；テストスイートは小規模サンプルで力任せとの等価性を表明しています。

**スキーマ推論。** 1回のパスで、フィールドごとに、それを含むオブジェクトレコードの数と、その値が取る JSON 型を記録します。全レコードに現れるフィールドは `required` になり、値が `int` と `float` のみのフィールドは `number` に、型が混在するフィールドは `any` に解決されます。

**汚染レイヤー。** 完全一致と正規化一致のマッチングは、比較対象テキストに対するハッシュ参照です。フラグメントレイヤーは、ベンチマークテキスト（正規化済み）の文字 n-gram の逆引きインデックスを構築し、ペアごとに、ベンチマークテキストの n-gram のうちデータセットテキストに現れる割合を報告します——類似度スコアではなく、カバレッジの数値です。Near レイヤーは、2つのファイルにまたがって SimHash のバンド機構を再利用します。

**認証情報スキャン。** 5つのルールファミリ（[secrets](#secrets--認証情報の形状)参照）を行ごとにマッチさせます。行が JSON オブジェクトとしてパースできる場合、一致は最上位フィールドに帰属されます。一致した値は、プロセス内部での帰属と重なりの抑制にのみ使われ、結果には決して保存されません。

**マニフェスト。** `report` スキャンの過程で、読み込まれる行の生バイトごとに SHA-256 が更新されます；マニフェストはそのハッシュ、実際に読んだバイト数、スペックファイルの SHA-256（スペック読み込み時に読んだバイト列から計算）、有効ポリシーの SHA-256 指紋（閾値、トークン化、厳密さ、スペック指紋）、ツールとマニフェストのバージョン、セクションごとの判定、`complete` フラグを保持します。

## 終了コード

全コマンド共通の1つの方式：

| コード | 意味 |
| --- | --- |
| 0 | スキャンが完了し、合格。（`report` / `contaminate`：判定 PASS、または `--strict` なしの WARN。） |
| 1 | ゲート失敗：問題が見つかった（不正な行、違反、重複、汚染の証拠、認証情報の形状）。 |
| 2 | 使い方・設定・I/O のエラー——**またはスキャンが完了しなかった**。未完のスキャンが 0 や 1 で終了することは決してありません。指定したフィールド（`contaminate --train-field` / `--eval-field`、`dupes --field`）がどちらかの側で使用可能な値を1つも抽出できなかった場合も未完となります：フィールド名のタイプミスは、合格として見過ごされることなく明示的に報告されます。 |

## 制限事項

率直に述べます。証拠がある箇所には証拠を添えます：

- **深い書き換えは汚染検出を逃れます。** 大半を別の語で言い換えられたベンチマーク項目は、どのレイヤーでも捕捉されません（`tests/fixtures/` のフィクスチャ第3グループがこれを示します）。それを捕まえるには埋め込みやモデルの判定が必要であり、それは依存ゼロのルールを破ります；私たちはルールを選びました。
- **Near レイヤーは確率的です。** 閾値付近の SimHash 類似度は近似であり、閾値を動かすと境界のペアはどちらにも転び得ます。完全一致、正規化一致、フラグメントの証拠は決定的です。
- **フラグメントレイヤーは、非常に短いベンチマークテキストを無視します**（`--min-fragment` 文字未満、デフォルト 24）：カバレッジが意味を持つにはテキストが短すぎます。
- **認証情報スキャンはパターンのみです。** 難読化・分割・エンコードされた秘密は見えません；新しいキー形式は、ルールができるまで見逃されます；そして一般的な PII（メールアドレス、電話番号、IBAN、カード番号）は完全に対象外です。
- **JSON の重複キー：** パーサーは最後の値を保持し（標準の `json.loads` の挙動）、すべてのチェックはその値を見ます。先に現れた値は報告されません。
- **オブジェクトでない行**（配列、スカラー）は `check` にとって有効な JSON であり、`schema` では違反として数えられ、スキーマ推論では無視され、`dupes` と `contaminate` では生/正規化テキストとして比較されます。
- **ファイルは UTF-8 としてデコードされます。** バイトオーダーマークは許容されます；その他のエンコーディングは、推測されることなく、大きな音を立てて失敗します（終了コード 2）。
- **行は1行ずつ丸ごとメモリに保持されます**（[メモリプロファイル](#メモリプロファイル)参照）；行ごとのサイズ上限はありません。

## ロードマップ

- ~~近似重複のためのバンド分割（LSH 方式）候補生成~~ —— 0.2.0 で出荷済み。
- ~~ベンチマーク汚染チェック~~ —— 0.2.0 で出荷済み。
- ~~認証情報形状のスキャン~~ —— 0.2.0 で出荷済み（範囲は狭い。[secrets](#secrets--認証情報の形状)参照）。
- ~~機械可読の実行マニフェスト~~ —— 0.2.0 で出荷済み。
- `dupes` コマンドのファイル間近似重複検出（現在は1ファイル内部の比較のみ；ファイル間のベンチマークケースは `contaminate` が担います）。
- `stats` でのトークン予算の粗い見積もり（フィールドごとの文字/単語ベース近似で、見積もりであることを明記）。
- シェルパイプラインで使うための、標準入力（`-`）からの読み取り。
- 一般的な PII 検出（メールアドレス、電話番号、IBAN、カード番号）：今日のところ `secrets` コマンドには意図的に入れてい**ません**——そこのパターンのみの検出は誤った安心感を生むためです；チェックサム検証と正直な精度の説明が伴う場合にのみ導入します。
- スキーマファイルの追加制約（文字列パターン、数値範囲）。

## コントリビューション

[CONTRIBUTING.md](CONTRIBUTING.md) を参照してください。テストスイートは標準ライブラリだけで実行できます：

```bash
python3 -m unittest discover -s tests -v
```

## ライセンス

MIT —— [LICENSE](LICENSE) を参照してください。
