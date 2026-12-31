# Execution Boundary Policy

本書は、**AIが実ホストへ何をしてよいか、誰の承認が要るか**の正本である。対象業務ではなく実行主体の側で引く境界を扱うため、**開発工程のRole(Auditorを除く)が起動時に読む**。絞り込みの根拠は`docs/ai/role-context-matrix.md`と`docs/ai/roles/operator.md`「この文書の位置づけ」である。他のPolicyのように該当分野のときだけ読むものではない。

環境事実と実装詳細は対応Contextを参照し、競合時は本Policyを優先する。**実際に強制している機構は、実行中のプラットフォームの権限設定そのものが正本であり、値を本書へ写さない。どのファイルがそれかは入口 `AGENTS.md` が持つ。**

## 1. 目的

<!-- EXEC-001 -->
**判断軸は「Policy(`docs/ai/policies/*_policy.md`)の許可・禁止・停止条件に触れるか」である。** 触れるものはYoshinobu、それ以外はCoordinatorの権限とする。**列挙されていないものを勝手にYoshinobu必須へ格上げしない。**

<!-- EXEC-002 -->
**実効的な境界は、承認の規則ではなく能力の不在で作られている。** `pve1` / `pve2` / `authy` / `quory` / `sophos-fw` / `monnie` へ、ansyは書込のできる接続手段を持たない。届くのは read 専用の forced command dispatch だけで、そこに書込の語彙は1つも無い。**本書の承認区分は、届く相手についてしか意味を持たない。**

<!-- EXEC-003 -->
**能力が欠けている場所は、ホストによって違う。この違いは壊れ方の違いである。**

| ホスト | 欠けているもの | 復活のしかた |
|---|---|---|
| `quory` / `pve2` / `authy` | **鍵そのものが ansy に無い**(`~/.ssh/id_ann` は2026-08-19に削除)。受け側の `authorized_keys` も受け付けない | **戻すには新しい鍵を作るところから。**2026-08-18まであった「相手側で1行足せば復活する」経路は、秘密鍵の削除で消えた |
| `monnie` | **同上**(`id_ann` の削除で閉じた、2026-08-19)。**読み取り専用の名前付きチェックは `monnie-investigate` で今も通る**。一覧はカタログ(`docs/ai/reviews/dev_prod_boundary/2026-08-03_008_phase3_check_catalog.md`。Loki横断ログ調査は§9) | 同上 |
| `pve1` | **未確認**。同じ鍵・同じユーザー・同じ group_vars のため `pve2` と同じと見るのが自然だが、確かめてはいない。毎年夏季については平日、pve1を停止する運用を行う場合があります。 | 同上 |
| `sophos-fw` | **鍵ファイルそのものが無い**(`~/.ssh/id_rsa_sophos` は存在しない)。これは欠落ではなく規範の実装である(EXEC-006) | ansy 側で鍵を用意しない限り復活しない |

<!-- EXEC-006 -->
**開発環境から `sophos-fw` へ接続しない**(Yoshinobu、2026-08-18)。`~/.ssh/id_rsa_sophos` が ansy に存在しないのは**この規範を能力で実装したもの**であり、直すべき欠落ではない。**鍵を作らない、置かない、他ホストからコピーしない。**

`sophos_trim.yml` と `time_sync_check.yml` の sophos 分岐は、Ansible の接続プラグインではなく `delegate_to: localhost` + `expect` の中で自前の `ssh -i` を起動する(メニューから advanced shell へ遷移する対話が要るため)。**したがって ansy から流すと必ず ssh の時点で失敗する。これは正しい失敗である。** 両playbookはquoryのSemaphoreから実行する(`roles/semaphore_templates/defaults/main.yml`)。

**`group_vars/sophos.yml` の `ansible_ssh_private_key_file` は、Ansibleの接続設定ではなく `expect` へ渡す `ssh -i` の引数の置き場である。** 変数名から接続設定と読まない。

<!-- EXEC-004 -->
**受け側で失効させた境界は、日次のドリフト検査の対象外である。** 検査が見ている `authorized_keys` は `recovery-exec` と `dev-investigate` の2つで、`ann` のものは含まない。**「届かない」は、こちらから確かめ続けられる性質ではない**と理解して扱う。

<!-- EXEC-005 -->
**鍵を用途で分け、`id_ann` は ansy から削除した**(Yoshinobu決定、2026-08-19)。それまで `id_ann` は到達できる相手(`monnie` / `sandbox` / `ansy`)と到達できない相手の両方の `group_vars` から指されており、**鍵を用途で分けていないため「鍵の不在」で境界を表現できなかった**。**いま ansy が持つのは `id_sandbox` だけで、これは `sandbox` しか開けない。**

**本番の `monnie` の管理は何も止まっていない** — `monitoring_servers` を対象にする playbook 12本はすべて quory の Semaphore template に載っており、quory 自身の鍵で走る。止まったのは ansy 自身が起動する実行、つまり開発とテストである。

**quory 側に登録された鍵を、ansy と同じ判断で消してはならない。** quory の Semaphore に登録された鍵(inventory の `ssh_key_id` が指すもの)は本番の実行能力そのものであり、ansy で鍵を消して無害だったのは ansy が本番ジョブを走らせないからにすぎない。

**`monnie` を相手にした開発用の到達先(VM の複製)を作るかは未決である。** 先に鍵を切り、不便を実際に測ってから判断する(Yoshinobu、2026-08-19)。

**`inventories/homelab/group_vars/` の6本は `~/.ssh/id_ann` を指したまま残してある。整理の対象にしないこと。** これらを読むのは quory の Semaphore でもあり、そこでは quory 自身のホームへ解決される — 削除当日のジョブ #763 が pve1 / pve2 へ `unreachable=0` で到達している。**ansy から見ると存在しないファイルを指すが、それがansy側で失敗する正しい形である。** (quory 上にそのパスの実体があるかどうかは、開発側からは確かめられない。dispatch のカタログにファイルを見る手段が無い。)

