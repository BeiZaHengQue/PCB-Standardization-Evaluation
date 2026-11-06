from __future__ import annotations

import locale
import logging
import socket
import subprocess
import sys

try:
    import psutil
except ImportError:  # pragma: no cover - 依赖清单已固定版本
    psutil = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)
_missing_psutil_warned = False


# 虚拟/隧道网卡的名字特征。它们同样有 IPv4，但手机连不到：选进二维码就是
# 一张必然超时的死码（2026-11-03 真机两次踩到 VMnet1 和旧网段地址）。
_VIRTUAL_INTERFACE_HINTS = (
    "vmware",
    "virtualbox",
    "hyper-v",
    "vethernet",
    "loopback",
    "bluetooth",
    "蓝牙",
    "tailscale",
    "zerotier",
    "clash",
    "mihomo",
    "wireguard",
    "openvpn",
    "vpn",
    "tun",
    "tap",
    "wsl",
    "docker",
    "npcap",
    "本地连接*",
)


def is_usable_lan_address(address: str) -> bool:
    """排除回环、链路本地，以及 Clash 一类 TUN 常用的 benchmark 网段。"""

    if address.startswith(("127.", "169.254.", "198.18.", "198.19.")):
        return False
    return True


def lan_addresses() -> list[str]:
    """列出手机真正可能访问到的本机 IPv4，默认路由所在网卡排最前。

    虚拟/隧道网卡整张排除：它们有 IPv4 却不在手机可达的局域网里。psutil
    不可用时退回系统主机名解析，只做网段过滤（此时无法识别虚拟网卡）。
    默认路由用 UDP ``connect`` 探测，只设置对端地址、不发包。
    """

    physical = _interface_ipv4_addresses()
    if physical is None:
        candidates: list[str] = []
        try:
            infos = socket.getaddrinfo(
                socket.gethostname(), None, socket.AF_INET
            )
            candidates = [info[4][0] for info in infos]
        except OSError:
            pass
    else:
        candidates = physical

    usable = sorted({a for a in candidates if is_usable_lan_address(a)})
    primary = _primary_address()
    if primary in usable:
        usable.remove(primary)
        usable.insert(0, primary)
    return usable


def preferred_lan_address() -> str | None:
    """返回首选局域网地址；没有可用地址时返回 None。"""

    addresses = lan_addresses()
    return addresses[0] if addresses else None


def wifi_ssid() -> str:
    """当前连接的 Wi-Fi 名称；取不到（未连 Wi-Fi、非 Windows）返回空串。

    只用于给用户提示「手机要连哪个 Wi-Fi」，取不到不影响上传流程。
    """

    if sys.platform != "win32":
        return ""
    try:
        completed = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    encoding = locale.getpreferredencoding(False)
    text = (completed.stdout or b"").decode(encoding, errors="replace")
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() == "SSID":
            return value.strip()
    return ""


def _interface_ipv4_addresses() -> list[str] | None:
    """返回物理网卡上处于启用状态的 IPv4；psutil 不可用时返回 None。"""

    if psutil is None:
        # 只提醒不阻断：缺 psutil 时仍列出全部地址，但可能把 VMware/Hyper-V
        # 网卡排到前面，二维码会指向手机连不上的死地址。
        global _missing_psutil_warned
        if not _missing_psutil_warned:
            _missing_psutil_warned = True
            logger.warning(
                "未安装 psutil，无法排除虚拟网卡，二维码地址可能选到 "
                "VMware/Hyper-V 网卡；请用项目 .venv 启动（requirements.txt 已含 psutil）"
            )
        return None
    try:
        stats = psutil.net_if_stats()
        addresses: list[str] = []
        for name, addrs in psutil.net_if_addrs().items():
            info = stats.get(name)
            if info is not None and not info.isup:
                continue
            if _is_virtual_interface(name):
                continue
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    addresses.append(addr.address)
        return addresses
    except Exception:  # psutil 在个别环境会抛平台相关异常
        return None


def _is_virtual_interface(name: str) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in _VIRTUAL_INTERFACE_HINTS)


def _primary_address() -> str:
    """默认路由所在网卡的地址；完全断网时返回空串。"""

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
    except OSError:
        return ""
