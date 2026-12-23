#!/bin/sh
# shellcheck disable=SC2154 # 変数は udhcpc が渡す
# e2e.py の LAN の端末が、DHCP で受け取った値を自分に付ける (udhcpc -s)
[ "$1" = bound ] || [ "$1" = renew ] || exit 0
ns=$(ip netns identify $$)
ip addr flush dev "$interface" scope global
ip addr add "$ip/$subnet" dev "$interface"
ip route replace default via "$router"
# ip netns exec が /etc/resolv.conf に重ねる
mkdir -p "/etc/netns/$ns"
: >"/etc/netns/$ns/resolv.conf"
for server in $dns; do echo "nameserver $server"; done >"/etc/netns/$ns/resolv.conf"
echo "bound $ip"
