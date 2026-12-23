# hgwbase

PC を家庭用のルーター (HGW) にする、Debian 13 ベースのインストーラーです。
**インターネットが無くても、USB メモリだけで入ります。** ONU につなぐと、日本の IPv4 over IPv6
サービス (v6プラスなど) に [mapeced](https://github.com/negineri/mapeced) が自動で接続します。

- 入るのは普通の Debian です。設定は systemd-networkd、systemd-resolved、nftables、mapeced の
  標準の設定ファイルで、独自の常駐プログラムや Web の管理画面はありません
- 自分の設定、パッケージ、スクリプトを USB メモリで持ち込めます ([docs/site.md](docs/site.md))

> [!NOTE]
> Debian プロジェクトの公式の製品ではありません。v6プラスなどのサービスの提供元とも関係ありません。
> 仮想マシンと疑似的な ISP で試験していますが、実際の回線での動作はまだ確認していません。

## 対応する回線

| `service` | サービス | 入力するもの |
| --- | --- | --- |
| `mape` | v6プラス、OCN バーチャルコネクト (MAP-E) | なし |
| `fixed-ip` | v6プラス 固定 IP サービス | 固定 IPv4 アドレス、BR のアドレス、インターフェース ID |
| `dslite` | DS-Lite (transix など) | AFTR のホスト名 (DHCPv6 で配られるなら不要) |

IPv6 の受け取り方は、ひかり電話の契約があるかフレッツ 光クロスなら `pd` (DHCPv6-PD)、
それ以外は `ra` (RA の /64) を選びます。

## 必要なもの

- x86_64 の PC。有線の NIC が 2 つ以上、ディスク 8 GB 以上、メモリ 2 GB 以上。Secure Boot は有効のままでかまいません
- 2 GB 以上の USB メモリ

## 使い方

1. [Releases](https://github.com/negineri/hgwbase/releases) から ISO を取り、`SHA256SUMS` と照合して
   USB メモリに書きます。

   ```bash
   sha256sum -c SHA256SUMS --ignore-missing
   sudo dd if=hgwbase-<バージョン>-amd64.iso of=/dev/<USB メモリ> bs=4M conv=fsync status=progress
   ```

2. PC を USB メモリから起動し、`Install hgwbase` を選びます。**選んだディスクの中身は消えます。**
   聞かれるのは、管理ユーザー `hgw` のパスワード、消すディスク、書き込みの確認です。
   `Running preseed...` のまま数分止まって見えるのは、パッケージを入れているところです。
3. USB メモリを抜いて再起動すると、初回だけ設定の画面が出ます。WAN と LAN のポート、サービス、
   LAN のアドレスを答えると、ルーターとして動き始めます。
4. WAN のポートを ONU につなぎます。つなぐのは設定の前でも後でもかまいません。

LAN 側の端末には DHCP でアドレスを配ります。ルーターには LAN からだけ
`ssh hgw@192.168.1.1` で入れます。

## 設定を変える

```bash
sudo hgwbase-config wizard   # 画面で答え直す
sudoedit /etc/hgwbase/config.toml   # または直接書く
sudo hgwbase-config apply
```

```toml
[wan]
interface = "enp1s0"
service = "fixed-ip"  # mape / fixed-ip / dslite
ipv6 = "pd"           # pd / ra

[fixed_ip]            # service = "fixed-ip" のとき
address = "203.0.113.10"
br = "2404:9200:225:100::65"
interface_id = "::12:3456:789a:bc00"

# [dslite]            # service = "dslite" のとき。書かなければ DHCPv6 で受け取る
# aftr = "gw.transix.jp"

[lan]
interfaces = ["enp2s0", "enp3s0"]  # 1 つのブリッジ (lan0) にまとめる
address = "192.168.1.1/24"
```

作られるのは次のファイルです。手で直したファイルがあると `apply` は止まり、上書きしません
(`--force` で上書きします。元のファイルは `.hgwbase-old` に残ります)。

| ファイル | 内容 |
| --- | --- |
| `/etc/systemd/network/*-hgwbase-*` | WAN、LAN のブリッジと DHCP サーバー、トンネル (`wan4`) の経路 |
| `/etc/systemd/resolved.conf.d/hgwbase.conf` | LAN 向けの DNS。ISP の DNS サーバーに転送する |
| `/etc/sysctl.d/90-hgwbase.conf` | DNS を IPv6 の TCP でも受けるための設定 |
| `/etc/nftables.conf` | WAN から入る通信を既定で落とすファイアウォール、固定 IP の NAT |
| `/etc/mapeced/config.toml` | IPv4 over IPv6 のトンネル |

VLAN などを足すときは、`/etc/systemd/network/` に別の名前のファイルを置きます。1 つの YAML に
まとめて書きたいときは、同梱の [networkctl-yaml](https://github.com/negineri/systemd-networkd-yaml) が使えます。
`networkctl-yaml apply --sync` は `/etc/systemd/network/` の既存のファイルを全部消すので、
hgwbase の設定に足すときは `--sync` を付けないでください。

## 更新

Debian のセキュリティ更新は unattended-upgrades が自動で入れます (再起動はしません)。
hgwbase と mapeced は apt のリポジトリが無いので、新しい deb を手で入れます。

## 制限

- PPPoE には対応していません
- ポート開放の設定は `/etc/nftables.conf` を直接直します。MAP-E で外から使えるポートは、割り当てられた範囲だけです

## ISO を作る

Debian か Ubuntu で `xorriso`、`apt-utils`、`debian-archive-keyring` を入れて動かします。

```bash
scripts/build-iso.py --version 13.$(date +%Y%m%d) -o hgwbase.iso
sudo tests/e2e.py hgwbase.iso   # QEMU に入れて試す (KVM が要る)
```

試験の内容は [tests/e2e.py](tests/e2e.py) にあります。必要なパッケージは
[.github/workflows/build.yml](.github/workflows/build.yml) を見てください。

## 含まれるソフトウェアとライセンス

このリポジトリのファイルは [MIT License](LICENSE) です。ISO は Debian 公式の netinst に、
Debian のパッケージ (CPU のマイクロコードと NIC のファームウェアを含む) と mapeced、networkctl-yaml、hgwbase を
足したものです。それぞれのライセンスは、入れたあとの `/usr/share/doc/<パッケージ>/copyright` にあります。

どのパッケージのどのバージョンが入っているかは、各 Release の `.packages.txt` にあります。Debian のパッケージの
ソースは、同じバージョンのものを [snapshot.debian.org](https://snapshot.debian.org/) から取れます。

Debian は Software in the Public Interest, Inc. の登録商標です。
