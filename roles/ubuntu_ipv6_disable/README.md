# Ubuntu IPv6 disable

1回につき `-e target_host=<inventory hostname>` で1台を明示する。`--limit` は使わず、この引数で選択する。対象は ansy / monnie / authy / quory と `sandbox_nodes`。再起動機能、Semaphore template、Slack通知は持たない。

**同じホストへのAnsible実行は、apply / verify / rollbackを含めて同時に1つだけにする。** 別端末・別の制御ノードから重ねて実行しない。手作業のpause/retryも、実行中のplaybookを終了してから行う。Ansibleを終了しても独立したsystemdの適用・復旧処理は停止しないため、必要なら下記のpauseを使う。

```bash
# 計画・観測のみ。対象設定・backup・timer・reportを変更しない
scripts/safe-ansible-check.sh playbooks/ubuntu_ipv6_disable.yml -e target_host=sandbox --check

# Coordinatorが適用する例。R3cを実際に確認した証跡ファイルを渡す
ansible-playbook playbooks/ubuntu_ipv6_disable.yml -e target_host=sandbox -e @/tmp/ipv6-recovery-evidence.json

# 再起動後は必ずverify。設定・backup・timerを変えず、制御ノードへreportを保存
ansible-playbook playbooks/ubuntu_ipv6_disable.yml -e target_host=sandbox -e ubuntu_ipv6_disable_mode=verify

# 最初の適用前へ戻す。戻す直前の状態も別backupへ保存
ansible-playbook playbooks/ubuntu_ipv6_disable.yml -e target_host=sandbox -e rollback=true -e @/tmp/ipv6-recovery-evidence.json

# backup選択のみを確認
scripts/safe-ansible-check.sh playbooks/ubuntu_ipv6_disable.yml -e target_host=sandbox -e rollback=true --check
```

ansy は指定された `-c local -e ansible_user=yoshi` を加える。ただし local 接続でも、新規 IPv4 SSH は制御ノードから実際に開く。必要な公開鍵登録・known_hosts・SSH鍵/agent・無対話sudoが機能することを事前チェックする。準備できていなければ設定変更の前に停止する。パスワード認証や独自のSSH接続プラグインは扱わない。inventory の SSH user/port/key/args を使用し、probe は `-4`・多重化無効・ホスト鍵検証必須とする。

証跡ファイルは、VMでは次の構造で、値を実際の確認結果にする。`path` には復旧を実行する主体・経路と実行した無害なguest-execコマンドを記す。quory では `physically_present: true` と `checked_at` を記し、Yoshinobuが物理コンソールの前にいることを表す。これは追加の採否承認ではなくR3cの観測証跡である。

```json
{
  "ubuntu_ipv6_disable_recovery_evidence": {
    "method": "guest-exec",
    "path": "実際に使用して確認した復旧経路とコマンド",
    "completed": true,
    "rc": 0,
    "checked_at": "実際の確認日時(JST)"
  }
}
```

`rollback_to` の無指定は `original`。`-e rollback_to=original` または report / 対象の `backups` に存在する `pre-rollback-<run_id>` を選べる。存在しないbackupは失敗する。最初の `original.json` を削除・上書きしない。

設定は `/etc/netplan/99-ubuntu-ipv6-disable.yaml`、`/etc/sysctl.d/99-ubuntu-ipv6-disable.conf`、`/etc/cloud/cloud.cfg.d/99-ubuntu-ipv6-disable.cfg`。状態とbackupは root専用の `/var/lib/ubuntu-ipv6-disable/`。netplan は元のマージ結果を統合し、各deviceの `link-local` からIPv6だけを除去する。`/run/netplan`・`/lib/netplan` の追加ソース、未対応device種別、抑止を上書きするcloud-init設定は変更前に停止する。

適用中はcloud-initのネットワーク生成を恒久的に止めるため、**Proxmoxのcloud-init設定から将来IPアドレス・経路・DNSなどを変更しても、その変更はVMへ反映されない**。その管理へ戻す場合はrollbackで元のnetplanとcloud-init設定へ戻す。適用中のネットワーク変更は統合したnetplanを管理対象とし、復旧backupとのdriftにも注意する。

