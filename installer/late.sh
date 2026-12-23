#!/bin/sh
# preseed/late_command。ISO と持ち込みのファイルをインストール先へ写し、chroot で setup.sh を動かす
set -e
mkdir -p /target/var/lib/hgwbase
cp -a /cdrom/hgwbase /target/var/lib/hgwbase/installer
. /cdrom/hgwbase/site.sh
if [ -n "$site" ]; then
  rm -rf /target/var/lib/hgwbase/installer/site
  cp -r "$site" /target/var/lib/hgwbase/site
  # パスワードなどが入りうるので、root だけが読めるようにする
  chmod 0700 /target/var/lib/hgwbase/site
fi
site_done
in-target /bin/bash /var/lib/hgwbase/installer/setup.sh
