# 計画: 週次の4製品をmonnieの月次full-upgradeの適用から外す

2026-12-28 (JST)、Coordinator。commit 1312f56 の続き。

## 決定(Yoshinobu、relay経由)

relayの問い「週次で見る4製品(Grafana、Loki、Alloy、unpoller)は月次から外す。次の月次確認は1月2日だから、それまでに直してもらう」への答え: 「3つともそれで、pushもOK」。

理由: 今のままでは、人が承認する月次のapplyでGrafana 13.3→13.4が入りうる。UV-096はGrafanaのマイナーを「承認の後で当てる範囲」に置いており、名指しの経路を通らない。期限は2027-01-02の月次確認。

## 前 / 後

| | 前 | 後 |
|---|---|---|
| 月次の判定(inspect) | 4製品も候補に含め、重要コンポーネントとして `REVIEW_REQUIRED` へ上げる(UV-084) | 4製品の候補は「週次のjobで扱う」として別に示し、Statusの判定に入れない |
| 月次の適用(apply) | 4製品もfull-upgradeで上がる | 4製品はfull-upgradeで上げない |
| 単製品ジョブ・週次ジョブ | hold中の製品は失敗する | 変わらない |

対象はmonnieだけ。Prometheusはapt管理外なので、もともと月次の適用に入らない(UV-039)。

## 方式

### 適用: 共有lockの中だけの一時hold

1. 月次のapplyは、monnieでは既に共有lock(`/run/lock/monnie-package-mutation.lock`)を取る。その中で、`apt-mark showhold` を記録し、4製品のうちholdされていないものだけを `apt-mark hold` する。
2. holdを付けた後に `apt-get -s full-upgrade` をもう一度流し、Inst / Remvの集合が、gateで人に見せた集合(4製品を除いたもの)と一致することを確かめる。**一致しなければ、full-upgradeを流さずに止める**(4製品を止めたことで依存の解決が変わり、人が見ていない変更が出る場合)。
3. full-upgradeの後、**このapplyが付けたholdだけを外す**。前からあったholdは残す。外すのはlockの解放より前。
4. full-upgradeのtimeout(rc 124 / 137)では、今と同じく共有lockを残して止まる。holdも残す(残ったholdは、単製品ジョブのhold検査が「holdを解いてから」と止めるので、気づかれずに進むことはない)。通知に、残したholdの製品名を足す。

単製品ジョブとのぶつかり: 単製品ジョブ・週次ジョブは共有lockを取ってからholdを確かめる。月次のholdはlockの中でしか存在しないので、正常の経路では見えない。見えるのは、上の4の異常終了のときだけで、その時は止まるのが正しい。

却下した案:
- **常時hold**(4製品を常にholdし、単製品ジョブが一時的に外す): 単製品ジョブのhold検査の意味が変わり、人が付けたholdと区別できなくなる。
- **apt pinning**(実行ごとのpreferencesで候補を抑える): 入っている版自体への優先度の効き方を実機で確かめる手段が今は無い。holdはdpkgの標準で、simulationにもそのまま効く。

### 判定: 4製品を候補から分ける

- `ubuntu-full-upgrade-simulate.sh` の出力から、monnieでは4製品のInst行を「週次のjobで扱う」へ分ける。Statusの判定(`classify.yml`)と件数は、分けた後の集合で行う。4製品だけが候補のときは `NO_UPDATES`。
- 通知と報告には、分けた4製品をold→newの版付きで1行ずつ示す(「週次のjobで扱う。月次では当てない」)。他の候補に埋めない。
- UV-084(主力serviceの候補を埋没させない)のmonnieのパターンから4製品を外し、Prometheusは残す。
- Remv行に4製品が出たとき(削除の候補)は分けずに残し、今までどおり `REVIEW_REQUIRED` にする。週次のjobは削除を扱わないため。

対象の製品の一覧は1か所に持つ: `roles/ubuntu_vm_full_upgrade/defaults/main.yml` に新しい変数を置き、`roles/monnie_package_update/defaults/main.yml` の製品表のpackage名と一致することを試験で確かめる(2つのroleの間で値を共有しない現行の形に合わせる)。

## 試験

