# 設定やパッケージを持ち込む

インストールのときに、自分のファイルを一緒に入れられます。人の操作を減らすことも、標準の構成を
丸ごと自分のものに置き換えることもできます。

## 置き方

次のどちらかで渡します。両方あれば ISO の中を使います。

- **USB メモリ**: ラベルを `HGWBASE` にした FAT32 のボリュームの一番上に置き、インストーラーの USB メモリと
  一緒に挿しておく。ISO を作り直さなくてよい
- **ISO の中**: `scripts/add-site.sh hgwbase.iso site/ my-hgw.iso` で、配布の ISO に足す

## ファイル

どれも無くてかまいません。上から順に使います。

| ファイル | いつ | 内容 |
| --- | --- | --- |
| `preseed.cfg` | インストールの始め | Debian のインストーラーの応答。`installer/preseed.cfg` に重ねる。使い終わったら消す |
| `debs/*.deb` | パッケージを入れるとき | 追加で入れる deb。依存関係の deb も一緒に置く |
| `config.toml` | インストールの終わり | `/etc/hgwbase/config.toml` になる。初回の設定の画面が出なくなる |
| `authorized_keys` | インストールの終わり | 管理ユーザーの SSH の公開鍵 |
| `setup.sh` | インストールの最後 | 入れたシステムの chroot で、root で動く。サービスは動いていない |
| `firstboot.sh` | 初回の起動 | root で動く。成功する (終了コード 0) まで、起動のたびに動く |

全体は `/var/lib/hgwbase/site` に写るので (root だけが読める)、`setup.sh` と `firstboot.sh` からは
ほかのファイルも使えます。

**`firstboot.sh` があると、`config.toml` の反映と設定の画面はどちらも動きません。** 標準の構成も使うなら、
`firstboot.sh` の中で `hgwbase-config apply` を呼びます。途中で再起動したいときは、どこまで進んだかを
自分で記録し、`systemctl reboot` のあとに 0 以外で終わります。

`firstboot.sh` の標準出力は画面 (tty1) に出ます。後から `journalctl` で見たいものは、`systemd-cat` などで
journal にも送ってください。

## 例: 操作なしで入れる

`preseed.cfg` に、聞かれることの答えを書きます。**書いたディスクは確認なしで消えます。**

```text
d-i passwd/user-password-crypted password <mkpasswd -m yescrypt の出力>
d-i partman-auto/disk string /dev/nvme0n1
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i finish-install/reboot_in_progress note
```

## 例: 自分の構成に置き換える

FRR や Kea を使う構成を Ansible で管理しているなら、`debs/` にそれらと `ansible-core` を、
ほかにロールと設定を置き、`firstboot.sh` から自分自身に流します。

```bash
#!/bin/bash
set -euo pipefail
site=/var/lib/hgwbase/site
ansible-playbook -i localhost, -c local "$site/playbook.yml"
```

`systemd-networkd` の設定を [networkctl-yaml](https://github.com/negineri/systemd-networkd-yaml) の
YAML で持っているなら、`networkctl-yaml apply --sync "$site/network.yaml"` で丸ごと置き換えられます。

## 注意

持ち込みのファイルにパスワードや鍵を書いたときは、USB メモリと、それを入れた ISO も秘密として扱ってください。
