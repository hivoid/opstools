import unittest

import ding


class Pure(unittest.TestCase):
    def test_split_target(self):
        self.assertEqual(ding.split_target("8080"), ("127.0.0.1", 8080))
        self.assertEqual(ding.split_target("1"), ("127.0.0.1", 1))
        self.assertEqual(ding.split_target("65535"), ("127.0.0.1", 65535))
        self.assertEqual(ding.split_target("localhost:5432"), ("localhost", 5432))
        self.assertEqual(ding.split_target("[::1]:80"), ("::1", 80))

    def test_split_target_empty_string(self):
        with self.assertRaises(ValueError):
            ding.split_target("")

    def test_split_target_non_numeric_port(self):
        with self.assertRaises(ValueError):
            ding.split_target("localhost:abc")

    def test_fmt_secs_zero(self):
        self.assertEqual(ding.fmt_secs(0), "0s")

    def test_fmt_secs(self):
        self.assertEqual(ding.fmt_secs(59), "59s")
        self.assertEqual(ding.fmt_secs(60), "1m00s")
        self.assertEqual(ding.fmt_secs(125), "2m05s")
        self.assertEqual(ding.fmt_secs(3599), "59m59s")
        self.assertEqual(ding.fmt_secs(3600), "1h00m")
        self.assertEqual(ding.fmt_secs(3661), "1h01m")
        self.assertEqual(ding.fmt_secs(3720), "1h02m")

    def test_fmt_secs_negative(self):
        out = ding.fmt_secs(-5)
        self.assertIsInstance(out, str)
        self.assertIn("-", out)


class RunChild(unittest.TestCase):
    def test_exit_code_passthrough(self):
        self.assertEqual(ding.run_child(["sh", "-c", "exit 7"], None, True), 7)

    def test_timeout_is_124(self):
        self.assertEqual(ding.run_child(["sleep", "30"], 0.5, True), 124)

    def test_missing_command_is_127(self):
        self.assertEqual(ding.run_child(["no-such-bin-xyz"], None, True), 127)


class Wait(unittest.TestCase):
    def test_wait_condition_timeout(self):
        rc = ding.wait_until(lambda: False, "nothing", "ok", 0.05, 0.1, True)
        self.assertEqual(rc, 124)

    def test_wait_file_success(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f")
            open(p, "w").close()
            rc = ding.wait_until(lambda: os.path.exists(p), p, "ok", 0.05, 1, True)
            self.assertEqual(rc, 0)

    def test_wait_file_appears_later(self):
        import os
        import tempfile
        import threading

        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f")
            threading.Timer(0.2, lambda: open(p, "w").close()).start()
            rc = ding.wait_until(lambda: os.path.exists(p), p, "ok", 0.05, 2, True)
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
