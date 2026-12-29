<p align="right">
  <a href="README.md">English</a> | <a href="README.vi.md">Tiếng Việt</a> | <strong>日本語</strong>
</p>

# VieForge（ヴィエフォージ）

**まずコード。次にローカルLLM。クラウドは最後に。**

[![VieForge CI](https://github.com/vieforge/vieforge/actions/workflows/ci.yml/badge.svg)](https://github.com/vieforge/vieforge/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/vieforge.svg)](https://pypi.org/project/vieforge/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Core: 100% Stdlib](https://img.shields.io/badge/Core-100%25%20Python%20Stdlib-brightgreen.svg)](docs/ja/SECURITY_AND_COMPLIANCE.md)
[![OS: Windows | macOS | Linux](https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](skills/three-tier-orchestrator/references/hardware-profiles.md)
[![Website: vieforge.dev](https://img.shields.io/badge/Website-vieforge.dev-2563eb.svg)](https://vieforge.dev)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-vieforge-vieforge-77475acb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-vieforge-vieforge-77475acb)


<p align="center">
  <a href="https://vieforge.dev">
    <img src="website/assets/og-card.png" alt="VieForge — 3層ハイブリッドAIエージェント実行基盤" width="760" />
  </a>
</p>

<p align="center">
  <img src="website/assets/vieforge-demo.gif" alt="VieForge 動作デモ — 0.3秒ベンチマーク・ブラウザ連携計測・VieForge Lens" width="760" />
</p>

**VieForge** は、お手元のPCや社内ワークステーションを **チェックポイント保存・予算上限ガード・複数プロジェクト並列対応のローカルAI実行基盤** に変えるオープンソース（MIT）ハーネスです。

冗長なCIログを純Pythonで **91.0% 圧縮（8.3 ms）**、途中中断からのSQLite WAL再開、8 GB GPUのOOM防止、さらに短い `<4K` コンテキストの定型抽出バッチのみをローカルLLMへ逃がすことで、定型バッチでは **実測 97.4% 削減**（RTX 3060 Ti + `qwen3:8b` 30件実機測定）、日常の開発セッションでは無駄なログ・再実行を中心に **30〜65%** の消費を削減します（※複雑な複数ファイル実装や設計判断は引き続きクラウドAIが担当します）。

---

## 日本語ドキュメント一覧（導入評価・社内稟議向け）

日本の開発チーム・情報システム部門・法人導入ご担当者様向けに、検証手順・セキュリティ仕様・稟議チェックリストを体系的にまとめています。

| ドキュメント | 対象・目的 |
| :--- | :--- |
| **[5分導入・評価ガイド（アンインストール手順付き）](docs/ja/QUICKSTART.md)** | 外部APIキー不要のオフライン体験（`--mock-llm`）、11種LLM設定、IDE連携、完全削除手順 |
| **[セキュリティ・ライセンス・コンプライアンス仕様書](docs/ja/SECURITY_AND_COMPLIANCE.md)** | OS非改変保証、ゼロテレメトリ、シークレット自動秘匿、MITクリーンルーム監査、SLSA/PEP 740証明 |
| **[導入評価チェックリスト・FAQ（稟議書サポート）](docs/ja/EVALUATION_AND_FAQ.md)** | 社内承認にそのまま添付できる10項目検証コマンド、課金暴走対策、オープンコア範囲、お問い合わせ窓口 |

---

## 3層ハイブリッド設計（なぜ確実にコストが下がるのか）

```mermaid
flowchart LR
    U["開発者 / 複数プロジェクト"] --> T1["Tier 1: クラウド頭脳\n(Antigravity / Claude / Cursor / Codex)\n設計・レビュー・承認ゲート"]
    T1 -- "軽量JSON / MCP呼び出し" --> T2["Tier 2: ローカル中核 ($0)\nPython標準ライブラリ + SQLite WAL\nローカルLLM (自動検出・VRAM制御)"]
    T2 -- "要点サマリー (-85%〜-95%)" --> T1
    T2 -- "段階実行" --> T3["Tier 3: 隔離実行層\nGPU子プロセス排他制御\nまたは上限付き外部API (--dry-run + USD上限)"]
    T3 -- "コスト台帳・進捗" --> T2
```

| 階層 | 実行主体 | 主な役割 | 目安コスト |
| :--- | :--- | :--- | :---: |
| **Tier 1（頭脳）** | クラウドAIエージェント | 設計判断、コードレビュー、承認ゲート、根本原因の調査 | クラウド枠 |
| **Tier 2（中核）** | Python標準ライブラリ + SQLite WAL + ローカルLLM | 項目別チェックポイント、SHA-256重複排除、JSON整形、CIログ圧縮、秘匿処理 | **`$0.00`** |
| **Tier 3（実行）** | OS隔離GPUサブプロセス / 予算上限付き外部API | 高負荷ローカル推論・メディア処理、および `--dry-run`・`MAX_JOB_USD`・`DAILY_USD_CAP` 保護下の外部API | **`$0` または上限固定** |

---

## 幅広いLLM・推論モデルへの対応（11プリセット + 自動検出）

特定のモデルやツールに縛られず、お手元の環境に合わせて **1単語の指定** で切り替えられます（`TIERFORGE_LLM_PROVIDER`）。

- **ローカルサーバー自動検出（`provider="auto"`）:** **Ollama**（`:11434`）が起動していない場合でも、**LM Studio**（`:1234`）・**llama.cpp**（`:8080`）・**vLLM**（`:8000`）・**Jan**（`:1337`）を自動で検出して接続します。
- **主要クラウドAPI直接対応:** **Google Gemini**・**Anthropic Claude（Messages API直接対応）**・**OpenAI**・**DeepSeek**・**Groq**・**OpenRouter**。各社の標準環境変数（`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` 等）を自動読み込みします。
- **推論モデル（Reasoning）対応:** **DeepSeek-R1・QwQ・Qwen3** が出力する `<think>...</think>` ブロックを自動除去してJSONを抽出。`o1`/`o3`/`gpt-5` 系の `temperature` 制約にも自動対応します。

---

## 誠実な適用範囲（損益分岐点の透明性）

VieForgeは万能薬ではありません。導入前に **「使うべき場面」と「使わなくてよい場面」** を明確に開示しています。

- **初回オーバーヘッド:** セッション開始時に `1,039トークン`（`SKILL.md` + `AGENTS.md` + MCP定義）を1回だけ消費します。
- **導入効果が出る境界:** 冗長なCIログ解析 **1回**、またはバッチ処理 **3〜5件** で元が取れます。
- **使わなくてよい場面（L0）:** 単発のちょっとした質問や、1ファイルの数行修正だけであれば、クラウドAIを直接呼ぶ方がシンプルで効率的です。
- **ローカル7B–8Bモデルの現実的な限界:** `RTX 3060 Ti 8GB` + `qwen3:8b`（`think=false`, `4K ctx`）の実機検証では、30件の定型JSON抽出は **19.9秒・69.3 tok/s・30/30（100%正確）・クラウド消費 -97.4%** を達成した一方、単独のCLIコーディング試験は **3/4**（`think=true` では推論枠切れで **0/4**）、`18K ctx` の重いエージェント実行では **19〜20 tok/s** まで低下しました。そのため VieForge は **定型抽出・ログ圧縮をローカル担当、複雑な設計・実装をクラウド担当** と厳格に分離しています。

### 実機検証 & オフライン再現ベンチマーク

```bash
pip install vieforge
vieforge bench                                                        # 0.3秒オフライン再現（Trimmer/SQLiteは実処理、バッチLLMはモック）
python scripts/benchmark_token_savings.py --live-ollama --model qwen3:8b --items 30  # 実機GPU・モックなし測定
```

| ワークロード（`vieforge bench` オフライン再現） | クラウド単体 | VieForge併用 | 削減倍率 | 削減率 |
| :--- | ---: | ---: | ---: | ---: |
| セッション初回オーバーヘッド（1回のみ） | 0 | 1,039 | — | 初回負担 |
| 100文書バッチ分類 & JSON抽出（ローカル逃がし試算） | 23,662 | 200 | **118.3倍** | **-99.2%** |
| 冗長なCI / Pytestログ圧縮（389行・**実測 8.3 ms**） | 11,150 | 998 | **11.2倍** | **-91.0%** |
| 50件バッチの30件目中断 → SQLite再開（※クラウド単体再開は `37.5%` 削減） | 17,920 | 457 | **39.2倍** | **-97.4%** |
| **純合計（初回1,039トークン込み）** | **52,732** | **2,694** | **19.6倍** | **-94.9%** |

ご自身のプロジェクトでの実測効果は `vieforge savings --html report.html` でいつでも確認できます。**ローカル処理（推定換算・コード/AI）** と **外部ブラウザ連携（実測・Extension経由の Gemini Web / ChatGPT Web / Claude Web）** を別々に透明表示します（プロンプト本文は一切ログ保存しません）。

> **計測範囲と錯覚防止ガード（`core/telemetry.py`）:** VieForge のローカル計測は **VieForge ツール／ブリッジ経由の処理のみ** を対象とします。ホスト IDE 側の多ターン会話再送・サブエージェント・クラウド側で課金される非公開の Thinking/推論トークン（High モード等）はローカルから取得できないため、マシン全体のクォータ残高としては扱わず、常に `verify_telemetry_integrity()` により計測範囲とリスクを明示します。

---

## オープンコア境界（MITコア vs 有償 Operating Kit）

- **MITコア（永久無料・このリポジトリ）:** 3層オーケストレーション基盤（`core/` は100% Python標準ライブラリ・外部依存ゼロ）、SQLite WALチェックポイント、クロスOS排他ロック、CIログ圧縮とシークレット自動秘匿（`redact_secrets=True`）、1コマンド再現 [`benchmarks/`](benchmarks/README.md)、MCPサーバー、マルチIDEスキル導入ツール。
- **VieForge Operating Kit（`$79` 個人 / `$199` チーム — 買い切り＋12か月アップデート、`PUBLIC_MIT` 外の別リポジトリ提供）:** **VieQA**（多段回帰テスト＆リリースゲート）、**One-Way Door Brake**（不可逆操作の承認ブレーキ）、**Clean-Room Commercial Cockpit**（4つの集中UX柱・`cockpit.config.json` 分離設定・EN/VIバイリンガル（英語・ベトナム語）・1ファイル500行未満）を追加します。**本MITリポジトリにはクローズドソースコードは一切含めず**、公開インターフェース仕様と設定例のみ配置しています（[docs/OPEN_CORE_COCKPIT_CONTRACT.md](docs/OPEN_CORE_COCKPIT_CONTRACT.md) / [config/cockpit.config.example.json](config/cockpit.config.example.json)）。
- **エンタープライズ（オンプレ／エアギャップ）:** マルチノードGPUワーカープール、SAML/OIDC SSO、OPAポリシー、専任SLA。詳細は [docs/ENTERPRISE_ARCHITECTURE.md](docs/ENTERPRISE_ARCHITECTURE.md) をご覧ください。

---

## ライセンス・安全性・お問い合わせ

- **コアライセンス:** MIT License（`core/` は **100% Python標準ライブラリのみ**・外部依存ゼロ）
- **供給網の透明性:** PyPI OIDC Trusted Publishing + **PEP 740 / SLSA Build Provenance** 署名付きリリース
- **ライセンス自動監査:** `python -m core.license_audit` により `AGPL-3.0`・`BUSL-1.1`・`CC-BY-NC` を自動ブロック
- **導入相談・法人ライセンス:** `hello@vieforge.dev`
- **セキュリティ報告:** `security@vieforge.dev`（または GitHub Private Security Advisories）