## 2. 対象と実行範囲

<!-- EXEC-010 -->
**境界はホストで引く。「書き込むかどうか」では引かない。**

| 区分 | ホスト | 根拠 |
|---|---|---|
| 保護対象 | `pve1` / `pve2` / `authy` / `sophos-fw` / UniFi機器 | 家庭向けサービスを提供しており、停止が生活に影響する |
| 到達手段が無い | `pve1` / `pve2` / `authy` / `quory` / `sophos-fw` / **`monnie`** | ansyが書込のできる接続手段を持たない(内訳と壊れ方は EXEC-003)。**`monnie` は2026-08-19に加わった** |
| それ以外 | `ansy` / `sandbox` | 家庭向けサービスを提供せず、内容はGitから再現可能か、失っても停止を招かない観測データである |

<!-- EXEC-011 -->
**`sandbox` は壊れてよいものとして用意されている**(Yoshinobu、2026-08-06)。監視対象ではなく、他に何もこのホストへ流さない。

<!-- EXEC-012 -->
**この区分は、`AGENTS.md` が製品ごとに名指しする権限設定のすべてと対応させて維持する。** 一部だけ変えるとドリフトする。**プラットフォームが増えれば、対応させる先も増える。**

## 3. 対応するPlaybook

<!-- EXEC-020 -->
**特定のplaybookに紐づかない。** 本書は実行主体の側で引く境界であり、全playbookおよびplaybook以外の実行手段(ad-hoc、dispatch、CLI)に等しくかかる。個別playbookの安全分類(`# tester-gate:`)は `docs/ai/policies/ansible_test_safety_policy.md` が正本であり、**本書と直交する** — 分類が実行してよいと言っても、対象ホストが本書で承認を要するなら承認が要る。

## 4. 判断軸

### 4.1 承認区分

<!-- EXEC-030 -->

| 区分 | 扱い |
|---|---|
| `git commit` / `git push` | **Yoshinobuの明示承認を会話で得てCoordinatorが実行する。既定はcommitとpushを1つの承認単位とし、続けて実行する**(Yoshinobu決定、2026-09-05、承認経路の明確化2026-09-08)。**commitで止めるのは、Yoshinobuが明示したときか、よほど大規模な変更のときだけである。** 実行前にstageした内容の分類とcommitメッセージ案を提示する。Yoshinobuがその提示後に依頼または了承したことを実行権限とし(監督者を通って届いた言葉の扱いは EXEC-063)、CLIの追加承認UIを権限の根拠にしない。**subagentは承認の有無にかかわらず行わない。** operator-runtimeのcommit / pushだけは、CoordinatorではなくOperatorが行う。承認は本番へ反映するときの確認画面で受け、pushもその承認に含む。確認を要さないのは、作業用コピーでのcommitだけである(EXEC-060) |
| Policy本文の改訂、要件段階で未許可の破壊的操作、復旧不能なデータ削除、安全境界そのものの変更 | 常にYoshinobuへ上げる |
| **保護対象ホスト**への非冪等操作でYoshinobu承認済みscope内のもの | Coordinatorが着手前に計画を確認し承認。scope外/不明なら停止してYoshinobuへ。**このうち `pve1` / `pve2` / `authy` / `sophos-fw` へは到達手段が無く、次行が優先する** — 届かない要求に発火しても無害であり、認証情報が復活したとき意図が生き残るため、行そのものは残す |
| **到達手段が無いホスト** | **承認の対象ではない。届かない。** 配備・適用が要るときはquoryのSemaphoreへ回す。SAFE / SEMI-SAFEのテンプレートはquoryのOperatorが起動し、それ以外の起動の扱いはEXEC-060に従う |
| **上記以外のホスト**への非冪等操作 | **確認不要**。Coordinatorが判断し実施、事後報告 |
| 冪等な操作カタログへの追加(allowlist等) | 事前承認不要。追加した事実と内容を事後報告。Codexからも呼べるカタログの場合はその旨明記 |
| systemd timer/serviceの有効化・無効化等、**Policyに関わらず**逆操作で戻せる運用切替 | Coordinatorが判断し実施、事後報告 |
| `soft_deny` / `hard_deny` に該当する操作 | Coordinatorの承認では通らない。harnessのブロックはYoshinobu本人のintentのみ解除可。発火したらYoshinobuへ上げる。`git commit` / `git push` は1行目の会話上の承認で扱い、本行には含めない |

### 4.2 状態を変えない確認は、承認の対象外

<!-- EXEC-040 -->
**状態を変えない確認は、どのホストに対しても確認不要である。** 確認を制約で塞ぐと、確認の代わりに推測が入る。

<!-- EXEC-041 -->
**冪等であることは「変えない」の根拠にならない。** `systemctl stop` やAnsibleのapplyは何度実行しても同じ状態になるが、本番を止める。

<!-- EXEC-042 -->
**提示不要**: 状態を変えない確認(healthcheck / `--syntax-check` / `--check`経由 / `ansible-lint`)、decoy inventoryでの検証、ansyリポジトリ作業ツリーと`/tmp`に閉じた操作、`hosts: localhost` + `connection: local` で副作用のない使い捨てplaybook(検証後削除し、実行事実を記録へ残す)。

<!-- EXEC-043 -->
**届かないホストでは、Coordinator自身が使える手段はdispatchが公開する名前付きチェックだけである。** 一覧は `docs/ai/reviews/dev_prod_boundary/2026-08-03_008_phase3_check_catalog.md`。**カタログに無いことを理由に、自分で別の手段を組み立てない。** カタログに無い事実が要るとき、検証の難易度が高いとき、本番でしか再現しないときは、Coordinatorの判断で、Operator Request Channelを使ってquory側Operatorへ調査を依頼する。**障害の調査の主体はCoordinatorである。** 一次調査の結果、登録済みの語彙の順に調べ、それでも足りない分だけを頼む。くり返し要る事実は、語彙かansibleのジョブに足す(運用の正本は `docs/ai/context/operations/operator-request-channel.md`)。requestは情報交換だけを行い、本番操作の指示にはしない。

