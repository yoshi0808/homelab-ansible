# 本番初回の観測(AC1、2026-12-05)

状態: 観測結果(Coordinator)

kernelの更新で再起動した最初の週次パッチ(Semaphoreジョブ #2125、`UN-SAFE: Proxmox patch weekly full`)で、古いkernelの削除が本番で初めて動いた。requirement 10章「どこで観測するか」のAC1を、Coordinatorが状態を変えない手段で確かめた。

## 確認した手段

- `ssh quory-investigate semaphore-query task-time 2114`〜`2130`: ジョブの特定
- `ssh quory-investigate semaphore-query task-output 2125`: ジョブ出力(3354行)
- `ssh pve1-investigate` / `ssh pve2-investigate` の `kernel-status` と `pkg-list 'proxmox-kernel-*'`: 削除後の状態
- Slack `#patches` の pve1 完了通知(Yoshinobuが会話へ貼付)
- 比較の基準: `2026-11-28_001_requirement.md`(R2・R11)、`2026-11-28_001a_measured_output.md`、`2026-11-28_002_plan_review.md`

## 結果

### ジョブ

- #2125: 2026-12-05 06:00〜06:32 JST、status `success`。PLAY RECAP は `failed=0`(localhost / pve1 / pve2)。適用順は pve2 → pve1。
- 両nodeとも、収集 → 評価 → dpkg / apt の simulation → 検証 → purge(切り離し起動)→ 完了待ち → 事後収集 → 検証 → `Mark fully verified cleanup as removed` を通った。中断・abort の task は skip されている。

### 削除後の状態(R2との一致)

| node | running | 残った `proxmox-kernel-*-pve-signed`(`ii`) | `reboot-required` |
|---|---|---|---|
| pve1 | 7.0.14-32-pve | 6.17.13-21 / 7.0.14-30 / 7.0.14-32 | no |
| pve2 | 7.0.14-32-pve | 6.17.13-21 / 7.0.14-30 / 7.0.14-32 | no |

- `/boot/vmlinuz-*` も両nodeとも同じ3つだけ。
- 2026-11-28 の `proxmox-boot-tool kernel list` は両nodeとも Automatically selected = `6.17.13-21 / 7.0.14-28 / 7.0.14-30`。新しいkernel `7.0.14-32` が入ったことで新しい側が1つずれた集合と、残った3つは一致する。**今回の `proxmox-boot-tool kernel list` そのものは見ていない**(dispatchに語彙が無い)。一致は削除後の `ii` 集合と、11/28の実測からの推移で判断した。

### 件数(pve1 の完了通知)

- 通知: `kernel cleanup: removed` / `削除件数: 31` / `削除範囲: 6.17.2-1-pve ～ 7.0.14-28-pve` / `残したkernel: 6.17.13-21-pve, 7.0.14-30-pve, 7.0.14-32-pve`
- 31件の内訳の見立て: 11/28時点の `ii` 29件 + 今回の 7.0.14-32 − 残した3件 = `ii` 27件と、11/28に pve1 で観測した `rc` 4件(R11で削除対象)の合計。**内訳そのものは apply report JSON にあり、ansyからは読めないため件数の一致で判断した。**
- pve2 の完了通知の本文は見ていない。pve2 の削除後の状態は上表のとおり pve1 と同じ。

### 所要時間

- 完了待ちの `async_status` 照会(5秒間隔)の再試行回数から: pve2 32回(約2分40秒)、pve1 26回(約2分10秒)。上限(purge timeout 1800秒 + 30秒)に対し十分な余裕がある。
- pve2 の root filesystem 使用率は、適用前の post-healthcheck 4% から、削除後の healthcheck 2% へ下がった。

### hook出力と通知の長さ

- hookの出力はジョブのログにも通知にも出ない(apply report JSON側)。**直接は見ていない。** hookが失敗した場合は事後検証が `broken` → FAILED になる作りのため(`2026-11-28_003_implementation.md` 2・7)、SUCCESS終了をもって失敗が無かったと判断した。
- pve1 の完了通知は Phase 1〜6 で約70行。Phase 6 は5行に収まっており、削除31件の版を列挙せず範囲で示している。

## 判定

AC1 は満たされた。残した集合はR2どおりで、削除は検証を通り、通知に件数・範囲・残した版が載り、playは終了コード0で終わった。
