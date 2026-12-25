import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from slurm_arena import board, forecast, gpus, slurm, status, storage
from slurm_arena.config import Config

NOW = datetime(2026, 12, 10, 15).timestamp()
HOUR = 3600


def config(folder="/nonexistent", **kw):
    return Config(Path(folder), Path(folder), "ann", **{"partitions": ["gpu"], **kw})


def job(**kw):
    kw = {"total": slurm.times(kw.get("need", {"a100": 2}), kw.get("nodes", 1)), "ready": kw.get("submitted", NOW - HOUR), **kw}
    return {"id": "7", "partition": "gpu", "state": "PENDING", "name": "mine", "need": {"a100": 2}, "nodes": 1,
            "elapsed": 0, "limit": 4 * HOUR, "node": "", "reason": "Priority", "submitted": NOW - HOUR,
            "start": None, "priority": 100, "tasks": 1, **kw}


def place(pending=True, priority=500, partition="gpu", reason="Priority", n=1, ends=None, node="", tasks=1, model="a100"):
    return {"partitions": [partition], "pending": pending, "reason": reason, "priority": priority, "gpus": {model: n},
            "tasks": tasks, "ends": ends, "node": node}


def row(user="bob", part="gpu", start="2026-12-09T10:00:00", submit="2026-12-09T09:00:00", eligible="2026-12-09T09:00:00", n=2):
    return "|".join(("1", user, part, "COMPLETED", submit, start, "2026-12-09T12:00:00", f"gres/gpu:a100={n},gres/gpu={n}", "n1", eligible))


class SlurmTest(unittest.TestCase):
    def test_the_line_is_read_by_position(self):
        def line(**fields):
            return "".join(str(fields.get(k.replace("-", "_"), "")).ljust(w)[:w] for k, w in slurm.LINE.items())
        rows = slurm.parse_line([
            line(Partition="gpu,spare", State="PENDING", PriorityLong=9, Reason="Priority", tres_per_node="gres/gpu:a100:2",
                 NumNodes=2, EndTime="N/A", ArrayTaskID="1,3-5%2"),
            line(Partition="gpu", State="RUNNING", PriorityLong=9, Reason="None", tres_per_node="N/A", NumNodes=1,
                 tres_alloc="cpu=4,gres/gpu=3,gres/gpu:a100=3", EndTime="2026-12-10T18:00:00", NodeList="n[1-2]"), ""])
        self.assertEqual(rows[0]["partitions"], ["gpu", "spare"])
        self.assertEqual((rows[0]["gpus"], rows[0]["tasks"], rows[0]["ends"]), ({"a100": 4}, 2, None))  # %2: two at once
        self.assertEqual((rows[1]["gpus"], rows[1]["node"], rows[1]["ends"]), ({"a100": 3}, "n1", NOW + 3 * HOUR))
        self.assertEqual(len(rows), 2)

    def test_nobody_is_named_in_what_we_ask_about_others(self):
        self.assertFalse({"UserName", "UserID", "Name", "Account", "JobID", "JobArrayID", "WorkDir", "Command"} & set(slurm.LINE))

    def test_gpus_asked_for_in_other_ways_are_found(self):
        def run(*command, **_):
            if "-O" in command:
                return ["5".ljust(80) + "cpu=4,node=2,gres/gpu=3,gres/gpu:a100=3".ljust(400) + "2026-12-03T09:00:00".ljust(24)]
            return ["5|gpu|N/A|PENDING|0:00|(Priority)|2026-12-01T09:00:00|1:00:00|2|N/A|1|N/A|x"]
        with mock.patch.object(slurm, "run", side_effect=run):
            found = slurm.queue("ann")[0]
        self.assertEqual((found["need"], found["total"]), ({"a100": 2}, {"a100": 3}))  # 2 on one node, 1 on the other
        self.assertEqual(found["ready"] - found["submitted"], 2 * 24 * HOUR)  # it waited for a dependency first

    def test_an_older_slurm_still_shows_the_queue(self):
        def run(*command, **_):
            if "-O" in command:
                raise subprocess.CalledProcessError(1, command)
            return ["5|gpu|N/A|PENDING|0:00|(Priority)|2026-12-01T09:00:00|1:00:00|1|N/A|1|N/A|x"]
        with mock.patch.object(slurm, "run", side_effect=run):
            self.assertEqual(slurm.queue("ann")[0]["need"], {})

    def test_array_sizes(self):
        self.assertEqual(slurm.array_tasks("1-500%2", at_once=True), 2)
        for text, n in (("1-9%2", 9), ("[3,7-9]", 4), ("0-10:5", 3), ("N/A", 1), ("", 1), ("4", 1)):
            self.assertEqual(slurm.array_tasks(text), n, text)