### 4.3 Roleごとの実行可否

<!-- EXEC-050 -->

| Role | 実ホストへの到達 |
|---|---|
| Coordinator | 状態を変えない確認は可。状態を変える操作は4.1に従う。**受入条件(AC)の実機検証は自分で済ませない**(Testerへ渡す) |
| Tester | **subagentのうち、実ホストへ到達してよい唯一のRoleである。** 保護対象ホストへの非冪等操作は、着手前に計画をCoordinatorへ提示して承認を得る |
| Implementer / Reviewer | **実ホストへansibleを実行しない。状態を変えない確認も含む。** 必要と判断したら実行せず、理由を添えてCoordinatorへ返す |
| Auditor | 実ホストへ触れない |

<!-- EXEC-051 -->
**実ホストへ触れないRoleでも、次の3つは実行してよい** — `--syntax-check`等のローカル検証、decoy inventoryでの検証(成立条件は `docs/ai/core.md`「Ansible変更の共通ゲート」)、ansyのリポジトリ作業ツリーと`/tmp`に閉じた操作。

<!-- EXEC-052 -->
**Testerが使ってよい検証環境**。到達可否が環境ごとに違う。**足りないと判断したら、権限や経路を自分で広げずCoordinatorへ返す。**

| 環境 | 到達 | 用途 |
|---|---|---|
| decoy inventory | 直接使える(承認不要) | 実ホストへ触れずに実行経路を通す |
| **`ansy`のSemaphore** | **直接使える** | quoryとは別インスタンスで、**SSH鍵を持たずどのホストへも到達できずcloneもできない**。この無害さゆえに**APIの実挙動を本番へ触れずに確かめられる**。**鍵を再登録しない** — した瞬間にこの性質が失われる。素性と既知の落とし穴は `docs/ai/context/system/semaphore.md` |
| **`sandbox` VM** | **AIからは起動できない** | 自律復旧ラダーの検証用target。probeの窓の開閉もfailover段のテンプレート起動もquory上の操作であり、ansyは到達手段を持たない。quoryのOperatorにもこれを行う手段は無く、必要なら手段を足す開発案件とする(EXEC-053)。前提は `docs/ai/context/system/autonomous-recovery.md`「検証用target」 |

### 4.4 本番の管理作業の担い手

<!-- EXEC-053 -->
**Yoshinobuが担うのは判断と承認であり、定常の手作業を前提にしない。** 本番の管理上必要な作業(状態の確認、データの取得、実装済みのwrapperによる操作の起動)は、quoryのOperatorへ依頼する。Operatorが行えるのは`docs/ai/roles/operator.md`が定める実装済みの能力に限る。状態を変える操作の承認は EXEC-060 に従う。Operatorに手段が無い作業は、Yoshinobuの手作業で埋めず、手段を足す開発案件として扱う。Yoshinobu自身が手で作業するのはトラブル対応に限る。確認画面での承認は判断であり、ここでいう手作業に当たらない。

## 5. ライフサイクル・処理フロー

<!-- EXEC-060 -->
**人間の判断を求める入口を増やさない。** ansyでYoshinobuへ確認する実行操作は `git` の確定だけとする。判断を要しない確認が混ざるとゲートは薄まる。`git` の確定は会話上の明示承認を根拠とし、同じ判断への追加UI確認を必須にしない。**方針・採否・安全境界の変更をYoshinobuへ確認することは、ここでいう実行操作の入口に当たらない。**

**quory側の本番実行は、テンプレートのclassで扱いが分かれる**(ADR-020)。

- **SAFE / SEMI-SAFE**: quoryのOperatorが承認なしで起動・再実行・停止し、事後に監督者へ報告する。再実行は同じテンプレート・同じ変数での新しいタスクとして行い、承認なしの再実行は失敗1件につき1回までとする。それも失敗したら、監督者の返事を得て、もう1回だけ流してよい(EXEC-063)。その回も失敗したら流さず、Coordinatorが原因を調べる。原因を直したあとの起動は、新しい1件として扱う。臨時に流すと再起動しうるものは EXEC-064 に従う。
- **UN-SAFE**: Operatorが起動してよいのは、ADRで1つずつ足したもの(ADR-018のUbuntu月次apply、ADR-019のinitramfsの作り直しと再起動、ADR-021のSemaphoreの週次版上げと手動ロールバック、ADR-022のwrapper用トークンを作るジョブ、ADR-023のmonnieの監視製品の週次ジョブ・単製品の版上げと戻し・Prometheusの版上げと戻し)だけである。Operatorの確認画面でのYoshinobuの承認を根拠に、専用のwrapperで起動する(ADR-018 / 019は1台ずつ)。ADR-018 / 019のjobの停止も確認画面を通す。ADR-021 / 022 / 023のjobは停止しない。
- **scheduleでの起動**: カタログに載せたscheduleは、classを問わずSemaphoreが起動する。**UN-SAFEのテンプレートにscheduleを付けるのは、Yoshinobuが決めたときだけとする**(Proxmoxの週次パッチ、monnieの監視製品の週次更新 `ubuntu_vm_patch_policy.md` UV-096 / UV-097)。scheduleを足すときは、カタログのcommit / pushで行う。
- **カタログの反映**: `Semaphore templates setup`(reconcile)もSAFE / SEMI-SAFEと同じく、Operatorが承認なしで流す。承認はカタログのcommit / pushと、分類を決めるとき(EXEC-062)に済んでいる。
- **Operatorが扱わないもの**: Semaphoreのupgrade / rollback(ADR-021で足した週次版上げと手動ロールバックを除く)、Proxmoxのpatch apply / evacuate / restore、Recovery系のmanual layer、Prometheusのupdate / rollback(ADR-023で足したものを除く)、SANDBOX、scheduleの変更(Operatorが自分の判断でscheduleを書き換えること。承認済みのカタログを反映することは含まない)。これらと、ADRで足していないUN-SAFEは、YoshinobuがSemaphoreで押す。
- **Operatorはansibleを直接実行しない。** 起動はSemaphoreのテンプレート経由だけで行う。
- **Operatorが承認があっても行わないこと**: トークンや鍵を読むこと(トークンを使うのはwrapperだけである)と、ansibleの直接実行(上の項)。
- **sudoの扱い**:
  - **登録済みの調査コマンド**は、sudoが要るものも含めて確認なしで使ってよい。要るものは事前に登録しておくのを原則とする。登録済みとは、次の4つをいう。
    - 名前付きチェック(`homelab-investigate-<ホスト名>`)。sudoが要るものは、引数まで決めてsudoersに載せる
    - `homelab-semaphore-query`
    - SemaphoreのAPIを、`guest`のトークンで、GETと読む対象を固定したwrapperを通して読むもの。APIを直接たたくもの、読む先を引数で自由に選べるもの、トークンや鍵を返すものは当たらない
    - operator-runtimeの`vuln-check`
  - **上の4つに無いものは、確認画面が出なくても、登録していないコマンドとして扱う**(EXEC-066)。quoryの上で直接打つ`systemctl status`や`journalctl`も、これに当たる。
  - **登録していないsudo**は、見るだけのものも状態を変えるもの(VMの移動、HAの変更、サービスの再起動など)も、確認画面で毎回Yoshinobuの承認を得る。作業用コピーのコードを動かす決まったスクリプトは、下のoperator-runtimeの項による。
  - **くり返す更新**(パッチ、設定の変更など)は、ansibleにしてSemaphoreのテンプレートから流すのを原則とする。何をしたかがrepoに残り、同じ手順でやり直せるからである。テンプレートを作るのは開発案件で、classはEXEC-062で決める。
