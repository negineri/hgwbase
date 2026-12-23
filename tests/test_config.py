"""hgwbase-config の検査と、作る設定の単体テスト。"""

import importlib.machinery
import importlib.util
import tomllib
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "debian-pkg/usr/sbin/hgwbase-config"
loader = importlib.machinery.SourceFileLoader("hgwbase_config", str(PATH))
hc = importlib.util.module_from_spec(
    importlib.util.spec_from_loader("hgwbase_config", loader)
)
loader.exec_module(hc)

LAN = '[lan]\ninterfaces = ["enp2s0"]\naddress = "{}"\n'
FIXED = """
[fixed_ip]
address = "203.0.113.10"
br = "2404:9200:225:100::65"
interface_id = "::12:3456:789a:bc00"
"""


def config(wan: str = "", address: str = "192.168.1.1/24", extra: str = "") -> dict:
    text = f'[wan]\ninterface = "enp1s0"\n{wan}\n' + LAN.format(address) + extra
    return hc.validate(tomllib.loads(text))


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        c = config()
        self.assertEqual((c["service"], c["ipv6"]), ("mape", "pd"))

    def test_rejects(self):
        for kwargs in (
            {"wan": 'service = "pppoe"'},
            {"wan": 'servise = "mape"'},
            {"wan": 'ipv6 = "slaac"'},
            {"wan": 'service = "fixed-ip"'},
            {"address": "192.168.1.0/24"},
            {"address": "192.168.1.1"},
            {"address": "192.168.1.1/30"},
            {"extra": "[nat]\n"},
            {"wan": 'service = "dslite"', "extra": '[dslite]\naftr = "a\\nb"\n'},
        ):
            with self.subTest(kwargs), self.assertRaises(hc.ConfigError):
                config(**kwargs)

    def test_rejects_shared_port(self):
        raw = {"wan": {"interface": "eth0"}, "lan": {"interfaces": ["eth0"]}}
        with self.assertRaises(hc.ConfigError):
            hc.validate(raw)

    def test_dhcp_pool_never_contains_the_router(self):
        for address in ("192.168.1.1/24", "192.168.1.254/24", "10.0.0.128/24",
                        "10.0.0.17/28", "10.0.255.1/16", "10.0.0.1/8"):  # fmt: skip
            with self.subTest(address):
                c = config(address=address)
                text = hc.lan_network(c)
                offset = int(text.split("PoolOffset=")[1].split()[0])
                size = int(text.split("PoolSize=")[1].split()[0])
                network = c["address"].network
                host = int(c["address"].ip) - int(network.network_address)
                self.assertNotIn(host, range(offset, offset + size))
                self.assertGreater(offset, 0)
                self.assertLess(offset + size, network.num_addresses)

    def test_mapeced_config_is_toml(self):
        fixed = config('service = "fixed-ip"', extra=FIXED)
        self.assertEqual(
            tomllib.loads(hc.mapeced(fixed))["fixed_ip"][0]["interface_id"],
            "::12:3456:789a:bc00",
        )
        self.assertIn("masquerade", hc.nftables(fixed))
        self.assertNotIn("masquerade", hc.nftables(config()))
        dslite = config('service = "dslite"')
        self.assertNotIn("aftr", tomllib.loads(hc.mapeced(dslite))["dslite"])
        self.assertIn("RequestOptions=64", hc.wan_network(dslite))


if __name__ == "__main__":
    unittest.main()
