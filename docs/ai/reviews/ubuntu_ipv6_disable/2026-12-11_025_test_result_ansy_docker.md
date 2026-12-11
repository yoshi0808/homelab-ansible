# test_result: ansy で Docker の network / container を新規作成した後の IPv6 (AC2 の一部)

- 日時: 2026-12-11 16:09〜16:12 JST(ホスト時計)
- 対象: ansy(ローカル実行、状態を変えない確認のみ)。ansy 起動は 2026-12-09 16:43:39(`uptime -s`)
- 実施者: Tester
- 結果: **PASS**(項目1・3)、項目2は事実記録のみ(合否対象外)

## 前提の現物確認

- `ipv6probe-net`(id 8eda7ef0c645、driver bridge、`EnableIPv6=false`、IPv4 のみの IPAM)は 2026-12-11 16:09:07 JST 作成。
- `ipv6probe`(alpine)は同日 07:09:10Z(=16:09:10 JST)開始、`Up`。依頼どおり新規作成のもの。ansy の起動(12/9)より後なので、再起動後に作られた network / container である。
- 既存: `docker0`(NO-CARRIER、container 無し)、`agmsg_default`(br-6e26296fc79d、container 2つ)。
- 一般ユーザー yoshi は docker.sock へ権限が無く(`permission denied`)、`sudo`(NOPASSWD)経由で `docker inspect` / `network ls` / `ps` と `nsenter -n` の読み取りだけを行った。create / rm / exec による変更はしていない。

## 項目1: ホスト側(合否対象)

実測(`ip -6 -o addr show dev <if>`、`/proc/sys/net/ipv6/conf/<if>/disable_ipv6`)。

| インタフェース | 種別 | IPv6アドレス数 | disable_ipv6 |
|---|---|---|---|
| docker0 | 既存 bridge | 0 | 1 |
| br-6e26296fc79d | 既存 bridge(agmsg_default) | 0 | 1 |
| veth0070dd3 | 既存 veth | 0 | 1 |
| vethc3e3522 | 既存 veth | 0 | 1 |
| **br-8eda7ef0c645** | **新規 bridge(ipv6probe-net)** | **0** | **1** |
| **veth2bdab4b** | **新規 veth(ipv6probe のホスト側、master=br-8eda7ef0c645、`@if8` が container の eth0 と対応)** | **0** | **1** |
| eth0 | 物理 | 0 | 1 |
| lo | loopback | 1(`::1`のみ) | 0(設計どおり。lo は対象外) |

- `ip -6 addr show` 全体の出力は `lo` の `::1/128` のみ。link-local(fe80::)も無い。
- `net.ipv6.conf.all.disable_ipv6 = 1`、`net.ipv6.conf.default.disable_ipv6 = 1`。
- 新規インタフェース(br-8eda7ef0c645 / veth2bdab4b)は作成時に `default=1` を継承して 1 になっている。再起動前(2026-12-09 16:39 の `729eae...json`、`all=0`/`default=0`)には bridge / veth に fe80:: が付いていた対照があり、同じ構成で今回は付いていない。
- 判定: 新規 bridge / veth、既存の docker0 / br-* / veth のいずれにも IPv6 アドレス無し、実効値も全て 1。**PASS**。

## 項目2: container 内から見た IPv6(合否対象外・事実記録)

`nsenter -t <pid> -n` で ipv6probe(PID 2741235)の netns を読み取り。

- `ip -6 addr`: `lo` の `::1/128` のみ。`eth0`(@if8)に IPv6 アドレス無し。IPv6 route も無し。
- `net.ipv6.conf.all.disable_ipv6 = 0`、`default = 0`、`eth0 = 1`。
- 所見: container の netns ではホストの sysctl(all/default=1)は引き継がれず all/default は 0 だが、`eth0` は 1 で IPv6 アドレスは付いていない。network が `EnableIPv6=false` のため Docker 側が eth0 を無効化していると推測される(推測、Docker の挙動そのものは未確認)。

## 項目3: 再起動後 verify の report

`ssh quory-investigate report-list ubuntu_ipv6_disable ansy` と `report-show` で3本を読み取り。

| report | mode | status | 収集時刻 | 備考 |
|---|---|---|---|---|
| 894ecaf653b04804a561980e2e6e2fed.json | verify | **verified** | 2026-12-09 16:47:57 | phase=再起動後、`error=""`、`checks.ok=true`(items の failed_units / ipv4_services / ipv6_addresses / ports / qnetd / services / sysctls が全て true)、after.addresses は `lo` の `::1` のみ、after.sysctls は all/default/docker0/br-*/veth/eth0=1、docker・semaphore active。起動(16:43:39)より後の収集であり再起動後と整合 |
| 729eae7f7de846bf8bdd542b7951490e.json | verify | failed | 2026-12-09 16:39:17 | 適用前(sysctls 全て0、fe80::あり)。適用前の事前検証として失敗は想定どおり |
| 6bbc9b5572844fc481363c1c319815df.json | apply | applied | 2026-12-09 16:40:26 | 適用の記録 |

- 判定: 再起動後 verify は `status=verified`。**PASS**。

## 未確認・残存リスク

- 本実測は ansy 上で、起動後に1回作った network / container の1回分である。`docker network rm` → 再作成、docker サービス再起動後の再作成は見ていない(依頼範囲外)。
- `/etc/docker/daemon.json` 等の Docker 設定は読んでいない。したがって「IPv6 が戻らない」理由が sysctl `default=1` の継承だけによるのか、Docker 側の設定も効いているのかは切り分けていない。
- 894ecaf の verify は 12/9 時点のもので、ipv6probe-net / ipv6probe を含まない(当時存在しなかった)。新規作成後の状態は本記録の実測だけが根拠。
- container 側 all/default=0 は仕様確認が取れていない(上記推測)。
- 本テストは ansy だけが対象。他ホストの Docker は対象外。
- 片付け(ipv6probe / ipv6probe-net の削除)は未実施。報告時点で container は稼働中(`sleep 1800` により約30分後に終了、`--rm`)。network は container 終了後も残るため Coordinator が `docker network rm ipv6probe-net` を要する。
