# Policy改訂案(playbook一覧・Policy監査の仕分けC)— 照らし直しと改訂案

日付: 2026-12-20 (JST)
作成: Coordinator
状態: Yoshinobuの判断待ち

入力: `docs/ai/reviews/playbook_catalog_policy_audit/2026-09-26_005_summary.md` の仕分けC。あわせて、規範監査の残り③(`docs/ai/reviews/norm_docs_audit/2026-08-25_013_review_phase2.md` Suggestion #2)を取り込む。

## 0. 判断してほしいこと(先に)

| # | 件 | 推奨 |
|---|---|---|
| J1 | UV-048 / UV-053: ansy・quoryを「Ansible管理・監視・healthcheckの対象にしない」 | **文言を「nightlyの自動適用と固定時刻rebootの対象にしない」へ狭める** |
| J2 | Ubuntu月次のStatus判定の順序が、Policyの表と実装で違う | **実装をPolicyに合わせる**(ubuntu系の実装案件へ回す。Policyは変えない) |
| J3 | LOG-042: Alloy配備の成功条件に「Lokiへの到達」の確認が無い | **実装をPolicyに合わせる**(Alloy roleに到達確認を足す。Policyは変えない) |
| J4 | UniFi backup(毎週金曜18:30)と月次restore検証(毎月28日18:30)が、28日が金曜の月に同時刻に起動する | **どちらかの時刻をずらす**。どちらをいつへ動かすかは、Notionの「バッチ処理工程管理表」を見てから案を出す |
| J5 | TS-036: Semaphoreカタログに、tester-gateの分類名と理由文の複製がある | **実装側で理由文を参照へ置き換える**(小粒の束へ回す。Policyは変えない) |

J1以外は、Policyを変えずに実装を直す側への振り替えである。G1〜G13(§2)は文言を現物・決定済み事項に合わせるだけなので、まとめて可否をもらえれば足りる。

## 1. 照らし直しの結果

9/26以降のcommit 75件を経た現物(HEAD `d704d5a`)と照らした。**仕分けCの全件が今も食い違ったまま**で、解消済みのものは無かった。新たに1件(G3、UNIFI-014の実行機構の記述)を見つけた。

確認した手段: 各Policyの該当行と、指摘が引いた実装の該当行を `grep` / `sed` で読んだ。実行はしていない。

## 2. 文言を合わせるだけのもの(G1〜G13)

| # | Policy | 今の文 | 現物 | 改訂案 |
|---|---|---|---|---|
| G1 | log_observability LOG-068の表 | `monnie` 行のLokiのjobが「system stream」 | jobは `ubuntu-nodes`(`roles/alloy/defaults/main.yml` の `alloy_journal_sources`) | 表の値を `ubuntu-nodes` に改める。LOG-021の「system stream」はAlloy componentの名前なので残す |
| G2 | log_observability LOG-047 | 「**syslog系統からの通知は未実装である。**」 | 週次ダイジェストがLokiを読んで `#syslog` へ送っている(LOG-063も記載済み) | 「**Lokiを参照する検知(alert)は未実装である。** 定期の要約通知はLOG-063の週次ダイジェストだけである。」 |
| G3 | unifi_backup_fetch UNIFI-014 | 「quoryのsystemd timerで週次実行する(Semaphore UI導入後はScheduleへ移行)」 | Semaphore Schedule `SEMI-SAFE:Unifi backup fetch` で実行している | 「quoryのSemaphore Scheduleで週次実行する」。移行の注記を消す |
| G4 | proxmox_operations SB-025 | 判定の並びで「removeありの置換関係」が最後 | 置換先の無い重要removeの `BLOCKED` を `MAJOR_UPGRADE_DETECTED` より先に判定する(2026-09-26 Yoshinobu承認、`patch_confirm_and_blocked_remove` R4) | 並びを「更新なし → simulation失敗 → **置換先の無い重要remove: `BLOCKED`** → major疑い → 重要コンポーネント更新 / 置換先のあるremove: `MAINTENANCE_REQUIRED` → `PATCH_READY`」へ |
| G5 | proxmox_operations SB-041付近 | 「dry-run段は件数閾値を持たず、apply直前のre-dry-run段だけが件数で判定する」 | weekly fullはdry-run段でapply段の閾値を先読みし、超過nodeがあれば退避とmuteの前にclean-skipする(2026-09-20 Yoshinobu承認、`proxmox_weekly_full_count_gate`) | 括弧内を「dry-run段のStatusは件数で変わらない。weekly fullは退避の前にapply段の閾値で見込みを判定し、超えるnodeがあれば今回の実行を見送る」へ |
| G6 | autonomous_recovery(manual復旧3本の対象) | restart: authy/monnie、reboot: authy/monnie/sophos-fw、failover: authy/sophos-fw | 3本とも `sandbox` を許可し、SANDBOX classのtemplateがある | 各文に「検証用の `sandbox`」を加える。**sandboxを使わないなら、逆に実装から外す選択もある**(status.mdの「sandboxの活用」行は2026-12-20に落としたが、VMとtemplateは残っている) |
| G7 | autonomous_recovery(authorized_keys) | 「investigate / actionの2 entryだけを排他的に管理する」 | 3本目に開発側の調査鍵(`claude-investigate.pub`)があり、同じ調査dispatchへ着地する。いまも `monnie-investigate` として使っている | 「investigate / actionと、開発側の調査鍵(investigateと同じdispatchへ着地する)の3 entryだけを…」。**権限の記述なので、念のため確認をもらう** |
| G8 | autonomous_recovery(自動muteの契約) | 「段階単位のplaybookは一律120分」で列挙に無いplaybookを想定していない | `grafana_provisioning` がmonnieへ15分のmuteを張る | 契約の列挙に「grafana_provisioningのrestartは15分(monnieのみ)」を足す |
| G9 | incident_capture(書込権の範囲) | `reports/` 直下への書込禁止の理由として「パッチ適用ゲートの入力がある」 | 適用可否は直前のre-dry-runで決まり、`reports/` のファイルはゲートの入力ではない | 禁止はそのまま残し、誤った理由の文を消す |
| G10 | incident_capture IC-026 | 「`recovery.io` allowlistの拡張」 | そのallowlistは存在しない。実在するのは `recovery_exec_targets`(AR-027) | 「`recovery_exec_targets`(AR-027)の拡張」 |
| G11 | cert_renew_cloudkey(配信の検証) | 指紋は `get_certificate` で取る / チェーンは `openssl s_client -showcerts` で取る | `get_certificate`(`get_certificate_chain: true`)でチェーンを取り、指紋は `x509_certificate_info` で出す。`s_client` は使っていない | 手段の記述をこの2つに改める。「判定はtask側」の原則は残す |
| G12 | cert_renew | 処理の所在として `prepare_ca.yml` / `issue.yml` を名指し | 主入口は `prepare_ca_check` / `issue_apply` などを使い、名指しされたファイルは互換用のラッパー | ファイル名を消し、段の名前(「CA準備の点検段」「発行段」)で書く |
| G13 | unifi_backup_fetch / time_sync_check(認証情報の置き場所) | `inventories/vars/cloudkey.yml` を名指ししている | CCK-020は「credential保管pathの実値はPolicyへ書かない」 | 2 Policyからpathの実値を消し、変数名(`cloudkey_api_user` など)とVaultを正本とする書き方に揃える。規範監査の残り③はこれで閉じる |

G7だけは権限の記述なので、他と分けて確認をもらう。

## 3. 判断が要るもの(J1〜J5)

### J1. UV-048 / UV-053(ansy・quoryの扱い)

- **今の文**: UV-048「方針2 node(ansy / quory)をAnsible管理、監視、healthcheckの対象にしない」。UV-053「本Policy対応playbookは方針1 VMだけを対象とし、方針2 nodeをAnsible管理対象にしない」。
- **現物**: 月次full-upgradeはansy・quoryも点検し、手動applyの選択肢に入れている(ansyはapply後に即時reboot)。ほかに4つのPolicy(quory月次health・ログ収集・時刻同期など)がansy・quoryの監視と管理を定めている。
- **推奨**: UV-048を「方針2 nodeを `ubuntu_nightly.yml` の自動適用と固定時刻rebootの対象にしない」へ狭める。UV-053は「月次full-upgradeは方針2 nodeを点検と手動applyの対象に含める」へ改める。UV-011に「手動apply後は即時rebootする」を足す。
- **もう一つの道**: 規定どおり、実装から月次full-upgradeのansy・quoryを外す。実装の変更になる。

### J2. Ubuntu月次のStatus判定の順序

- 表は `BLOCKED` → `MAJOR_UPGRADE_DETECTED` → …の順で「上から当てる」と書いている。実装では、置換先の無い重要removeによる `BLOCKED` を `MAJOR` の後で判定する。
- どちらでもapplyは拒否されるため、変わるのは通知先(`#alerts` / critical か `#patches` / warning か)だけである。
- **推奨**: 実装を表に合わせる。Proxmox側(G4)と同じ順序になる。ubuntu系の実装案件で扱う。

### J3. LOG-042(Lokiへの到達確認)

- Policyは「Alloyがactiveなだけでは成功にせず、実データがLokiへ届くことを確かめる。失敗ならPromtailへ戻す」と定める。実装は active・ready・Alloy自身のログしか見ない。
- Alloy roleは今も配備のたびにこの検証を通るため、cutover時だけの話ではない。
- **推奨**: 実装に到達確認を足す(Lokiへ問い合わせ、直近のstreamがあることを見る)。Policyは変えない。
- **もう一つの道**: Policyを「到達の確認は配備後にTesterが行う」へ改め、自動のrestore条件から外す。

### J4. UniFi backupと月次restore検証の重なり

- 毎週金曜18:30と毎月28日18:30。次に重なるのは **2027-05-28**、その次は2028-01-28。どちらも同じSynologyのNFSを使う。
- **推奨**: どちらかをずらす。cronを決める前にNotionの「バッチ処理工程管理表」を読む決まりなので、案はそれを見てから出す。

### J5. TS-036(tester-gateの理由文の複製)

- `roles/semaphore_templates/defaults/main.yml` のカタログに、tester-gateの分類名と理由文(2026-08-04にYoshinobuが判断した2件を含む)が書き写されている。TS-036は複製を禁じている。
- **推奨**: 実装側で理由文を「playbookヘッダ参照」に置き換える。小粒の束へ回す。
- あわせて、TS-005「`safe-readonly` = 完全read-only」とTS-027(副作用を持つ場合がある)の食い違いは、2026-08-04の判断(パッケージ索引の更新は `safe-readonly` に含めてよい)に合わせて、TS-005に「パッケージ索引の更新は含めてよい」と足す。これは文言合わせなので、§2と同じ扱いでよい。

## 4. このあと

1. Yoshinobuの判断を受けて、Policy本文と各Policyの変更履歴を直す。
2. Reviewerに独立に見てもらう(規範文書のレビュー観点)。
3. commit / pushの承認をもらう。
4. J2・J3・J5で実装へ回したものは、実装側の案件2〜5に合流させる。
