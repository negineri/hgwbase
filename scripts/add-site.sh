#!/bin/sh
# 持ち込みのファイル (docs/site.md) を、できあがった ISO に入れる。
#   scripts/add-site.sh hgwbase.iso site/ my-hgw.iso
set -eu
[ $# -eq 3 ] || { echo "usage: $0 <hgwbase.iso> <site directory> <output.iso>" >&2; exit 2; }
rm -f "$3"
xorriso -indev "$1" -outdev "$3" -map "$2" /hgwbase/site \
  -chown_r 0 /hgwbase/site -- -chgrp_r 0 /hgwbase/site -- \
  -boot_image any replay