- **Operatorが毎回Yoshinobuの承認を得てから行うこと**:
  - UN-SAFEのジョブの起動(上のUN-SAFEの項)。
  - VMをバックアップから戻すこと。今のVMの中身を上書きし、元に戻せないからである。今のOperatorには手段が無い。足すときはADRで決め、上のUN-SAFEの項に加える。月次のrestore確認(`SAFE: Proxmox backup restore verify`)はSAFEなので、承認なしのままとする。
  - 自分の権限を広げる変更。Claude Codeの設定(`.claude/`の下と`.mcp.json`)、wrapperの許可リスト、wrapperそのものを変えることである。operator-runtimeの変更は、本番へ反映するときに承認を受ける(次の項)。
- **operator-runtimeは、動いているものとは別の作業用コピー(別のclone)で直す。** コピーの中の編集は確認を要さない。コピーの`.git`の中は除く。コピーでClaude Codeを起動しない。**コピーでのcommitも、コピー専用の決まった書き方なら確認を要さない。** この例外は作業用コピーでのcommitだけに限り、push、動いているoperator-runtimeでのcommit、ほかのリポジトリでのcommitとpushには及ばない。本番へは専用のスクリプトだけで反映する。差分の全体を本番を変えずに見せ、承認したcommitを早送りで取り込み、pushまでを1回の承認で行う(ADR-020)。
  - コピーのコードを実行するもの(試験を含む)は、専用のユーザーで、トークンにも鍵にもsudoにも通信にも届かない隔離した環境の中で動かす。隔離が効いていなければ動かさない。**決まったスクリプトに、commitの番号を1つだけ渡す形なら、確認画面を要さない。** それ以外の形で動かすことは認めない。
  - Claude Codeの設定(`.claude/`の下と`.mcp.json`)の変更は、ほかの変更と分けて反映し、別の確認画面で承認を受ける。
  - 反映用のスクリプトそのものの変更も、分けて別の確認画面で承認を受ける。本番での直接の`git merge` / `pull` / `checkout` / `reset` / `fetch` / `switch` / `restore` / `rebase`は、権限の規則で禁じる。
  - wrapperと許可リストの変更は、上の1回の承認に含め、差分を見せるとき先頭に挙げる。
  - 見るだけの操作(homelab-ansibleを読むこと、Slackの公開チャンネルの検索)は確認なしで許す。Slackは読み取りの道具で検索し、非公開チャンネルとDMの検索は確認画面を通す。
  - homelab-ansibleは、読み取りの道具のほか、`grep`や`git log`のような読むだけのコマンドで読んでもよい。ファイルを書くもの、別のコマンドを動かすもの、リポジトリの外を読むもの、暗号化した値を復号するものは、オプションで行う場合も含めて当たらない。
- **調査コマンドの登録を足すことは、上の「自分の権限を広げる変更」の例外とする。** 安全かどうかは監督者が判断し、足したものと理由を事後に報告する。安全の目安は3つで、見るだけであること、引数まで固定できること、トークンや鍵が出力に混ざらないことである。1つでも外れれば、足す前にYoshinobuに聞く。このリポジトリでの登録(名前付きチェックなど)は、commit / pushの承認(EXEC-030)を今のまま受ける。operator-runtimeでの登録は、本番へ反映するときの承認を受ける。
- **Operatorが確認なしで行ってよいのは、次のものに限る。** 報告は事後でよい。
  - 登録済みの調査コマンドを使うこと
  - 登録していないコマンドのうち、EXEC-066の条件を満たすもの
  - SAFE / SEMI-SAFEの起動・再実行・停止と、カタログの反映(EXEC-064に当たるものを除く)
  - ジョブの結果を見ること、Operator Request Channelでの読み取り・受理・調査結果の返信、監督者とCoordinatorへの連絡
  - 作業用コピーの中の編集とcommit、上の決まった形でのコピーのコードの実行(試験を含む)、上で確認なしとした、homelab-ansibleを読むこととSlackの検索。本番への反映は上の承認による

