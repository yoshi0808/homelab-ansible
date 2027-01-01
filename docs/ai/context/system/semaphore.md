# System Context: Semaphore

## 領域の役割

SemaphoreはAnsible playbookをGUIから手動またはschedule実行し、jobの成否と標準出力を運用者へ提示する入口である。`semaphore_servers` groupには`ansy`と`quory`が含まれるが、`ansy`は開発側、`quory`は確定済みコードを使う本番実行側である。

## ノードの役割

- `ansy` (`ansy.internal`): 開発・レビュー・検証環境であり、開発側Semaphoreの対象でもある。
- `quory` (`quory.internal`): `control_nodes`に属する本番Ansible実行基盤であり、本番Semaphoreとschedule実行の制御点である。
- `pve1` / `pve2`、`authy`、`monnie`: Semaphoreから起動されるhealthcheck、patch dry-run、証明書更新等の管理対象。

`ansy`と`quory`の両方にSemaphoreがあっても、同一jobを同時実行する構成や自動フェイルオーバーを意味しない。開発系と本番系の境界を保つ。

## 依存関係

- Semaphore jobは、Gitから取得したplaybook、inventory、role、実行環境の名前解決、必要なsecret、対象ホストへの到達性に依存する。**UI上の inventory / repository / environment オブジェクトと、登録済みの key・user の現在状態はGitだけでは完結しない。**
- **template と schedule の正本は `roles/semaphore_templates/defaults/main.yml` のカタログにある**(template=2026-08-04、schedule=2026-08-10 の `semaphore_schedules_as_code` 案件)。templateの同定は各templateの `description` に書いたマーカー、scheduleの同定は schedule 自身の name で行う。実物の一覧は `semaphore-query template-list` で読める(下記)。**「いつ押されるか」は `semaphore_schedules_catalog` が持ち、実行パラメータ(`task_params`)も同じエントリが持つ。**
- 日次reconcileは毎日04:00 JSTにtemplateとscheduleを同期する。既存scheduleの`active`はcanonical接続先で現状値を保持し、非canonical接続先では常に`false`へ倒す。新規scheduleもcanonical接続先ではカタログ値、非canonical接続先では`false`で作る。最新成功印は`<semaphore_templates_report_dir>/reconcile/latest-success.json`であり、資源別`latest.json`は生存確認の正本ではない。
- **カタログが管理しないもの** — inventory / repository / environment のオブジェクト定義そのもの(カタログはこれらを名前で参照するだけ)、users、access key の実体、task の実行履歴。**これらは `semaphore.db` の中にしか無い。**
- 定期実行の窓はSemaphoreの外にも広がっており、管理元が別々で、横断して見えるのはYoshinobuが維持する「バッチ処理工程管理表」だけである(このリポジトリの外にあり、所在はCoordinatorが持つ。公開リポジトリのためここへは書かない)。**時刻・scheduleを決める・変えるときの義務は `roles/semaphore_templates/defaults/main.yml` の `semaphore_schedules_catalog` ヘッダコメントが正本である。**
- `roles/systemd_timers/defaults/main.yml`では、RADIUS・Proxmox・monitoringのhealthcheck、Proxmox patch dry-run等がSemaphore UI scheduleへ移行済みとしてコメント化されている。ただし、UI上で現在有効かどうかと正確な時刻はSemaphore UIで確認する。
- `proxmox_healthcheck`と`proxmox_hw_check`は、複数ホストの結果、次の対応、warnings/criticals、確認項目を1行のSemaphore summaryとして標準出力へ出す。job表示は概要、実行コントローラ上のJSON reportは詳細として使い分ける。
- `cert_renew.yml`は`quory`から実行するSemaphore向けの変更系playbookで、`ansy`のSemaphore、Proxmox UI、`monnie`のGrafanaへ証明書を配布し、必要なserviceをrestartする。CAの秘密情報は一時領域にだけ展開し、cleanupを行う設計である。
- `quory`自身のSemaphore証明書更新は、SemaphoreをrestartするためSemaphore jobから実行せず、`cert_renew_quory.yml`をsystemd timerから実行する。制御平面自身を自分で停止させないための分離である。

