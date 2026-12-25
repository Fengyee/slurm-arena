import os
import sqlite3
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from slurm_arena import check, gpus, slurm, status
from slurm_arena.config import Config

SINFO = """\
node01  mix     gpu:a100:4          gpu:a100:3(IDX:0-2)
node01  mix     gpu:a100:4          gpu:a100:3(IDX:0-2)
node02  alloc   gpu:a100:4          gpu:a100:1(IDX:0)
node03  drain*  gpu:v100:8          gpu:v100:0(IDX:N/A)
node04  idle    gpu:2(S:0-1)        gpu:0
node05  mix-    (null)              (null)
"""
QUEUE = ["11|gpu|gres/gpu:a100:2|RUNNING|1-02:03:04|node01|2026-12-01T09:00:00|2-00:00:00|2|2026-12-01T10:00:00|900|N/A|train|with|pipes",
         "12_[1-9%2]|gpu|N/A|PENDING|0:00|(Priority)|2026-12-01T09:00:00|UNLIMITED|1|N/A|800|1-9%2|sweep"]


class ParserTest(unittest.TestCase):
    def test_nodes_count_once_and_only_reachable_gpus_are_free(self):
        self.assertEqual(slurm.parse_nodes(SINFO.splitlines()), {
            "a100": {"total": 8, "free": 1, "block": 1, "hosts": {"node01", "node02"}},
            "v100": {"total": 8, "free": 0, "block": 0, "hosts": set()},
            "gpu": {"total": 2, "free": 2, "block": 2, "hosts": {"node04"}}})

    def test_queue(self):
        run, wait = slurm.parse_queue(QUEUE)
        self.assertEqual((run["name"], run["elapsed"], run["limit"], run["node"], run["need"], run["nodes"]),
                         ("train|with|pipes", 93_784, 172_800, "node01", {"a100": 2}, 2))
        self.assertEqual((wait["reason"], wait["limit"], wait["node"], wait["need"], wait["start"], wait["priority"], wait["tasks"]),
                         ("Priority", None, "", {}, None, 800, 9))

    def test_a_reason_never_carries_node_names(self):
        def job(state, where):
            return slurm.parse_queue([f"1|gpu|gpu:1|{state}|1:00|{where}|2026-12-01T09:00:00|1:00:00|1|N/A|1|N/A|x"])[0]
        for where in ("(ReqNodeNotAvail, UnavailableNodes:node[01-05])", "(ReqNodeNotAvail(Unavailable:node01))"):
            self.assertEqual(job("PENDING", where)["reason"], "ReqNodeNotAvail")
        for state in ("COMPLETING", "SUSPENDED"):
            self.assertEqual((job(state, "node07")["node"], job(state, "node07")["reason"]), ("node07", ""))

    def test_your_shell_settings_do_not_change_what_slurm_prints(self):
        with mock.patch.dict(os.environ, SLURM_TIME_FORMAT="relative", SQUEUE_STATES="PD", SLURM_CONF="/etc/x"):
            env = slurm.environment()
        self.assertEqual((env["SLURM_TIME_FORMAT"], env["SLURM_CONF"]), ("standard", "/etc/x"))
        self.assertNotIn("SQUEUE_STATES", env)

    def test_unreadable_dates_are_an_error_not_an_empty_week(self):
        with mock.patch.object(slurm, "run", return_value=["1|ann|gpu|RUNNING|Mon 10:00|Mon 10:00|Unknown|gres/gpu=1"]):
            with self.assertRaises(OSError):
                slurm.accounting(datetime(2026, 12, 1), datetime(2026, 12, 2), 1)

    def test_finished_keeps_recent_jobs_newest_first(self):
        lines = ["1|1|FAILED|2026-12-01T09:00:00|2026-12-01T10:00:00|1:0|a|b", "2|9_1|CANCELLED by 7|None|2026-12-01T11:00:00|0:0|c",
                 "3|3|FAILED|2026-11-01T09:00:00|2026-11-01T10:00:00|1:0|old",
                 "4|4|RUNNING|2026-12-01T09:00:00|Unknown|0:0|d"]
        jobs = slurm.parse_finished(lines, slurm.parse_time("2026-12-01T00:00:00"))
        self.assertEqual([(j["id"], j["state"], j["name"]) for j in jobs], [("2", "CANCELLED", "c"), ("1", "FAILED", "a|b")])
        self.assertEqual([(j["job"], j["start"]) for j in jobs],
                         [("9_1", None), ("1", slurm.parse_time("2026-12-01T09:00:00"))])

    def test_gpu_spellings(self):
        for text, counts in (("gres:gpu:h100:8", {"h100": 8}), ("gres/gpu:a100=2", {"a100": 2}), ("gres/gpu:2", {"gpu": 2}),
                             ("gpu:4(S:0-1)", {"gpu": 4}), ("gpu:a100_3g.20gb:2,gpu:a100:1", {"a100_3g.20gb": 2, "a100": 1}),
                             ("shard:8", {}), ("(null)", {})):
            self.assertEqual(slurm._gres(text), counts, text)

    def test_first_node(self):
        for text, node in (("gpu[03-05,09],big1", "gpu03"), ("gpu07", "gpu07"), ("a1,b2", "a1"), ("r[1-2]n0", "r1n0"), ("", "")):
            self.assertEqual(slurm.first_node(text), node)

    def test_check_explains_what_a_site_lacks(self):
        def marks(**conf):
            return [mark for mark, _ in check.judge_config(conf)]
        db = "accounting_storage/slurmdbd"
        self.assertEqual(marks(AccountingStorageType="accounting_storage/none"), [check.BAD])
        self.assertEqual(marks(AccountingStorageType=db, AccountingStorageTRES="cpu,mem"), [check.OK, check.BAD, check.OK])
        self.assertEqual(marks(AccountingStorageType=db, AccountingStorageTRES="cpu,gres/gpu", PrivateData="jobs,usage"),
                         [check.OK, check.NOTE, check.NOTE])
        self.assertEqual(marks(AccountingStorageType=db, AccountingStorageTRES="gres/gpu,gres/gpu:a100", PrivateData="none"),
                         [check.OK] * 3)

    def test_durations(self):
        self.assertEqual([slurm.parse_duration(x) for x in ("5:06", "1:00:00", "2-00:00:01", "UNLIMITED")],
                         [306, 3600, 172_801, None])


