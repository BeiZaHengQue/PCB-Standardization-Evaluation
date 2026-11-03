from __future__ import annotations

import socket


def is_usable_lan_address(address: str) -> bool:
    """排除回环、链路本地，以及 Clash 一类 TUN 常用的 benchmark 网段。"""

    if address.startswith(("127.", "169.254.", "198.18.", "198.19.")):
        return False
    return True


def lan_addresses() -> list[str]:
    """列出可用于局域网访问的 IPv4 地址，默认路由所在网卡排最前。

    UDP ``connect`` 只设置对端地址、不发包，断网环境同样可用。虚拟网卡
    （VMware/Hyper-V）无法零依赖识别，仍会列出，由使用者挑手机能通的那个。
    """

    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass

    primary = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            primary = probe.getsockname()[0]
            addresses.add(primary)
    except OSError:
        pass

    usable = sorted(a for a in addresses if is_usable_lan_address(a))
    if primary in usable:
        usable.remove(primary)
        usable.insert(0, primary)
    return usable


def preferred_lan_address() -> str | None:
    """返回默认路由所在网卡的地址；没有可用地址时返回 None。"""

    addresses = lan_addresses()
    return addresses[0] if addresses else None
