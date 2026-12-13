# OPRES: qnetd の出力書式は取れなかった(2026-12-13)

- request: req-20261213T115215+0900-64335ab9d560a8de
- response: req-20261213T115251+0900-f934803a5e02fcfa

- 2026-12-13T11:52:38+0900、quoryのOperator(user yoshi、sudoなし)で `corosync-qnetd-tool -l -v` を1回実行。出力は1行で、`corosync-qnetd-tool: Can't connect to qnetd socket (is QNetd running?): Permission denied`。rc=3。一覧の行(キー名・Ring ID・membership・node id)は取得できていない。
- `systemctl is-active corosync-qnetd` は active(同日11:52台、sudoなし)。
- /var/run/corosync-qnetd は drwxrwx--- で所有者・グループとも coroqnetd。yoshiはこのグループに入っていないため、配下を ls することもできない(Permission denied)。yoshiのグループは yoshi adm sudo homelab-ansible recovery-exec。
- 結論: 一般ユーザー(yoshi)では corosync-qnetd-tool は動かない。rootまたは coroqnetd グループが要る。sudoを付ければ動く可能性が高いが、Operatorはsudoを使っていない。
- 出力の書式(行構造・キー名・Ring ID・membershipの表記)は未確認。sudoで実行した場合の出力と rc は確認していない。
- Operatorにこのコマンドをsudoで実行する権限があるか。CONNECTIONS.md・AGENTS.md・operator.md・settings.jsonに定義が無いため、実行していない。sudoでの実行が要る場合は、Yoshinobuが実行して出力を渡すか、Operatorの権限として定義する必要がある。

## Coordinator 判断

新しい role の qnetd 判定は、2026-12-11 に quory で通った ubuntu_ipv6_disable の判定と同じ書式を前提にしている。合わなければ作り直しの前に止まる。実機の書式との一致は、本番の初回(quory)で確かめる。
