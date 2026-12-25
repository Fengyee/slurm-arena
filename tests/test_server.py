import gzip
import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from slurm_arena import config, server


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        config.write_private(Path(self.folder.name) / "status.json", '{"kind":"status"}')
        self.web = server.make(Path(self.folder.name), "s3cret", 0)
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()

    def ask(self, path, method="GET", body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.web.server_address[1], timeout=5)
        conn.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        response = conn.getresponse()
        text = response.read().decode()
        conn.close()
        return response, text

    def test_nothing_without_the_key(self):
        for path in ("/", "/index.html", "/app.js", "/api/status", "/api/leaderboard", "/../config.py", "/?key=wrong"):
            with mock.patch("time.sleep"):
                response, text = self.ask(path)
            self.assertEqual(response.status, 401, path)
            self.assertNotIn("kind", text)

    def test_the_key_opens_the_page_and_is_not_stored_in_the_cookie(self):
        response, _ = self.ask("/?key=s3cret")
        cookie = response.getheader("Set-Cookie")
        self.assertEqual(response.status, 303)
        self.assertNotIn("s3cret", cookie)
        jar = cookie.split(";")[0]
        self.assertIn("app.js", self.ask("/", Cookie=jar)[1])
        self.assertEqual(json.loads(self.ask("/api/status", Cookie=jar)[1])["doc"], {"kind": "status"})
        self.assertEqual(self.ask("/api/leaderboard", Cookie=jar)[1], "null")
        self.assertEqual(self.ask("/config.py", Cookie=jar)[0].status, 404)
        self.assertEqual(self.ask("/login", "POST", "key=s3cret")[0].status, 303)

    def test_the_page_holds_the_first_answer_and_no_job_name_can_break_out(self):
        jar = self.ask("/?key=s3cret")[0].getheader("Set-Cookie").split(";")[0]
        doc = {"kind": "status", "name": "</script><script>alert(1)</script>\\1"}
        config.write_private(Path(self.folder.name) / "status.json", json.dumps(doc))
        html = self.ask("/", Cookie=jar)[1]
        inside = html.split('id="first">')[1].split("</script>")[0]
        self.assertEqual(json.loads(inside)["doc"], doc)
        self.assertNotIn("<script>alert", html)

    def test_an_open_connection_answers_at_once(self):
        jar = self.ask("/?key=s3cret")[0].getheader("Set-Cookie").split(";")[0]
        conn = http.client.HTTPConnection("127.0.0.1", self.web.server_address[1], timeout=5)
        self.addCleanup(conn.close)
        took = []
        for _ in range(9):
            start = time.monotonic()
            conn.request("GET", "/app.js", headers={"Cookie": jar})
            self.assertTrue(conn.getresponse().read())
            took.append(time.monotonic() - start)
        self.assertLess(sorted(took)[4], 0.03)  # a delayed receipt costs 0.04

    def test_the_login_form_is_at_both_names_of_the_page(self):
        for path in ("/", "/index.html"):
            self.assertIn("/login", self.ask(path)[1])

    def test_what_the_browser_has_is_not_sent_again(self):
        jar = self.ask("/?key=s3cret")[0].getheader("Set-Cookie").split(";")[0]
        for path, kept in (("/app.js", "private, no-cache"), ("/api/status", "no-store")):
            first, body = self.ask(path, Cookie=jar)
            self.assertEqual(first.getheader("Cache-Control"), kept)  # data never reaches the disk
            again, nothing = self.ask(path, Cookie=jar, If_None_Match=first.getheader("ETag"))
            self.assertEqual((again.status, nothing), (304, ""))
            self.assertEqual(self.ask(path, If_None_Match=first.getheader("ETag"))[0].status, 401)
            conn = http.client.HTTPConnection("127.0.0.1", self.web.server_address[1], timeout=5)
            conn.request("GET", path, headers={"Cookie": jar, "Accept-Encoding": "gzip"})
            zipped = conn.getresponse()
            raw = zipped.read()
            conn.close()
            if zipped.getheader("Content-Encoding"):
                self.assertEqual(gzip.decompress(raw).decode(), body)
        config.write_private(Path(self.folder.name) / "status.json", '{"kind":"other"}')
        self.assertEqual(self.ask("/api/status", Cookie=jar, If_None_Match=first.getheader("ETag"))[0].status, 200)

    def test_other_host_names_are_refused(self):
        self.assertEqual(self.ask("/?key=s3cret", Host="evil.example")[0].status, 421)


class ConfigTest(unittest.TestCase):
    def load(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        Path(folder.name, "config.ini").write_text(text)
        with mock.patch.dict(os.environ, SLURM_ARENA_CONFIG=folder.name, SLURM_ARENA_STATE=folder.name):
            return config.load()

    def test_the_template_is_valid_and_private_by_default(self):
        cfg = self.load(config.TEMPLATE.format(partitions="gpu, scavenge"))
        self.assertEqual(cfg.partitions, ["gpu", "scavenge"])
        self.assertEqual((cfg.board, cfg.real_names, cfg.node_names), (False, False, False))

    def test_a_typo_in_names_never_means_real(self):
        with self.assertRaises(ValueError):
            self.load("[leaderboard]\nnames = aliases\n")

    def test_the_range_of_useful_cards(self):
        self.assertEqual((self.load("").hide_below, self.load("").hide_above), ("titan_xp", "a100"))
        self.assertEqual(self.load("[gpus]\nhide_above =\n").hide_above, "")
        with self.assertRaises(ValueError):
            self.load("[gpus]\nhide_above = a1oo\n")

    def test_keys_are_generated_once_and_private(self):
        cfg = self.load("")
        key = cfg.secret("VIEW_KEY")
        self.assertEqual(cfg.secret("VIEW_KEY"), key)
        self.assertEqual(stat.S_IMODE(cfg.secrets_file.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