## ansy の Semaphore(検証用インスタンス、2026-08-04)

**ansy にも Semaphore が動いており、quory とは別インスタンスである。** 素性は**quory のバックアップからの復元**で、quory が VM でないため Semaphore のバックアップが必要になり、その復元手順を ansy で検証した経緯による(Yoshinobu 談、2026-08-04)。そのため project 名・inventory 名・repository 名は quory と同じだが、**id は両インスタンスで異なり、変わったことがある**。**id を固定値として扱わず、都度実測する**(`semaphore-query template-list` 等)。過去の実測値をこの行へ書き足さない。

- 接続は `https://ansy.internal:3000`。**HTTPS である**(httpで叩くと400が返る)。証明書は `homelab_cert_renew` が配っている。
- **2026-08-04 に SSH 鍵を2本(サーバ群向け / github)削除した。** 残るのは `type=none` の1本のみで、inventory と repository はそれを指す。**したがってこのインスタンスは、どのホストへも到達できず、リポジトリを clone することもできない。**
- **EXEC-052の「ansyからホストへ到達できない」という根拠から、「Semaphore scheduleが発火しない」とは導けない。** schedulerは鍵の有無と独立してscheduleを起動し、taskは実行開始後にSSH接続で失敗しうる。2026-09-16にはactiveなansy scheduleが実際に発火し、ホストへ到達しないまま本番Slackへ通知したIncidentがある。ansyのscheduleを試験でactiveのまま残さない。
- この「鍵が無いことによる無害さ」は、**API の実挙動を本番へ触れずに確かめられる**という価値を持つ。実際、2026-08-04 に id の固定値・`arguments` の型・API と DB スキーマの差という3つの誤った前提が、本番へ入る前にここで判明した。
- 鍵を再登録しない義務の正本は `docs/ai/policies/execution_boundary_policy.md`(EXEC-052)。

quory 側の鍵を、ansy と同じ判断で消してはならない義務の正本は `docs/ai/policies/execution_boundary_policy.md`(EXEC-005)。Semaphore は inventory の `ssh_key_id` を通じて ansible へSSH鍵を渡すため、quory 側の鍵は本番の認証経路そのものでありうる。ansy で消して無害だったのは、ansy が本番ジョブを走らせないからにすぎない。

## ジョブ結果の読み取り(2026-08-19、SQLite直読みからAPI経由へ移行)

**Semaphoreのジョブ結果はREST API(`GET /project/{id}/tasks` 等)で読む。** AIが読む経路は名前付き操作 `homelab-semaphore-query`(`recovery_exec` が配備)に限る。quoryのOperatorに認める範囲は `docs/ai/policies/execution_boundary_policy.md` EXEC-060 が定める。**project role `guest`(読み取り専用)のトークンを使い、admin権限は持ち込まない。** project idは名前(`homelab-ansible`)で解決し固定値を持たない。トークンファイルは `/etc/homelab-recovery/semaphore-query-token`(root所有、named-user POSIX ACL read — Semaphoreが再作成するファイルではないため通常のACLで足りる)。設計の正本は `docs/ai/reviews/semaphore_query_api/2026-08-19_001_requirement.md`。