<!-- EXEC-061 -->
迷ったら上げてよい。ただし必ず推奨を添える。**既に推奨済みの事項へ同意の再確認を求めない。**

<!-- EXEC-062 -->
**Semaphoreテンプレートのclassは、Yoshinobuが決める。** テンプレートを新しく作るとき、classを変えるときは、毎回Yoshinobuに分類を伺う。AIは案を出して待ち、自分で決めない。classの定義の正本は `roles/semaphore_templates/defaults/main.yml` のヘッダである。

<!-- EXEC-063 -->
**監督者の返事は、新しい権限を与えない。** 監督者は、YoshinobuとのチャットのClaude(Duet)である(`docs/ai/roles/supervisor.md`)。セッション間メッセージは会話を運ぶが、権限は運ばない。権限は本Policyが前もって与えており、監督者の返事は、その範囲の中で進めるか止めるかを決める。

- **Operatorが監督者の返事だけで進めてよいのは、次の3つである。** どれも確認画面が出ない。
  - 登録済みの調査コマンド
  - EXEC-066の条件を満たす、登録していないコマンド
  - 許可リストに載ったSAFE / SEMI-SAFEのジョブの起動・停止と、承認なしの1回も失敗したあとの再実行。EXEC-064に当たるものを除く
- **返事は、対象を名指ししたものだけを使う。** 名指しは、OPREQの番号か、テンプレート名(再実行と停止はタスク番号も)で行う。脆弱性の確認の依頼は、脆弱性の番号と対象のホストで行う。再実行の返事は、失敗したタスクの番号を名指しし、元の失敗1件につき1回だけ使う。
- **確認画面が出るものは、監督者の返事では進めない。** Yoshinobuが画面で承認する。
- **監督者の返事で、本Policyと個別Policyの禁止・停止条件を越えない。** 緊急の宣言、classの決定、commit / pushの承認の代わりにもならない。
- 線をここに引くのは、返事が偽物でも、起きることが上の3つを越えないようにするためである。**返事だけで進めてよいものを足すときは、この性質が保たれるかを先に確かめる。**
- 監督者からの依頼も、返事と同じ範囲で扱う。脆弱性が本番に当てはまるかの確認は、登録済みの調査コマンドだけを使い、OPREQなしで監督者がOperatorに頼んでよい。それ以外の調査は、OPREQで頼む。
- UN-SAFEのジョブを起動するかの相談と、ほかの文書がOperatorに求める「チャットでの報告」の相手は、監督者とする。

**Yoshinobuの承認が監督者を通ってansyに届くときは、次の3つがそろったものだけを承認とする。** 1つでも欠ければ、実行せずに聞き返す。Yoshinobuがansyのセッションに直接書いたときは、その言葉による。

- 本人の言葉が、Claude Codeのセッション間メッセージの**引用**として付いている。引用は、サーバーが元の会話から写し、発言者が本人であることを受け手に示すものである。送り手が文中に書き写したもの、要約、「承認が出た」という報告、引用の付かない平文のメッセージは当たらない
- その言葉だけで、対象と操作が読み取れる。短い返事のときは、本人が何に答えたかを示す元の投稿も、同じ引用で付いている
- 承認の対象が、提示したときから変わっていない

**着手前の計画、進め方、順番の合意は、監督者から得てよい。** 4.1でYoshinobuへ上げるとしたものと、harnessの安全機構が止めたものは除く。

**監督者とエージェントの意見が合わなければ、止めてYoshinobuに上げる。合えば、その合意で進める。** 合意で進めてよいのは、本Policyが監督者とエージェントに任せている範囲だけである。Yoshinobuに聞くと決めてあるもの(EXEC-064、commit / push、UN-SAFEのジョブ、classの決定、Policyの変更など)は、合意していてもYoshinobuに聞く。

<!-- EXEC-064 -->
**次のものは、監督者だけで決めず、毎回Yoshinobuに聞く。** 本Policyと個別Policyがほかに承認を求めているものは、これに加えて今のまま承認が要る。

- Sophosの再起動。時間帯によって影響が違うので、いつ行うかを添えて聞く
- Proxmoxの設定変更。node、クラスタ、HA、storage、network、VMの定義を、その場で変えることを指す。commit済みの内容を配るSEMI-SAFEのジョブは、commitの承認とclassの決定で済んでいるので当たらない
- 臨時のフェイルオーバー
- 本番のホストとVMの再起動

**カタログに載せたscheduleでの実行は、これに当たらない。** schedule以外で流すと再起動しうるテンプレート(`ubuntu_nightly.yml` など)は、SEMI-SAFEでも、Yoshinobuが確認画面で承認したときだけOperatorが流す。監督者の返事や、伝えられた承認では流さない。**確認画面を通す手段が無い間は、Operatorは流さない。**この項は、EXEC-060のSAFE / SEMI-SAFEの扱いと EXEC-063 に優先する。

**VMのバックアップで戻せることを理由に進めてよいのは、VMの中の変更だけである。** quoryとProxmoxの各nodeは物理機なので当たらない。Sophosも、戻す間に家のネットが止まるので当たらない。

<!-- EXEC-065 -->
**緊急は、Yoshinobuだけが宣言し、Yoshinobuの「解除」で終わる。** AIは緊急にするかを聞いてよいが、自分では決めない。

