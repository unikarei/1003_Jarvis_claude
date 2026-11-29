# JARVIS

個人用AIアシスタント。Phase 1 MVPは「AIニュース日次収集・要約」（RSS取得 → Claude APIで要約 → Markdownレポート生成）。

仕様・設計・タスクの詳細は `docs/spec.md` / `docs/architecture.md` / `docs/task.md`、プロジェクト全体の方針は `AGENTS.md` を参照。

## JARVISと対話する

```powershell
python chat.py
```

Mac mini では、1003 の直下の起動用ファイルでも始められる（Finder でダブルクリック、またはターミナルで実行）。

- `run_text_chat.command`: 文字で会話する（`chat.py`）
  - 会話の LLM（2026-11-14 から既定は Claude、`JARVIS_HARNESS=claude`）: 経路 A・B とも Claude で答え、使えなければ Codex → Ollama に自動で切り替える。会話の間は同じ Claude のプロセスを使い続け（毎回起動しない）、切り替えたときは直近 6 往復と、それより前の短いまとめ・記憶を引き継ぐ。「Codex にして」「Ollama にして」「おまかせにして」で切り替え（おまかせは前の既定: 通常の会話は Ollama、ナレッジの質問は Codex から）。Claude・Codex は共通の窓口で Jarvis の道具（ナレッジの検索・記憶の検索・記憶のメモ・状態）と Web を使える。ツールごとの初回だけ確認し、一度承認すると次の会話も確認不要（削除・送信・課金など既存の操作ごとの確認は残る）。Web の検索・取得は Codex 選択中も専用の Claude を使う。シェル・任意のファイル書き込みは使えない。「覚えておいて」と言うと記憶のメモに書き、次の会話でも思い出す（`python -m memory notes` で一覧、`forget-note <ID>` で消す）。設定は `.env.example` の `JARVIS_HARNESS`・`JARVIS_WEB_SEARCH` など
  - 会話の終わりの知識化（T-1803）: Owner の発言が 3 回以上ある会話を exit・quit（声の会話は「終了」・q）で終えると「この会話から知識の候補を作りますか？」と聞く（`y` で「ナレッジ化して」と同じ流れ）。ブラウザでは「終了」・「会話を終える」で候補を保存待ちにし、次の会話の始めに件数を知らせる（「ナレッジ化して」で 1 件ずつ確認）。止めるときは `JARVIS_CAPTURE_ON_END=0`
  - Obsidian のノートの編集（`obsidian-note`、T-1702）: 「Obsidian の〈ノート〉に〜を追加して」「Obsidian で〜ってノートを作って」「Obsidian の〜を削除して」のように話すと、足りない項目を聞き返し、書く前に内容を見せて確認する（削除と全体の書き直しは続けて「削除」「置き換え」と入力）。jarvis-skills で宣言が有効になるまでは「今は使えません」と答える
- 声の選択: `.venv/bin/python -m acc.voice_settings` で音声エンジン・話者・話速・抑揚を選んで試聴し、「この音声を使う」で保存する（次に起動する声の会話から使う）。「候補の比較」で、AivisSpeech・VOICEVOX・macOS の候補を同じ文で聞き比べられる
- 実マイクの評価: `.venv/bin/python -m acc.voice_eval` で表示した URL を開き、10 の文を 1 件ずつ「測る」→ 読み上げて黙る。認識の誤り（CER）と、話し終えてから最初の声までの p50・p95 を示す（結果は `data/voice/eval/`、音声は保存しない）
  - 選んだ音声のエンジン（VOICEVOX・AivisSpeech、`~/Applications` に導入済み）は、声の会話（`run_voice_chat.command`）と評価の画面の間だけ自動で起動し、終わると止まる（起動していたものはそのまま使い、止めない）。起動できなければ say（Kyoko）で読む。試聴の画面で使うときだけは手で起動する:
    `~/Applications/VOICEVOX-Engine/run --host 127.0.0.1 --port 50021`、`~/Applications/AivisSpeech-Engine/run --host 127.0.0.1 --port 10101 --disable_sentry`