**このtokenを直接読む識別子は4つ**(2026-08-19、R13): `recovery-exec` / `incident-inspect` / `dev-investigate`(R9)に加え、`incident_investigate_run_user`(`yoshi`。旧設計ではsemaphore.dbの所有者として直接読めていたが、token file方式では明示ACLが要る——R13で追加)。**ただしincident-inspect自身のCodexセッションはこのtokenを実際には使わない**(R14)。incident-inspectのsandbox(`--sandbox read-only`)は外向き通信を塞ぐため、`homelab-semaphore-query`をこのセッションの中から呼んでも必ず失敗する(2026-08-19実測)。Semaphoreの情報はyoshi(`roles/incident_investigate`)がsandboxの外で先読みし、incident-inspect専用のcontext directoryへジョブ番号入りのファイル名(`semaphore-context-<job-id>.txt`)で渡す——workspaceとは別のディレクトリで、AGENTS.md(LLMが従う指示書)と同居させない設計にしている(独立レビューround2 High #1/#2/#3を参照、`docs/ai/reviews/semaphore_query_api/2026-08-19_002_implement.md`)。

- **時刻はAPIが返すRFC3339をそのまま出力する。** SQLite直読み時代の保存形式(`YYYY-MM-DD HH:MM:SS.nnnnnnnnn +0000 UTC`、Goの `time.Time.String()`)は、下記の移行後はもう出力されない。
- `status` の語彙は `success` / `error` / `stopped`(終端3値)、それ以外は実行中側とみなす。
- **`task-hosts` / `task-errors` はAPIに構造化エンドポイントが無い**(`GET /project/{id}/tasks/{task_id}/hosts` と `.../errors` はいずれも404、2.19で追加された `/stages` もstage単位でホスト内訳を持たない)。ジョブ出力テキスト(`task-output` と同じ取得元)からの導出になっている — `task-hosts` は `PLAY RECAP` 行以降、`task-errors` は `fatal:` で始まる行。出力にはANSI SGRエスケープが埋め込まれるため、導出前に除去する。`PLAY RECAP` が見つからない場合は0件の正常終了ではなく非ゼロ終了とする(完了したjobの出力には必ずPLAY RECAPがあるはずなので、無い場合は取得・整形側の異常とみなす)。
- **`template-list <n>`は、テンプレート1件ごとに自己記述的なJSON1行を返す**(2026-08-19、旧: `project__template` の CREATE TABLE文+行dumpの2文形式から変更。APIの応答が既にフィールド名付きJSONであるため、列名を推測しない目的はより直接に満たせる)。
- **2.19.8 で `semaphore.db` の直読みが壊れたことが、この移行の理由である**(2026-08-19、quory / ansy とも実測)。2.19.8 は SQLite を **WAL モード**で開き(上げる前は `journal_mode=delete`)、`semaphore.db-shm` / `semaphore.db-wal` が現れる。**この2ファイルに ACL は付かず、WAL では読み手も `-shm` を読み書きできる必要がある**ため、`semaphore.db` に `r--` を持つだけの `recovery-exec` / `incident-inspect` / `dev-investigate` は `unable to open database file (14)` になっていた。**ファイル個別に ACL を足しても直らない** — 停止中に `journal_mode=delete` へ戻しても、起動時に必ず WAL へ戻され `-shm` / `-wal` が ACL なしで作り直される。**そもそも SQLite の直読みは Semaphore がサポートする接し方ではない**(公開された口は API であり、ストレージの内部形式は上流が自由に変えてよい)。当時の実測は `docs/ai/reviews/semaphore_upgrade/2026-08-18_003_result.md`。
- ansy / quory ともSemaphoreのバージョンとサービス実行ユーザーは一致させる(現在値は`semaphore version`で都度確認する。版を揃えた案件の記録: `docs/ai/reviews/semaphore_upgrade/`)。スキーマ調査は開発側(ansy)で先に行い、本番の読み取りを最小化する。**両者の版が揃っていることがこの前提を支えているので、片方だけ上げた状態を作ったら、その間は ansy のスキーマを quory のものとして読まない。**

## OperatorがUbuntu月次applyを起動するトークン(2026-12-12)

**quoryのOperatorは、Ubuntu月次applyを1台分だけ起動するwrapperからjobを起動する**(ADR-018、`ubuntu_vm_patch_policy.md` UV-095)。Operatorが起動できるほかのjobは、下の節(ADR-019〜023、025)にある。wrapperと手順の正本はquory側のoperator-runtimeにある。

- トークンは専用のSemaphoreユーザー `semaphore-ubuntu-apply` のもので、project `homelab-ansible` でのroleは `task_runner`(jobを起動できる最小のrole)。読み取り用のguestトークン(上の節、Operatorの`~/.semaphore/api`)とは別に発行し、別に失効できる。
- **Semaphoreのroleはテンプレート単位に絞れない。** 起動できる範囲を1テンプレート・1台に絞っているのはwrapperであり、トークンそのものはproject内の任意のテンプレートを起動できる。トークンをほかの用途へ流用しない。
- 発行の手順は `docs/ai/reviews/semaphore_query_api/2026-08-19_006_deploy_procedure.md` の1-1〜1-3と同じ形で、roleだけが `task_runner` になる。

## Operatorがinitramfsの作り直しと再起動を起動するトークン(2026-12-13)

ADR-019。wrapper `bin/semaphore-initramfs-reboot`(operator-runtime)がテンプレート `UN-SAFE: Initramfs rebuild reboot` を1台分だけ起動する。トークンは専用ユーザーの `task_runner` のもので、`~/.semaphore/initramfs-reboot-token` に置き、上の2つのトークンとは別に発行・失効する。roleがテンプレート単位に絞れないこと、ほかの用途へ流用しないことは上の節と同じ。

## OperatorがSemaphoreの週次版上げと手動ロールバックを起動するトークン(2026-12-27)

ADR-021。operator-runtimeの専用wrapperが、テンプレート `UN-SAFE: Semaphore upgrade weekly` と `UN-SAFE: Semaphore rollback (rollback)` だけを、決まった値で起動する。トークンは専用ユーザーの `task_runner` のもので、ほかのwrapper用のトークンとも、guestトークンとも別に発行・失効する。roleがテンプレート単位に絞れないこと、ほかの用途へ流用しないことは上の節と同じ。

週次版上げが毎回作って消す試験用のトークン(専用ユーザー `semaphore-upgrade-smoke`、TTL 1h)は、これとは別物である。

## Operatorのwrapper用トークンを作るジョブ(2026-12-27)

ADR-022。テンプレート `UN-SAFE: Semaphore operator token`(`playbooks/semaphore_operator_token.yml`)が、wrapper用の専用ユーザー(`task_runner`)とトークンを作り、作り直し、失効させる。種類の表(ユーザー名と置き場)はroleのdefaultsが持つ。今の種類は、ADR-021のwrapperが使う `semaphore-upgrade`、このジョブのwrapperが使う `operator-token`、ADR-023のwrapperが使う `monitoring-update`、ADR-025の共通のwrapperが使う `confirm-run` の4つで、置き場はOperatorのユーザーの `~/.semaphore/` である。

- 作るのはSemaphore CLI(`users token create`)で、admin用トークン(reconcileのもの)はユーザーとroleの確認と失効にだけ使う。
- 失効は専用ユーザーの削除で行う。ユーザーを消すと、そのユーザーのトークンも効かなくなる(2026-12-27、ansyで確認)。
- 最初の1回はYoshinobuがSemaphoreで押す。2回目からは、承認のあとでOperatorがwrapperで起動する。`operator-token` が使えなくなったときも、Yoshinobuが押す。
- 作るトークンは、どれもproject内の任意のテンプレートを起動できる(roleがテンプレート単位に絞れないことは上の節と同じ)。種類ごとに1つのwrapperだけが使い、ほかの用途へ流用しない。

## Operatorがmonnieの監視製品の版上げと週次ジョブを起動するトークン(2026-12-28)

ADR-023。operator-runtimeの専用wrapperが、週次ジョブ、単製品の版上げと戻し、Prometheusの版上げと戻しの5つのテンプレートだけを、決まった値で起動する。トークンは専用ユーザーの `task_runner` のもので、ADR-022のジョブで、種類 `monitoring-update` として発行する。トークンはほかのwrapper用のトークンとも、guestトークンとも別に失効する。roleがテンプレート単位に絞れないこと、ほかの用途へ流用しないことは上の節と同じ。

## OperatorがほかのUN-SAFEを起動する共通のwrapperとトークン(2027-01-01、まだ無い)

ADR-025。上の節のwrapperが扱わないUN-SAFEとSANDBOXは、共通のwrapper 1つで、毎回確認画面を通して起動する。許可リストの正本はoperator-runtimeにある。許可リストの項目と要件は `docs/ai/reviews/operator_unsafe_run/2027-01-01_002_wrapper_requirements.md`。

- トークンは、共通のwrapper用に1つ持つ。専用ユーザーの `task_runner` のもので、ADR-022のジョブで、種類 `confirm-run` として発行する。上の節の専用wrapperのトークンとも、確認画面を通さないwrapper(下の節)のトークンとも分ける。
- **失効の単位が大きくなる。** このトークンを失効させると、共通のwrapperで流すものがすべて起動できなくなる。漏れたときに起動できる範囲は、上の節のトークンと変わらない。

## OperatorがSAFE / SEMI-SAFEのテンプレートを起動・再実行・停止するトークン(2026-12-22)

ADR-020。operator-runtimeのwrapper `semaphore-run` / `semaphore-rerun` / `semaphore-stop` が、許可リストに載ったテンプレートだけを扱う。許可リストの正本はoperator-runtimeにある。schedule以外で流すと再起動しうるもの(`ubuntu_nightly.yml` など)は、別のwrapper `semaphore-confirm-run` が、毎回確認画面を通して起動する(EXEC-064)。下のトークンと許可リストの説明は、前の3つのwrapperについてのものである。`semaphore-confirm-run` の分はoperator-runtimeを見る。

- トークンは専用のSemaphoreユーザーの `task_runner` のもので、guestトークンとも、上の2つ(Ubuntu月次apply / initramfs)のトークンとも別に発行し、別に失効できる。Operatorはトークンを読めない。
- **このトークンもテンプレート単位に絞れない。** 漏れると、UN-SAFEやOperatorが扱わないテンプレートも起動できる。範囲を絞っているのはwrapperの許可リストである。ほかの用途へ流用しないことは上の節と同じ。
- **再実行は、同じテンプレート・同じ変数での新しいタスクとして起動する。** 過去のタスクのrelaunchは古いcommitを固定する(`docs/ai/context/operations/code-delivery-to-production.md` §3.1)。

## UIは新しいテンプレートを即座に表示しない(2026-08-05 Yoshinobu実測)

**APIで作成したテンプレートは、一度ログアウトするまでUIの一覧に現れない。** 作成自体は成功しており、DBにもAPIにも入っている。

**症状の出方が紛らわしい。** reconcileを流した本人が「ボタンが出ない」と見るため、ジョブの失敗・カタログの記述ミス・reconcileが走っていないこと、のいずれかを疑って実行ログ側を探しに行くことになる。実際には表示だけの問題である。

**確かめ方**: `ssh quory-investigate "semaphore-query template-list <n>"` で実物を見る。ここに在ればUIの表示の問題で、無ければ本当に作られていない。**UIの見た目を、作成されたかどうかの判断に使わない。**

## インストールと版上げ(2026-08-10 ansy 実測)

**apt リポジトリは存在しない。`apt upgrade` では上がらない。** 導入は GitHub Releases の `.deb` を `apt install ./semaphore_X.Y.Z_linux_amd64.deb` で入れた形で、apt から見た供給元は `/var/lib/dpkg/status` だけである(`apt-cache policy semaphore`)。`/etc/apt/sources.list.d/` に semaphore の source は無い。上流も apt リポジトリを提供しておらず、公式の Upgrading 手順自体が「Releases から `.deb` を落として `dpkg -i`」である。**新版の検知は `roles/semaphore_update_check/` が GitHub Releases API で行う**(毎月10日、`SAFE: Semaphore update check monthly`)。**版を指定する手動の適用は `playbooks/semaphore_upgrade.yml` が行い、schedule には載せない。週次版上げ(ADR-021、`playbooks/semaphore_upgrade_weekly.yml`)は、`semaphore_schedules_catalog` のscheduleで毎週土曜13:00 JSTに動き、quoryまで進む**(手順の正本はこの playbook と `roles/semaphore_upgrade/` であり、`docs/ai/reviews/semaphore_upgrade/2026-08-18_002_manual_procedure.md` は自動化が使えないときの退避路として残す)。

**この `.deb` が持つファイルは `/usr/bin/semaphore` の1つだけで、maintainer script を持たない**(`/var/lib/dpkg/info/semaphore.list`、postinst / prerm ともに存在しない)。したがって:

- **`apt install` は `needrestart` 経由でサービスを再起動する**(2026-08-18 ansy 実測)。`.deb` 自身は maintainer script を持たないが、Ubuntu の apt hook である `needrestart` が `systemctl restart semaphore.service` を打つため、**install した瞬間にマイグレーションまで走る**。**`NEEDRESTART_MODE=l` を付けると抑止でき**(同日、同じ `.deb` の `--reinstall` で MainPID が変わらないことを確認)、install と restart を分離できる。**版上げの playbook は、この抑止を明示しない限り install と restart を分けられない。**
- `/etc/systemd/system/semaphore.service` と `/etc/semaphore/config.json` は **dpkg の管理外**(`dpkg -S` が一致なし)。パッケージを入れ替えても unit と config は変化しない。
- unit は `KillMode=control-group` なので、restart で死ぬのは `semaphore.service` の cgroup だけである。**別セッションから手で流している `ansible-playbook` は巻き添えにならない。** 巻き添えになるのは Semaphore job として流したときに限る。**そして `setsid` / `nohup` による切り離しでは逃げられない**(2026-08-18 実測) — cgroup の所属は fork で継承されるため、非同期化しても同じ cgroup に留まり一緒に殺される。**逃げる唯一の方法は `systemd-run` で PID1 に別 unit を作らせることである。** 実績は `roles/ubuntu_vm_full_upgrade/tasks/reboot_quory.yml`(quory が自分を reboot する同型の問題)。

**不可逆なのはプロセスではなく DB である。** dialect は `sqlite`、実体は `/var/lib/semaphore/semaphore.db`。`semaphore server` は起動時にマイグレーションを実行するため、restart した時点でスキーマが上がる。バイナリを戻しても旧版が動く保証は無い。**退避すべきはバイナリではなく `semaphore.db`。** なお `semaphore migrate` サブコマンドが独立に存在するので、マイグレーションを `server` の起動任せにせず明示のタスクへ切り出せる。

版の読み取りは `semaphore version` で、出力は `2.19.8-3449a04-1786894505` の形(`X.Y.Z` の後に commit hash とビルド番号が付く)。

**ansy / quory とも community 版 2.20.23 である**(両ホストとも 2026-12-05。ビルドは `2.20.23-1d78fef-1794296285`。案件記録 `docs/ai/reviews/semaphore_upgrade_2_20/`)。**2.20 系は DB の migration で権限モデル(`role` テーブル)を作り直しており、2.20 から 2.19 系へのロールバックは、DB 本体と一緒に `-wal` / `-shm` を退避時点へ揃えないと旧 binary が起動しない**(`roles/semaphore_upgrade/` が対処済み)。2026-08-18〜19 に**両ホスト・両版**(2.18.4 / 2.19.8)で `/usr/bin/semaphore` の sha256 を upstream の `.deb` から展開したバイナリと照合して確定した。**`.deb` は2種類公開されており(`semaphore_` と `semaphore_community_`)、取り違えると版と一緒にエディションまで入れ替わる。** **版上げのたびに、入れる前(現行バイナリ)と入れた後の両方で照合する**(`roles/semaphore_upgrade/` が自動で行う)。期待値はここへ書かない — 版ごとに変わるため、upstream の該当リリースの `.deb` を展開して都度求める。

**ロールバックは Semaphore 自身のジョブ台帳を巻き戻す。** `semaphore.db` を書き戻す以上、**退避時点より後のジョブ記録は失われ、退避時に走行中だった行が `running` として復活する**(2026-09-06 実測。#992 / #993 が消え、別の回では手で止めた #986 が `running` へ戻った)。**復活した行は次の版上げを preflight で止める。** UI で `stopped` にしてから再実行する。この説明は `roles/semaphore_upgrade/` の通知と preflight の `fail_msg` が実行時に出す。**ansy はジョブを実行しないため、この性質は quory でしか現れない。**

**quory の unit は `unit-cat semaphore.service` で読める**(2026-09-05 実測。`journal-unit` / `unit-cat` の enum に `semaphore.service` が入っている)。**ansy と内容が同一である** — `User=yoshi` / `Group=yoshi`、`Restart=always`、`RestartSec=10s`、`ConditionPathExists` 2件、`KillMode` の明示は無く systemd 既定の `control-group` が効く。**config の中身は今も測っていない。**

**`ConditionPathExists=/usr/bin/semaphore` があるため、バイナリが壊れていると condition 不成立で「起動しないまま成功」する。** `systemctl start` の rc を健全の根拠にしない。**`Restart=always` / `RestartSec=10s` があるため、1回の `is-active` も根拠にならない。**

**ロールバックはバイナリを直接書き戻すため、直後は `dpkg -V semaphore` が checksum 不一致を示す。破損ではない。** 次の版上げが pin 済み package を `--reinstall` した時点で解消する。

## 可用性

- 本番Semaphoreの停止は、新しいGUI・schedule jobの起動と結果閲覧に影響する。すでに稼働中の管理対象serviceの可用性と、制御平面の可用性は分けて判断する。
- `quory`はProxmoxクラスタ外の制御点として、rolling patch中も到達可能であることが重要である。
- Semaphoreはjobをsuccess/failで表現するため、意図的なskipやWARNINGの意味が潰れないよう、playbook側のsummary・通知・終了状態を併せて読む。
- `ansy`と`quory`は役割分離であり、片方の障害時にもう片方が同じscheduleを自動継続することはコードから確認できない。
- UI設定はリポジトリ外で変化し得る。scheduleが存在するという過去記録だけで、現在も実行されていると判断しない。

## 安全上の注意

- Semaphore UIからの起動も本番操作である。job templateに`--check`や安全用extra variablesがあるという推測だけで変更系playbookを実行しない。playbook先頭の`tester-gate`と実際のtemplate設定を確認する。
- `cert_renew.yml`は`check-mode-native`であり、`--check`では更新要否とCA鍵の確認だけを行い、鍵生成・配布・再起動は行わない。`cert_renew_quory.yml`は`risk-accepted`であり、`--check`では各変更playのpre_tasksで停止する。通常のdry-runと同一視しない。
- Semaphoreのtemplate、schedule、secret、UI設定を変更する作業はリポジトリ編集とは別の外部状態変更であり、人間の明示依頼なしに行わない。例外は、commit / push済みのカタログをquoryのOperatorが`Semaphore templates setup`で反映することだけである(ADR-020)。
- private key、password、token、secret変数の値をjob log、Context、レビュー文書へ転載しない。
- IPアドレス、VLAN ID、VM IDを記載せず、inventory名またはFQDNで表す。

想定読者Role: Coordinator=実行経路とGit外状態を詳細確認(2026-07-29、Tech Lead廃止に伴い統合)、Implementer/Reviewer/Tester=Semaphore経由案件時に詳細確認、その他=概要のみ。