- 判定: 4製品だけの候補 → `NO_UPDATES` と「週次で扱う」の表示。4製品+他 → 他だけで判定。4製品のRemv → `REVIEW_REQUIRED`。monnie以外のnodeは変わらない。
- 適用(既存の `test_monnie_package_lock.py` の流れを使うfixture): holdを付けて外す。前からあったholdは外さない。再simulationの集合が違えばfull-upgradeを流さない(holdは外し、lockも解放する)。timeoutでholdとlockが残り、通知に製品名が出る。
- 既存: `test_status_order.yml`、`apply_timeout`、task_flow一式、`run-tests.py`、`test_weekly.py`。

## Policy(文面の案は別に出す。Yoshinobuの承認まで書き込まない)

UV-096の末尾の「表に無いパッケージは、今までどおりmonthly full-upgradeで扱う」に、「表のapt製品は、monthly full-upgradeの適用で当てず、判定では別に示す」を足す。UV-084、UV-019、UV-085の表を合わせる。

## 止める所

commitの手前で止める。本番では流さない。

## 改訂1(計画査読の指摘を受けて、2026-12-28)

査読(Request Changes)の要点: 一時holdはdpkgのselectionに残るため、jobの中断・SSH切断・停電で外れずに残り、誰が付けたか分からないholdが週次ジョブを毎週止める(M1)。再simulationの比較の基準が定まらない(M2)。`simulation.inst / remv` を読む箇所が多い(M3)。正規表現と製品名の食い違い(M4)。holdした製品のRemv(M5)。代案として、実行ごとのpreferencesで入っている版に固定する方式(S1)が示された。

**方式をholdから、実行ごとのpin(S1)へ替える。** 上の「方式」節の一時holdと再simulationは採らない。

### ansyでの確認(2026-12-28、simulationだけ)

ansy(apt 3.2.1)で、入っている版に `Pin-Priority: 1001` を付けた一時ファイルを `-o Dir::Etc::Preferences=<file>` で渡して `apt-get -s full-upgrade` を流した。pinした2件(gpgv、ansible-core)だけがInstから消え、ほかの34件は変わらなかった。`/etc/apt/preferences.d/` の既存のpin(nodejs、nsolid、ubuntu-pro-esm-*)は、そのまま効いている。monnieのapt版と `/etc/apt/preferences` の有無は未確認。

### 方式

1. 対象はmonnieだけ。4製品のpackage名(完全一致)のうち、入っているものについて、入っている版に `Pin-Priority: 1001` を付けたpreferencesを、実行ごとの一時ディレクトリに作る。終わったら消す。ホストに残る状態は無い。
2. `-o Dir::Etc::Preferences=<一時ファイル>` を、判定のsimulation(`ubuntu-full-upgrade-simulate.sh`)と、applyの `apt-get full-upgrade` の両方に同じ形で渡す。判定とapplyが同じ解決になるので、再simulationと比較は要らない。applyは同じrunの中で判定をやり直してから当てる(今と同じ)。
3. **`/etc/apt/preferences` があるときは、判定を `BLOCKED` にする。** このoptionは既存のファイルを置き換えてしまうため。`preferences.d` は置き換えない。
4. 4製品の候補は、pinしないsimulationのInst行から完全一致で取り出し、「週次のjobで扱う」として別に示す(old→new)。simulationはpinあり・なしの2回になる。`apt-get update` は1回だけ流す。
5. Statusと件数、重要コンポーネント(UV-084)の判定、報告と通知の候補、applyの後の「適用」の表示は、pinありのsimulationの結果だけを使う。`simulation.inst / remv` を読む箇所は今のまま、pinありの結果を指す。4製品の行は新しい項目(例: `simulation.weekly_handled`)だけが持つ。
6. UV-084のパターン(`grafana.*` など)は変えない。pinするのは完全一致の4つだけなので、`grafana-<何か>` のような関連packageは今までどおり重要コンポーネントとして示される。
7. pinした製品がRemvに出るときは、pinありのsimulationにそのまま現れ、今までどおり `REVIEW_REQUIRED` になる。判定とapplyは同じ解決なので、Status gateを通ってapplyで外れることはない。

これで査読のM1(残る状態)、M2(比較の基準)、M5、m1〜m3(holdの順と残り)は生じない。M3は5で、M4は6で扱う。

### 試験(上の「試験」節を置き換える)