- `run_voice_chat.command`: 声で会話する（`voice_chat.py`。ハンズフリー: そのまま話しかける。JARVIS が話している途中でも、話し始めれば止まって聞く（割り込み。`--no-barge-in` で無効）。終了は「終了」と話すか q と Enter。Enter を押してから話す従来の形は `.venv/bin/python voice_chat.py --push-to-talk`）
- ブラウザで声の会話（手元の Windows のマイクとスピーカーを使う、T-1504 の段階）: Mac mini で `.venv/bin/python -m voice.web [--port 8771]` を起動し、表示された `http://localhost:8771/?token=...` を VS Code の「ポート」で 8771 を転送してから手元のブラウザ（Edge・Chrome）で開く（転送先が別の番号になったら URL の番号を読み替える）。「会話を始める」を押してマイクを許可すれば、あとは話すだけで自動で区切って送り、認識した文と回答を文字で表示し、回答を文ごとにブラウザで読み上げる（声は `python -m acc.voice_settings` で選んだもの。VOICEVOX などのエンジンは会話の間だけ起動する）。始めに短いあいさつ（「ジャービスです。どうぞ。」）が流れ、スピーカーからマイクへの回り込みを測る（その間は黙っている。再生中だけ発話の判定のしきい値を上げる。倍率は `JARVIS_VOICE_BARGE_MARGIN`、既定 5）。考えている間・読み上げている間に話し始めると、読み上げを止めて新しい発言を聞く（割り込み。止まるまでの時間を画面の注記に出す）。履歴には読み上げを聞き終えた文だけが残る（割り込んだときは聞いた文に割り込みの印を付ける）。マイクの拒否・マイクが抜けた・再生の失敗・接続の切断・認識の失敗・音声エンジンの失敗は、それぞれ画面に理由と次の操作を出す。接続が切れたら会話を終えてマイクを止める（自動では再開しない。もう一度「会話を始める」で新しい会話）。書き込み・課金のあるスキルは、画面に確認の文と「実行する」「実行しない」のボタン・残りの秒数が出る（「画面で確認してください」と読み上げる）。「実行する」を 60 秒以内に押したときだけ実行する（承認の要求ごとの使い捨ての ID と発言の番号に結び付く。期限切れ・使用済み・別の発言・前の会話の答えでは実行しない）。声の「はい」では承認しない（待っている間に話すと割り込みになり、確認は取り消される）。会話を終える・接続が切れたときも実行しない。「ナレッジ化して」は、「実行する」の後に知識の候補を 1 件ずつ画面に出し、「保存する」「保存しない」「あとで」で答える（T-1802。「保存する」の候補だけをその場で保存し、「あとで」・期限切れ・割り込みの候補は保存待ちに残る。修正・既存の知識の置き換えは `ckc_cli.py review` で行う）。テーマ登録のように端末での対話が要るスキルは、ブラウザでは実行しない（`chat.py` か `voice_chat.py` で行う）。終了は「会話を終える」か「終了」と話す。サーバーは Ctrl-C で止める（常駐しない）
- 遅延の集計: `.venv/bin/python -m latency report`（会話の段階ごとの p50・p95。`--days 7`・`--mode voice`（ブラウザでの声の会話は `--mode web`）・`--skill knowledge-answer` で絞る。記録は `data/latency/latency.jsonl`、本文は残さない）
- tailnet 内のブラウザから声の会話を開く: Mac mini で `.venv/bin/python -m voice.web --port 8772 --allow-host ohidemac-mini.taild8cb51.ts.net` を起動し、`tailscale serve --bg --https=8446 http://127.0.0.1:8772` を設定する。表示された HTTPS のトークン付き URL を tailnet 内で開く。tailnet の ACL で tcp:8446 の許可が必要。インターネットには公開しない（Tailscale Funnel は使わない）。
- 評価セット（疑似 Q&A）の作成: `.venv/bin/python -m evaluation build [--n 60] [--seed 0] [--version V] [--split 30,15,15] [--db <パス>] [--keep-copy]`（本番の DB のコピーを読む子のプロセスで、Ollama だけを使う。結果は `data/eval/qa/<版>.jsonl`）
- 評価の実行: `.venv/bin/python -m evaluation run --qa <版> [--split dev|val|test|all] [--no-answer] [--judge|--no-judge] [--provider ollama|claude_warm|claude_cli] [--max-llm-calls 200] [--db <パス>]`（DB のコピーを読む子のプロセスで、振り分け・検索・答えを測る。有料の API は使わない。レポートは `data/eval/reports/<日時>.md`・`.json`）
- 改善のループ: `.venv/bin/python -m evaluation improve --qa <版> [--max-iterations 3] [--candidates 4] [--no-answer] [--judge|--no-judge] [--provider ollama|claude_warm|claude_cli] [--max-llm-calls 200] [--db <パス>] [--start <設定の JSON>] [--seed 0]`（決めた設定の空間だけを dev で選び val で採否、既定 3 回・上限 5 回、test は最後に 1 度。結果は `data/eval/tuned/<日時>.json` と `data/eval/reports/<日時>-improve.md`。本番の設定は変えない）

