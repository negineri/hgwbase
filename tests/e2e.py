#!/usr/bin/env python3
"""ISO を QEMU に入れて、ルーターとして使えるところまでを確かめる。

    sudo tests/e2e.py hgwbase.iso

インストールと初回の起動は、どこにもつながっていない状態でする。その後に疑似 ISP (isp.sh) へ
つなぎ、LAN 側の端末から DHCP、DNS、HTTP を試す。KVM と root が要る。要るパッケージは
.github/workflows/build.yml を参照。
"""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WAN, LAN1, LAN2 = "hb-wan", "hb-lan1", "hb-lan2"
CLIENT = "hb-client"
OVMF = Path("/usr/share/OVMF")

CONFIG = """\
[wan]
interface = "enp1s0"
service = "{service}"
ipv6 = "{ipv6}"

[lan]
interfaces = ["enp2s0", "enp3s0"]
address = "192.168.1.1/24"
"""
FIXED_IP = """
[fixed_ip]
address = "203.0.113.10"
br = "2404:9200:225:100::65"
interface_id = "::12:3456:789a:bc00"
"""
DSLITE = '\n[dslite]\naftr = "aftr.lab.example"\n'
PRESEED = """\
d-i passwd/user-password password e2e-password
d-i passwd/user-password-again password e2e-password
d-i partman-auto/disk string /dev/vda
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i finish-install/reboot_in_progress note
d-i debian-installer/exit/poweroff boolean true
"""

DIAGNOSTICS = [
    "systemctl list-units --failed --plain --no-legend; systemctl list-jobs",
    "networkctl list --no-pager; ip -br address; ip route; ip -6 route",
    "resolvectl --no-pager; resolvectl query www.lab.example",
    "curl -4 -sS -m 5 http://198.51.100.10/; ip -6 neigh",
    "echo e2e-password | sudo -S -p '' sh -c 'nft list ruleset; conntrack -L'",
    "echo e2e-password | sudo -S -p '' journalctl -b --no-pager -o short-monotonic -n 60 "
    "-u mapeced -u systemd-networkd -u systemd-resolved -u hgwbase-firstboot "
    "-u systemd-networkd-wait-online -u hgwbase-lan-ipv6-relay",
]
# 手元 (端末と疑似 ISP) で見るもの
LOCAL_DIAGNOSTICS = [
    f"ip netns exec {CLIENT} sh -c 'ip -br a; ip r; cat /etc/resolv.conf; "
    "dig +time=2 +tries=1 www.lab.example; curl -4 -sSv -m 5 http://198.51.100.10/'",
    "ip netns exec isp sh -c 'ip -br a; ip r; ip -6 r; ip -6 neigh; ip -6 tunnel; "
    "nft list ruleset; ss -lunpt'",
    "ip netns exec inet sh -c 'ip -br a; ip r; ss -ltnp'",
    f"timeout 6 ip netns exec isp tcpdump -nni any -c 30 & sleep 1; "
    f"ip netns exec {CLIENT} curl -4 -sS -m 4 http://198.51.100.10/; wait",
    "tail -n 20 /var/tmp/hgwbase-isp/*.log",
]


