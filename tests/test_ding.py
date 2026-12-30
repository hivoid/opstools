#!/usr/bin/env python3
"""ding.py 的单元测试。

运行方式：
    python3 -m pytest tests/test_ding.py -v
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import ding


@pytest.fixture(autouse=True)
def _isolate_log(tmp_path, monkeypatch):
    """把日志重定向到临时目录，避免污染真实的 ~/.local/state/ding.log。"""
    monkeypatch.setattr(ding, "LOG_PATH", str(tmp_path / "ding.log"))


class TestPure:
    def test_split_target(self):
        assert ding.split_target("8080") == ("127.0.0.1", 8080)
        assert ding.split_target("1") == ("127.0.0.1", 1)
        assert ding.split_target("65535") == ("127.0.0.1", 65535)
        assert ding.split_target("localhost:5432") == ("localhost", 5432)
        assert ding.split_target("[::1]:80") == ("::1", 80)

    def test_split_target_empty_string(self):
        with pytest.raises(ValueError):
            ding.split_target("")

    def test_split_target_non_numeric_port(self):
        with pytest.raises(ValueError):
            ding.split_target("localhost:abc")

    def test_fmt_secs_zero(self):
        assert ding.fmt_secs(0) == "0s"

    def test_fmt_secs(self):
        assert ding.fmt_secs(59) == "59s"
        assert ding.fmt_secs(60) == "1m00s"
        assert ding.fmt_secs(125) == "2m05s"
        assert ding.fmt_secs(3599) == "59m59s"
        assert ding.fmt_secs(3600) == "1h00m"
        assert ding.fmt_secs(3661) == "1h01m"
        assert ding.fmt_secs(3720) == "1h02m"

    def test_fmt_secs_negative(self):
        out = ding.fmt_secs(-5)
        assert isinstance(out, str)
        assert "-" in out


class TestRunChild:
    def test_exit_code_passthrough(self):
        assert ding.run_child(["sh", "-c", "exit 7"], None, True) == 7

    def test_timeout_is_124(self):
        assert ding.run_child(["sleep", "30"], 0.5, True) == 124

    def test_missing_command_is_127(self):
        assert ding.run_child(["no-such-bin-xyz"], None, True) == 127


class TestWait:
    def test_wait_condition_timeout(self):
        rc = ding.wait_until(lambda: False, "nothing", "ok", 0.05, 0.1, True)
        assert rc == 124

    def test_wait_file_success(self, tmp_path):
        p = tmp_path / "f"
        p.touch()
        rc = ding.wait_until(lambda: p.exists(), str(p), "ok", 0.05, 1, True)
        assert rc == 0

    def test_wait_file_appears_later(self, tmp_path):
        p = tmp_path / "f"
        threading.Timer(0.2, p.touch).start()
        rc = ding.wait_until(lambda: p.exists(), str(p), "ok", 0.05, 2, True)
        assert rc == 0


class TestOnDone:
    def test_hook_runs_on_success(self, tmp_path):
        out = tmp_path / "out"
        rc = ding.run_child(["true"], None, True, f'echo "$DING_STATUS" > {out}')
        assert rc == 0
        assert out.read_text().strip() == "ok"

    def test_hook_runs_on_failure(self, tmp_path):
        out = tmp_path / "out"
        rc = ding.run_child(
            ["sh", "-c", "exit 7"], None, True, f'echo "$DING_LABEL" > {out}'
        )
        assert rc == 7
        assert out.read_text().strip() == "失败 (退出码 7)"

    def test_hook_env_vars(self, tmp_path):
        out = tmp_path / "out"
        hook = (
            f'printf "%s|%s|%s|%s" "$DING_STATUS" "$DING_RC" '
            f'"$DING_SECS" "$DING_WHAT" > {out}'
        )
        rc = ding.run_child(["sh", "-c", "exit 3"], None, True, hook)
        assert rc == 3
        status, hook_rc, secs, what = out.read_text().split("|")
        assert (status, hook_rc) == ("rc=3", "3")
        assert secs.endswith("s")
        assert what == "sh -c 'exit 3'"

    def test_hook_runs_on_timeout(self, tmp_path):
        out = tmp_path / "out"
        rc = ding.run_child(["sleep", "30"], 0.3, True, f'echo "$DING_STATUS" > {out}')
        assert rc == 124
        assert out.read_text().strip() == "timeout"

    def test_wait_mode_hook(self, tmp_path):
        out = tmp_path / "out"
        p = tmp_path / "f"
        p.touch()
        rc = ding.wait_until(
            lambda: p.exists(),
            "wait file",
            "ok",
            0.05,
            1,
            True,
            f'echo "$DING_WHAT" > {out}',
        )
        assert rc == 0
        assert out.read_text().strip() == "wait file"

    def test_hook_exit_code_does_not_change_rc(self, tmp_path):
        out = tmp_path / "out"
        rc = ding.run_child(["true"], None, True, f"echo x > {out}; exit 9")
        assert rc == 0
        assert out.read_text().strip() == "x"

    def test_missing_command_skips_hook(self, tmp_path):
        out = tmp_path / "out"
        rc = ding.run_child(["no-such-bin-xyz"], None, True, f"echo hi > {out}")
        assert rc == 127
        assert not out.exists()


class TestCli:
    def test_short_alias(self, tmp_path):
        out = tmp_path / "out"
        r = subprocess.run(
            [
                sys.executable,
                str(Path(ding.__file__).resolve()),
                "-q",
                "-d",
                f"echo hi > {out}",
                "--",
                "true",
            ],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "HOME": str(tmp_path)},
        )
        assert r.returncode == 0, r.stderr
        assert out.read_text().strip() == "hi"

    def test_help_lists_on_done(self):
        r = subprocess.run(
            [sys.executable, str(Path(ding.__file__).resolve()), "-h"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0
        assert "--on-done" in r.stdout
        assert "DING_STATUS" in r.stdout