timerは既定600秒（600〜3600秒）。変更開始前にPID1へ登録・active確認し、その後にpendingを確定して適用処理も独立serviceで動かす。完了markerを新しいIPv4 SSH経由で読み、R5の自動確認が通ってからtimerを取り消す。失敗時は独立した復旧serviceを即時起動する。接続不能ならtimerが復旧する。復旧は**同じtokenにつき初回を含め合計5回まで**試行する。失敗後の待ち時間を15秒 → 1分 → 5分 → 15分と伸ばし、最終試行まで最短21分15秒を確保する。timerとresumeのserviceは同じ保存済み回数と次回予定時刻を共有し、予定前の起動は回数を消費せず復元もしない。同じbootのresumeは保存済み予定時刻を引き継ぐ。pendingには発行boot IDを保存し、別bootでは明示retryを必要とする。上限到達時はpendingを保持して停止し、人が確認するまで再開しない。applyはpendingが残る間は停止する。rollbackは新規IPv4 SSHとR3c確認後、上限未到達のpending復旧を再開し、完了してから指定backupへのrollbackを行う。quoryのrollbackはqnetdの健全性を前提にせず、状態だけをreportへ残す。timer/serviceはtransientであり再起動を越えないため、適用が成功し取り消されるまでは再起動しない。

再試行予定は壁時計に依存し、残り待ち時間が最大間隔900秒を超えたら時計の巻き戻しとみなして予定を現在時刻へ丸め、その回を直ちに試みる。

復旧はnetplanと管理対象2ファイルを元の内容・所有者・mode・存在状態へ戻し、`netplan apply` 後に all → default → 各interface の順で実効値を書き戻す。`all/default/lo` と現存する元interfaceを比較する。消滅したvethなどは再作成せず、名前の欠落だけでrollbackを取り消さない。追加interfaceには退避した `default` の値を明示的に書き、比較する。`restore_comparison` に消滅・追加・不一致を記録し、engineのrestoreとplaybookのrollback検証は同じ比較関数を使う。

出力とJSONには同じ証拠を含める。JSONは制御ノードの `reports/ubuntu_ipv6_disable/<host>/<run_id>.json`。verifyは対象設定を変更しないが、新規SSH/HTTP、monnieへのテストsyslog送信とLoki照合を行い、制御ノードへreportを書き込む。`--check` はreportも保存しない。HTTPはIPv4直指定、proxyとredirectを使わず100〜499の応答を到達証拠とする（サービス稼働・待受も別に確認）。9096/gRPC、5403/qnetd、RADIUSはHTTPとして扱わない。

HTTPの一覧は `ubuntu_ipv6_disable_http`、問い合わせ位置は `ubuntu_ipv6_disable_http_location[host][endpoint]`（`controller` / `target`、未指定は `controller`）で指定する。monnieは3000を制御ノードから、3100 / 9090 / 9130を対象上から対象自身の管理IPv4へ問い合わせる。Loki照合位置は `ubuntu_ipv6_disable_loki_location[host]` で指定し、monnieは `target`。syslogのテスト行は常に制御ノードから送る。対象側の問い合わせは既存のAnsible接続を使い、実行可能なpython3と必要な標準ライブラリを確認して選ぶ。curlは不要で、観測手段を取得できなければその項目を不合格として残す。

`controller_ipv4` は互換性のため従来のキー名を維持し、両位置のHTTP結果をまとめる。HTTPの各項目の `location`、syslogの `send_location` / `query_location` が実際の問い合わせ位置を示す。問い合わせが失敗・タイムアウトしても他の結果を保持し、HTTPは `status: 0` と `error`、Lokiは `matched_lines: 0` と `error` に記録する。対象observerの確認結果は `target_observer_result` にrc・stderr・msgを保存し、確認失敗や対象collectorの実行失敗では各項目の `error` にもrcと理由を残す。HTTPでない応答や途中で切れた応答も個別失敗として保持する。全体の合格条件は従来と同じ。

authyは、自動確認が通ったあとに専用のhealthcheck（`playbooks/radius_healthcheck.yml`、Semaphoreでは `SAFE: Authy healthcheck`）を流し、合格してから次ホストへ進む。quoryの再起動直前にはYoshinobuが `corosync-qnetd-tool -l -v` を再実行し、両接続・両membership・同一Ring IDを確認する。

## 適用前のサービス名・経路の確認

`ubuntu_ipv6_disable_outbound_udp[host]` は、サービス判定から外す送信用UDPの明示設定（未指定は空）で、各指定に `process`（完全一致）、`port_range`（両端を含む範囲）、`reason`（必須）を持つ。IPv6側はワイルドカードのUNCONN UDP、所有者は指定した単一process/PIDで、その同じ所有者のIPv4ワイルドカードUNCONN UDPも指定範囲内にある場合だけ外す。authyはFreeRADIUSのproxy送信用として高位ポート範囲を指定し、起動ごとに変わる個別の番号には依存しない。1812 / 1813など範囲外の待ち受け、所有者不明・複数所有者、別プロセスは従来どおり判定する。これは設定で送信用と宣言する仕組みであり、UDPの用途をssだけから自動判別するものではない。同じ条件の固定高位ポートを新しくサービスに使う場合は、この指定も見直す。

