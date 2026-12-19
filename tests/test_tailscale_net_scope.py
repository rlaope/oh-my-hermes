"""One Tailscale scope check for the three places that used to copy the IPv4-only `100.64.0.0/10` test.

Covers the shared helper (``omh.plugin_bundle.omh.net_scope``) and the two local-endpoint judges that
import it: ``local_runtime.is_local_base_url`` and ``delegation_backend_mode.is_local_option``.
"""

from __future__ import annotations

import ipaddress
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import local_runtime, net_scope  # noqa: E402
from omh.plugin_bundle.omh.delegation_backend_mode import is_local_option  # noqa: E402
from omh.surfaces import mobile_pair  # noqa: E402

TAILSCALE_IPV4 = ("100.64.0.1", "100.83.1.2", "100.127.255.254")
NOT_TAILSCALE_IPV4 = ("100.63.255.255", "100.128.0.1", "192.168.1.2", "8.8.8.8")
TAILSCALE_IPV6 = ("fd7a:115c:a1e0::1", "fd7a:115c:a1e0:ab12::42", "FD7A:115C:A1E0::FFFF")
NOT_TAILSCALE_IPV6 = ("fd7a:115c:a1e1::1", "fd7b:115c:a1e0::1", "fc00::1", "::1")
TAILSCALE_NAMES = ("gpu.tail1234.ts.net", "GPU.Tail1234.TS.NET", "gpu.tail1234.ts.net.")
NOT_TAILSCALE_NAMES = ("evil.ts.net.example.com", "ts.net", ".ts.net", "notts.net", "gpu.ts.net.evil", "",
                       "a..ts.net", "user" + "@" + "gpu.ts.net", "gpu.ts.net/path", "bad host.ts.net", "gpu.ts.net:8000")


class NetScopeHelperTests(unittest.TestCase):
    def test_is_tailscale_address(self) -> None:
        for text in TAILSCALE_IPV4 + TAILSCALE_IPV6:
            with self.subTest(text=text):
                self.assertTrue(net_scope.is_tailscale_address(text))
                self.assertTrue(net_scope.is_tailscale_address(ipaddress.ip_address(text)))
                self.assertTrue(net_scope.is_tailscale_address(f"[{text}]"))
        for text in NOT_TAILSCALE_IPV4 + NOT_TAILSCALE_IPV6:
            with self.subTest(text=text):
                self.assertFalse(net_scope.is_tailscale_address(text))
        for value in (None, "", "not-an-ip", "gpu.tail1234.ts.net", 100, ["100.64.0.1"]):
            with self.subTest(value=value):
                self.assertFalse(net_scope.is_tailscale_address(value))

    def test_is_tailscale_hostname(self) -> None:
        for name in TAILSCALE_NAMES:
            with self.subTest(name=name):
                self.assertTrue(net_scope.is_tailscale_hostname(name))
        for name in NOT_TAILSCALE_NAMES:
            with self.subTest(name=name):
                self.assertFalse(net_scope.is_tailscale_hostname(name))
        self.assertFalse(net_scope.is_tailscale_hostname(None))


class LocalRuntimeTailscaleTests(unittest.TestCase):
    LOCAL_URLS = (
        "http://gpu.tail1234.ts.net:8000/v1",
        "http://GPU.TAIL1234.TS.NET.:8000/v1",
        "http://[fd7a:115c:a1e0::1]:8000",
        "http://100.83.1.2:11434",
    )
    NOT_LOCAL_URLS = (
        "https://api.openai.com/v1",
        "http://100.128.0.1:11434",
        "http://evil.ts.net.example.com:8000/v1",
        "http://ts.net:8000/v1",
    )
    REGRESSION_LOCAL = (
        "http://localhost:11434/v1",
        "http://127.0.0.1:11434/v1",
        "http://[::1]:11434/v1",
        "http://192.168.1.20:8000/v1",
        "http://10.0.0.5:8000/v1",
        "http://gpu-box.local:8000/v1",
        "http://ollama:11434/v1",
    )
    REGRESSION_NOT_LOCAL = (
        "http://8.8.8.8:11434/v1",
        "https://openrouter.ai/api/v1",
        "http://[bad/v1",
    )

    def test_tailscale_urls_are_local(self) -> None:
        for url in self.LOCAL_URLS:
            with self.subTest(url=url):
                self.assertTrue(local_runtime.is_local_base_url(url))

    def test_cloud_lookalikes_and_out_of_range_are_not_local(self) -> None:
        for url in self.NOT_LOCAL_URLS:
            with self.subTest(url=url):
                self.assertFalse(local_runtime.is_local_base_url(url))

    def test_existing_local_judgement_is_unchanged(self) -> None:
        for url in self.REGRESSION_LOCAL:
            with self.subTest(url=url):
                self.assertTrue(local_runtime.is_local_base_url(url))
        for url in self.REGRESSION_NOT_LOCAL:
            with self.subTest(url=url):
                self.assertFalse(local_runtime.is_local_base_url(url))


class DelegationLocalOptionTailscaleTests(unittest.TestCase):
    @staticmethod
    def option(base_url: str) -> dict[str, str]:
        return {"name": "x", "provider": "", "model": "m", "reasoning_effort": "", "base_url": base_url,
                "service_tier": ""}

    def test_tailscale_base_urls_are_local(self) -> None:
        for url in LocalRuntimeTailscaleTests.LOCAL_URLS:
            with self.subTest(url=url):
                self.assertTrue(is_local_option(self.option(url)))

    def test_cloud_lookalikes_and_out_of_range_are_not_local(self) -> None:
        for url in LocalRuntimeTailscaleTests.NOT_LOCAL_URLS:
            with self.subTest(url=url):
                self.assertFalse(is_local_option(self.option(url)))

    def test_existing_local_judgement_is_unchanged(self) -> None:
        for url in LocalRuntimeTailscaleTests.REGRESSION_LOCAL:
            with self.subTest(url=url):
                self.assertTrue(is_local_option(self.option(url)))
        for url in LocalRuntimeTailscaleTests.REGRESSION_NOT_LOCAL:
            with self.subTest(url=url):
                self.assertFalse(is_local_option(self.option(url)))


class MobilePairTailscaleScopeTests(unittest.TestCase):
    def test_tailscale_range_rank_uses_the_shared_scope(self) -> None:
        ifconfig = ("en0: flags\n\tinet 100.83.1.2 netmask x\n\tinet 100.128.0.1 netmask x\n")
        run = lambda argv: {("scutil", "--get", "LocalHostName"): (0, "studio\n", ""),
                            ("ifconfig",): (0, ifconfig, "")}.get(tuple(argv))
        self.assertEqual(
            mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
            [{"host": "studio.local", "kind": "local_name"}, {"host": "100.83.1.2", "kind": "tailscale_range"},
             {"host": "100.128.0.1", "kind": "other"}],
        )


if __name__ == "__main__":
    unittest.main()
