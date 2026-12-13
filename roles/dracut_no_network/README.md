# dracut_no_network

initramfs で不要なネットワークが動かないよう、設定1ファイルだけを配置する。
配置先の正本は [vars/main.yml](vars/main.yml)、内容の正本は
[files/90-no-network.conf](files/90-no-network.conf)。root:root / 0644 で配置する。
initramfs の再生成、再起動、handler は持たない。

```bash
scripts/safe-ansible-check.sh playbooks/dracut_no_network.yml -e target_host=sandbox --check --diff
# 適用判断後、本番実行基盤から1台ずつ実行する
ansible-playbook playbooks/dracut_no_network.yml -e target_host=sandbox
```

`target_host` は ansy / monnie / authy / quory または `sandbox_nodes` の
inventory hostname 1つを指定する。パターンと省略は接続前に拒否する。
localhost の事前検査が必要なため `--limit` を使わず、この引数で対象を選ぶ。
安全区分は呼び出し元 playbook のヘッダを参照。

`--check` でも cmdline、findmnt のルート種別、dpkg の導入状態、crypttab、
`/etc/dracut.conf` と `/etc/dracut.conf.d/*.conf` を読み取る。
配置対象自身と `/usr/lib/dracut/dracut.conf.d/` は設定検査から除外する。
ネットワーク起動を要求する設定・パッケージがあれば、停止理由を表示して配置前に失敗する。
`dracut-network` と `open-iscsi` の導入だけでは停止しない。
dracut-core 未導入、設定ディレクトリ不在、観測失敗、パッケージの不完全な導入状態も停止する。

設定ファイルを source せず、filter が静的な代入（`=` / `+=`）、引用符、コメント、
セミコロン、行継続を解析する。変数展開・コマンド置換・source・条件式などは
判定不能として停止する。既存設定の動的な評価は行わない。
配置後も既存 initramfs は変わらず、次回の正規の生成経路で設定が使われる。

`ubuntu_ipv6_disable` の verify は配置先の定義を参照し、有無を report へ記録する。
欠落の警告は既存のIPv6検証の合否を変えない。

自己検証（実ホストへの接続なし）:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/dracut_no_network/tests -v
```

filter / sensor の単体テストと、decoy inventory の経路テストを含む。
経路テストは role を `/tmp` へコピーし、観測のみ fixture に置換する。
配置先と owner/group をテスト実行者用へ差し替え、実際の copy module により
差分のみの check、2回目 changed=0、停止時の配置未到達を確認する。
実機の root 所有確認と sandbox の受入条件は Tester が別途確認する。
