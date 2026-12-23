import contextlib
import io
import json
import os
import stat
import tempfile
import time
import unittest
from argparse import Namespace
from dataclasses import replace
from pathlib import Path
from unittest import mock

from slurm_arena import __main__ as main
from slurm_arena import cloud, config, status

STATUS = {"kind": "status"}


class CollectTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.cfg = config.Config(self.dir, self.dir, "ann", board=True, real_names=True)
        self.cfg.save_secrets(CLOUD_URL="https://x.invalid")
        self.stored = {}
        for patch in (mock.patch.object(status, "document", side_effect=lambda *a: dict(STATUS)),
                      mock.patch.object(main, "start_board"),
                      mock.patch.object(cloud, "push", side_effect=lambda c, kind, text: self.stored.update({kind: text})),
                      mock.patch.object(cloud, "purge", side_effect=lambda c, kind: self.stored.pop(kind, None))):
            patch.start()
            self.addCleanup(patch.stop)

    def board_made_with(self, cfg):
        config.write_private(self.dir / "leaderboard.settings", main.board_settings(cfg))
        main.save(cfg, {"kind": "leaderboard", "me": "ann"})

    def test_a_new_leaderboard_is_uploaded_once(self):
        self.board_made_with(self.cfg)
        main.collect(self.cfg)
        self.assertEqual(json.loads(self.stored["leaderboard"])["me"], "ann")
        self.stored.clear()
        main.collect(self.cfg)
        self.assertNotIn("leaderboard", self.stored)

    def test_a_failed_upload_is_tried_again(self):
        self.board_made_with(self.cfg)
        with mock.patch.object(cloud, "push", side_effect=OSError("down")), self.assertRaises(OSError):
            main.collect(self.cfg)
        main.collect(self.cfg)
        self.assertEqual(set(self.stored), {"status", "leaderboard"})

    def test_stricter_settings_take_the_old_leaderboard_down_at_once(self):
        for stricter in (replace(self.cfg, real_names=False), replace(self.cfg, board=False)):
            self.board_made_with(self.cfg)
            main.collect(self.cfg)
            self.assertIn("leaderboard", self.stored)
            main.collect(stricter)
            self.assertNotIn("leaderboard", self.stored)
            self.assertFalse((self.dir / "leaderboard.json").exists())

    def test_it_comes_down_even_when_slurm_does_not_answer(self):
        self.board_made_with(self.cfg)
        main.collect(self.cfg)
        with mock.patch.object(status, "document", side_effect=OSError("squeue")), self.assertRaises(OSError):
            main.collect(replace(self.cfg, board=False))
        self.assertNotIn("leaderboard", self.stored)

    def test_changed_settings_make_a_new_one_due(self):
        settings = main.board_settings(self.cfg)
        (self.dir / "leaderboard.attempt").write_text(settings)
        (self.dir / "leaderboard.stamp").write_text(f"{main.board.slot_of(time.time())} {settings}")
        self.assertFalse(main.board_due(self.cfg))
        self.assertTrue(main.board_due(replace(self.cfg, real_names=False)))

    def test_a_folder_that_cannot_lock_is_reported(self):
        with mock.patch("fcntl.flock", side_effect=OSError(38, "Function not implemented")):
            with self.assertRaisesRegex(ValueError, "SLURM_ARENA_STATE"):
                main.collect(self.cfg)


class CronTest(unittest.TestCase):
    """Against a stand-in crontab that keeps its table in a file."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.table = self.dir / "table"
        stub = self.dir / "crontab"
        stub.write_text(f"""#!/bin/sh
if [ "$1" = -l ]; then
  [ -e '{self.dir}/broken' ] && {{ echo 'cannot reach spool' >&2; exit 1; }}
  [ -e '{self.table}' ] || {{ echo 'no crontab for ann' >&2; exit 1; }}
  cat '{self.table}'
else cat > '{self.table}'; fi
""")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        self.cfg = config.Config(self.dir, self.dir, "ann")
        patch = mock.patch.dict(os.environ, PATH=f"{self.dir}:{os.environ['PATH']}", SLURM_CONF="/etc/site.conf")
        patch.start()
        self.addCleanup(patch.stop)

    def cron(self, command):
        with contextlib.redirect_stdout(io.StringIO()):
            return main.cron(self.cfg, Namespace(command=command))

    def test_other_lines_survive(self):
        self.table.write_text("MAILTO=me\n1 2 * * * other\n")
        self.cron("install-cron")
        self.cron("install-cron")
        text = self.table.read_text()
        self.assertEqual(text.count("slurm_arena collect"), 1)
        self.assertIn("SLURM_CONF='/etc/site.conf'", text)
        self.cron("uninstall-cron")
        self.assertEqual(self.table.read_text(), "MAILTO=me\n1 2 * * * other\n")

    def test_a_first_crontab(self):
        self.cron("install-cron")
        self.assertTrue(self.table.read_text().startswith(main.CRON[0]))

    def test_nothing_is_written_when_in_doubt(self):
        for text, broken in (("1 2 * * * other\n", True), (f"{main.CRON[0]}\nx\n1 2 * * * other\n", False),
                             (f"{main.CRON[1]}\n{main.CRON[0]}\n1 2 * * * other\n", False)):
            self.table.write_text(text)
            if broken:
                (self.dir / "broken").touch()
            for command in ("install-cron", "uninstall-cron"):
                with self.assertRaises(ValueError):
                    self.cron(command)
            (self.dir / "broken").unlink() if broken else None
            self.assertEqual(self.table.read_text(), text)


if __name__ == "__main__":
    unittest.main()
