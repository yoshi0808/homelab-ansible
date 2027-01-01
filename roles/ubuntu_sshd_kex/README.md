# sshdの鍵交換を絞る

sshdが受け付ける鍵交換を、耐量子の方式と `curve25519-sha256` だけにする。P-256とDHは受け付けなくなる。変えるのは `/etc/ssh/sshd_config.d/01-homelab-kex.conf` の1行だけで、ホスト鍵とログイン用の鍵には触れない。

| 入口 | 対象 | 残す方式 |
|---|---|---|
| `playbooks/ubuntu_sshd_kex.yml` | sandbox / ansy / monnie / authy / quory | 耐量子の3つと `curve25519-sha256` |
| `playbooks/proxmox_sshd_kex.yml` | pve1 / pve2 | 耐量子の3つだけ |

1回に1台を `-e target_host=` で明示する。同じホストに同時に流さない。下の例と説明は、ことわりが無ければ両方に当てはまる。

```bash
# 今の値と予定だけを見る
scripts/safe-ansible-check.sh playbooks/ubuntu_sshd_kex.yml -e target_host=sandbox --check
# 入れる
ansible-playbook playbooks/ubuntu_sshd_kex.yml -e target_host=sandbox
# 外して、OpenSSHの標準へ戻す
ansible-playbook playbooks/ubuntu_sshd_kex.yml -e target_host=sandbox -e rollback=true
```

本番のホストは、quoryのSemaphoreのテンプレート `SEMI-SAFE: Ubuntu sshd kex` から流す。`node` で1台を選び、戻すときは `rollback` を `true` にする。Proxmoxは `UN-SAFE: Proxmox sshd kex` を使う。

ansyをansy自身から流すときは `-c local` を足す。

## 動き

1. 今の設定を読み、対象と実行元のOpenSSHが、入れる方式をすべて知っていることを確かめる。知らなければ何も変えずに止まる。
2. 対象の上で、元へ戻すタイマーを先に仕掛ける。そのあとで設定を置き、`sshd -t` と実効値を確かめてreloadする。今の接続は切れない。
3. 新しい接続でログインし直し、外から方式を1つずつ出して、選ばれる方式と断られることを確かめる。対象が自分自身のとき(Semaphoreからのquory、`-c local` のansy)はログインのし直しにならず、鍵交換だけを外から確かめる。
4. 全部合えば確定し、タイマーを止める。合わなければ、すぐ元へ戻して失敗で終わる。
5. SSHでつながらなくなったときは、playbookは到達不能で終わり、対象が300秒(`ubuntu_sshd_kex_restore_seconds`)で自分で元へ戻る。戻せなければ1分ごとに試し直す。手で直すときは、上書きされないように、先に `systemctl stop ubuntu-sshd-kex-restore.timer` を行う。失敗か到達不能で終わったら、次のホストへ進まない。

すでに入っていれば何も変えず、3の確かめだけを行う。確定の前に再起動したときは、起動の途中、sshdが動く前に元へ戻る。それでもつながらなければ、コンソールで `/etc/ssh/sshd_config.d/01-homelab-kex.conf` を消し、`systemctl reload ssh` を行う。

`rollback=true` は設定を消す。版を選ぶ `rollback_to` は無い。中身がrepoの値1つだけで、前の値はrepoの履歴から入れ直せるためである。

## Proxmoxで足している確かめ

レプリケーションとVMの移動は、node同士のrootのsshを使う。そこで、Proxmox自身が使うのと同じコマンドで、両方向ともログインし、耐量子の方式が選ばれることを確かめる。変える前と、確定の前の2回行う。

- 変える前に合わなければ、何も変えずに止まる。rootの個人のssh設定の影響も、ここで分かる。
- 確定の前に合わなければ、元へ戻す。
- VMの移動かレプリケーションが動いている間は始めない。
- 相手のnodeが止まっていると始まらない。

`rollback=true` では、この確かめを行わない。node同士がつながらないときや、相手が止まっているときにも戻せるようにするためである。戻したあとは、次のレプリケーションが成功したことを見る。

片方のnodeだけに入れた状態でも、node同士はつながる。耐量子の方式は、標準の設定でも最初に選ばれるためである。

入れたあとは、次のレプリケーションが成功したことを見る。

## 選ばれる方式

選ばれるのは、**クライアントが並べた順で、最初に合ったもの**である。P-256を先頭に置くクライアントも、その次が耐量子の方式なら耐量子になる。`curve25519-sha256` を耐量子より先に並べるクライアントは、残しているあいだ curve25519 になる。

## curve25519を外す

`defaults/main.yml` の `ubuntu_sshd_kex_classical` を `[]` にして、1台ずつ流し直す。外す条件は案件の記録(`docs/ai/reviews/ubuntu_sshd_kex/2027-01-01_001_plan.md`)にある。

## OpenSSHの版を上げるとき

ここに書いた方式が新しい版から消えると、sshdは設定エラーで起動しない。Ubuntuのリリースを上げる前に、新しい版の `ssh -Q kex` に全部あることを確かめる。

## 試験

```bash
python3 -B -m unittest discover -s roles/ubuntu_sshd_kex/tests -p 'test_*.py'
```
