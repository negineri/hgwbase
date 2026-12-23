#!/bin/bash
# 疑似 ISP。netns "isp" に NGN (RA + DHCPv6) と BR / AFTR を、netns "inet" に HTTP サーバーを作る。
#   isp.sh up <mape|fixed-ip|dslite> <WAN の tap> [pd|ra] / isp.sh down <WAN の tap>
#
# 期待するアドレスとポートは v6プラスの仕様から計算した値で、mapeced の試験 (tools/lab) と同じ。
# CE の計算が違えば、BR がパケットを捨てるので通信できない
set -euo pipefail

isp() { ip netns exec isp "$@"; }
inet() { ip netns exec inet "$@"; }

if [ "$1" = down ]; then
  for ns in isp inet; do
    ip netns pids $ns 2>/dev/null | xargs -r kill -9 || true
  done
  sleep 1
  ip -n isp link set "$2" netns 1 2>/dev/null || true
  ip netns del isp 2>/dev/null || true
  ip netns del inet 2>/dev/null || true
  exit 0
fi

service=$2 wan=$3 ipv6=${4:-pd}
prefix=240b:250:1234:5600
case $service in
  mape) br=2404:9200:225:100::64 ce=$prefix:e:a12:3400:5600 v4=14.10.18.52 ;;
  fixed-ip) br=2404:9200:225:100::65 ce=$prefix:12:3456:789a:bc00 v4=203.0.113.10 ;;
  dslite) br=2404:8e00:ffff::100 ce=2001:db8:ffff:1::1000 v4=192.0.0.2 ;;
esac

ip netns add isp
ip netns add inet
ip link set "$wan" netns isp
ip -n isp link add core0 type veth peer name eth0 netns inet
for i in lo core0 "$wan"; do ip -n isp link set "$i" up; done
for i in lo eth0; do ip -n inet link set "$i" up; done
isp sysctl -qw net.ipv4.ip_forward=1 net.ipv6.conf.all.forwarding=1
ip -n isp addr add 198.51.100.1/24 dev core0
ip -n inet addr add 198.51.100.10/24 dev eth0
ip -n inet route add default via 198.51.100.1
ip -n isp addr add 2001:db8:100::1/64 dev core0 nodad
ip -n inet addr add 2001:db8:100::10/64 dev eth0 nodad
ip -n inet -6 route add default via 2001:db8:100::1
ip -n isp addr add "$br"/128 dev lo
ip -n isp addr add 2404:9200:225:200::53/128 dev lo

ip -n isp -6 tunnel add br0 mode ipip6 local "$br" remote "$ce" encaplimit none
ip -n isp link set br0 mtu 1460 up
if [ "$ipv6" = pd ]; then
  # 委任したプレフィックスは、ISP と同じようにルーターへ向ける (e2e.py の WAN の MAC から決まるアドレス)
  ip -n isp -6 route add $prefix::/56 via fe80::5054:ff:fe00:1 dev "$wan"
else
  ip -n isp -6 route add $prefix::/64 dev "$wan"
fi
ip -n isp route add "$v4"/32 dev br0
[ "$service" != dslite ] || ip -n isp route add 192.168.0.0/16 dev br0

# 本物の BR と同じ検査。カウンターは e2e.py が見る
{
  echo "table inet br {"
  echo " chain c_in { type filter hook input priority 0;"
  echo "  ip6 daddr $br ip6 nexthdr 60 counter drop comment \"encap-limit\"; }"
  echo " chain c_fwd { type filter hook forward priority 0;"
  if [ "$service" != dslite ]; then
    echo "  iifname br0 ip saddr != $v4 counter drop comment \"bad-saddr\";"
  fi
  if [ "$service" = mape ]; then
    echo "  iifname br0 meta l4proto { tcp, udp } th sport < 4096 counter drop comment \"port-min\";"
    echo "  iifname br0 meta l4proto { tcp, udp } th sport & 0x0ff0 != 0x0560 counter drop comment \"port-psid\";"
  fi
  echo " }"
  echo " chain c_nat { type nat hook postrouting priority 100;"
  if [ "$service" = dslite ]; then
    echo "  iifname br0 oifname core0 snat ip to 198.51.100.1;"
  fi
  echo " }"
  echo "}"
} | isp nft -f -

run=/var/tmp/hgwbase-isp
mkdir -p $run
# 元のパスの kea-dhcp6 は、AppArmor でここの設定を読めない
cp "$(command -v kea-dhcp6)" $run/kea-dhcp6
managed=on ra_prefix=
if [ "$ipv6" = ra ]; then
  managed=off
  ra_prefix="prefix $prefix::/64 { AdvOnLink on; AdvAutonomous on; };"
fi
cat >$run/radvd.conf <<X
interface $wan {
  AdvSendAdvert on; AdvManagedFlag $managed; AdvOtherConfigFlag on;
  MinRtrAdvInterval 3; MaxRtrAdvInterval 5;
  $ra_prefix
  RDNSS 2404:9200:225:200::53 { };
};
X
pools=
if [ "$ipv6" = pd ]; then
  pools=", \"pd-pools\": [{\"prefix\": \"$prefix::\", \"prefix-len\": 56, \"delegated-len\": 56}]"
fi
cat >$run/kea.json <<X
{"Dhcp6": {
  "interfaces-config": {"interfaces": ["$wan"]},
  "lease-database": {"type": "memfile", "persist": false},
  "valid-lifetime": 14400, "preferred-lifetime": 12600,
  "option-data": [{"name": "dns-servers", "data": "2404:9200:225:200::53"}],
  "subnet6": [{"id": 1, "subnet": "2001:db8:ffff:1::/64", "interface": "$wan",
    "pools": [{"pool": "2001:db8:ffff:1::1000 - 2001:db8:ffff:1::1000"}]$pools}]
}}
X
# DS-Lite の CE は WAN のアドレスを使うので、BR からの戻りを WAN に向ける
ip -n isp -6 route add 2001:db8:ffff:1::/64 dev "$wan"

until ip -n isp -6 addr show dev "$wan" scope link | grep -q inet6 &&
  ! ip -n isp -6 addr show dev "$wan" scope link | grep -q tentative; do sleep 0.5; done
ip netns exec isp dnsmasq --no-resolv --no-hosts --local=/lab.example/ --bind-interfaces --user=root \
  --listen-address=2404:9200:225:200::53 --pid-file=$run/dnsmasq.pid \
  --host-record=www.lab.example,198.51.100.10,2001:db8:100::10 \
  --host-record=aftr.lab.example,"$br"
ip netns exec isp radvd -C $run/radvd.conf -p $run/radvd.pid -m logfile -l $run/radvd.log
KEA_LOCKFILE_DIR=$run KEA_PIDFILE_DIR=$run ip netns exec isp $run/kea-dhcp6 -c $run/kea.json >$run/kea.log 2>&1 &
mkdir -p $run/www
head -c 20000000 /dev/zero >$run/www/blob
echo hello >$run/www/index.html
(cd $run/www && exec ip netns exec inet python3 -m http.server --bind :: 80 >$run/http.log 2>&1) &
sleep 2
grep -q DHCP6_STARTED $run/kea.log || { cat $run/kea.log >&2; exit 1; }
