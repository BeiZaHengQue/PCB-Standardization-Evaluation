from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from backend.utils import network


@pytest.mark.parametrize(
    "name",
    [
        "VMware Network Adapter VMnet1",
        "VMware Network Adapter VMnet8",
        "vEthernet (Default Switch)",
        "VirtualBox Host-Only Network",
        "Bluetooth Network Connection",
        "本地连接* 9",
        "Tailscale",
        "WireGuard Tunnel",
        "Clash",
        "WSL",
    ],
)
def test_virtual_interface_names_are_recognised(name: str) -> None:
    assert network._is_virtual_interface(name)


@pytest.mark.parametrize("name", ["WLAN", "以太网", "Ethernet", "Wi-Fi"])
def test_physical_interface_names_are_kept(name: str) -> None:
    assert not network._is_virtual_interface(name)


def test_interface_addresses_skip_virtual_and_down(monkeypatch) -> None:
    def ipv4(address: str) -> SimpleNamespace:
        return SimpleNamespace(address=address, family=socket.AF_INET)

    addrs = {
        "WLAN": [ipv4("192.168.3.130")],
        "VMware Network Adapter VMnet1": [ipv4("192.168.152.1")],
        "以太网": [ipv4("10.0.0.5")],
    }
    stats = {
        "WLAN": SimpleNamespace(isup=True),
        "VMware Network Adapter VMnet1": SimpleNamespace(isup=True),
        "以太网": SimpleNamespace(isup=False),
    }
    monkeypatch.setattr(
        network,
        "psutil",
        SimpleNamespace(net_if_addrs=lambda: addrs, net_if_stats=lambda: stats),
    )

    assert network._interface_ipv4_addresses() == ["192.168.3.130"]


def test_lan_addresses_puts_default_route_first(monkeypatch) -> None:
    monkeypatch.setattr(
        network,
        "_interface_ipv4_addresses",
        lambda: ["192.168.3.130", "10.0.0.5"],
    )
    monkeypatch.setattr(network, "_primary_address", lambda: "10.0.0.5")

    assert network.lan_addresses() == ["10.0.0.5", "192.168.3.130"]


def test_lan_addresses_drops_loopback_and_link_local(monkeypatch) -> None:
    monkeypatch.setattr(
        network,
        "_interface_ipv4_addresses",
        lambda: ["127.0.0.1", "169.254.1.2", "192.168.3.130"],
    )
    monkeypatch.setattr(network, "_primary_address", lambda: "")

    assert network.lan_addresses() == ["192.168.3.130"]


def test_lan_addresses_falls_back_to_hostname_without_psutil(monkeypatch) -> None:
    monkeypatch.setattr(network, "psutil", None)
    monkeypatch.setattr(network, "_primary_address", lambda: "")

    assert all(network.is_usable_lan_address(a) for a in network.lan_addresses())


def test_wifi_ssid_parses_netsh_output(monkeypatch) -> None:
    output = (
        "    SSID                   : C513_Wi-Fi5\n"
        "    BSSID                  : c2:02:c9:90:e4:e4\n"
    ).encode("utf-8")
    monkeypatch.setattr(
        network.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=output),
    )

    assert network.wifi_ssid() == "C513_Wi-Fi5"


def test_wifi_ssid_returns_empty_when_netsh_fails(monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise OSError("netsh 不可用")

    monkeypatch.setattr(network.subprocess, "run", boom)

    assert network.wifi_ssid() == ""
