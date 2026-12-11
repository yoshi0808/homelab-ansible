# monnie への適用結果(AC4)

2026-12-09。実行は Yoshinobu(quory の yoshi の端末)、記録は Coordinator。report は dispatch の `report-show ubuntu_ipv6_disable monnie <file>` で読んだ。コードは `edebaa7`(r5)。

## 結果

| 区分 | report | 結果 |
|---|---|---|
| 適用前 verify | `330a2fdd159348f8bfb75dccd3741571.json`(21:02) | IPv6 の2項目以外すべて合格 |
| R3c | — | pve2 の root で `qm guest exec 211 -- /bin/true` → `exitcode: 0`(Yoshinobu) |
| 適用 | `95ecc475c732470fadcd7809f620d10a.json`(21:05) | `status=applied`、全項目合格 |
| 再起動後 verify | `e977924694d540b19cc234a9368af37a.json`(21:11) | `status=verified`、全項目合格。SSH rc=0、3000(controller)400、3100 / 9090 / 9130(target)200、syslog の Loki 照合 2 行、`pending` 無し |

## 途中の失敗

- 適用前 verify の初回(r4 のコード)は、制御ノードから 3100 へ届かず観測スクリプトが例外終了した。r5(`_015`〜`_017`)で直した。
- r5 適用前 verify の1回目(`44eab5f9...`、20:59)と、再起動後 verify の2回(`2fb71633...` 21:07、`1f7c4f55...` 21:08)は、Loki の `/ready` が 503(`Pattern Ingester not ready: waiting for 15s after being ready`)で不合格になった。再起動後の2回は Loki の起動(21:06:51)から2分以内で、その後 21:09〜21:11 に 10 秒おき 12 回の問い合わせはすべて 200 だった。適用前の 503 は Loki が 14 時間以上稼働していたときに出ており、原因は調べていない。
- 再起動直後の verify(`5bb2d056...`、21:06)は確認項目を取る前に止まった。monnie の再起動中だったと見られる(未確認)。

## Coordinator の判断(AC5 との関係、2026-12-11 追記)

再起動後 verify の不合格2回(21:07、21:08)は、いずれも Loki の `/ready` が 503 を返した1項目だけで、IPv6 の項目(アドレス、sysctl)、サービス、待ち受け、IPv4 の SSH・HTTP(3100 以外)・syslog の Loki 照合はすべて合格していた。503 の本文は Loki 内部の Pattern Ingester の起動待ちで、Loki の起動(21:06:51)から2分以内だった。21:09〜21:11 の 12 回の問い合わせはすべて 200、同じ起動のまま 21:11 の verify は全項目合格した。**IPv6 の無効化に起因する問題ではないと判断し、AC5 の「問題」に当たらないものとして、monnie を戻さずに次のホストへ進んだ。** 適用前に一度出た 503(20:59、Loki 稼働 14 時間後)の原因は調べておらず、IPv6 の適用前に出ているため本案件の判断には影響しない。

## R3c 証跡の時刻(2026-12-11 追記)

適用 report の `recovery_evidence.checked_at` は `2026-12-09 HH:MM JST` のままである。Coordinator が渡した記入例の置き換え箇所が残った。guest-exec の確認(`qm guest exec 211 -- /bin/true` → exitcode 0)は、21:02 の適用前 verify と 21:05 の適用の間に Yoshinobu が行い、会話で結果を受け取った。
