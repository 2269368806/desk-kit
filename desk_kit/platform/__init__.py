"""跨平台底座：端口、进程、PATH、换行符。

Windows 走 ctypes 直接问系统，不启子进程；Linux 读 /proc；
macOS 用 lsof。三个平台对外暴露的接口完全一样，
上层命令不需要知道自己跑在哪。
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SYSTEM = platform.system()  # Windows / Darwin / Linux


@dataclass(frozen=True)
class Listener:
    """一个正在监听的端口。"""

    port: int
    address: str
    pid: int
    process: str = ""

    @property
    def label(self) -> str:
        who = self.process or "未知进程"
        return f"{who} (pid {self.pid})"


# --------------------------------------------------------------------------
# Windows 实现：ctypes 调 iphlpapi，一次拿到所有 TCP 表项
# --------------------------------------------------------------------------

def _windows_listeners() -> list[tuple[str, int, int]]:
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class MIB_TCPROW_OWNER_PID(ctypes.Structure):  # noqa: N801 - Windows API 官方结构名
        _fields_ = [
            ("dwState", wintypes.DWORD),
            ("dwLocalAddr", wintypes.DWORD),
            ("dwLocalPort", wintypes.DWORD),
            ("dwRemoteAddr", wintypes.DWORD),
            ("dwRemotePort", wintypes.DWORD),
            ("dwOwningPid", wintypes.DWORD),
        ]

    af_inet = 2
    tcp_table_owner_pid_listener = 3
    mib_tcp_state_listen = 2
    no_error = 0

    # 先问大小，再分配缓冲区，避免表变大时截断
    size = wintypes.DWORD(0)
    get_size = ctypes.windll.iphlpapi.GetExtendedTcpTable
    get_size(None, ctypes.byref(size), False, af_inet,
             tcp_table_owner_pid_listener, 0)
    if size.value == 0:
        return []

    buf = ctypes.create_string_buffer(size.value)
    ret = get_size(buf, ctypes.byref(size), False, af_inet,
                   tcp_table_owner_pid_listener, 0)
    if ret != no_error:
        return []

    count = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
    rows_array = ctypes.cast(
        ctypes.addressof(buf) + ctypes.sizeof(wintypes.DWORD),
        ctypes.POINTER(MIB_TCPROW_OWNER_PID),
    )

    out: list[tuple[str, int, int]] = []
    for i in range(count):
        row = rows_array[i]
        if row.dwState != mib_tcp_state_listen:
            continue
        # dwLocalPort 低 16 位是端口，高字节序
        port = ((row.dwLocalPort & 0xFF) << 8) | ((row.dwLocalPort >> 8) & 0xFF)
        addr_int = row.dwLocalAddr
        addr = ".".join(str((addr_int >> s) & 0xFF) for s in (0, 8, 16, 24))
        out.append((addr, port, int(row.dwOwningPid)))
    return out


def _windows_process_name(pid: int) -> str:
    """查进程名。用 tasklist 而不是 OpenProcess，免管理员权限也能拿到。

    tasklist 找不到进程时不是报错退出，而是打印一行提示（"信息: 没有运行的
    任务匹配指定标准"）。早先靠 line.startswith("INFO:") 判断，只在英文
    系统上成立。实测在 pythonw 无控制台环境下，中文提示的编码会坏掉，
    于是那段乱码被当成进程名返回，输出里就出现一坨垃圾。

    所以不再猜提示文本长什么样，而是校验结果本身像不像进程名：
    tasklist 的 CSV 第一列是带引号的 exe 名，例如 "chrome.exe"。
    不是这个形状就当作没查到。
    """
    if pid <= 0:
        return ""
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=5,
            encoding="utf-8", errors="replace",
            # 无控制台环境下（pythonw / 计划任务）不给 stdin 会挂住
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""

    line = result.stdout.strip()
    if not line:
        return ""
    first = line.split(",")[0].strip().strip('"')
    # 合法形状：非空、不含空白和逗号、带扩展名的可执行名
    if not first or "," in first or any(ch.isspace() for ch in first):
        return ""
    if "." not in first:
        return ""
    return first


# --------------------------------------------------------------------------
# Linux 实现：读 /proc/net/tcp + /proc/<pid>/comm
# --------------------------------------------------------------------------

def _linux_listeners() -> list[tuple[str, int, int]]:
    rows: list[tuple[str, int, int]] = []
    for name in ("tcp", "tcp6"):
        table = Path("/proc/net") / name
        try:
            text = table.read_text()
        except OSError:
            continue
        for line in text.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 10:
                continue
            if parts[3] != "0A":  # 0A = LISTEN
                continue
            addr_hex, _, port_hex = parts[1].partition(":")
            if not port_hex:
                continue
            port = int(port_hex, 16)
            if name == "tcp":
                # /proc/net/tcp 里是小端序：0100007F 是 127.0.0.1
                n = int(addr_hex, 16)
                addr = ".".join(str((n >> s) & 0xFF) for s in (0, 8, 16, 24))
            else:
                addr = "::"
            pid = _linux_inode_to_pid(parts[9])
            rows.append((addr, port, pid))
    return rows


def _linux_inode_to_pid(inode: str) -> int:
    """按 socket inode 反查 pid。扫 /proc/<pid>/fd，快路径先试常见目录。"""
    target = f"socket:[{inode}]"
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        fd_dir = entry / "fd"
        try:
            for fd in fd_dir.iterdir():
                try:
                    if os.readlink(fd) == target:
                        return int(entry.name)
                except OSError:
                    continue
        except (OSError, PermissionError):
            continue
    return 0


def _linux_process_name(pid: int) -> str:
    if pid <= 0:
        return ""
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


# --------------------------------------------------------------------------
# macOS 实现：lsof -nP -iTCP -sTCP:LISTEN
# --------------------------------------------------------------------------

def _macos_listeners() -> list[tuple[str, int, int]]:
    lsof = shutil.which("lsof")
    if not lsof:
        return []
    try:
        result = subprocess.run(
            [lsof, "-nP", "-iTCP", "-sTCP:LISTEN", "-F", "pn"],
            capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    rows: list[tuple[str, int, int]] = []
    pid = 0
    for line in result.stdout.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid:
            # lsof -nP 给的是 address:port，IPv6 会是 [::1]:3000
            body = line[1:]
            host, _, port_text = body.rpartition(":")
            if not port_text.isdigit():
                continue
            rows.append((host.strip("[]") or "*", int(port_text), pid))
    return rows


def _empty_process_name(pid: int) -> str:
    return ""


# --------------------------------------------------------------------------
# 对外统一接口
# --------------------------------------------------------------------------

def list_listeners() -> list[Listener]:
    """当前所有监听中的 TCP 端口。查不到就返回空列表，不抛异常。"""
    if SYSTEM == "Windows":
        raw = _windows_listeners()
        namer = _windows_process_name
    elif SYSTEM == "Linux":
        raw = _linux_listeners()
        namer = _linux_process_name
    elif SYSTEM == "Darwin":
        raw = _macos_listeners()
        namer = _empty_process_name
    else:
        raw = []
        namer = _empty_process_name

    seen: dict[int, Listener] = {}
    for addr, port, pid in raw:
        if port in seen:
            continue
        seen[port] = Listener(port=port, address=addr, pid=pid,
                             process=namer(pid) if pid else "")
    return sorted(seen.values(), key=lambda item: item.port)


def port_owner(port: int) -> Listener | None:
    for item in list_listeners():
        if item.port == port:
            return item
    return None


def path_entries(scope: str = "process") -> tuple[list[str], str]:
    """返回 (PATH 条目, 这个 PATH 的来源说明)。

    scope: process 当前进程 / user 用户级持久 / machine 系统级持久
    """
    if scope == "process":
        raw = os.environ.get("PATH", "")
        return _split(raw), "当前进程"

    if SYSTEM == "Windows":
        return _windows_persistent_path(scope)

    home = Path.home()
    if scope == "user":
        candidates = [home / ".profile", home / ".bash_profile", home / ".zshrc"]
        for file in candidates:
            if file.is_file():
                entries = _path_from_shell_rc(file)
                if entries:
                    return entries, f"用户级（{file.name}）"
        return [], "用户级（没找到 PATH 设置）"
    return [], "系统级（/etc/profile 未解析）"


def _split(raw: str) -> list[str]:
    sep = ";" if SYSTEM == "Windows" else ":"
    return [p.strip().strip('"') for p in raw.split(sep) if p.strip()]


def _windows_persistent_path(scope: str) -> tuple[list[str], str]:
    if sys.platform != "win32":
        return [], "读不到注册表"
    try:
        import winreg
    except ImportError:
        return [], "读不到注册表"
    if scope == "user":
        hive, sub, label = winreg.HKEY_CURRENT_USER, "Environment", "用户级"
    else:
        hive = winreg.HKEY_LOCAL_MACHINE
        sub = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
        label = "系统级"
    try:
        with winreg.OpenKey(hive, sub) as key:
            raw, _ = winreg.QueryValueEx(key, "Path")
    except OSError as exc:
        return [], f"{label}读不到（{exc.winerror}）"
    return _split(str(raw)), label


def _path_from_shell_rc(file: Path) -> list[str]:
    """从 shell 配置里抠 PATH= 那一行。够用就行，不做完整 shell 解析。"""
    try:
        text = file.read_text(errors="replace")
    except OSError:
        return []
    entries: list[str] = []
    home = Path.home()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("export PATH=") and not stripped.startswith("PATH="):
            continue
        _, _, value = stripped.partition("=")
        value = value.strip().strip('"').strip("'")
        # 先切分再展开，否则 Windows 的 C:\ 会被当成路径分隔符切坏
        for piece in value.split(":"):
            if not piece or piece.startswith("$"):
                continue
            piece = piece.replace("${HOME}", str(home)).replace("$HOME", str(home))
            if piece == "~" or piece.startswith("~/"):
                piece = str(home) + piece[1:]
            entries.append(piece)
    return entries


def which_all(name: str) -> list[str]:
    """找可执行文件的所有副本，按 PATH 顺序。"""
    found: list[str] = []
    exts = [""]
    if SYSTEM == "Windows":
        exts = os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(";")
    for entry in path_entries()[0]:
        base = Path(entry) / name
        for ext in exts:
            candidate = base.with_name(base.name + ext.lower()) if ext else base
            if candidate.is_file():
                found.append(str(candidate))
                break
    return found


def default_hosts_file() -> Path:
    if SYSTEM == "Windows":
        root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        return Path(root) / "System32" / "drivers" / "etc" / "hosts"
    return Path("/etc/hosts")


def can_write(path: Path) -> bool:
    """能不能写这个文件。Windows 上 hosts 需要管理员，这里先静态判断。"""
    if not path.exists():
        return os.access(path.parent, os.W_OK)
    return os.access(path, os.W_OK)


__all__ = [
    "SYSTEM",
    "Listener",
    "can_write",
    "default_hosts_file",
    "list_listeners",
    "path_entries",
    "port_owner",
    "which_all",
]
