#!/bin/sh
# preseed/early_command。ブートローダーの入れ先を決めるフックを置き、持ち込みの preseed.cfg を重ねる

# grub-installer/bootdev の既定 (default) は先頭のディスクで、USB メモリのことがある。
# インストール先 (/target) のあるディスクにする
mkdir -p /usr/lib/post-base-installer.d
cat >/usr/lib/post-base-installer.d/90hgwbase-bootdev <<'X'
#!/bin/sh
part=$(sed -n 's#^/dev/\([^ ]*\) /target .*#\1#p' /proc/mounts | head -n 1)
disk=$(basename "$(dirname "$(readlink -f "/sys/class/block/$part")")")
if [ -n "$part" ] && [ -b "/dev/$disk" ]; then
  logger -t hgwbase "bootloader on /dev/$disk"
  debconf-set grub-installer/bootdev "/dev/$disk"
fi
X
chmod 755 /usr/lib/post-base-installer.d/90hgwbase-bootdev

. /cdrom/hgwbase/site.sh
if [ -n "$site" ] && [ -e "$site/preseed.cfg" ]; then
  logger -t hgwbase "loading $site/preseed.cfg"
  debconf-set-selections "$site/preseed.cfg"
fi
site_done