class StatusTest(unittest.TestCase):
    def document(self, finished=None, **settings):
        cfg = Config(Path("/nonexistent"), Path("/nonexistent"), "ann", partitions=["gpu"], **settings)
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        ended = time.time() - 60
        failed = [{"id": "9", "state": "FAILED", "ended": ended, "exit": "1:0", "name": "secret-idea"},
                  {"id": "8", "state": "COMPLETED", "ended": ended, "exit": "0:0", "name": "x"},
                  {"id": "7", "state": "CANCELLED", "ended": ended, "exit": "0:0", "name": "x"}]
        with mock.patch.object(slurm, "queue", return_value=slurm.parse_queue(QUEUE)), \
                mock.patch.object(slurm, "line", side_effect=OSError("no")), mock.patch.object(slurm, "accounting", return_value=[]), \
                mock.patch.object(slurm, "finished", return_value=failed, side_effect=finished), \
                mock.patch.object(slurm, "nodes", return_value=slurm.parse_nodes(SINFO.splitlines())):
            return status.document(cfg, conn)

    def test_counts_and_trend(self):
        doc = self.document()
        self.assertEqual(doc["counts"], {"running": 1, "pending": 9, "failed": 1, "completed": 1})
        self.assertEqual([j["gpus"] for j in doc["active"]], ["a100:4", ""])  # on two nodes
        self.assertEqual(doc["trend"]["free"]["gpu/a100"], [1])
        self.assertEqual([g["model"] for g in doc["pools"][0]["gpus"]], ["a100", "v100", "gpu"])

    def test_without_accounting_the_queue_still_shows(self):
        doc = self.document(finished=OSError("no slurmdbd"))
        self.assertEqual(doc["counts"], {"running": 1, "pending": 9, "failed": None, "completed": None})

    def test_node_names_stay_home_by_default_and_job_names_can(self):
        self.assertNotIn("node01", str(self.document()))
        self.assertIn("node01", str(self.document(node_names=True)))
        self.assertIn("secret-idea", str(self.document()))
        hidden = str(self.document(job_names=False))
        self.assertNotIn("secret-idea", hidden)
        self.assertNotIn("pipes", hidden)


class GpuNameTest(unittest.TestCase):
    def test_spellings_agree(self):
        for a, b in (("a100", "nvidia_a100"), ("v100", "Tesla-V100"), ("a6000", "nvidia_rtx_a6000"),
                     ("rtx2080ti", "geforce_rtx_2080_ti"), ("rtx6000ada", "rtx_6000_ada"), ("h100", "h100-sxm")):
            self.assertEqual(gpus.weight(a, {}), gpus.weight(b, {}), (a, b))

    def test_similar_names_stay_apart(self):
        order = ["b200", "h200", "h100", "a100", "l40s", "a6000", "a40", "a4000", "gtx_1080_ti"]
        weights = [gpus.weight(m, {}) for m in order]
        self.assertEqual(weights, sorted(weights, reverse=True))
        self.assertEqual(len(set(weights)), len(weights))

    def test_slices_unknown_models_and_overrides(self):
        self.assertAlmostEqual(gpus.weight("a100_3g.20gb", {}), 3 / 7, places=2)
        self.assertFalse(gpus.known("npu9000", {}))
        self.assertEqual(gpus.weight("NPU9000", {"npu9000": 2.5}), 2.5)
        self.assertTrue(gpus.known("NPU9000", {"npu9000": 2.5}))


if __name__ == "__main__":
    unittest.main()
