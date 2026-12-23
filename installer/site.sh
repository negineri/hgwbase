# early.sh と late.sh が読み込む (インストーラーの busybox の sh で動く)。
# 持ち込みのファイル (docs/site.md) を $site に見えるようにする。無ければ空にする。
# ISO の /hgwbase/site を先に見て、無ければラベル HGWBASE のボリューム (USB メモリなど) を読む
site=
if [ -d /cdrom/hgwbase/site ]; then
  site=/cdrom/hgwbase/site
else
  modprobe -a vfat nls_cp437 nls_ascii nls_utf8 ext4 2>/dev/null || true
  for i in 1 2 3 4 5; do
    [ -e /dev/disk/by-label/HGWBASE ] && break
    sleep 1
  done
  if [ -e /dev/disk/by-label/HGWBASE ]; then
    mkdir -p /tmp/hgwbase-site
    if mount -o ro /dev/disk/by-label/HGWBASE /tmp/hgwbase-site; then
      site=/tmp/hgwbase-site
    else
      logger -t hgwbase "cannot mount the HGWBASE volume"
    fi
  fi
fi
site_done() {
  [ "$site" != /tmp/hgwbase-site ] || umount "$site"
}
