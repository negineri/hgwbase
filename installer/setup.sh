#!/bin/bash
# late.sh が、入れたばかりのシステムの chroot で動かす。サービスは動いていないので、
# パッケージと初回の起動の準備だけをする
set -euo pipefail

installer=/var/lib/hgwbase/installer
site=/var/lib/hgwbase/site
export DEBIAN_FRONTEND=noninteractive

# ISO に入れた deb だけを見る。ISO を作ったときの最新なので、netinst の時点から後に出た
# セキュリティ修正も、インターネットにつなぐ前に入る。取得元の設定には残さない
list=$(mktemp)
echo "deb [trusted=yes] file:$installer/repo ./" >"$list"
apt_offline() {
  apt-get -y \
    -o Dir::Etc::SourceList="$list" -o Dir::Etc::SourceParts=/dev/null \
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@"
}
apt_offline update
apt_offline full-upgrade
mapfile -t packages < <(grep -v '^#' "$installer/packages" | grep .)
apt_offline install hgwbase "${packages[@]}"

if compgen -G "$site/debs/*.deb" >/dev/null; then
  apt_offline install "$site"/debs/*.deb
fi
rm -f "$list"

# つながった後の取得元
: >/etc/apt/sources.list
install -m 0644 "$installer/debian.sources" /etc/apt/sources.list.d/debian.sources
apt-get clean

# インターフェースは systemd-networkd だけで扱う
systemctl disable networking.service 2>/dev/null || true
rm -f /etc/network/interfaces
systemctl enable systemd-networkd.service hgwbase-firstboot.service

if [ -e "$site/config.toml" ]; then
  install -D -m 0644 "$site/config.toml" /etc/hgwbase/config.toml
fi
if [ -e "$site/authorized_keys" ]; then
  user=$(id -nu 1000)
  install -d -m 0700 -o "$user" -g "$user" "/home/$user/.ssh"
  install -m 0600 -o "$user" -g "$user" "$site/authorized_keys" "/home/$user/.ssh/authorized_keys"
fi
# 応答ファイルにはパスワードが入りうる。もう使わない
rm -f "$site/preseed.cfg"

install -m 0644 "$installer/version" /etc/hgwbase-release
rm -rf "$installer"

if [ -e "$site/setup.sh" ]; then
  bash "$site/setup.sh"
fi
