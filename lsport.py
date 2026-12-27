#!/usr/bin/env python3
"""lsport — 谁在监听这个端口？

用法:
  lsport                列出所有监听中的 TCP 端口
  lsport 8080 5432      只看这些端口（也可写 /etc/services 里的服务名，如 http）
  lsport -u 5353        看 UDP
  lsport -v 8080        显示完整命令行
  lsport -k 8080        向占用端口的进程发 SIGTERM（先确认）
  lsport -k -n 8080     dry-run：只打印会做什么，不发信号
  lsport -k -y 8080     跳过确认

依赖: Linux 用 ss；macOS/其他系统用 lsof；进程详情用 ps。只用 Python 3 标准库。
限制: 非 root 时只能看到自己进程的 PID，这是内核规则，不是脚本能绕开的。
退出码: 0 正常；1 没有匹配的监听端口；2 参数错误；3 缺少 ss 和 lsof。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import socket
import subprocess
import sys

# ---- 配置：改这里就够了 ----
YES_WORD = "y"  # 确认时输入的词
CMD_WIDTH = 60  # 非.verbose 时命令行的显示宽度
CMD_TIMEOUT = 5  # 外部命令超时（秒）
# ----------------------------

LINUX = sys.platform.startswith("linux")


def run(cmd: list[str]) -> str | None:
    """运行外部命令，返回 stdout；命令不存在或超时返回 None。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=CMD_TIMEOUT)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return r.stdout


def truncate(s: str, w: int) -> str:
    return s if len(s) <= w else s[: w - 1] + "…"


# ---------------------------------------------------------------- 解析


def parse_ss(text: str) -> list[dict]:
    """解析 `ss -ltnpH` / `-lunpH` 输出。
    行形如: LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:* users:(("node",pid=1234,fd=21))
    """
    rows, seen = [], set()
    for line in text.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 5:
            continue
        port = parts[3].rsplit(":", 1)[-1]
        if not port.isdigit():
            continue
        proc = parts[5] if len(parts) > 5 else ""
        procs = re.findall(r'\("([^"]*)",pid=(\d+)', proc)
        if not procs:  # 看不到进程：通常是别人的
            key = (port, None)
            if key not in seen:
                seen.add(key)
                rows.append({"port": int(port), "pid": None, "name": None})
            continue
        for name, pid in procs:
            key = (port, int(pid))
            if key not in seen:
                seen.add(key)
                rows.append({"port": int(port), "pid": int(pid), "name": name})
    return rows


def parse_lsof(text: str) -> list[dict]:
    """解析 `lsof -nP -iTCP -sTCP:LISTEN -Fpcn` 输出。
    行形如: p1234 / cnode / n*:8080
    """
    rows, seen = [], set()
    pid = name = None
    for line in text.splitlines():
        if len(line) < 2:
            continue
        tag, val = line[0], line[1:]
        if tag == "p":
            pid, name = int(val), None
        elif tag == "c":
            name = val
        elif tag == "n" and pid is not None:
            port = val.rsplit(":", 1)[-1]
            if not port.isdigit():
                continue
            key = (port, pid)
            if key not in seen:
                seen.add(key)
                rows.append({"port": int(port), "pid": pid, "name": name})
    return rows


def list_listeners(udp: bool) -> list[dict] | None:
    """返回监听端口列表；两个工具都没有时返回 None。"""
    if shutil.which("ss"):
        out = run(["ss", "-lunpH" if udp else "-ltnpH"])
        if out is not None:
            return parse_ss(out)
    if shutil.which("lsof"):
        args = (
            ["lsof", "-nP", "-iUDP"]
            if udp
            else ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]
        )
        out = run(args + ["-Fpcn"])
        if out is not None:
            return parse_lsof(out)
    return None


def resolve_port(s: str, udp: bool) -> int | None:
    if s.isdigit():
        return int(s)
    try:
        return socket.getservbyname(s, "udp" if udp else "tcp")
    except OSError:
        return None


# ---------------------------------------------------------------- 进程详情


def proc_detail(pid: int) -> dict:
    """取 cwd / 命令行 / 用户 / 启动时间。任何一项拿不到就不显示。"""
    d: dict = {"pid": pid}
    if LINUX:
        try:
            d["cwd"] = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            pass
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = [x.decode(errors="replace") for x in f.read().split(b"\0") if x]
            if argv:
                d["cmdline"] = " ".join(argv)
        except OSError:
            pass
    out = run(["ps", "-o", "user=,lstart=,command=", "-p", str(pid)])
    if out:
        # "user  Sun Dec 27 09:10:11 2026  /usr/bin/node server.js"
        parts = out.strip().split(None, 6)
        if len(parts) >= 7:
            d.setdefault("user", parts[0])
            d.setdefault("started", " ".join(parts[1:6]))
            d.setdefault("cmdline", parts[6])
    return d