継続的な対話型CLI。入力内容に応じてナレッジ検索（`ask.py`と同じ検索対象: ニュース・民泊ノート・大洗Project OS等すべてのcategory）またはコード実行サブエージェントに自動で振り分けられる（`run_task.py`と同じ分類ロジック）。終了は `exit` / `quit` / Ctrl+C。

## セットアップ（Windows）

```powershell
pip install -r requirements.txt
```

`.env.example` を `.env` にコピーし、`ANTHROPIC_API_KEY` を設定する（`OPENAI_API_KEY` はPhase 4以降のコード実行サブエージェント導入時まで未設定でよい）。

```powershell
copy .env.example .env
```

## 実行

```powershell
python run_daily.py
```

`fetch_news.py`（RSS取得） → `summarize.py`（Claude APIで要約） → `generate_report.py`（レポート生成）を順に実行する。初回実行時に `jarvis.db`（SQLite）が `schema.sql` から自動初期化される。

対象カテゴリ: news（AIニュース）/ trading（仮想取引）/ realestate（不動産）/ manufacturing（製造業）/ minpaku（民泊）/ piano（ピアノ教室アクセス分析）。レポートはカテゴリごとに別ファイルとして `reports/{category}_{日時}.md` に出力される。

各ステップは個別にも実行できる（`python fetch_news.py` など）。`python generate_report.py <category>` でカテゴリを指定したレポート単体生成も可能（省略時は全カテゴリ）。

## ①ピアノ教室アクセス分析（Search Console / GA4）

Google Search Console・GA4のサービスアカウント連携が必要（`.env`に`GOOGLE_APPLICATION_CREDENTIALS`/`SEARCH_CONSOLE_SITE_URL`/`GA4_PROPERTY_ID`を設定）。接続確認:

```powershell
python scripts/test_google_integrations.py
```

分析の単体実行:

```powershell
python piano_analytics.py
```

直近28日（Search Console）・直近7日（GA4）のデータを前期間と比較し、検索クエリの分類（表示回数多×CTR低、順位4〜15位、順位/クリック数の増減、地域・ブランドクエリ）、問い合わせ系イベント件数、Claudeによる優先度順Top3の改善提案を含むレポートをKnowledgeとして保存する。Search Console・GA4のどちらかが取得失敗しても、取得できた方のデータのみで処理を継続する。`run_daily.py`からも自動実行される（失敗しても全体は止めない）。

