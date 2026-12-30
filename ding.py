#!/usr/bin/env python3
"""ding — 等它结束，然后通知我。

用法:
  ding -- make test          跑命令，结束时通知成功/失败和耗时；退出码原样传出去
  ding make test             同上（命令不以 - 开头时可以省略 --）
  ding -p <pid>              等 PID 退出（每 2 秒探测一次）
  ding -w 8080               等本机端口开始监听（可写 host:port）
  ding -f /tmp/x.lock        等文件出现
  ding -t 600 -w 8080        最多等 600 秒，超时退出码 124
  ding -d CMD -p 1234        结束时执行自定义命令（--on-done CMD）
  ding -l [N]                看最近 N 条日志（默认 20）
  ding -q -- make test       只记日志，不弹通知

通知方式按顺序尝试: notify-send → osascript (macOS) → 终端标题 + 响铃
日志: ~/.local/state/ding.log，每行: 时间<TAB>结果<TAB>秒数<TAB>说明
退出码: 子命令的退出码；等待超时 124；等待被 Ctrl-C 打断 130；参数错误 2

-d/--on-done CMD: 结束时用 shell 执行 CMD（成功/失败/超时/中断都触发），
  结果经环境变量 $DING_STATUS/$DING_RC/$DING_SECS/$DING_WHAT/$DING_LABEL
  传入；其退出码不影响 ding 自身的退出码
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime

# ---- 配置：改这里就够了 ----
LOG_PATH = os.path.expanduser("~/.local/state/ding.log")
INTERVAL = 2.0  # 等待模式的探测间隔（秒）
NOTIFY_APP = "ding"  # 通知里显示的应用名
NOTIFY_MS = 8000  # notify-send 的显示时长（毫秒），部分桌面忽略此项
# ----------------------------


def fmt_secs(s: float) -> str:
    s = int(s)
    h, m = s // 3600, (s % 3600) // 60
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s % 60:02d}s"
    return f"{s}s"


def truncate(s: str, w: int) -> str:
    return s if len(s) <= w else s[: w - 1] + "…"


# ---------------------------------------------------------------- 日志与通知


def log_line(status: str, secs: float, what: str) -> None:
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(
                f"{datetime.now():%Y-%m-%dT%H:%M:%S}\t{status}\t{int(secs)}\t{what}\n"
            )
    except OSError as e:
        print(f"ding: 写日志失败: {e}", file=sys.stderr)


def show_log(n: int) -> int:
    try:
        with open(LOG_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        print("ding: 还没有日志", file=sys.stderr)
        return 0
    for line in lines[-n:]:
        parts = line.split("\t", 3)
        if len(parts) == 4:
            ts, status, secs, what = parts
            print(f"{ts}  {status:<10} {fmt_secs(int(secs)):>8}  {what}")
        else:
            print(line)
    return 0


def notify(title: str, body: str, ok: bool) -> None:
    if shutil.which("notify-send"):
        subprocess.run(
            [
                "notify-send",
                "-a",
                NOTIFY_APP,
                "-u",
                "normal" if ok else "critical",
                "-t",
                str(NOTIFY_MS),
                title,
                body,
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    if sys.platform == "darwin" and shutil.which("osascript"):
        esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification "{esc(body)}" with title "{esc(title)}"',
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    # 退化：写终端标题并响铃
    sys.stdout.write(f"\x1b]0;ding: {title}\x07\a")
    sys.stdout.flush()


# ---------------------------------------------------------------- 完成动作


def run_hook(
    cmd: str, status: str, rc: int, secs: float, what: str, label: str
) -> None:
    """--on-done: 结束后用 shell 执行自定义命令，结果经 DING_* 环境变量传入。"""
    env = {
        **os.environ,
        "DING_STATUS": status,
        "DING_RC": str(rc),
        "DING_SECS": fmt_secs(secs),
        "DING_WHAT": what,
        "DING_LABEL": label,
    }
    try:
        hrc = subprocess.run(cmd, check=False, shell=True, env=env).returncode
    except OSError as e:
        print(f"ding: --on-done 无法执行: {e}", file=sys.stderr)
        return
    if hrc != 0:
        print(f"ding: --on-done 退出码 {hrc}", file=sys.stderr)


# ---------------------------------------------------------------- 三种探测


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # 进程存在，只是不是我的
        return True
    return True


def split_target(s: str) -> tuple[str, int]:
    """'8080' -> ('127.0.0.1', 8080)；'localhost:5432' -> ('localhost', 5432)。"""
    host, sep, port = s.rpartition(":")
    if not sep:
        return "127.0.0.1", int(s)
    return host.strip("[]") or "127.0.0.1", int(port)


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- 两种运行模式


def run_child(
    cmd: list[str], timeout: float | None, quiet: bool, on_done: str | None = None
) -> int:
    what = shlex.join(cmd)
    t0 = time.monotonic()
    try:
        rc = subprocess.run(cmd, timeout=timeout).returncode
        status, ok, label = (
            ("ok", True, "成功")
            if rc == 0
            else (f"rc={rc}", False, f"失败 (退出码 {rc})")
        )
    except subprocess.TimeoutExpired:  # run() 会先 kill 并等待子进程
        rc, status, ok, label = 124, "timeout", False, "超时"
    except FileNotFoundError:
        print(f"ding: 找不到命令: {cmd[0]}", file=sys.stderr)
        return 127
    except KeyboardInterrupt:
        rc, status, ok, label = 130, "interrupt", False, "中断"
    secs = time.monotonic() - t0
    log_line(status, secs, what)
    print(
        f"ding: {label}，用时 {fmt_secs(secs)} · {truncate(what, 80)}", file=sys.stderr
    )
    if not quiet:
        notify(label, f"{fmt_secs(secs)} · {truncate(what, 80)}", ok)
    if on_done:
        run_hook(on_done, status, rc, secs, what, label)
    return rc


def wait_until(
    probe,
    describe: str,
    ok_label: str,
    interval: float,
    timeout: float | None,
    quiet: bool,
    on_done: str | None = None,
) -> int:
    t0 = time.monotonic()
    deadline = t0 + timeout if timeout else None
    print(f"ding: 等待 {describe} …（Ctrl-C 取消）", file=sys.stderr)
    try:
        while True:
            if probe():
                status, rc, ok, label = "ok", 0, True, ok_label
                break
            if deadline and time.monotonic() >= deadline:
                status, rc, ok, label = "timeout", 124, False, "超时"
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        status, rc, ok, label = "interrupt", 130, False, "中断"
    secs = time.monotonic() - t0
    log_line(status, secs, describe)
    print(f"ding: {label}，等待 {fmt_secs(secs)} · {describe}", file=sys.stderr)
    if not quiet:
        notify(label, f"{fmt_secs(secs)} · {describe}", ok)
    if on_done:
        run_hook(on_done, status, rc, secs, describe, label)
    return rc


# ---------------------------------------------------------------- 主流程


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="ding",
        description="等它结束，然后通知我。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  ding -- make test        跑命令并在结束时通知\n"
            "  ding -p 12345            等 PID 退出\n"
            "  ding -d 'say done' -p 12345   结束后执行自定义命令\n"
            "  ding -t 300 -w 5432      最多等 5 分钟，等端口开起来\n"
            "  ding -f build/done        等文件出现\n"
            "  ding -l 10                看最近 10 条日志\n"
        ),
    )
    ap.add_argument("-p", "--pid", type=int, metavar="PID", help="等这个 PID 退出")
    ap.add_argument("-w", "--wait-port", metavar="[HOST:]PORT", help="等端口开始监听")
    ap.add_argument("-f", "--wait-file", metavar="PATH", help="等文件出现")
    ap.add_argument(
        "-i",
        "--interval",
        type=float,
        default=INTERVAL,
        metavar="SEC",
        help="探测间隔（默认 %(default)s 秒）",
    )
    ap.add_argument(
        "-t", "--timeout", type=float, metavar="SEC", help="最长等多久；超时退出码 124"
    )
    ap.add_argument(
        "-d",
        "--on-done",
        metavar="CMD",
        help="完成时用 shell 执行 CMD（成功/失败/超时/中断都触发）；"
        "结果经 $DING_STATUS/$DING_RC/$DING_SECS/$DING_WHAT/$DING_LABEL 传入",
    )
    ap.add_argument("-q", "--quiet", action="store_true", help="不弹通知，仍记日志")
    ap.add_argument(
        "-l",
        "--log",
        type=int,
        nargs="?",
        const=20,
        metavar="N",
        help="看最近 N 条日志",
    )
    args, cmd = ap.parse_known_args(argv)

    if cmd and cmd[0] == "--":
        cmd = cmd[1:]

    modes = [
        bool(args.pid),
        bool(args.wait_port),
        bool(args.wait_file),
        args.log is not None,
        bool(cmd),
    ]
    if sum(modes) == 0:
        ap.print_help()
        return 2
    if sum(modes) > 1:
        ap.error("同一时间只能做一件事：命令、-p、-w、-f、-l 只选一个")

    if args.log is not None:
        return show_log(args.log)

    if cmd:
        return run_child(cmd, args.timeout, args.quiet, args.on_done)

    if args.pid is not None:
        if args.pid <= 0:
            ap.error("-p 需要一个正整数 PID")
        return wait_until(
            lambda: not pid_alive(args.pid),
            f"PID {args.pid} 退出",
            f"PID {args.pid} 已结束",
            args.interval,
            args.timeout,
            args.quiet,
            args.on_done,
        )

    if args.wait_port is not None:
        try:
            host, port = split_target(args.wait_port)
        except ValueError:
            ap.error("-w 格式应为 PORT 或 HOST:PORT")
        return wait_until(
            lambda: port_open(host, port),
            f"端口 {host}:{port} 开放",
            f"端口 {port} 已就绪",
            args.interval,
            args.timeout,
            args.quiet,
            args.on_done,
        )

    if args.wait_file is not None:
        path = os.path.expanduser(args.wait_file)
        return wait_until(
            lambda: os.path.exists(path),
            f"文件 {path} 出现",
            f"文件已出现: {path}",
            args.interval,
            args.timeout,
            args.quiet,
            args.on_done,
        )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