外したエントリも `checks.ipv4_services`（適用前は `ipv4_preflight`）に元のソケット・`ipv4_provided` / `ipv4_peers`を残し、`excluded: true`、`exclusion_reason`、`exclusion_rule`、同じPIDの `ipv4_sender_peers` を併記する。`ipv4_services`の合否だけで除外を考慮し、必要なサービスポートのIPv4提供確認は維持する。指定不正は判定エラーとして停止する。

各ホストは先に `-e ubuntu_ipv6_disable_mode=verify -e ubuntu_ipv6_disable_phase=適用前` を実行する。既存のIPv6アドレス/sysctlのため全体は非ゼロになり得るが、JSONの `checks.items.services` / `ports` / `failed_units` / `ipv4_services` と `controller_ipv4`（SSH/HTTP/syslog）、monnieのMonitoring healthcheckは通ることを確認する。service名・port・URLの誤りや既存failed unitを、netplan適用後に初めて発見しないようにする。誤りや取得不能は適用前に解消する。再起動後はIPv6項目も含むverify全体の成功が必要。

## pendingが残ったときの復旧

`pending.json` や初回backupを削除してゲートを外さない。IPv4で到達できる場合は、上記の `rollback=true` をR3c証跡付きで実行すれば、pendingの復旧を残り回数の範囲で再開する。未完了なら非ゼロで止まる。上限到達/paused/緊急復元済み、またはpending発行後にbootが変わった場合は、rollbackや通常のresumeも停止するので、下記の確認・retry手順を使う。verifyは復旧を起動しない。

IPv4で到達できない場合は、確認済みguest-exec経路（VM）または物理コンソール/GRUB（quory）からrootとして次を実行する。同じbootでPID1/systemdが動いていれば、timerが失われていても `resume` が再試行付きserviceを作り直す。OS再起動後は下記の状態確認と明示retryを行う。tokenの手入力は不要。

```bash
/usr/bin/python3 - <<'PY'
import json
from pathlib import Path
import subprocess
state = Path('/var/lib/ubuntu-ipv6-disable')
pending = json.loads((state / 'pending.json').read_text())
subprocess.run(['/usr/bin/python3', str(state / 'state.py'), 'resume',
                '--token', pending['token']], check=True)
print('Recovery scheduled:', pending['token'])
PY
```

`journalctl -u 'ubuntu-ipv6-retry-*.service' -u 'ubuntu-ipv6-deadman-*.service'` で失敗理由と再試行を確認する。成功時は対応する `recovered-<token>` ができ、pendingが消える。完了markerは復旧確認後の時刻として扱わず、復旧済みtokenは `latest_operation_completed_at` から除外する。復旧後も同ホストで結果を確認し、次ホストへ進まない。

## 復旧の上限到達・一時停止・再開・中止

回数はroot専用の `recovery-<token>.json` に、試行前に保存する。5回目が失敗すると `status: exhausted` と `attempts: 5` を残し、journalへ `Recovery halted: exhausted` を出して終了75になる。復旧serviceの `RestartPreventExitStatus=75` により自動再起動を止める。timer停止に失敗した場合や別の復旧serviceが起動待ちでも、保存済み上限を確認してから終了するため、追加の `netplan apply` は行わない。verifyのJSONにもpendingに対応する `before.recovery` / `after.recovery` が載る。停止は復旧成功を意味しないので、pendingとbackupは保持する。

走り続けている復旧を止めたい場合は、playbookの実行を終了した後、対象上のroot shell（または確認済みguest-exec経路）で次を実行する。tokenはpendingから取得する。`pause` はflockで進行中の処理が終わるのを待ち、paused markerを保存して、該当tokenの `ubuntu-ipv6-deadman-<token>.timer` / `.service` と `ubuntu-ipv6-retry-<token>.service` を停止する。進行中の `netplan apply` は最大90秒待つ場合がある。待機中のworkerもpaused markerにより追加の復旧を行わない。SSHが保てないときはguest-exec/物理コンソールを使う。

```bash
/usr/bin/python3 - <<'PY'
import json
from pathlib import Path
import subprocess
state = Path('/var/lib/ubuntu-ipv6-disable')
pending = json.loads((state / 'pending.json').read_text())
subprocess.run(['/usr/bin/python3', str(state / 'state.py'), 'pause',
                '--token', pending['token']], check=True)
print((state / ('recovery-' + pending['token'] + '.json')).read_text())
PY
```