定期情報収集は、対応するレポート種別については隣接プロジェクト`../1004_insight_reporter`が上位ソースとなる（`run_daily.py`は`piano_analytics.run_piano_update()`を呼ぶ）。Insight Reporterの`reports/piano_growth/latest.json`が存在し十分（生成から10日以内・必須フィールドあり）なら、それをSource/Knowledge化して使う。無ければJARVIS独自のSearch Console/GA4取得にフォールバックする。JARVISはInsight Reporter配下のファイルを変更・importしない（読み取り専用）。

## 質問応答（Phase 2）

```powershell
python ask.py "先週のAIニュースで重要だったのは？"
```

蓄積したKnowledgeをSQLiteで検索し、出典URL付きで回答する。引数を省略すると対話入力になる。検索はjanomeで質問文から名詞を抽出してLIKE検索するため、全履歴（ニュースだけでなく後述の民泊ノート等）が対象になる。

## 民泊ノートの取り込み（Obsidianボルト連携）

```powershell
python ingest_obsidian.py
```

GitHub上の個人Obsidianボルト（`unikarei/oarai-obsidian`、private）から「民泊@大洗」ノートを取得し、category=minpakuのSource/Knowledgeとして保存する（要約せず全文保存）。privateリポジトリのため`gh auth login`でのGitHub CLI認証が必要（`gh auth token`で取得したトークンを使う）。再実行時は、新規ノートは追加、既存ノートは内容が変わっていればcontentを更新する（重複作成はしない）。取り込み後は `python ask.py "大洗の物件の所在地は？"` のように質問できる。

ボルトへの書き込み（手動実行のみ、自動では書き込まない）:

```powershell
python update_obsidian.py create "民泊@大洗/02_購入調査/大洗_新規メモ.md" "本文"
python update_obsidian.py append "民泊@大洗/01_物件/大洗_物件概要.md" "追記内容"
```

`create`は既存ファイルと衝突するとエラーになる。`append`は末尾に日付とJARVIS追記である旨を付けて追記する。取得後に他端末等で編集されていた場合はGitHubのsha不一致により409エラーで中断する（上書き事故防止）。書き込み後は`ingest_obsidian.py`を再実行してローカルのKnowledgeに反映する。

## 民泊: 大洗Project OS連携（oarai-project-os）

大洗物件の購入判断〜開業準備を管理する別リポジトリ（`unikarei/oarai-project-os-since2026`、private、独自のSDD統治`AGENTS.md`を持つ）との連携。

```powershell
python ingest_oarai_project_os.py
python ingest_oarai_project_os.py --migrate-sections                 # DB のファイル単位の Knowledge を節に置き換える（1 回だけ）
python ingest_oarai_project_os.py --rollback-sections <バックアップ>  # Project OS の Knowledge だけをバックアップの時点に戻す（ほかの知識は残す）
```

`data/*.json`（タスク・決定事項・リスク等の構造化データ）・`docs/**/*.md`を取得し、category=minpakuのSource/Knowledgeとして保存する（要約せず保存）。1,000 字を超えるファイルは見出し・項目ごとの節に分けて節ごとの Knowledge にする（T-1419）。`--migrate-sections` は GitHub を呼ばず、先に DB を `data/backups/jarvis-<日時>-before-sections.db` に写してから置き換える（表示されたバックアップのパスを `--rollback-sections` に渡すと戻せる）。`ask.py`で大洗Project OSのタスク・リスク・決定事項について質問できる。

対話からの改造提案（Python関数として利用。CLIは未提供）:

```python
from oarai_project_os import propose_change, submit_or_hold

envelope = propose_change(
    summary="南側庭にサウナ設置候補地あり、分電盤の容量確認が必要",
    entity_type="task",  # activity/evidence/task/decision_candidate/risk/topic_update/note
    payload={"priority": "B"},
)
submit_or_hold(envelope)
```

