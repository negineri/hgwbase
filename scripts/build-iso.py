#!/usr/bin/env python3
"""hgwbase のインストール用の ISO を作る。

    scripts/build-iso.py --version 13.20261223 [-o hgwbase.iso]

Debian の公式の netinst の ISO に、応答ファイルとメニュー (installer/)、hgwbase の deb、
依存関係まで含めた deb を足す。カーネルとブートローダーは公式のもののままなので、
Secure Boot でも起動する。

作るときはインターネットが要る。Debian か Ubuntu の上で、root でなくても動く。要るコマンドは
xorriso、apt-get、apt-ftparchive (apt-utils)、dpkg-deb。鍵は debian-archive-keyring。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUITE = "trixie"
DEBIAN = "13"
KEYRING = Path("/usr/share/keyrings/debian-archive-keyring.gpg")
ISO_BASE_URL = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd"

# sha256 は Releases の SHA256SUMS から書き写す
MAPECED_VERSION = "0.4.2"
MAPECED_SHA256 = "01556d87479be3210de36475904a3dcc6ccde0c328012e874e607c67e3a2e268"
MAPECED_URL = (
    f"https://github.com/negineri/mapeced/releases/download/v{MAPECED_VERSION}/"
    f"mapeced_{MAPECED_VERSION}-1_amd64.deb"
)

NETWORKCTL_YAML_VERSION = "0.1.1"
NETWORKCTL_YAML_SHA256 = (
    "f278f85945c360d605c1de1ef8e968a1f06a712c284ab6df79ac0678254256b3"
)
NETWORKCTL_YAML_URL = (
    "https://github.com/negineri/systemd-networkd-yaml/releases/download/"
    f"v{NETWORKCTL_YAML_VERSION}/"
    f"networkctl-yaml_{NETWORKCTL_YAML_VERSION}_linux_amd64.tar.gz"
)

# インストーラーが自分で入れるもの。setup.sh の full-upgrade で最新にするために載せる
UPGRADE_PACKAGES = [
    "amd64-microcode",
    "grub-efi-amd64",
    "intel-microcode",
    "linux-image-amd64",
    "shim-signed",
]


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch_verified(url: str, digest: str) -> bytes:
    data = fetch(url)
    if hashlib.sha256(data).hexdigest() != digest:
        sys.exit(f"{url} の sha256 が合いません")
    return data


def fetch_netinst(cache: Path) -> Path:
    """いまの安定版の netinst を取り、SHA256SUMS と照合する。"""
    for line in fetch(f"{ISO_BASE_URL}/SHA256SUMS").decode().splitlines():
        digest, name = line.split()
        if re.fullmatch(rf"debian-{DEBIAN}\.[0-9.]+-amd64-netinst\.iso", name):
            break
    else:
        sys.exit(f"{ISO_BASE_URL} に Debian {DEBIAN} の netinst がありません")
    iso = cache / name
    if not iso.exists() or sha256(iso) != digest:
        print(f"{name} を取得します", flush=True)
        part = iso.with_suffix(".part")
        with urllib.request.urlopen(f"{ISO_BASE_URL}/{name}", timeout=60) as response:
            with part.open("wb") as f:
                shutil.copyfileobj(response, f)
        if sha256(part) != digest:
            sys.exit(f"{name} の sha256 が SHA256SUMS と合いません")
        part.rename(iso)
    return iso


def build_networkctl_yaml_deb(output: Path, work: Path) -> None:
    """networkctl-yaml は tar.gz だけで配られているので、deb に包む。"""
    tree = work / "networkctl-yaml"
    doc = tree / "usr/share/doc/networkctl-yaml"
    for path in (tree / "DEBIAN", tree / "usr/sbin", doc):
        path.mkdir(parents=True)
    archive = fetch_verified(NETWORKCTL_YAML_URL, NETWORKCTL_YAML_SHA256)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        binary = tree / "usr/sbin/networkctl-yaml"
        binary.write_bytes(tar.extractfile("networkctl-yaml").read())
        (doc / "copyright").write_bytes(tar.extractfile("LICENSE").read())
    (tree / "DEBIAN/control").write_text(f"""\
Package: networkctl-yaml
Version: {NETWORKCTL_YAML_VERSION}
Architecture: amd64
Maintainer: negineri <negineri@sfc.wide.ad.jp>
Section: net
Priority: optional
Homepage: https://github.com/negineri/systemd-networkd-yaml
Description: generate systemd-networkd files from a single YAML file
""")
    for path in [tree, *tree.rglob("*")]:
        path.chmod(0o755 if path.is_dir() or path == binary else 0o644)
    subprocess.run(
        ["dpkg-deb", "--root-owner-group", "--build", tree, output],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def build_deb(output: Path, work: Path, version: str) -> None:
    tree = work / "deb"
    shutil.copytree(
        ROOT / "debian-pkg", tree, ignore=shutil.ignore_patterns("__pycache__")
    )
    control = tree / "DEBIAN/control"
    control.write_text(control.read_text().replace("@VERSION@", version))
    # git は実行権のほかを覚えないので、umask によらず揃える
    for path in [tree, *tree.rglob("*")]:
        path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o100 else 0o644)
    doc = tree / "usr/share/doc/hgwbase"
    doc.mkdir(parents=True)
    shutil.copy(ROOT / "LICENSE", doc / "copyright")
    subprocess.run(
        ["dpkg-deb", "--root-owner-group", "--build", tree, output],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def build_repo(repo: Path, work: Path, local: Path, packages: list[str]) -> str:
    """何も入っていない Debian に packages を入れるときの deb を全部集め、apt の取得元にする。

    手元のシステムの apt の設定と入っているパッケージは使わない。Debian の署名は apt が確かめる。
    入れた deb の一覧 (名前、バージョン、ソースパッケージ) を返す。
    """
    apt = work / "apt"
    for path in ("lists/partial", "archives/partial", "etc"):
        (apt / path).mkdir(parents=True)
    (apt / "status").touch()
    signed = f"signed-by={KEYRING}"
    components = "main non-free-firmware"
    (apt / "sources.list").write_text(f"""\