class WhyTest(unittest.TestCase):
    def test_reasons(self):
        for reason, answer in (("Priority", "queue"), ("Resources", "next"), ("QOSMaxGRESPerUser", "quota"),
                               ("QOSMaxJobsPerUserLimit", "quota"), ("AssocGrpGRES", "group"), ("QOSGrpGRES", "group"),
                               ("QOSMaxGRESPerJob", "never"), ("QOSMaxWallDurationPerJobLimit", "never"),
                               ("DependencyNeverSatisfied", "never"), ("MaxGRESPerAccount", "group"), ("Something", "other"), ("Nodes required for job are DOWN", "nodes")):
            self.assertEqual(forecast.why(reason), answer, reason)


class WaitsTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript(forecast.SCHEMA)
        self.slot = board.slot_of(slurm.parse_time("2026-12-09T10:00:00"))

    def waits(self, *rows):
        return forecast.waits(rows, [self.slot], board.slot_of)

    def test_a_person_counts_once_however_many_tasks(self):
        found = self.waits(*[row()] * 50, row(user="eve"))
        self.assertEqual(list(found.values()), [2])
        self.assertNotIn("bob", str(found))

    def test_time_spent_on_a_dependency_is_not_waiting(self):
        (key,) = self.waits(row(submit="2026-12-01T09:00:00", eligible="2026-12-09T09:59:30"))
        self.assertEqual(key[-1], 0)

    def test_jobs_that_never_started_or_started_elsewhere_do_not_count(self):
        self.assertEqual(self.waits(row(start="Unknown"), row(start="2026-12-08T10:00:00", submit="2026-12-08T09:00:00",
                                                              eligible="2026-12-08T09:00:00"), "broken|line"), {})

    def past(self, counts, everyone=True):
        forecast.store_waits(self.conn, [self.slot], {(self.slot, "gpu", "a100", 2, b): n for b, n in counts.items()}, everyone)
        return forecast.Past(self.conn, 0, True)

    def test_the_longer_you_have_waited_the_longer_the_rest(self):
        past = self.past({0: 50, 9: 40, 15: 10})  # a minute; 2 to 3 hours; 16 to 24 hours
        fresh, later = past.similar(["gpu"], "a100", 2, 0), past.similar(["gpu"], "a100", 2, HOUR)
        self.assertLessEqual(fresh["p50"], 60)
        self.assertGreater(later["p50"], HOUR)
        self.assertEqual((later["like"], later["n"], later["shorter"]), ("size", 100, 0.5))
        beyond = past.similar(["gpu"], "a100", 2, 40 * HOUR)
        self.assertEqual((beyond["shorter"], "p50" in beyond), (1.0, False))

    def test_a_wider_group_when_there_are_few(self):
        past = self.past({3: 20})
        self.assertEqual(past.similar(["gpu"], "a100", 8, 0)["like"], "model")
        self.assertEqual(past.similar(["gpu"], "v100", 1, 0)["like"], "partition")
        self.assertIsNone(past.similar(["other"], "a100", 2, 0))

    def test_without_the_leaderboard_other_peoples_waits_are_not_used(self):
        self.past({3: 20})
        self.assertEqual(forecast.Past(self.conn, 0, False).rows, [])

    def test_my_own_past_is_read_a_week_at_a_time_and_not_every_round(self):
        with mock.patch.object(slurm, "accounting", return_value=[row(user="ann")]) as ask:
            forecast.read_own(self.conn, config(), NOW)
            forecast.read_own(self.conn, config(), NOW + 120)
        self.assertIn(ask.call_count, (2, 3))
        for call in ask.call_args_list:
            self.assertLessEqual((call.args[1] - call.args[0]).days, 7)
            self.assertEqual(call.args[3], "ann")
        self.assertEqual(self.conn.execute("SELECT SUM(n), MAX(everyone) FROM waits").fetchone(), (1, 0))