本番API（`https://oarai.rebirth-lab.site/health`、2026-10-09時点で停止中）が疎通可能なら`POST /api/ingest`でステージングのみ行う（正本の`data/*.json`は直接書き換えない）。疎通不可なら提案をJARVISのDBにTaskノード（「未送信」）として保持し、`resubmit_pending_proposals()`で後から送信し直せる。`decision_candidate`は常にユーザー承認必須として送信される。

## 音声対話（Phase 3）

音声合成には[VOICEVOX ENGINE](https://voicevox.hiroshiba.jp/)が必要（本リポジトリには含まない）。Windows CPU版のセットアップ:

```powershell
# https://github.com/VOICEVOX/voicevox_engine/releases から
# voicevox_engine-windows-cpu-<version>.vvpp をダウンロード（.vvppはzip形式）
Expand-Archive voicevox_engine-windows-cpu-<version>.vvpp -DestinationPath voicevox_engine
voicevox_engine\run.exe
```

ENGINEが `http://127.0.0.1:50021` で起動していることを確認してから、以下を実行する。

```powershell
# ファイルベース（自動テスト・デバッグ用）
python talk.py <入力音声ファイル.wav> <出力音声ファイル.wav>

# 実機マイク/スピーカー（Windows開発機での検証用）
python live_talk.py 8  # 8秒間録音し、回答をスピーカーで再生
```

いずれも 音声/テキスト → `speech_to_text.py`（faster-whisper） → `ask.answer()` → `text_to_speech.py`（VOICEVOX） → 音声、を接続する。ENGINE未起動の場合は明確なエラーで停止する。`speech_to_text.py` / `text_to_speech.py` は単体でも実行できる。

現在はWindows開発機で実機マイク/スピーカーの動作検証まで完了している。Mac mini での音声対話の確認は未実施。

## セットアップ（Mac mini）

2026-10-11 から Mac mini を正本の実行環境としている。

```sh
cd 1003_Jarvis_claude
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env   # 値を設定する。Google の鍵ファイルは jarvis-piano-reader-key.json として配置
```

python.org 版の Python は、インストールしただけでは HTTPS の証明書検証に使う CA ファイルを持たない。インストール後に付属のスクリプトを1回実行する（Mac mini では 2026-10-11 に実行済み）。実行しないと、feedparser が証明書エラーを例外にせず、RSS 取得がエラーなしで 0 件になる。

```sh
"/Applications/Python 3.13/Install Certificates.command"
```

`.venv/` は `.gitignore` に含まれていないため、`.git/info/exclude` に追加してローカルで除外している。

## 定期実行（launchd、Mac mini）

`~/Library/LaunchAgents/com.ohide.jarvis.daily-news.plist`（正本は `scripts/launchd/`）で、起動時と毎時 0 分に `.venv/bin/python run_daily.py --catch-up` を実行する。06:00 より前と、今日の分が成功で終わっているときは何もしないので、実際に動くのは毎日 6:00（Mac が止まっていた日は起動後）の 1 回。実行の記録は `data/daily/runs.jsonl`。ログは `~/Library/Logs/jarvis/daily-news.log`（標準エラーは `daily-news.err.log`）。

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ohide.jarvis.daily-news.plist   # 登録
launchctl kickstart gui/$(id -u)/com.ohide.jarvis.daily-news                                # 今すぐ1回実行
launchctl print gui/$(id -u)/com.ohide.jarvis.daily-news | grep -E "state|last exit"        # 状態確認
launchctl bootout gui/$(id -u)/com.ohide.jarvis.daily-news                                  # 登録解除
```

### Obsidian の毎日の取り込み（T-1801）

`com.ohide.jarvis.ingest-obsidian`（`scripts/launchd/com.ohide.jarvis.ingest-obsidian.plist`）で毎日 5:45 に `.venv/bin/python ingest_obsidian.py --scheduled` を実行し、Obsidian に書いたノートを Jarvis の知識に取り込む（新規・変わったノートだけ。消えたノートは記録だけで知識は消さない）。ログは `~/Library/Logs/jarvis/ingest-obsidian.log`。登録・確認は上と同じ `launchctl` の手順（ラベルを読み替える）。

## 定期実行（タスクスケジューラ、Windows。2026-10-11 に停止済み）

`config.py` はすべてのパスを `__file__` 基準で解決するため、作業ディレクトリに依存しない。PowerShellで以下を実行してタスクを登録する（`python.exe`のパスは環境に合わせて変更）。

```powershell
$pythonExe = "C:\Users\<user>\AppData\Local\Programs\Python\Python312\python.exe"
$script = "D:\usr8_work\work_23_chatgpt\16_PoCs\1003_Jarvis_claude\run_daily.py"
$tr = "`"$pythonExe`" `"$script`""
schtasks /Create /TN "JARVIS_DailyNews" /TR $tr /SC DAILY /ST 06:00 /F
```

確認・削除:

```powershell
schtasks /Query /TN "JARVIS_DailyNews" /V /FO LIST
schtasks /Delete /TN "JARVIS_DailyNews" /F
```

## タスク実行・スキル蓄積（Phase 4）

```powershell
python run_task.py "Pythonで文字列を逆順にする関数を実装して"   # コード関連 → code_agent.py（OpenAI）に委譲
python run_task.py "先週のAIニュースで重要だったのは？"          # ナレッジ関連 → ask.answer()
```

タスクの説明文に`コード`/`実装`/`関数`/`バグ`/`デバッグ`/`スクリプト`/`プログラム`/`リファクタ`のいずれかが含まれるとコードタスクと判定し、`code_agent.py`（`OPENAI_API_KEY`が必要）に委譲する。それ以外はナレッジ質問応答として`ask.answer()`を使う。実行結果はTaskノードとして保存され、同種のタスクで使った方法はSkillノードとして再利用される（Task→uses→Skill、Task→executed_by→Agent）。

エージェントの判断履歴（階層型エスカレーション・コード委譲）は `jarvis_agent.log` に記録される（`.gitignore`で除外）。

## RSSフィードの追加

`config.py` の `RSS_FEEDS` にエントリを追記する。

- 会話の隔離評価: `python -m evaluation conversation --help`（固定110会話、Ollamaのみ、DB/Vaultコピー・確認は拒否。結果と制限は [T-1901レポート](docs/conversation-selfimprove-2026-11-10.md)）。

### 会話のツールの初回承認（T-2501）

初回は用途と今回の入力を表示し、端末では `y`、ブラウザでは「実行する」で承認します。拒否・時間切れ・切断時は実行しません。承認は `data/tool-consent.json` に保存し（Git の管理外）、Claude・Codex と後続の会話で共有します。`JARVIS_TOOL_CONSENT_PATH` で保存先を指定できます。ツールの権限の版が変わった場合は再承認が必要です。

```sh
python -m tool_consent                       # 承認の一覧
python -m tool_consent --revoke web_search   # Web 検索の許可を取り消す
python -m tool_consent --revoke all          # すべての許可を取り消す
```

Web の初回承認には、検索語・URL の外部送信と Claude の利用枠を使うことも表示します。会話の履歴・記憶は Web 専用プロセスには渡しません。`JARVIS_HARNESS_TOOLS=0` で全ツール、`JARVIS_WEB_SEARCH=0` で Web を停止できます。制御用の JSON を読み上げないよう、ツールの使えるセッションでは最終回答がそろってから表示・読み上げます。

「管理画面を開いて」の実行後は、文字・音声・ブラウザのどの経路でも、Windows／ほかの端末で使う Tailscale の URL を先頭に表示します。Mac 本体用と、VS Code で Mac の8765番を転送した Windows 用の URL も接続条件とともに表示します。転送先の番号が異なる場合は、VS Code の「ポート」に表示されたローカル番号に置き換えます（統合仕様 §3.4.5、T-2700）。