def sh(*args: object, check: bool = True, **kwargs) -> str:
    result = subprocess.run(
        [str(a) for a in args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **kwargs,
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"{args}: {result.returncode}\n{result.stdout}{result.stderr}"
        )
    return result.stdout


def wait(what: str, timeout: float, probe) -> None:
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if probe():
            print(f"ok   {what} ({time.monotonic() - start:.0f}s)", flush=True)
            return
        time.sleep(2)
    raise RuntimeError(f"時間切れ: {what}")


def ok(what: str, condition: object) -> None:
    if not condition:
        raise RuntimeError(f"失敗: {what}")
    print(f"ok   {what}", flush=True)


class Lab:
    def __init__(self, work: Path) -> None:
        self.work = work
        self.qemu: subprocess.Popen | None = None

    def monitor(self, command: str) -> None:
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(self.work / "monitor"))
            s.recv(4096)
            s.sendall(f"{command}\n".encode())
            time.sleep(0.5)

    def screenshot(self) -> None:
        try:
            self.monitor(f"screendump {self.work}/screen.ppm")
            sh("convert", self.work / "screen.ppm", "e2e-failure.png")
            print("画面を e2e-failure.png に保存した", flush=True)
        except (OSError, RuntimeError) as e:
            print(f"画面を保存できない: {e}", flush=True)

    def start(self, *media: Path) -> None:
        args = ["qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "2"]
        args += ["-m", "2048", "-machine", "q35,smm=on", "-display", "none"]
        args += ["-global", "driver=cfi.pflash01,property=secure,value=on"]
        code = OVMF / "OVMF_CODE_4M.secboot.fd"
        args += ["-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}"]
        args += ["-drive", f"if=pflash,format=raw,unit=1,file={self.work}/vars.fd"]
        args += ["-monitor", f"unix:{self.work}/monitor,server,nowait"]
        args += ["-object", "rng-random,id=rng,filename=/dev/urandom"]
        args += ["-device", "virtio-rng-pci,rng=rng"]
        # ルートポートの順に enp1s0、enp2s0、enp3s0 になる
        for i, tap in enumerate((WAN, LAN1, LAN2), 1):
            args += ["-device", f"pcie-root-port,id=rp{i},chassis={i}"]
            # vnet_hdr=off: チェックサムを計算し終えてから渡させる。QEMU の e1000e は、トンネルの
            # 内側の後回しのチェックサムを直さず、ルーターが壊れたパケットとして捨てる
            tap_options = f"ifname={tap},script=no,downscript=no,vnet_hdr=off"
            args += ["-netdev", f"tap,id=n{i},{tap_options}"]
            args += ["-device", f"e1000e,netdev=n{i},bus=rp{i},mac=52:54:00:00:00:0{i}"]
        args += [
            "-drive",
            f"if=none,id=disk,format=qcow2,cache=unsafe,file={self.work}/disk.qcow2",
        ]
        args += ["-device", "virtio-blk-pci,drive=disk,bootindex=1"]
        args += ["-device", "qemu-xhci"]
        for i, path in enumerate(media):
            args += ["-drive", f"if=none,id=m{i},format=raw,readonly=on,file={path}"]
            args += ["-device", f"usb-storage,drive=m{i},bootindex={i + 2}"]
        self.qemu = subprocess.Popen(args)

    def client(self, *args: object, check: bool = True, **kwargs) -> str:
        return sh("ip", "netns", "exec", CLIENT, *args, check=check, **kwargs)

    def ssh(self, command: str, stdin: str = "") -> str:
        return self.client(
            *("ssh", "-i", self.work / "key", "-o", "StrictHostKeyChecking=no"),
            *("-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR"),
            *("-o", "ConnectTimeout=5", "hgw@192.168.1.1", command),
            input=stdin,
        )

    def sudo(self, command: str) -> str:
        return self.ssh(f"sudo -S -p '' {command}", "e2e-password\n")

    def resolve(self, name: str, kind: str) -> str:
        """DHCP で受け取った DNS サーバーに聞く (libc に任せると、手元の resolved に聞くことがある)。"""
        conf = Path(f"/etc/netns/{CLIENT}/resolv.conf").read_text()
        server = re.search(r"nameserver (\S+)", conf).group(1)
        return self.client(
            *("dig", "+short", "+time=2", "+tries=1", f"@{server}", name, kind),
            check=False,
        ).strip()

    def curl(self, family: str, path: str = "", *options: str) -> str:
        address = self.resolve("www.lab.example", {"-4": "A", "-6": "AAAA"}[family])
        if family == "-6":
            address = f"[{address}]"
        return self.client(
            *("curl", family, "-gsS", "-m", "10", *options, f"http://{address}/{path}"),
            check=False,
        ).strip()


def dhcp(lab: Lab) -> bool:
    """LAN の端末として、アドレスと DNS を DHCP で受け取る。"""
    output = lab.client("udhcpc", "-i", LAN1, "-n", "-q", "-t", "3", "-T", "1", "-f",
                        "-s", HERE / "udhcpc.sh", check=False)  # fmt: skip
    return "bound" in output


def drops() -> dict[str, int]:
    rules = sh("ip", "netns", "exec", "isp", "nft", "list", "table", "inet", "br")
    return {
        name: int(packets)
        for packets, name in re.findall(r"packets (\d+) .*comment \"([\w-]+)\"", rules)
    }


def check_service(lab: Lab, service: str, ipv6: str) -> None:
    print(f"== {service} / {ipv6}", flush=True)
    text = CONFIG.format(service=service, ipv6=ipv6)
    text += {"fixed-ip": FIXED_IP, "dslite": DSLITE}.get(service, "")
    lab.ssh("cat > /tmp/config.toml", text)
    lab.sudo("install -m 0644 /tmp/config.toml /etc/hgwbase/config.toml")
    lab.sudo("hgwbase-config apply")
    connect(lab, service, ipv6)
    sh(HERE / "isp.sh", "down", WAN)


def connect(lab: Lab, service: str, ipv6: str) -> None:
    """WAN を疑似 ISP につなぎ、LAN の端末から外に出られることを見る。"""
    sh(HERE / "isp.sh", "up", service, WAN, ipv6, stdin=subprocess.DEVNULL)
    wait("IPv4 で HTTP", 120, lambda: lab.curl("-4") == "hello")
    size = lab.curl("-4", "blob", "-o", "/dev/null", "-w", "%{size_download}")
    ok("大きなファイルの転送", size == "20000000")
    wait("IPv6 で HTTP", 60, lambda: lab.curl("-6") == "hello")
    # RA で配る DNS サーバーは、LAN のリンクローカルアドレス
    route = lab.client("ip", "-6", "route", "show", "default")
    servers = ["192.168.1.1", re.search(r"via (\S+)", route).group(1) + f"%{LAN1}"]
    for server in servers:
        for option in ("+notcp", "+tcp"):
            query = ["dig", "+short", "+time=3", "+tries=1", option, f"@{server}"]
            answer = lab.client(*query, "www.lab.example", check=False).strip()
            ok(f"DNS {option} @{server}", answer == "198.51.100.10")
    if service == "mape":
        # 16 ポートの 1 ブロックでは足りない数を同時に張る
        many = "for i in $(seq 100); do curl -4 -sS -m 20 --limit-rate 2M "
        many += f"-o /dev/null -w '%{{http_code}}\\n' http://198.51.100.10/blob & done; wait"
        codes = lab.client("sh", "-c", many, check=False).split()
        ok(f"100 本の同時接続 ({codes.count('200')} 本)", codes.count("200") == 100)
    counters = drops()
    ok(f"BR が捨てたパケットなし {counters}", not any(counters.values()))
    # WAN の側から SSH と DNS が見えない
    ce = {"mape": "240b:250:1234:5600:e:a12:3400:5600"}.get(
        service, "240b:250:1234:5600:12:3456:789a:bc00"
    )
    if service != "dslite":
        # 下の「届かない」が空振りでないことを示すためのもの。1 個落ちただけでは失敗にしない
        ping = sh(
            *("ip", "netns", "exec", "isp", "ping", "-6", "-c5", "-i0.5", "-W2", ce),
            check=False,
        )
        summary = re.search(r"\d+ packets transmitted.*", ping)
        ok(f"WAN から ping は届く ({summary and summary[0]})", "bytes from" in ping)
        for port in ("22", "53"):
            probe = [
                "ip",
                "netns",
                "exec",
                "isp",
                "nc",
                "-6",
                "-z",
                "-w",
                "2",
                ce,
                port,
            ]
            ok(f"WAN から {port}/tcp に届かない", subprocess.run(probe).returncode != 0)


def main() -> None:
    iso = Path(sys.argv[1]).resolve()
    work = Path(tempfile.mkdtemp(prefix="hgwbase-e2e-"))
    lab = Lab(work)
    sh(HERE / "isp.sh", "down", WAN)
    sh("ip", "netns", "del", CLIENT, check=False)
    try:
        for tap in (WAN, LAN1, LAN2):
            sh("ip", "link", "del", tap, check=False)
            sh("ip", "tuntap", "add", tap, "mode", "tap")
            sh("ip", "link", "set", tap, "up")
        sh("qemu-img", "create", "-q", "-f", "qcow2", work / "disk.qcow2", "16G")
        sh("cp", OVMF / "OVMF_VARS_4M.ms.fd", work / "vars.fd")
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", work / "key")

        # 持ち込みのファイルを入れた USB メモリ (ラベル HGWBASE の FAT32)
        site = work / "site"
        site.mkdir()
        (site / "preseed.cfg").write_text(PRESEED)
        (site / "config.toml").write_text(CONFIG.format(service="mape", ipv6="pd"))
        (site / "authorized_keys").write_text((work / "key.pub").read_text())
        (site / "setup.sh").write_text("touch /etc/site-setup-ran\n")
        sh("mkfs.vfat", "-F", "32", "-n", "HGWBASE", "-C", work / "site.img", 65536)
        sh("mcopy", "-i", work / "site.img", *site.iterdir(), "::/")

        print("== インストール (どこにもつながっていない)", flush=True)
        lab.start(iso, work / "site.img")
        time.sleep(20)
        lab.monitor("sendkey ret")
        wait("インストール", 1500, lambda: lab.qemu.poll() is not None)

        print("== 初回の起動 (WAN なし)", flush=True)
        sh("ip", "netns", "add", CLIENT)
        sh("ip", "-n", CLIENT, "link", "set", "lo", "up")
        lab.start()
        # QEMU が root の netns で tap を開くのを待ってから、端末の側へ移す
        time.sleep(3)
        sh("ip", "link", "set", LAN1, "netns", CLIENT)
        sh("ip", "-n", CLIENT, "link", "set", LAN1, "up")
        wait("DHCP", 180, lambda: dhcp(lab))
        wait("SSH", 60, lambda: "ok" in ssh_probe(lab))
        wait(
            "初回の設定の完了", 60,
            lambda: "done" in ssh_probe(lab, "ls /var/lib/hgwbase"),
        )  # fmt: skip
        ok(
            "失敗したユニットなし",
            not lab.ssh("systemctl --failed --plain --no-legend").strip(),
        )
        ok("持ち込みの setup.sh", lab.ssh("ls /etc/site-setup-ran"))
        ok("/boot/efi を検査できる", lab.ssh("ls /usr/sbin/fsck.fat"))
        ok("応答ファイルが残っていない",
           "preseed" not in lab.sudo("ls /var/lib/hgwbase/site"))  # fmt: skip
        ok(
            "ISO の deb が残っていない",
            "installer" not in lab.sudo("ls /var/lib/hgwbase"),
        )
        print(
            lab.ssh("cat /etc/hgwbase-release; uname -r; df -h / | tail -1"), flush=True
        )

        # 起動した後のやり直し。ログイン画面が tty1 を使っていても動くこと
        lab.sudo("rm /var/lib/hgwbase/firstboot-done")
        lab.sudo("systemctl start hgwbase-firstboot")
        ok("初回の設定のやり直し", "done" in lab.ssh("ls /var/lib/hgwbase"))
        wait(
            "ログイン画面が戻る", 30,
            lambda: "active" == ssh_probe(lab, "systemctl is-active getty@tty1").strip(),
        )  # fmt: skip

        print("== mape / pd (後から WAN をつなぐ)", flush=True)
        connect(lab, "mape", "pd")
        sh(HERE / "isp.sh", "down", WAN)
        check_service(lab, "fixed-ip", "pd")
        check_service(lab, "dslite", "pd")
        # RA のアドレスは WAN にしばらく残り、次の試験に影響するので最後にする
        check_service(lab, "mape", "ra")

        print("== 手で直したファイルを守る", flush=True)
        lab.sudo("sh -c 'echo \"# edited\" >> /etc/nftables.conf'")
        refused = lab.ssh(
            "sudo -S -p '' hgwbase-config apply 2>&1 || echo refused", "e2e-password\n"
        )
        ok("apply が止まる", "refused" in refused and "/etc/nftables.conf" in refused)
        lab.sudo("hgwbase-config apply --force")
        ok("--force は元のファイルを残す",
           "edited" in lab.ssh("tail -1 /etc/nftables.conf.hgwbase-old"))  # fmt: skip
        print("すべて成功")
    except Exception:
        lab.screenshot()
        for command in DIAGNOSTICS:
            print(f"$ {command}\n{ssh_probe(lab, command)}", flush=True)
        for command in LOCAL_DIAGNOSTICS:
            print(f"# {command}", flush=True)
            subprocess.run(["sh", "-c", command], stderr=subprocess.STDOUT, check=False)
        if "--keep" in sys.argv:
            input("止めてある。Enter で片付ける")
        raise
    finally:
        if lab.qemu and lab.qemu.poll() is None:
            lab.qemu.kill()
            lab.qemu.wait()
        sh(HERE / "isp.sh", "down", WAN)
        sh("ip", "netns", "del", CLIENT, check=False)
        for tap in (WAN, LAN1, LAN2):
            sh("ip", "link", "del", tap, check=False)


def ssh_probe(lab: Lab, command: str = "echo ok") -> str:
    try:
        return lab.ssh(command)
    except RuntimeError:
        return ""


if __name__ == "__main__":
    main()