class LineTest(unittest.TestCase):
    MODELS = {"a100": {"total": 8, "free": 1, "block": 1, "hosts": {"n1", "n2"}}}

    def test_who_goes_first(self):
        line = [place(), place(n=4, tasks=3), place(priority=50), place(partition="cpu"), place(model="v100"),
                place(reason="Dependency"), place(reason="QOSMaxGRESPerUser")]
        found = forecast.in_line(job(), line, self.MODELS, NOW)
        self.assertEqual((found["ahead"], found["same"], found["same_gpus"]), (5, 4, 13))

    def test_when_enough_gpus_come_free(self):
        def run(hours, n, node="n1"):
            return place(pending=False, ends=NOW + hours * HOUR, n=n, node=node)
        # One free; one job ahead wants 1 and I want 2, so two more must come free.
        line = [place(), run(5, 4), run(1, 1), run(2, 1), run(0.5, 8, node="elsewhere")]
        self.assertEqual(forecast.in_line(job(), line, self.MODELS, NOW)["room"], NOW + 2 * HOUR)
        self.assertNotIn("room", forecast.in_line(job(), [place(n=90), run(5, 4)], self.MODELS, NOW))

    def test_progress(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript(forecast.SCHEMA)
        self.assertEqual(forecast.moved(conn, NOW, {"7": 20}, 280), {})
        self.assertEqual(forecast.moved(conn, NOW + 600, {"7": 12}, 280), {"7": [8, 600]})
        forecast.moved(conn, NOW + 2 * HOUR, {}, 280)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM place").fetchone(), (0,))


class EtaTest(unittest.TestCase):
    def eta(self, active=(), **kw):
        mine = job(**kw)
        return forecast.eta({**mine, "why": forecast.why(mine["reason"])}, list(active), NOW)

    def test_slurms_own_plan_comes_first(self):
        found = self.eta(start=NOW + HOUR, similar={"p50": 5}, line={"room": 9})
        self.assertEqual(found, {"by": "slurm", "at": NOW + HOUR})
        self.assertEqual(self.eta(start=NOW - 60)["at"], NOW)  # never in the past

    def test_then_history_then_the_time_limits(self):
        self.assertEqual(self.eta(similar={"p50": 600}, line={"room": 9}), {"by": "similar", "at": NOW + 600})
        self.assertEqual(self.eta(similar={"shorter": 1.0}, line={"room": NOW + 9}), {"by": "room", "at": NOW + 9})
        self.assertIsNone(self.eta())

    def test_a_plan_a_year_ahead_is_no_plan(self):
        self.assertIsNone(self.eta(start=NOW + 365 * 24 * HOUR))
        self.assertEqual(self.eta(start=NOW + 365 * 24 * HOUR, reason="BeginTime")["by"], "begin")

    def test_nodes_that_are_down_give_no_estimate(self):
        self.assertIsNone(self.eta(reason="ReqNodeNotAvail", similar={"p50": 5}, line={"room": 9}))

    def test_a_full_quota_waits_for_my_own_job(self):
        run = job(id="1", state="RUNNING", elapsed=HOUR, limit=3 * HOUR)
        other = job(id="2", state="RUNNING", elapsed=HOUR, limit=2 * HOUR, partition="cpu")
        self.assertEqual(self.eta([run, other], reason="QOSMaxGRESPerUser"), {"by": "quota", "at": NOW + 2 * HOUR, "after": "1"})
        self.assertIsNone(self.eta(reason="QOSMaxGRESPerUser"))
        # One GPU coming back is no use to a job that wants two; the next three are.
        small, big = {**run, "need": {"v100": 1}, "total": {"v100": 1}}, job(id="3", state="RUNNING", elapsed=HOUR, limit=9 * HOUR, need={"a100": 3})
        self.assertEqual(self.eta([small, big], reason="QOSMaxGRESPerUser")["after"], "3")
        self.assertEqual(self.eta([small, big], reason="QOSMaxJobsPerUserLimit")["after"], "1")
        self.assertIsNone(self.eta([small], reason="QOSMaxGRESPerUser"))

    def test_nothing_is_promised_to_a_job_that_cannot_start(self):
        for reason in ("PartitionTimeLimit", "JobHeldUser", "Dependency"):
            self.assertIsNone(self.eta(reason=reason, similar={"p50": 5}), reason)


class DocumentTest(unittest.TestCase):
    def build(self, active, line=None, models=None, **settings):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        cards = models or ("h100", "a100-sxm4-80gb", "a100", "titan_xp", "gtx_1080_ti", "npu9000")
        found = {m: {"total": 8, "free": 2, "block": 1, "hosts": {"secret-node"}} for m in cards}
        return status.build(config(**settings), conn, NOW, active, [], line, lambda name: found)

    def hidden(self, doc):
        return {g["model"] for g in doc["pools"][0]["gpus"] if g.get("hidden")}

    def test_cards_out_of_range_fold_away_on_preemptible_partitions_only(self):
        doc = self.build([], partitions=["scavenger"])
        self.assertEqual(self.hidden(doc), {"h100", "gtx_1080_ti"})
        self.assertNotIn("scavenger/h100", doc["trend"]["free"])
        self.assertIn("scavenger/a100", doc["trend"]["free"])
        self.assertEqual(self.hidden(self.build([])), set())
        self.assertEqual(self.hidden(self.build([], partitions=["scavenger"], hide_above="", hide_below="")), set())

    def test_time_in_line_starts_when_the_job_was_ready(self):
        mine = job(submitted=NOW - 72 * HOUR, ready=NOW - 60)
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript(forecast.SCHEMA)
        slot = board.slot_of(NOW) - 1
        forecast.store_waits(conn, [], {(slot, "gpu", "a100", 2, 6): 20}, True)
        doc = status.build(config(board=True), conn, NOW, [mine], [], None, lambda name: {})
        self.assertEqual(doc["active"][0]["eta"]["by"], "similar")
        self.assertEqual(doc["active"][0]["waited"], 72 * HOUR)

    def test_a_card_i_am_waiting_for_stays(self):
        doc = self.build([job(partition="scavenger", need={"h100": 1})], partitions=["scavenger"])
        self.assertEqual(self.hidden(doc), {"gtx_1080_ti"})

    def test_a_site_that_hides_other_jobs_gives_no_place_in_line(self):
        self.assertNotIn("line", self.build([job()], [place(priority=100)])["active"][0])
        self.assertEqual(self.build([job()], [place(), place(priority=100)])["active"][0]["line"]["ahead"], 1)

    def test_nothing_about_others_but_totals(self):
        doc = self.build([job()], [place(), place(pending=False, ends=NOW + HOUR, node="secret-node", n=8)])
        self.assertNotIn("secret-node", json.dumps(doc))
        self.assertEqual(set(doc["active"][0]["line"]), {"ahead", "same", "same_gpus", "room"})

    def test_a_day_of_trend_is_thinned_but_ends_now(self):
        trend = status._thin({"ts": list(range(288)), "free": {"x": list(range(288))}})
        self.assertLessEqual(len(trend["ts"]), status.POINTS)
        self.assertEqual((trend["ts"][-1], trend["free"]["x"][-1]), (287, 287))

    def test_range_of_cards(self):
        for model, out in (("titanxp", False), ("titanxpascal", True), ("tesla_k80", True), ("p100", False), ("l40s", False),
                           ("a100_80gb", False), ("h200-sxm5", True), ("mystery", False)):
            self.assertEqual(gpus.beyond(model, "titan_xp", "a100", {}), out, model)
        self.assertTrue(gpus.beyond("a100", "", "a10", {}))


class StorageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = config(folder.name, max_mb=1)
        self.conn = sqlite3.connect(self.cfg.db)
        self.addCleanup(self.conn.close)
        self.conn.executescript(board.SCHEMA + forecast.SCHEMA)

    def test_over_the_limit_the_oldest_history_goes_and_is_not_read_again(self):
        end = board.slot_of(NOW)
        usage = {(s, f"u{i}", "a100"): [1, 0] for s in range(end - 700, end) for i in range(220)}
        board.store(self.conn, range(end - 700, end), usage, {}, NOW)
        before = self.cfg.db.stat().st_size
        self.assertGreater(before, 1_000_000)
        self.assertTrue(storage.tidy(self.cfg, self.conn, NOW))
        self.assertLessEqual(storage.used(self.conn), 1_000_000)
        self.assertLess(self.cfg.db.stat().st_size, before)
        first, last = self.conn.execute("SELECT MIN(slot), MAX(slot) FROM usage").fetchone()
        self.assertEqual(last, end - 1)
        self.assertGreaterEqual(min(board.due_slots(self.conn, NOW, 365)), first)
        self.assertFalse(storage.tidy(self.cfg, self.conn, NOW + 60))  # once a day

    def test_a_month_is_kept_whatever_the_limit(self):
        end = board.slot_of(NOW)
        usage = {(s, f"u{i}", "a100"): [1, 0] for s in range(end - 62, end) for i in range(1500)}
        board.store(self.conn, range(end - 62, end), usage, {}, NOW)
        storage.shrink(self.conn, 1000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM slots").fetchone(), (62,))

    def test_people_leave_with_their_last_total_and_their_alias(self):
        end = board.slot_of(NOW)
        for slot, user in ((end - 900, "gone"), (end - 1, "bob")):
            board.store(self.conn, [slot], {(slot, user, "a100"): [1, 0]}, {}, NOW)
        board.public_names(self.conn, ["gone", "bob"], self.cfg)
        storage.tidy(self.cfg, self.conn, NOW)
        self.assertEqual({n for n, in self.conn.execute("SELECT name FROM names")}, {"bob", "a100"})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM aliases").fetchone(), (1,))

    def test_one_bad_old_week_does_not_repeat_the_recent_ones(self):
        def fetch(chunk, *_):
            if chunk[0] < board.slot_of(NOW) - 60:
                raise OSError("timeout")
            return {}, {}, {}
        with mock.patch.object(board, "fetch", side_effect=fetch), mock.patch("time.time", return_value=NOW):
            self.assertGreater(board.refresh(self.conn, config(self.cfg.state_dir, history_days=60)), 0)
        self.assertEqual(len(forecast.unread(self.conn, board.slot_of(NOW), 60)), 0)

    def test_old_waits_and_interrupted_writes_are_swept_up(self):
        slot = board.slot_of(NOW)
        forecast.store_waits(self.conn, [], {(slot - 60, "gpu", "a100", 1, 0): 1, (slot - 2, "gpu", "a100", 1, 0): 1}, True)
        left = self.cfg.state_dir / ".status.json.123"
        left.write_text("half")
        os.utime(left, (NOW - 2 * 86_400,) * 2)
        storage.tidy(self.cfg, self.conn, NOW)
        self.assertFalse(left.exists())
        self.assertEqual(self.conn.execute("SELECT slot FROM waits").fetchall(), [(slot - 2,)])

    def test_an_older_database_reads_the_last_two_weeks_again(self):
        end = board.slot_of(NOW)
        self.assertEqual(len(forecast.unread(self.conn, end, 365)), 2 * forecast.KEEP_DAYS)
        self.assertEqual(len(forecast.unread(self.conn, end, 2)), 4)  # history_days is a promise
        forecast.mark_read(self.conn)
        self.assertEqual(len(forecast.unread(self.conn, end, 365)), 0)


if __name__ == "__main__":
    unittest.main()
