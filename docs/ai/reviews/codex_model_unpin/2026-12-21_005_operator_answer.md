# Operatorの回答(OPRES、2026-12-21)

依頼: OPREQ `req-20261221T102513+0900-fa9399bb36b4ae93`(Coordinator)。回答: OPRES `req-20261221T103008+0900-43989ed68aae7e69`。Operator Request Channelから `operator-message-get` で取得し、本文を転記した。

## 目的

codex_model_unpin配備前の確認依頼(DEVREQ req-20261221T100616+0900-54711f01de50b173の続き)に答える。両ユーザーのCODEX_HOMEと追加設定ファイルの有無、recovery-execのwrapperをOperatorが呼べるか、recovery-execのログイン状態を、読むだけで確認した。

## 観測した事実

- 1a CODEX_HOME: 両wrapperともCODEX_HOMEを設定していない(sudo -n -u <user> catで配備物を読んだ)。incident-inspectは/usr/local/sbin/incident-investigate.py 696行目が sudo -H -u <inspect_user> <wrapper> exec --cd ... で呼ぶ。recovery-execはrecovery-io(/usr/local/bin/recovery-io、_run_codex)が sudo -H -u recovery-exec で呼び、push経路(/usr/local/sbin/recovery-push-dispatch.sh)はrecovery-execとしてSSHで入ったforced commandがwrapperを直接exec(sudo無し)。
- 1a 続き: /etc/sudoersはDefaults env_resetで、env_keepの追加はすべてコメントアウト。/etc/sudoers.d/のincident-inspect・recovery-ioにもenv_keepやCODEX_HOMEは無い(sudo -n grep)。systemctl showでhomelab-incident-investigate.serviceのEnvironmentはINCIDENT_INVESTIGATE_CONFIGだけ、recovery-io.serviceはEnvironment空でEnvironmentFileは/etc/recovery-io/recovery-io.env。そのenvファイルとincident-investigate.jsonにCODEXを含む行は0件(grep -c)。よって両ユーザーとも~/.codex(HOME配下)が使われる経路と読める。
- 1b 追加の設定ファイル: /home/incident-inspect/.codex と /home/recovery-exec/.codex の設定らしきファイルはconfig.tomlだけで、profileや*.config.tomlは無い(ls -la、名前だけ確認)。/etc/codexは存在しない。両workspace(/var/lib/incident-inspect/workspace、/var/lib/recovery-exec/workspace)にあるのはAGENTS.mdだけで、.codexディレクトリは無い。
- 1b 補足: 配備済みconfig.tomlの1行目は両ユーザーとも model = "gpt-5.5"(grep '^model')。
- 2 sudoersの定義: codex-exec-wrapperを名指しする規則は /etc/sudoers.d/recovery-io の recovery-io ALL = (recovery-exec) NOPASSWD: /usr/local/bin/codex-exec-wrapper だけで、yoshi向けの規則は無い。yoshiのsudo -n -lは (ALL : ALL) ALL、(ALL) NOPASSWD: ALL、(incident-inspect) NOPASSWD: codex-investigate-wrapper の3つ。包括規則があるため sudo -n -H -u recovery-exec <wrapper> は技術的には通るはずだが、wrapperは呼んでいない。
- 2 境界: recovery-execのwrapperは --sandbox workspace-write と sandbox_workspace_write.network_access=true を固定している(read-onlyのincident-inspect側と違う)。quory側のOperator定義(runtimeのAGENTS.md)には、recovery-execのcodexを起動する能力も手順も無い。包括sudoで呼べることは、Operatorの能力の根拠にしない。
- 2 受入の案(決めるのはYoshinobu): (a) Yoshinobuが自分でquoryで sudo -n -H -u recovery-exec /usr/local/bin/codex-exec-wrapper exec --cd /var/lib/recovery-exec/workspace '<無害な短い文>' を1回流す。(b) Operatorが確認画面を通して同じことを1回行う。ただしquory側のAGENTS.mdに能力として書き足すのが先(Operator Runtime側の変更)。(c) recovery-io(Slack経由)の正規経路に無害な短い依頼を1回投げる。応答は見られるが、起動時表示のモデル名が取れるかは未確認。
- 3 ログイン状態: /home/recovery-exec/.codex/auth.json の更新時刻は2026-12-04 19:20:56、logディレクトリは2026-12-04 19:20:28、models_cache.jsonは2026-10-05 08:12(stat / ls -la。中身は読んでいない)。incident-inspect側のmodels_cache.jsonは再ログイン後の試し呼びで更新された。
- 付記: 前回の一次調査で journalctl -u incident-investigate.service が空だったのは、unit名が homelab-incident-investigate.service だったため(systemctl list-unit-filesで確認)。

## 未確認

- 3: recovery-execのトークンが今も有効かは、更新時刻だけでは判断できない。auth.jsonが17日間書き換わっておらず、models_cache.jsonが10/5から更新されていないことは、12/4以降リフレッシュもモデル一覧の取得も成功していない可能性を示すが、使われていなかっただけかもしれない。incident-inspect側の旧auth.jsonの更新時刻は再ログインで上書きされており、比べられない。
- 2: 包括規則 (ALL) NOPASSWD: ALL で recovery-exec のwrapperが実際に通るかは、呼んでいないので確かめていない。
- codex-cli 0.179.0 がmodel行の無いときに選ぶ既定モデルは調べていない(依頼の範囲外。codexの実行が要る)。
- recovery-io・push経路のログ(dispatch.log、journal)で12/4以降にcodexエラーが出ているかは見ていない(依頼の範囲外)。
