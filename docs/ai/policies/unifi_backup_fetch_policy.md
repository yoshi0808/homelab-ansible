# UniFi Backup Fetch Policy

本書はUniFi OS system backupの生成・取得・世代保管に関する許可・禁止・停止条件・判断軸の正本である。

## 1. 目的


<!-- UNIFI-001 -->
### 1. 位置づけ（cert_renew_cloudkey_policy.md との関係）

本ポリシーは CloudKey へ「書き込む」cert デプロイとは独立した「取得」系である。
認証方式（UniFi OS 非公開 API ログイン）は cloudkey_cert_deploy と共有する
（共有範囲・正本は`cert_renew_cloudkey_policy.md` CCK-008。CSRF導出のみ本ポリシー
独自の差分を持つ）。実行ホスト・目的・保存先が異なる。両者は障害を分離しており、
片方が壊れてももう片方には影響しない。

| 項目 | cloudkey_cert_deploy | unifi_backup_fetch（本ポリシー） |
|---|---|---|
| 目的 | Web UI TLS 証明書の配備 | システムバックアップの取得・保管 |
| 実行ホスト | localhost（quory / ansy） | **pve1 優先・pve2 フェイルオーバー**（NFS マウント保有ホスト。ADR-001参照） |
| 認証 | UniFi OS 非公開 API ログイン | 同左（ローカルアカウント） |
| 主な変更先 | CloudKey 上の証明書 | CloudKey 上で新規バックアップ生成 + Synology へ書込/削除 |
| 安全度 | 変更系 | 変更系（CloudKey 設定は変えない） |


### 2. 目的

<!-- UNIFI-002 -->

CloudKey Gen2 Plus の UniFi OS システムバックアップ（`.unifi`）を週次で自動取得し、
Synology NAS に世代保管する。

- `/api/backup/download` は呼び出した瞬間に新規バックアップを生成して返すため、
  毎回「取得時点の最新」が保証される。
- 「設定が飛んだのに直近バックアップが無い／壊れていた」を避け、復旧の足場を常備する。

Network アプリ単体バックアップ（`.unf`）は取得しない。OS バックアップで十分とする。

## 2. 対象と実行範囲


<!-- UNIFI-003 -->
### 3. 対象と実行

| 項目 | 内容 |
|---|---|
| 取得元 | CloudKey Gen2 Plus（`cloudkey.internal`、私設 CA = Home-TLS-CA） |
| 保存先 | `<backup destination>/`（pve1・pve2 双方に存在するProxmox cluster storage経由のNFSマウント） |
| 実行ホスト | **pve1 優先・pve2 フェイルオーバー**（`connection: local` は使わず、選定されたホスト上で `become: true`/root で実行。preflightで到達可能な1ホストのみを選び、両方到達不能なら理由付きでfailする。詳細: `docs/ai/adr/001-unifi_backup_fetch-pve1-shutdown-target.md`） |
| 実行元 | quory（本番・週次・手動とも） |
| 安全度 | 変更系（CloudKey 上でバックアップ生成、Synology へ書込/削除） |

選定されたホストで root 実行する理由は、NFS のアクセス権が root に絞られているため。
CloudKey へは必ずホスト名で接続する（私設 CA + `Origin` ヘッダ必須。IP 直叩き禁止）。


<!-- UNIFI-014 -->
### 9. 自動実行

他の定常jobと衝突しない時間帯に、quory の Semaphore Schedule で**週次**実行する。
実行時刻・曜日の実値は Semaphore Schedule設定
（`roles/semaphore_templates/defaults/main.yml` の `semaphore_schedules_catalog`）を正本とする。

- Ansible playbook 内で git pull はしない（core.md）。
- 未確認コードを timer で自動実行しない（`docs/ai/core.md`「開発と本番の境界」）。確定済みコードのみ。

## 3. 対応するPlaybook


<!-- UNIFI-004 -->
### 対応するPlaybook

| Playbook | 役割 |
|---|---|
| `unifi_backup_fetch.yml` | CloudKey Gen2 PlusのUniFi OSシステムバックアップを週次で取得し、pve1優先・pve2フェイルオーバー経由でSynology NASに世代保管する。 |

実装ファイルの詳細（role / defaults / Vault変数）は §11「構成ファイル」を参照。