- `apt-get` のstubに `-o Dir::Etc::Preferences=` を渡したかどうかで出力を変える形を足す。simulateのscriptとapplyの両方が、同じpinファイルの中身(4製品と入っている版)を渡すことを確かめる。
- 判定: 4製品だけが候補 → `NO_UPDATES` と「週次で扱う」の表示。4製品+他 → 他だけで判定。`grafana-foo` は重要コンポーネントとして残る。unpollerの同じ版の候補(UV-023)だけのとき → 今と同じ扱い。`/etc/apt/preferences` があるとき → `BLOCKED`。入っていない製品はpinしない。
- 報告JSON、inspectの通知、applyの後の要約に「週次で扱う」の行があり、件数に入らないこと。
- monnie以外のnode(authy、quory、ansy)は、pinを作らず、出力も変わらない。既存の `test_monnie_package_lock.py` の `other_host`。
- `--check` のapplyはapplyのtaskに届かないので、applyの側はfixtureでしか確かめられない。
- 既存: `apply_timeout`(task名 `Run apt full-upgrade` とargvの `apt-get` を変えない)、`test_status_order.yml`(新しい変数を入力に足す)、task_flow一式、`run-tests.py`、`test_weekly.py`。

### Policy(文面の案は別に出す)

UV-096に「表のapt製品は、monthly full-upgradeの判定と適用で、入っている版に固定する。候補は判定で別に示す」を足す。UV-019、UV-085の表、UV-023(unpollerの同じ版の候補の扱い)を合わせる。UV-021 / UV-022(holdは表示だけ)は変わらない。

### 2つのroleの製品一覧

`ubuntu_vm_full_upgrade` 側にpackage名の一覧を持ち、試験で `monnie_package_update_products` のpackage名と一致することを確かめる(試験は `monnie_package_update/defaults/main.yml` を読む)。

## 改訂2(再査読の指摘を受けて、2026-12-28)

再査読(Request Changes)の要点: 判定のときの版でpinを作ると、判定とapplyの間に週次・単製品のジョブが製品を上げたとき、古い版のpinが残る。priority 1001ではダウングレードになる(N1)。unpollerの同じ版の候補(UV-023)は、pinの版が入っている版とrepositoryの版の両方に一致するので、Instに残りうる(N2)。

### ansyでの確認(2026-12-28、simulationだけ)

gpgv(入っている版 2.4.8-4ubuntu3.1、repositoryに 3 と 3.2)で、古い版 2.4.8-4ubuntu3 へのpinを試した。

| priority | 候補 | 結果 |
|---|---|---|
| 1001 | 2.4.8-4ubuntu3 | **ダウングレード1件**(査読のN1どおり) |
| 999 | 2.4.8-4ubuntu3.2 | ダウングレードしない。ただしpinが効かず、新しい版へ上がる |

入っている版へのpinは、999でも1001と同じ結果だった(改訂1の確認の2件が消え、ほかは変わらない)。

### 改める点

1. **priorityは999にする。** 古い版のpinでもダウングレードしない。
2. **applyでは、共有lockを取った後に、`dpkg-query` で読み直した版からpinを作り直す。** 判定のときのpinファイルは使わない。
3. **applyでは、lockの中でpinありの `apt-get -s full-upgrade`(`apt-get update` なし)を流し、4製品のInst / Remvが1件でもあれば、full-upgradeを流さずに止める。** 古いpinで新しい版へ上がる場合(上の表の999)、同じ版の候補(N2)、まだ見ていないpinの効き方を、ここで止める。止めたときはpinの一時ディレクトリを消し、lockを解放して通知する。
4. **判定でも同じ確認をする。** pinありのsimulationに4製品のInstが残るときは、Statusを `BLOCKED` にし、reasonに製品と版を書く。人がその月の扱いを決める。monnieのunpollerで同じ版の候補が今も出るかは、ansyからは確かめられない(apt を読むread-onlyの手段が無い)。2027-01-02の月次の判定で初めて分かる。出たら `BLOCKED` になって気づける。
5. pinファイルの中身を作るのは1か所(simulateのscriptのoptionか、scriptとapplyの両方が使う小さなscript)にする。一時ディレクトリは `mktemp -d`(root、0700)。inspectではscriptの中で作って `trap` で消す。applyではlockの中のtaskで作り、`always` でlockの解放より前に消す。timeoutでlockを残すときも消す。
6. `dpkg-query` の失敗や、入っているはずの製品の版が空のときは、空のpinで進めず `BLOCKED`(判定)/ 停止(apply)にする。入っていない製品はpinしない。
7. `/etc/apt/preferences` の有無に加えて、`apt-config dump` で `Dir::Etc::Preferences` の実効値が既定(`preferences`)であることを確かめる。違えば `BLOCKED`。monnieだけで確かめる。reasonに、何をすれば通るかを書く。
8. scriptは収集だけを行う(既存のheaderの規律)。pinなしのInst行は全件出し、4製品の取り出しと判定はAnsible側(`classify.yml`)で行う。pinあり・なし2回のsimulationのrcを両方出し、どちらかが失敗なら `BLOCKED`。`simulation.inst / remv / *_detail / phased_*` はpinありから作る。
9. 重要コンポーネントの表示の行(`Prometheus/Grafana/Loki/unpoller監視基盤`)は、4製品が別の行に出ることが分かるようlabelを改める。
10. Operatorが起動するapply(UV-095)も同じplaybookを通るので、同じ扱いになる。
11. `-o Dir::Etc::Preferences=...` は `apt-get` の後ろに置き、task名 `Run apt full-upgrade` は変えない(`apply_timeout` の試験の前提)。

