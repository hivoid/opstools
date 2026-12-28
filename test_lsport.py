import importlib
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

lsport = importlib.import_module("lsport")

SS_FIXTURE = """\
LISTEN 0      4096         0.0.0.0:8080      0.0.0.0:*  users:(("node",pid=1234,fd=21))
LISTEN 0      128          127.0.0.1:5432     0.0.0.0:*  users:(("postgres",pid=900,fd=5),("postgres",pid=901,fd=5))
LISTEN 0      511                    *:22                  *:*        users:(("sshd",pid=1,fd=3))
LISTEN 0      4096      [::ffff:0.0.0.0]:8080            [::]:*   users:(("node",pid=1234,fd=22))
LISTEN 0      100              0.0.0.0:9000            0.0.0.0:*
"""

LSOF_FIXTURE = """\
p1234
cnode
n*:8080
p900
cpostgres
n127.0.0.1:5432
p901
cpostgres
n127.0.0.1:5432
p4321
cmysqld
n*:3306
"""


class ParseSs(unittest.TestCase):
    def setUp(self):
        self.rows = lsport.parse_ss(SS_FIXTURE)

    def test_reads_port_pid_and_name(self):
        row = next(r for r in self.rows if r["port"] == 8080)
        self.assertEqual(row, {"port": 8080, "pid": 1234, "name": "node"})

    def test_multi_process_column_yields_each_pid(self):
        pids = sorted(r["pid"] for r in self.rows if r["port"] == 5432)
        self.assertEqual(pids, [900, 901])

    def test_v4_v6_same_port_same_pid_deduplicated(self):
        self.assertEqual(sum(1 for r in self.rows if r["port"] == 8080), 1)

    def test_no_process_means_pid_none(self):
        row = next(r for r in self.rows if r["port"] == 9000)
        self.assertIsNone(row["pid"])

    def test_lines_without_port_ignored(self):
        self.assertEqual(lsport.parse_ss("header\nfoo bar\n\n"), [])


class ParseLsof(unittest.TestCase):
    def test_groups_n_lines_under_current_process(self):
        rows = lsport.parse_lsof(LSOF_FIXTURE)
        self.assertIn({"port": 8080, "pid": 1234, "name": "node"}, rows)
        self.assertIn({"port": 3306, "pid": 4321, "name": "mysqld"}, rows)

    def test_same_port_different_pids_both_kept(self):
        rows = lsport.parse_lsof(LSOF_FIXTURE)
        self.assertEqual(sum(1 for r in rows if r["port"] == 5432), 2)

    def test_duplicate_same_port_pid_dedup(self):
        rows = lsport.parse_lsof("p1\ncx\nn*:80\nn*:80\n")
        self.assertEqual(rows, [{"port": 80, "pid": 1, "name": "x"}])

    def test_n_before_p_ignored(self):
        self.assertEqual(
            lsport.parse_lsof("n*:80\np1\ncx\nn*:80\n"),
            [{"port": 80, "pid": 1, "name": "x"}],
        )

    def test_n_line_without_port_ignored(self):
        rows = lsport.parse_lsof("p1\ncx\nnTCP\n")
        self.assertEqual(rows, [])


class Resolve(unittest.TestCase):
    def test_digit_string(self):
        self.assertEqual(lsport.resolve_port("8080", False), 8080)

    def test_unknown_name_is_none(self):
        self.assertIsNone(lsport.resolve_port("no-such-service", False))


class KillSafety(unittest.TestCase):
    """parse 层不碰系统；这里只验证 main 的决策，不发真实信号。"""

    @staticmethod
    def _proc_detail(*args, **kwargs):
        pid = args[0] if args else 1
        return {"pid": pid, "cmdline": "x"}

    def run_main(self, argv, listeners):
        with (
            mock.patch.object(lsport, "list_listeners", return_value=listeners),
            mock.patch.object(lsport, "proc_detail", side_effect=self._proc_detail),
            mock.patch.object(lsport.os, "kill") as kill,
        ):
            rc = lsport.main(argv)
        return rc, kill

    def test_dry_run_never_sends_signal(self):
        rc, kill = self.run_main(
            ["-k", "-n", "1"], [{"port": 1, "pid": 1, "name": "systemd"}]
        )
        self.assertIsInstance(rc, int)
        kill.assert_not_called()

    def test_refuses_pid_1(self):
        rc, kill = self.run_main(
            ["-k", "-y", "1"], [{"port": 1, "pid": 1, "name": "systemd"}]
        )
        self.assertIsInstance(rc, int)
        kill.assert_not_called()

    def test_refuses_self(self):
        me = os.getpid()
        rc, kill = self.run_main(
            ["-k", "-y", "9"], [{"port": 9, "pid": me, "name": "me"}]
        )
        self.assertIsInstance(rc, int)
        kill.assert_not_called()

    def test_yes_sends_sigterm(self):
        rc, kill = self.run_main(
            ["-k", "-y", "1"], [{"port": 1, "pid": 4242, "name": "x"}]
        )
        self.assertIsInstance(rc, int)
        kill.assert_called_once_with(4242, signal.SIGTERM)

    def test_pid_none_never_sends(self):
        rc, kill = self.run_main(
            ["-k", "-y", "1"], [{"port": 1, "pid": None, "name": None}]
        )
        self.assertIsInstance(rc, int)
        kill.assert_not_called()

    def test_kill_requires_port(self):
        with self.assertRaises(SystemExit) as cm:
            lsport.main(["-k"])
        self.assertEqual(cm.exception.code, 2)


class Integration(unittest.TestCase):
    """真起一个 http.server，验证全链路；只在 Linux 且有 ss 时跑。"""

    def setUp(self):
        if not (
            sys.platform.startswith("linux")
            and subprocess.run(["which", "ss"], capture_output=True).stdout
        ):
            self.skipTest("需要 Linux + ss")

        self.srv = subprocess.Popen(
            [sys.executable, "-m", "http.server", "18080"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                rows = lsport.list_listeners(False) or []
            except Exception:
                rows = []
            if any(r["port"] == 18080 for r in rows):
                break
            time.sleep(0.1)

    def tearDown(self):
        srv = getattr(self, "srv", None)
        if srv is None or srv.poll() is not None:
            return
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
            srv.wait()

    def test_finds_our_server(self):
        rows = [r for r in lsport.list_listeners(False) if r["port"] == 18080]
        self.assertTrue(rows, "5 秒内未发现监听端口 18080 的进程")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["port"], 18080)
        self.assertEqual(rows[0]["pid"], self.srv.pid)
        self.assertIn("python", (rows[0]["name"] or "").lower())


if __name__ == "__main__":
    unittest.main()