<!-- UNIFI-019 -->
tester gateはrisk-acceptedであり、`--check`は停止assertにより変更を一切行わず停止する（`docs/ai/policies/ansible_test_safety_policy.md` TS-030）。本表は実行許可を追加しない。

<!-- UNIFI-020 -->
入口1本、unifi_backup_fetch role 1本、共通Slack通知の対応を維持する。

## 4. 判断軸


<!-- UNIFI-008 -->
### 6. ファイル命名と世代管理

- ファイル名: ダウンロード応答からサーバ提示名をそのまま使う。
  例: `unifi_os_backup_1781526993574_<uuid>.unifi`
  - **実装上の注意**: `/api/backup/download` は `Content-Disposition` を返さない。
    `ansible.builtin.uri` は `dest` 利用時にサーバ提示名を **`filename`** フィールドへ
    格納するため、そこから取得する（`content_disposition` のパースは不可）。
- ファイル名検証（保存先外への書き出し防止 / 多層防御）:
  - allowlist 正規表現 `^unifi_os_backup_[0-9]+_[0-9A-Za-z-]+\.unifi$`
  - `basename` 一致、`/`・`..`・`\` の不在を確定前に assert する。

<!-- UNIFI-009 -->
<!-- UNIFI-022 -->
- 確定: 一時ファイルは保存先と**同一 FS**（NFS）に置き、原子的 rename（`mv -f`）で確定する。
  同名が既にあっても**毎回上書き**する（取得済みを捨てて成功扱いにしない）。

<!-- UNIFI-010 -->
- 世代数: `unifi_backup_keep_generations`（既定値は `roles/unifi_backup_fetch/defaults/main.yml` が正本）。ファイル名のタイムスタンプ昇順（= 文字列昇順、ms は固定桁）で
  ソートし、超過分を古い順に削除する。
- 保存パーミッション: `0640` / root。


### 7. 鮮度ガード（Phase 3）

<!-- UNIFI-011 -->
<!-- UNIFI-012 -->

ファイル名に埋め込まれたタイムスタンプ（エポックミリ秒）と**選定された実行ホスト（pve1 または pve2）の現在時刻**
（`date +%s%3N`）を比較し、差の絶対値が `unifi_backup_freshness_max_seconds`（既定値は `roles/unifi_backup_fetch/defaults/main.yml` が正本）を超える場合は fail する。

- 目的: 古いキャッシュや意図しないファイルを「最新」と誤認して保存しないため。
- 前提: 実行ホスト（pve1 / pve2 いずれも）と CloudKey の時刻が NTP 同期していること。大きくずれると Phase 3 で fail する。pve2側の同期状態は`playbooks/time_sync_check.yml`が独立監視しており、そちらの閾値は`docs/ai/policies/time_sync_check_policy.md` TIME-005を正本とする。
- 一時的に緩める場合は extra-vars: `-e unifi_backup_freshness_max_seconds=120`。

## 5. ライフサイクル・処理フロー


<!-- UNIFI-005 -->
<!-- UNIFI-006 -->
<!-- UNIFI-023 -->
<!-- UNIFI-024 -->
### 4. ライフサイクル（block / rescue / always）

```text
Phase 0  失敗時の always が参照する値を play スコープ fact として初期化する
Phase 1  POST /api/auth/login → TOKEN(Cookie, JWT) と CSRF を取得する
Phase 2  GET /api/backup/download → バックアップ生成 + 一時ファイルへ DL（数秒）
Phase 3  ファイル名のタイムスタンプで鮮度ガード（現在時刻との差が閾値以内）
Phase 4  同一 FS 内の原子的 rename で Synology の最終パスへ確定（毎回上書き）
Phase 5  世代数を超える古いファイルを古い順に削除してローテーションする
rescue   失敗を捕捉する（unifi_backup_failed / error を記録）
always   一時ファイル掃除 → サマリ生成 → Slack 通知 → 失敗時のみ再 fail
```

## 6. 通知方針


<!-- UNIFI-013 -->
### 8. 通知方針

`roles/common_slack/tasks/notify.yml` を `include_tasks` で呼ぶ（best-effort、本処理を止めない）。
サマリには `csrf source` / `freshness age` / `kept generations` / `deleted old backups` を含める。

| 状況 | チャンネル | status |
|---|---|---|
| 取得・保存 OK | #info | ok |
| 失敗（認証・DL・保存・鮮度 NG 等） | #alerts | error |

通知失敗（Vault 復号エラー・Webhook 到達不能など）は best-effort として無視する。

## 7. 制約・禁止事項


<!-- UNIFI-007 -->
<!-- UNIFI-021 -->
### 5. 認証方式（cloudkey_cert_deploy と共有。共有範囲はCCK-008を参照）

ログインパス・ボディ形状・TOKEN cookie・状態変更系に付与する認証ヘッダー（Cookie /
X-CSRF-Token / Origin）・`validate_certs: false`は、`cert_renew_cloudkey_policy.md`
（CCK-008「API contract」）を正本とする。以下は本ポリシー固有の補足と、CSRF導出の差分。

- バックアップ生成を伴う `GET /api/backup/download`（UNIFI-002）にも、状態変更系と
  同じ認証ヘッダー一式（CCK-008）を付与する。メソッドがGETであることを理由に省略しない。

- 認証情報は Ansible Vault で暗号化した変数（`cloudkey_api_user` / `cloudkey_api_password`）から取得する。保管pathの実値は本Policyへ書かない（CCK-020）。
  - アカウントは UniFi OS の**ローカルアカウント**（2FA 無効・API 利用可）。
    クラウド SSO / 2FA 有効アカウントは `/api/auth/login` で弾かれる。
- CSRF（優先順位。CCK-008との差分）: レスポンスヘッダー **`X-CSRF-Token` を最優先**、
  無ければ `X-Updated-CSRF-Token`。**両ヘッダーとも空のときに限り**、JWT ペイロードの
  `csrfToken` をデコードして fallback とする（ヘッダーが有効なら JWT は一切触らない）。
  - 実機（CloudKey Gen2 Plus）ではログイン応答に両ヘッダーが返り、
    供給源は `X-CSRF-Token` になる。JWT fallback は CloudKey 側仕様変更時の保険。
- 秘密情報（認証情報・TOKEN・CSRF・認証ヘッダー）を扱うタスクには `no_log: true` を付ける。


<!-- UNIFI-015 -->
### 10. 制約・禁止事項

```text
- IP リテラルをファイルに書かない（core.md）。cloudkey.internal で接続する。
- 秘密情報（認証情報・TOKEN・CSRF）を扱うタスクには no_log: true を付ける。
- 秘密情報・バックアップ実体をリポジトリにコミットしない。
- CloudKey の設定は変更しない（生成・取得のみ）。
- read-only 系と混ぜず、変更系 playbook として独立させる。
- 選定された実行ホスト（pve1 / pve2）が CloudKey へ到達できること・正しい機器であること（TLS subject/issuer）を前提とする。
```


### 11. 構成ファイル

<!-- UNIFI-016 -->

| ファイル | 役割 |
|---|---|
| `playbooks/unifi_backup_fetch.yml` | 入口。pve1 / become 実行、block・rescue・always、Slack 通知、再 fail。 |
| `roles/unifi_backup_fetch/tasks/main.yml` | Phase 0〜5 のライフサイクル本体。 |
| `roles/unifi_backup_fetch/defaults/main.yml` | 既定パラメータ（下表）。 |
| Vault変数 | `cloudkey_api_user` / `cloudkey_api_password`（cloudkey_cert_deploy と共有）。 |

### 既定パラメータ（defaults/main.yml）

既定値の正本は `roles/unifi_backup_fetch/defaults/main.yml` である。本表は変数の存在と意味だけを示す。

| 変数 | 意味 |
|---|---|
| `cloudkey_host` | 接続先（ホスト名必須） |
| `unifi_backup_login_path` | ログイン API |
| `unifi_backup_download_path` | 生成 + DL API |
| `unifi_backup_dest_dir` | 保存先（末尾スラッシュなし） |
| `unifi_backup_tmp_path` | 同一 FS の一時ファイル |
| `unifi_backup_keep_generations` | 残す世代数 |
| `unifi_backup_freshness_max_seconds` | 鮮度ガードの許容秒 |
| `unifi_backup_download_timeout` | DL タイムアウト秒 |

## 8. 変更履歴

作成日: 2026-06-15
版: v1.0
対象: CloudKey Gen2 Plus (UniFi OS) のシステムバックアップ週次取得（unifi_backup_fetch role / playbook）

参照:

- docs/ai/core.md、docs/ai/policies/ansible_test_safety_policy.md
- docs/ai/policies/cert_renew_cloudkey_policy.md（CloudKey への非公開 API 認証方式を共有）
- docs/ai/reviews/unifi_backup_fetch/（要求仕様・実装・レビュー一式）


### 変更履歴

| 版 | 日付 | 変更内容 |
|---|---|---|
| v1.0 | 2026-06-15 | 初版。UniFi OS システムバックアップを週次取得し Synology NFS へ保存する方式を定義。pve1 実機で E2E 検証済み。 |
| v1.1 | 2026-07-25 | 標準8見出しへ再編し、孤立code fenceを修正。 |
| v1.2 | 2026-07-25 | pve1夏季平日シャットダウン運用対応(ADR-001)。実行ホストをpve1固定からpve1優先・pve2フェイルオーバーへ変更したことを反映。 |
| v1.3 | 2026-08-02 | 本文に埋め込まれていた実測日付を除去し、規則本文とUNIFI番号だけを残す整理を行った(`docs/ai/reviews/norm_docs_rationale_removal_round3/`)。CSRFヘッダー優先順位の実機確認事実(実測日を除いても事実自体は不変)から日付だけを除去した。許可・禁止・停止条件、UNIFI番号はいずれも変更していない。UNIFI番号の新設・退番はない |
| v1.4 | 2026-08-25 | UNIFI-019の`--check`意味論をTS-030後の停止assert方式へ改めた(旧文はTS-030導入前のまま残っていた)。UNIFI-014から`ubuntu_vm_patch_policy.md`「深夜リブートスケジュール」への参照(参照先はOperations Contextへ委譲済みで実体を持たない)と、実行時刻・曜日の実値を落とし、`roles/systemd_timers/defaults/main.yml`・`semaphore_schedules_catalog`へのポインタへ改めた。UNIFI-010の世代数実値(8)、UNIFI-012の鮮度ガード実値(60秒・pve2側500ms)、既定パラメータ表(§11)の既定値列を落とし、`roles/unifi_backup_fetch/defaults/main.yml`（pve2側は`docs/ai/policies/time_sync_check_policy.md` TIME-005）へのポインタへ改めた。 |
| v1.5 | 2026-08-25 | UNIFI-001とUNIFI-007の「cloudkey_cert_deployと共有」という文言を、共有範囲・正本が`cert_renew_cloudkey_policy.md`（CCK-008）であることを明示する形へ改めた。UNIFI-007のログインパス・TOKEN cookie・認証ヘッダー・`validate_certs: false`の重複規定文をCCK-008へのポインタへ置換し、CSRF導出（ヘッダー優先+JWT fallback）を自分の差分として明示した。規定文の意味は変えていない。 |
| v1.6 | 2026-12-20 | UNIFI-014の実行機構を、移行済みのSemaphore Scheduleに改めた(systemd timerと移行の注記を削除)。認証情報の保管pathの実値を本文と表から外し、変数名とVaultを正本とするCCK-020の書き方に揃えた |


<!-- UNIFI-017 -->
### 12. 実機検証状況（2026-06-15, pve1）

- ログイン 200 / CSRF はヘッダー（`X-CSRF-Token`）から取得（JWT fallback 不発）。
- 取得 → 鮮度ガード通過 → Synology 保存 → ローテーション → Slack 通知（#info）まで
  E2E 成功（`PLAY RECAP: failed=0 rescued=0`）。
- 保存例: `unifi_os_backup_1781526993574_<uuid>.unifi`（約 669KB, `0640` root, 1 世代）。
- 8 世代超の実削除は世代蓄積後に運用で確認する（ロジックはダミーデータ検証済み）。


<!-- UNIFI-018 -->
### 運用メモ

- CloudKey 側パスワードを変更したら、`ansible-vault edit` でこの変数を持つVaultファイルの
  `cloudkey_api_password` を更新する。無効資格では `/api/auth/login` が
  `403 AUTHENTICATION_FAILED_INVALID_CREDENTIALS` を返す（cloudkey_cert_deploy も同時に失敗する）。

<!-- UNIFI-025 -->
旧L217の孤立code fenceを除去した。このformat修正は規範内容を変更しない。
