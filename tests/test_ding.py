#!/usr/bin/env python3
"""ding.py 的单元测试。

运行方式：
    python3 -m pytest tests/test_ding.py -v
"""

from __future__ import annotations

import threading

import pytest

import ding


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