### 試験(改訂1の試験に足す)

- 判定とapplyの間に入っている版が変わった(`dpkg-query` のstubの答えを変える): ダウングレードもアップグレードもせず、3で止まる。
- pinありのsimulationに4製品のInstが残る: 判定は `BLOCKED`、applyは止まる。
- `ubuntu-full-upgrade-simulate.sh` を実際に流すfixture(PATHに `apt-get`、`apt-cache`、`apt-mark`、`dpkg-query`、`apt-config` のstub): `apt-get update` が1回だけ、simulationが2回。pinファイルの中身(入っている製品だけ、`3.3.1+git` やepochを含む版、priority 999)、ディレクトリのmode 0700、終わったら消えること。
- pinファイルを作れない(`dpkg-query` の失敗、空の版): `BLOCKED` / 停止。
- 一時ディレクトリの後始末: 成功、aptの失敗(rc 100)、timeout(rc 124 / 137)、applyの前の失敗。
- `/etc/apt/preferences` がある、`Dir::Etc::Preferences` が別の値: monnieだけ `BLOCKED`。
- 人が付けた `apt-mark hold` とpinが重なっても、holdはそのまま残る。
- 報告JSON・inspectの通知・applyの後の要約: 「週次で扱う」の行があり、件数に入らない。

## 改訂3(3回目の査読: 条件付きで実装へ進めてよい、2026-12-28)

- **C1: 4製品のRemvも、判定で `BLOCKED` にする。** 改訂1の7(Remvは `REVIEW_REQUIRED`)は取り下げる。applyのlockの中の確認でも止まる。
- **C2: 同じ版の候補(old と new の版の文字列が同じ)は、判定でもlockの中の確認でも止めない。** 「同じ版の候補」として今と同じく表示し(UV-023)、full-upgradeがそのpackageを入れ直すことは受け入れる(今も毎月起きていること)。版が変わらないので、「月次で4製品の版を変えない」という決定の範囲に入る。版の違うInstと、Remvは止める。monnieでの実際の出方は、ansyからは確かめられない(aptを読むread-onlyの手段が無く、ansibleの直接実行もしない)。
- m1(4製品以外の候補が判定とapplyの間に変わる): 既存の隙間で、今回は扱わない。
- m2: `apt-config dump` の名前は大文字小文字を区別せずに比べ、`Dir::Etc` も既定であることを確かめる。項目名は実装で決め、記録003に書く。
- m3: 一時ディレクトリ(root、0700)でaptがpreferencesを読めることは、fixtureでは確かめられない。最初の月次の判定で分かる(読めなければpinが効かず、4製品のInstが残って `BLOCKED` になる)。
- m4: lockの中の確認で止めたときは、timeoutの経路と同じく `#patches` へ `status: error` で通知する。先に入れたmuteは消さない(aptの失敗の経路と同じ)。
- m5: pinの一時ディレクトリを消すtaskは、`apply_result` の有無に依らず、lockの解放の前に置く。
- 試験: 再査読の「Test gaps still open」1〜9を加える(10は上のとおり実ホストのため行わない)。simulateのscriptのfixtureは `run-tests.py` 相当の入口から流れるようにする。