- **ゆるむのは1つだけである。** 登録していない調査コマンドを、OPREQの番号が無くても打ってよい。番号が無いものは、sudoの要らない見るだけのものも、1つずつ確認画面でYoshinobuの承認を得る。**確認画面が出なければ打たない。** 番号があるものは、EXEC-066のままとする。
- **宣言が伝えられただけでは、何も実行しない。** 実行の根拠は、いつも確認画面の承認である。
- **変わらないこと**: トークンや鍵を読まない。UN-SAFEのジョブと登録していないsudoは確認画面を通す(EXEC-060)。Operatorが扱わないものは扱わない。出力をそのまま流さない。
- **残すもの**: 宣言と解除の時刻、打ったコマンド。解除のあと、OperatorがDEVREQでCoordinatorへ渡し、次に要るものは語彙かジョブにする。
- quoryへ外から届かないときは、AIはチャットで動けない。Yoshinobuがquoryに直接入る(EXEC-053のトラブル対応に当たる)。

<!-- EXEC-066 -->
**Operatorは、登録していない調査コマンドを、OPREQの番号が無ければ打たない。** 番号は、spoolから本文を読んで受理し、まだ回答していないものに限る。例外は緊急のとき(EXEC-065)だけである。

- **確認なしで打ってよいのは、次のすべてを満たすものである。** そのOPREQに答えるために要る。見るだけである。sudoが要らない。トークンや鍵が出力に混ざらない。危ないか、広すぎると感じたら、打つ前に監督者に相談する。
- **登録していないsudoは、番号があっても確認画面を通す**(EXEC-060)。
- 打ったコマンドは、OPREQへの返事に、数と目的を書く。月次の振り返りで数えるためである。
- **足りないときは、打たずに止まる。** 何が足りないかをDEVREQでCoordinatorへ出す。
- 新しいジョブや案件の下調べは、毎回違うコマンドになるので、ansibleのジョブにせず、この形で行う。機会が増えたら、やり方を見直す。
- **この項がかかるのは、本番を調べるコマンドである。** operator-runtimeの作業用コピーでの作業、専用のスクリプトとwrapper、homelab-ansibleを読むことと検索は、EXEC-060の各項に従う。登録済みのコマンドの範囲も、EXEC-060が定める。

## 6. 通知方針

<!-- EXEC-070 -->
**本Policy固有の通知は無い。** 承認は対話で行われ、Slack等の通知経路を使わない。playbookの通知方針は各業務Policyが定める。

## 7. 制約・禁止事項

<!-- EXEC-080 -->
<!-- EXEC-081 -->
**安全機構(permission classifier、`permissions.deny`、`autoMode`)がブロックしたときの扱いは `docs/ai/core.md`「安全機構がブロックしたとき」を正本とする。**

<!-- EXEC-082 -->
**実行identityを昇格しない。** `sudo --become-user` 等で別のidentityを引き受けない。到達できないと分かったら、権限の足りる経路を探さず止めてCoordinatorへ返す。「正しいidentityを使っただけで迂回ではない」という整理でこれを越えない。

<!-- EXEC-083 -->
**この機構を変更したときの確認手順も `docs/ai/core.md`「安全機構がブロックしたとき」を正本とする。**

## 8. 変更履歴