上限到達後やpause後は、journalとmarkerの状態、元backup、現在のnetplan/IPv4到達/サービスを確認し、恒久的な不一致や失敗原因を取り除く。再開を選ぶ場合だけ、上のコマンドのaction `'pause'` を **`'retry'`** に変えて実行する。`retry` は既存workerを停止し、前の状態を `recovery-history-<token>-<JST時刻>.json` へ保存してから、新たな5回・最短21分15秒の枠で復旧serviceを起動する。壊れた回数ファイルでも同じ明示的なretryを使う。retryはworkerを停止し、不正なJSON・型・値・UTF-8の元bytesを `recovery-corrupt-<token>-<JST時刻>.json` へ退避してから新しい記録を作る。退避できなければ上書きせず停止する。壊れた記録のpauseはworkerを停止した後に非ゼロを返すので、中止する場合はその状態とjournalを保持する。回数ファイルを手で消したり、systemctl startを繰り返して再開しない。通常のresumeはpaused/上限/緊急復元済み状態や別bootの停止を解除しない。retryは現在のbootを新たに承認し、緊急復元記録が残っていれば `recovery-emergency-<token>-<JST時刻>.json` へ保存してから使用済み記録を解除する。

中止を選ぶ場合はpausedのままにし、pending/backup/marker/journalを保持して担当者へ引き継ぐ。現状を成功扱いにせず、通常applyも引き続き禁止する。確認後に復旧が必要になった場合は明示的なretry、PID1が使えなければ下の停止OS用復元手順を使う。次ホストへは進まない。

## 回数を書けない場合の1回限りの緊急復元

適用時にboot IDをpendingへ保存し、root専用0700の `/run/ubuntu-ipv6-disable/` を準備する。これが準備できない場合はtimer予約や設定変更の前に停止する。通常の回数記録の書込が失敗しても、そのbootの中では緊急復元を一度試みる。復元の前に `/run/ubuntu-ipv6-disable/emergency-<token>.json` を排他的に作成し、使用済みの記録を確保してから元backupのrestoreを呼ぶ。

成功・失敗のどちらでも終了75で止まり、pending/backupは保持する。journalへ `Emergency recovery attempted once` と結果を出す。使用済み記録には `attempting` / `succeeded` / `failed` とboot ID・時刻が残り、verifyの `before.emergency_recovery` / `after.emergency_recovery` にも出る。途中でプロセスが停止して部分的な記録が残った場合も、ファイルが存在すれば使用済みとして扱う。別のtimerやservice、回数領域の復旧だけでは二度目を実行しない。

OS再起動で/runの記録が失われても、pendingのboot IDが一致しないためrecover/resumeは自動復元せず、明示retryを求める。全永続領域の書込不能は別の重大な障害として扱い、新bootでの自動復元までは保証しない（Coordinator承認仕様）。この判別ができないため、緊急復元が起きたかにかかわらず、未完了pendingが別bootへ持ち越された場合は一律に明示retryを必要とする。verifyでは `retry_required_after_boot` を確認できる。

記録不能・ディスク/ファイルシステムの原因と現在のIPv4/netplanを確認し、通常領域が書ける状態へ直してから、前節の明示retryを実行する。緊急復元の `succeeded` でも、pendingが残る間は担当者の確認とretryによる通常の復旧完了が必要。中止する場合は停止状態のまま引き継ぎ、pendingや/runの記録を手で消さない。PID1が使えないときは、次の停止OS用の手順で元設定を復元する。

使用済み記録を作る/runが利用可能であることが1回性の前提になる。/runも書込不能になった場合は、重複実行を防ぐため設定を変えず停止し、guest-exec/物理コンソールへ引き継ぐ。既存lockファイルは読取専用で開いてflockを取るため、通常state領域の読取専用化だけでは緊急復元への入口を妨げない。

GRUBの `init=/bin/bash` などPID1/systemdが使えない場合は、root filesystemを書込可能にし（必要なら `mount -o remount,rw /`）、`/proc` が未mountなら `mount -t proc proc /proc` を行ってから、次をrootで実行する。これは停止したOSの設定ファイルと実効値を復元する手順であり、`netplan apply` / systemdは呼ばない。通常起動で元のnetplanを反映した後、新しいbootのため状態確認後の明示的なretryで復旧全体を完了させる。pendingは途中で削除しない。

```bash
/usr/bin/python3 - <<'PY'
import importlib.util
import json
from pathlib import Path
state = Path('/var/lib/ubuntu-ipv6-disable')
spec = importlib.util.spec_from_file_location('ipv6_restore', state / 'state.py')
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
pending = json.loads((state / 'pending.json').read_text())
backup = engine.load_backup(pending['recovery'])
engine.restore_files(backup)
engine.write_sysctls(backup['sysctls'])
result = engine.compare(pending['recovery'])
print(json.dumps(result, indent=2))
if not result['ok']:
    raise SystemExit('Restoration incomplete; keep pending and investigate')
PY
```

## dracut 設定の補助観測

verify は `dracut_no_network` role の定義を参照して設定ファイルの存在を観測し、
コンソールとJSON reportの `dracut_no_network` に記録する。欠落・通常ファイル以外・
観測失敗は警告に留め、既存の `status`、`checks`、assert の合否には加えない。
配置内容と使い方は [dracut_no_network](../dracut_no_network/README.md) を参照。