# ---------------------------------------------------------------- 输出


def header() -> None:
    print(f"{'PORT':<11} {'PID':>7}  {'USER':<10} {'STARTED':<24} COMMAND")


def print_row(row: dict, detail: dict, udp: bool, verbose: bool) -> None:
    port = f"{row['port']}/{'udp' if udp else 'tcp'}"
    if row["pid"] is None:
        name = row["name"] or "未知"
        print(
            f"{port:<11} {'-':>7}  {'?':<10} {'?':<24} {name}  (其他用户的进程，需要 root 才能看 PID)"
        )
        return
    cmd = detail.get("cmdline") or row["name"] or "?"
    print(
        f"{port:<11} {row['pid']:>7}  {detail.get('user', '?'):<10} "
        f"{detail.get('started', '?'):<24} {truncate(cmd, CMD_WIDTH)}"
    )
    if verbose and len(cmd) > CMD_WIDTH:
        print(f"{'':<11} {'':>7}  {truncate(cmd, CMD_WIDTH) and ''}{cmd}")
    if detail.get("cwd"):
        print(f"{'':<11} {'':>7}  cwd: {detail['cwd']}")


def confirm(pid: int, cmd: str) -> bool:
    try:
        ans = (
            input(
                f"{'':<11} {'':>7}  向 PID {pid} ({truncate(cmd, 40)}) 发 SIGTERM？[y/N] "
            )
            .strip()
            .lower()
        )
    except (EOFError, KeyboardInterrupt):
        return False
    return ans == YES_WORD


# ---------------------------------------------------------------- 主流程


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="lsport",
        description="谁在监听这个端口？",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n  lsport 8080\n  lsport -k -n 5432\n  lsport -u dns\n",
    )
    ap.add_argument(
        "ports", nargs="*", metavar="PORT", help="端口或服务名；不填则列出全部"
    )
    ap.add_argument("-u", "--udp", action="store_true", help="看 UDP 而不是 TCP")
    ap.add_argument("-v", "--verbose", action="store_true", help="显示完整命令行")
    ap.add_argument(
        "-k",
        "--kill",
        action="store_true",
        help="向占用端口的进程发 SIGTERM（需指定端口）",
    )
    ap.add_argument(
        "-n", "--dry-run", action="store_true", help="只打印会做什么，不发信号"
    )
    ap.add_argument("-y", "--yes", action="store_true", help="跳过确认")
    args = ap.parse_args(argv)

    if args.kill and not args.ports:
        ap.error("-k 需要指定至少一个端口")
    if args.dry_run and not args.kill:
        ap.error("-n 只和 -k 一起用")

    ports = []
    for s in args.ports:
        p = resolve_port(s, args.udp)
        if p is None:
            print(f"lsport: 不认识的端口或服务名: {s}", file=sys.stderr)
            return 2
        ports.append(p)

    listeners = list_listeners(args.udp)
    if listeners is None:
        print("lsport: 既没有 ss 也没有 lsof，无法列出端口", file=sys.stderr)
        return 3

    want = set(ports)
    rows = [r for r in listeners if not want or r["port"] in want]
    rows.sort(key=lambda r: (r["port"], r["pid"] or 0))
    if not rows:
        if want:
            print(f"没有进程在监听: {', '.join(map(str, sorted(want)))}")
        return 1

    header()
    hinted_root = False
    for row in rows:
        detail = proc_detail(row["pid"]) if row["pid"] is not None else {}
        print_row(row, detail, args.udp, args.verbose)
        if not args.kill:
            continue
        pid = row["pid"]
        if pid is None:
            if not hinted_root:
                print(
                    "lsport: 看不到这个端口的 PID，需要 root 才能 kill", file=sys.stderr
                )
                hinted_root = True
            continue
        if pid == 1 or pid == os.getpid():
            print(f"{'':<11} {'':>7}  拒绝: 不会向 PID {pid} 发信号")
            continue
        if args.dry_run:
            print(f"{'':<11} {'':>7}  [dry-run] 会向 PID {pid} 发 SIGTERM")
            continue
        if not args.yes and not confirm(
            pid, detail.get("cmdline") or row["name"] or "?"
        ):
            print(f"{'':<11} {'':>7}  跳过")
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"{'':<11} {'':>7}  已发 SIGTERM")
        except ProcessLookupError:
            print(f"{'':<11} {'':>7}  进程已经不在了")
        except PermissionError:
            print(f"{'':<11} {'':>7}  没有权限")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
