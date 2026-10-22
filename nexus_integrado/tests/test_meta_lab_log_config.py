"""Regression for the deliberately path-only Meta LAB Gunicorn access log."""

from pathlib import Path
import runpy
import unittest


class MetaLabLogSecurityTests(unittest.TestCase):
    def test_log_format_never_includes_meta_challenge_query(self):
        config = runpy.run_path(
            str(Path(__file__).resolve().parents[1] /
                "gunicorn_meta_lab_conf.py")
        )
        fmt = config["access_log_format"]
        self.assertEqual(fmt, "%(m)s %(U)s %(s)s")
        self.assertEqual(config["accesslog"], "-")
        for forbidden in ("%(r)s", "%(q)s", "%(f)s",
                          "%({authorization}i)s", "%({cookie}i)s"):
            with self.subTest(atom=forbidden):
                self.assertNotIn(forbidden, fmt)


if __name__ == "__main__":
    unittest.main()