deb [{signed}] https://deb.debian.org/debian {SUITE} {components}
deb [{signed}] https://deb.debian.org/debian {SUITE}-updates {components}
deb [{signed}] https://security.debian.org/debian-security {SUITE}-security {components}
deb [trusted=yes] file:{local} ./
""")
    (apt / "apt.conf").write_text(f"""\
Dir::State "{apt}";
Dir::State::Lists "{apt}/lists";
Dir::State::status "{apt}/status";
Dir::Cache "{apt}";
Dir::Cache::Archives "{apt}/archives";
Dir::Etc "{apt}/etc";
Dir::Etc::SourceList "{apt}/sources.list";
APT::Architecture "amd64";
APT::Architectures {{ "amd64"; }};
APT::Get::Assume-Yes "true";
""")
    env = os.environ | {"APT_CONFIG": str(apt / "apt.conf"), "LC_ALL": "C"}

    subprocess.run(["apt-get", "-qq", "update", "--error-on=any"], env=env, check=True)
    available = subprocess.run(
        ["apt-cache", "dumpavail"], env=env, check=True, capture_output=True, text=True
    ).stdout
    base = set()
    for stanza in available.split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in stanza.splitlines()
            if line.startswith(("Package: ", "Priority: "))
        )
        if fields.get("Priority") in ("required", "important"):
            base.add(fields["Package"])
    subprocess.run(
        ["apt-get", "-qq", "--download-only", "install"]
        + sorted(base | set(packages) | set(UPGRADE_PACKAGES)),
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
    )

    repo.mkdir()
    for deb in [*(apt / "archives").glob("*.deb"), *local.glob("*.deb")]:
        # エポックの %3a は、file: の取得元で : に読み替えられて見つからなくなる
        shutil.copy(deb, repo / deb.name.replace("%3a", "."))
    index_repo(repo)
    manifest = []
    for deb in sorted(repo.glob("*.deb")):
        manifest.append(
            subprocess.run(
                ["dpkg-deb", "-W"]
                + ["--showformat", "${Package}\t${Version}\t${source:Package}\n", deb],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
    return "".join(manifest)


def index_repo(repo: Path) -> None:
    with (repo / "Packages").open("wb") as f:
        subprocess.run(
            ["apt-ftparchive", "packages", "."], cwd=repo, check=True, stdout=f
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True, help="例 13.20261223")
    parser.add_argument("-o", "--output", type=Path, default=Path("hgwbase.iso"))
    parser.add_argument(
        "--cache",
        type=Path,
        default=Path.home() / ".cache/hgwbase",
        help="netinst の ISO を置いておく場所",
    )
    args = parser.parse_args()

    if not re.fullmatch(r"[0-9][0-9A-Za-z.+~]*", args.version):
        sys.exit("--version は deb のバージョンに使える形にする")
    for command in ("xorriso", "apt-get", "apt-ftparchive", "dpkg-deb"):
        if not shutil.which(command):
            sys.exit(f"{command} がありません")
    if not KEYRING.exists():
        sys.exit(f"{KEYRING} がありません (debian-archive-keyring を入れる)")

    args.cache.mkdir(parents=True, exist_ok=True)
    netinst = fetch_netinst(args.cache)
    with tempfile.TemporaryDirectory(prefix="hgwbase-") as tmp:
        work = Path(tmp)
        # apt が別のユーザー (_apt) で file: を読むことがある
        work.chmod(0o755)
        tree = work / "hgwbase"
        shutil.copytree(
            ROOT / "installer",
            tree,
            ignore=shutil.ignore_patterns("grub.cfg", "isolinux.cfg"),
        )
        (tree / "version").write_text(f"{args.version}\n")

        local = work / "local"
        local.mkdir()
        (local / f"mapeced_{MAPECED_VERSION}_amd64.deb").write_bytes(
            fetch_verified(MAPECED_URL, MAPECED_SHA256)
        )
        build_networkctl_yaml_deb(
            local / f"networkctl-yaml_{NETWORKCTL_YAML_VERSION}_amd64.deb", work
        )
        build_deb(local / f"hgwbase_{args.version}_all.deb", work, args.version)
        index_repo(local)

        packages = [
            line
            for line in (ROOT / "installer/packages").read_text().splitlines()
            if line and not line.startswith("#")
        ]
        manifest = build_repo(tree / "repo", work, local, ["hgwbase", *packages])
        args.output.with_suffix(".packages.txt").write_text(
            f"# base image: {netinst.name}\n{manifest}"
        )

        args.output.unlink(missing_ok=True)
        # 公式の ISO の起動の仕組み (UEFI / BIOS、USB メモリ) はそのまま引き継ぐ
        subprocess.run(
            ["xorriso", "-indev", netinst, "-outdev", args.output]
            + ["-volid", "HGWBASE_ISO"]
            + ["-map", tree, "/hgwbase"]
            + ["-map", ROOT / "installer/grub.cfg", "/boot/grub/grub.cfg"]
            + ["-map", ROOT / "installer/isolinux.cfg", "/isolinux/isolinux.cfg"]
            + ["-chown_r", "0", "/hgwbase", "--", "-chgrp_r", "0", "/hgwbase", "--"]
            + ["-boot_image", "any", "replay"],
            check=True,
            stderr=subprocess.DEVNULL,
        )
    print(f"{args.output} ({args.output.stat().st_size // 1024**2} MiB)")


if __name__ == "__main__":
    main()