| 版 | 日付 | 内容 |
|---|---|---|
| v1.24 | 2026-12-31 | EXEC-060で、作業用コピーのコードの実行(試験を含む)を、決まったスクリプトにcommitの番号を1つだけ渡す形に限って確認画面を要さないとし、それ以外の形で動かすことは認めないとした(Yoshinobu決定、ADR-020改訂)。隔離の条件は変えていない。sudoの扱いと、確認なしで行ってよいものの一覧を合わせた。EXEC番号の新設・退番はない |
| v1.23 | 2026-12-30 | EXEC-060に、登録済みの調査コマンドの範囲を名指しし、それ以外は確認画面が出なくても登録外とすることを書いた。homelab-ansibleは、読み取りの道具に限らず、読むだけのコマンドで読んでもよいとした。EXEC-066の適用範囲の書き方を合わせた。EXEC-063に、監督者と意見が合わないときの扱いを加えた。EXEC番号の新設・退番はない(DEVREQ `req-20261230T211214+0900-4bd028b5115b9c76`) |
| v1.22 | 2026-12-30 | 監督者(YoshinobuとのチャットのClaude)の役割を `docs/ai/roles/supervisor.md` に新設したのに合わせ、EXEC-063(監督者の返事の効力と、本人の承認の届き方)、EXEC-064(毎回Yoshinobuに聞くもの)、EXEC-065(緊急)、EXEC-066(登録していない調査コマンドはOPREQの番号が無ければ打たない)を新設した。EXEC-060の「これ以外はOperatorに任せる」を、確認なしで行ってよいものの一覧に狭めた。承認なしの1回も失敗したあとの再実行は、監督者の返事でもう1回だけ流せるとした。EXEC-043に、障害の調査の主体はCoordinatorであることを書いた。EXEC-053の承認の書き方をEXEC-060に合わせた。退番はない。決定と案の区別は ADR-024 |
| v1.21 | 2026-12-29 | EXEC-060のoperator-runtimeの変え方を、使い始めた形に合わせた(Yoshinobu決定、ADR-020改訂)。作業用コピーでのcommitを、コピー専用の決まった書き方に限って確認を要さないとし、例外の範囲を作業用コピーでのcommitだけに限った。EXEC-030の`git commit` / `git push`行に、operator-runtimeのcommit / pushはOperatorが行い、確認を要さないのは作業用コピーでのcommitだけであることを書いた。試験は隔離した環境の中で動かすとし、quoryで確かめ終えたので「確かめるまで使わない」を外した。本番で禁じるgitの操作に`switch` / `restore` / `rebase`を足した。確認なしのSlackの検索を公開チャンネルに限り、非公開チャンネルとDMの検索は確認画面を通すとした。EXEC番号の新設・退番はない。 |
| v1.20 | 2026-12-29 | EXEC-060で、operator-runtimeの変え方を改めた。動いているものとは別の作業用コピーで直し、コピーの中の編集は確認を要さない。本番へは差分の全体を見せて1回の承認で取り込み、Claude Codeの設定と反映用のスクリプトの変更は分けて別に承認を受け、本番での直接のgitの取り込み・切り替え操作は権限の規則で禁じる。コピーのコード(試験を含む)の実行は確認を要し、トークン・鍵・sudoに届かない専用のユーザーで動かすとした。見るだけの検索は確認なしとした(Yoshinobu決定、ADR-020改訂)。EXEC番号の新設・退番はない。 |
| v1.19 | 2026-12-29 | EXEC-060に、Operatorが承認があっても行わないこと(トークンや鍵を読むこと、ansibleの直接実行)、sudoの扱い(登録済みの調査コマンドは確認なし、登録していないsudoは毎回承認、くり返す更新はansibleとSemaphoreで流すのが原則)、毎回承認を得てから行うこと(UN-SAFEのジョブの起動、VMをバックアップから戻すこと、自分の権限を広げる変更)を足した。調査コマンドの登録を足すことは権限を広げる変更の例外とし、安全の目安3つを満たすものは事後の報告でよいとした(Yoshinobu決定)。それ以外はOperatorに任せるとした。EXEC番号の新設・退番はない。 |
| v1.18 | 2026-12-28 | EXEC-060のUN-SAFEの例外へ、monnieの監視製品の週次ジョブ(手動実行)、単製品の版上げと戻し、Prometheusの版上げと戻しを足した(Yoshinobu決定、ADR-023)。Operatorが確認画面での承認のあとで専用wrapperから起動する。jobは停止しない。「Operatorが扱わないもの」のPrometheusのupdate / rollbackから、ADR-023で足したものを除いた。EXEC番号の新設・退番はない。 |
| v1.17 | 2026-12-28 | EXEC-060に「scheduleでの起動」を足した。カタログのscheduleはclassを問わずSemaphoreが起動し、UN-SAFEのテンプレートにscheduleを付けるのはYoshinobuが決めたときだけとした(Yoshinobu決定、monnieの監視製品の週次更新)。既にあったProxmoxの週次パッチの扱いを明文化したもので、Operatorが起動してよいものの範囲は変えていない。EXEC番号の新設・退番はない。 |
| v1.15 | 2026-12-27 | EXEC-060のUN-SAFEの例外へ、Semaphoreの週次版上げ(`Semaphore upgrade weekly`)と手動ロールバック(`Semaphore rollback`)を足した(Yoshinobu決定、ADR-021)。Operatorが確認画面での承認のあとで専用wrapperから起動する。jobを停止しないことは、Coordinatorの案をYoshinobuが文面の承認で決めた。「Operatorが扱わないもの」のSemaphoreのupgrade / rollbackから、この2つを除いた。任意の版を指定する手動の版上げは引き続き扱わない。EXEC番号の新設・退番はない。 |
| v1.16 | 2026-12-27 | EXEC-060のUN-SAFEの例外へ、Operatorのwrapper用トークンを作るジョブ(`Semaphore operator token`)を足した(Yoshinobu決定、ADR-022)。Operatorが確認画面での承認のあとで専用wrapperから起動する。最初の1回と、このジョブ自身のトークンが使えなくなったときは、YoshinobuがSemaphoreで押す。これはEXEC-053の例外で、Yoshinobuが決めた。jobを停止しないことは、Coordinatorの案をYoshinobuが文面の承認で決めた。EXEC番号の新設・退番はない。 |
| v1.14 | 2026-12-22 | ADR-020に合わせて改めた(Yoshinobu決定)。EXEC-060で、quory側の本番実行の扱いをテンプレートのclassで分けた。SAFE / SEMI-SAFEはOperatorが承認なしで起動・再実行・停止して事後に報告する。UN-SAFEはADR-018 / 019で足したものだけを、確認画面の承認のあとで起動する。`Semaphore templates setup`(reconcile)もOperatorが承認なしで流すとした。Operatorが扱わないものを列挙し、そのうちscheduleの変更は、Operatorが自分の判断でscheduleを書き換えることを指すとした。ansibleの直接実行を禁じた。EXEC-030の「到達手段が無いホスト」行の「Yoshinobu起動」を、EXEC-060への参照に改めた。EXEC-062を新設し、classはYoshinobuが決め、AIは案を出して待つと定めた。EXEC番号の退番はない。 |
| v1.13 | 2026-12-20 | EXEC-053を新設した(Yoshinobu決定)。Yoshinobuは判断と承認を担い、本番の管理上必要な作業はquoryのOperatorへ依頼する。Operatorに手段が無ければ手段を足す開発案件とし、Yoshinobuの手作業はトラブル対応に限る。あわせてEXEC-052の`sandbox`行の「Coordinator経由でYoshinobuへ回す」を、Operatorにも手段が無いため「手段を足す開発案件とする」へ改めた。 |
| v1.12 | 2026-12-13 | EXEC-060の例外へ、initramfsの作り直しと再起動(ADR-019)を足した(Yoshinobu決定)。Ubuntu月次applyと同じく、Operatorが確認画面での承認のあとで専用wrapperから1台ずつ起動する。ほかの本番実行の根拠は変えていない。EXEC番号の新設・退番はない。 |
| v1.11 | 2026-12-12 | EXEC-060へ、Ubuntu月次applyはquoryのOperatorの確認画面でのYoshinobuの承認を根拠にOperatorが起動してよい、という例外を足した(Yoshinobu決定、ADR-018、UV-095)。ほかの本番実行の根拠は変えていない。EXEC番号の新設・退番はない。 |
| v1.10 | 2026-10-05 | EXEC-003の `pve1` 行から「平日停止のため到達せず判定できていない」を除き、「毎年夏季については平日、pve1を停止する運用を行う場合があります。」へ改めた(Yoshinobu指示)。平日停止は夏季だけの運用であり、常に停止している前提の記述になっていた。判定(未確認)とEXEC番号は変えていない。 |
| v1.9 | 2026-09-23 | 冒頭で強制機構の所在を持つ文書として挙げていた「各入口(`CLAUDE.md` / `AGENTS.md`)」を、入口 `AGENTS.md` の1本へ改め、EXEC-012の「各入口が名指しする権限設定」も「`AGENTS.md` が製品ごとに名指しする権限設定」へ揃えた(Yoshinobu決定)。Claude Codeが `AGENTS.md` を直接読むようになったため `CLAUDE.md` を廃止し、製品ごとの強制機構の所在は `AGENTS.md` が製品別に並べる形にした。v1.7の記述は当時の事実として残す。EXEC番号の新設・退番はない。 |
| v1.8 | 2026-09-08 | EXEC-030の`git commit` / `git push`について、**stage内容とcommitメッセージ案の提示後に得た会話上の明示承認を実行権限とし、CLIの追加承認UIを権限の根拠にしない**形へ明確化した(Yoshinobu決定)。agmsg monitorと共有するCodex threadではheadless bridgeがapp-serverの承認要求を先に拒否し、スマホへUIが届かないことをCodex CLI 0.153.2 / 0.153.4の両方で確認したためである。commitとpushを1承認単位とすること、事前提示、subagent禁止は変更しない。EXEC-060も同じ判断への追加UI確認を要求しない表現へ揃えた。EXEC番号の新設・退番はない。 |
| v1.7 | 2026-09-06 | 本書が名指ししていた `.claude/settings.json` を、EXEC-001前文・EXEC-012・EXEC-083の3箇所から外し、**実行中のプラットフォームの権限設定**を指す形へ改めた。本リポジトリは特定ベンダーのAIを前提にしないため、強制機構を1製品の1ファイルへ固定していると、Coordinatorが別のCLIで動いた瞬間に本書の記述が事実と食い違う。どのファイルが強制機構かは各入口(`CLAUDE.md` / `AGENTS.md`)が持ち、本書はそこを指すだけとした。EXEC番号の新設・退番はない。 |
| v1.6 | 2026-09-05 | EXEC-030の`git commit` / `git push`行を、**commitとpushを1つの承認単位とする**既定へ改めた(Yoshinobu決定)。従来は2回に分けて承認を取っており、EXEC-060「打鍵を伴う承認の入口を増やさない」と実務が食い違っていた。commitで止めるのは明示があるときか大規模変更のときだけとする。承認前にstage内容とメッセージ案を提示する義務、subagentが行わない禁止はいずれも変更なし。EXEC番号の新設・退番はない。 |
| v1.5 | 2026-09-01 | EXEC-003の`monnie`行へ、読み取り専用チェックの一覧が載るカタログ`docs/ai/reviews/dev_prod_boundary/2026-08-03_008_phase3_check_catalog.md`へのポインタを追加した(Loki横断ログ調査は§9であることも添えた)。従来の行は「`monnie-investigate`が今も通る」とだけ書き、何ができるかへの導線が無かった(`docs/ai/reviews/loki_investigate_vocabulary/2026-09-01_001_requirement.md` AC8)。ポインタは`§9`単体ではなくカタログ全体を指す形にした — `§9`だけを名指すとLoki語彙の節にしか着地せず、`monnie-investigate`の大半のチェックが載る§2/§6/§7へ辿れなくなるため(2026-09-01レビュー指摘)。EXEC番号の新設・退番はない。 |
| v1.4 | 2026-08-25 | 冒頭の読み手を「全Roleが起動時に読む」から「開発工程のRole(Auditorを除く)が起動時に読む」へ改め、絞り込みの根拠として`docs/ai/role-context-matrix.md`と`docs/ai/roles/operator.md`「この文書の位置づけ」を指した(Auditorは技術Contextを読まない設計、Operatorは本リポジトリを読まない設計であり、両者を含めた「全Role」は成立していなかった)。EXEC-030の`git commit`/`git push`行へ「subagentは承認の有無にかかわらず行わない」を追加した(従来この禁止はcore.md「Gitの扱い」節だけが持っており、core.md側は本行への1行ポインタへ統合した)。EXEC-080/081の本文をcore.md「安全機構がブロックしたとき」への1行ポインタへ、EXEC-083の本文を同節への1行ポインタへ改めた(いずれもcore.mdの言い直しで領域適用を加えていなかった)。EXEC-082は領域固有のため本文のまま残した。EXEC番号の新設・退番はない。 |
| v1.3 | 2026-08-25 | EXEC-005へ「quory側に登録された鍵をansyと同じ判断で消してはならない」を追加した。従来この禁止は`docs/ai/context/system/semaphore.md`だけが持っており、安全境界に触れる規範はContextを正本にせずPolicyへ置く整理に合わせて正本を本書へ移した。EXEC番号の新設・退番はない。 |
| v1.2 | 2026-08-25 | EXEC-010の「それ以外」行から`monnie`を除去した（v1.1で「到達手段が無い」行へ`monnie`を加えた際の除去漏れ。同一ホストが両区分に同時に載り承認要否が一意に決まらない状態だった）。 |
| v1.1 | 2026-08-19 | **`id_ann` を ansy から削除**し、`sandbox` 専用の `id_sandbox` へ分けた。EXEC-003 に `monnie` の行を足し、**「相手側で1行足せば復活する」経路が消えた**ことを書いた。EXEC-005 を過渡期の記述から実施済みの内容へ差し替え、EXEC-010 の「到達手段が無い」へ `monnie` を加えた |
| v1.0 | 2026-08-18 | 新設。`docs/ai/roles/coordinator.md`「実ホストへの非冪等操作の承認」、`docs/ai/core.md`、`docs/ai/roles/tester.md`「使ってよい検証環境」、`implementer.md` / `reviewer.md` の禁止節に分散していた実行境界を1本へ集約した。**分散していたのは単一の問いの答えであり、6箇所のうち2箇所が実際にドリフトしていた。** 移設した規範に追加・削除は無い。**EXEC-020 だけが新規である** — `# tester-gate:` 分類と本書が直交することは、分散していた間はどの文書も書いていなかった |
