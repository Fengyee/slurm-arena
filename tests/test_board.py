import json
import sqlite3
import unittest
from datetime import datetime
from pathlib import Path

from slurm_arena import board as lb
from slurm_arena import gpus, storage
from slurm_arena.config import Config


def weigh(model):
    return gpus.weight(model, {})


def config(**kw):
    return Config(Path("/nonexistent"), Path("/nonexistent"), "ann", **kw)


def ts(text):
    return datetime.fromisoformat(text).timestamp()


def row(job="1", user="ann", part="scavenge", state="COMPLETED", submit="2026-12-01T09:00:00",
        start="2026-12-01T10:00:00", end="2026-12-01T14:00:00", tres="cpu=4,gres/gpu:a100=2,gres/gpu=2"):
    return "|".join((job, user, part, state, submit, start, end, tres))


AM = lb.slot_of(ts("2026-12-01T00:00:00"))
NOW = ts("2026-12-03T00:00:00")


class SlotTest(unittest.TestCase):
    def test_bounds_round_trip(self):
        start, end = lb.slot_bounds(AM)
        self.assertEqual((start, end), (ts("2026-12-01T00:00:00"), ts("2026-12-01T12:00:00")))
        self.assertEqual(lb.slot_of(end - 1), AM)
        self.assertEqual(lb.slot_of(end), AM + 1)

    def test_every_slot_of_a_year_is_contiguous(self):  # DST days have 11 h and 13 h halves
        for slot in range(AM - 730, AM):
            start, end = lb.slot_bounds(slot)
            self.assertEqual(lb.slot_bounds(slot + 1)[0], end)
            self.assertEqual((lb.slot_of(start), lb.slot_of(end - 1)), (slot, slot))


class AggregateTest(unittest.TestCase):
    def agg(self, *rows, slots=range(AM, AM + 2)):
        return lb.aggregate(rows, slots, NOW, config().is_preemptible)

    def test_job_is_split_at_the_slot_boundary_and_counts_every_gpu(self):
        usage, _ = self.agg(row())
        self.assertEqual(usage[(AM, "ann", "a100")], [4 * 3600, 4 * 3600])
        self.assertEqual(usage[(AM + 1, "ann", "a100")], [4 * 3600, 4 * 3600])

    def test_only_requested_slots_are_filled(self):
        usage, _ = self.agg(row(start="2026-11-20T00:00:00", end="2026-12-09T00:00:00"), slots=[AM])
        self.assertEqual(set(usage), {(AM, "ann", "a100")})
        self.assertEqual(usage[(AM, "ann", "a100")][0], 2 * 12 * 3600)

    def test_requeued_runs_add_up_and_exact_duplicates_do_not(self):
        first = row(state="PREEMPTED", start="2026-12-01T01:00:00", end="2026-12-01T02:00:00")
        second = row(start="2026-12-01T03:00:00", end="2026-12-01T04:00:00")
        usage, activity = self.agg(first, second, second)
        self.assertEqual(usage[(AM, "ann", "a100")][0], 2 * 2 * 3600)
        self.assertEqual(activity[(AM, "ann")].preempted, 1)

    def test_a_requeue_loop_is_not_preemption(self):
        loop = [row(state="REQUEUED", start=f"2026-12-01T01:{m:02}:00", end=f"2026-12-01T01:{m:02}:03") for m in range(30)]
        real = row(state="REQUEUED", start="2026-12-01T02:00:00", end="2026-12-01T03:00:00")
        _, activity = self.agg(*loop, real)
        self.assertEqual(activity[(AM, "ann")].preempted, 1)

    def test_running_job_counts_until_now_but_a_broken_record_does_not(self):
        usage, _ = self.agg(row(state="RUNNING", end="Unknown"))
        self.assertEqual(usage[(AM + 1, "ann", "a100")][0], 2 * 12 * 3600)
        usage, _ = self.agg(row(state="COMPLETED", end="Unknown"))
        self.assertEqual(usage, {})

    def test_untyped_accounting_takes_the_model_from_the_node(self):
        def row(nodes):
            return f"7|ann|gpu|COMPLETED|2026-01-01T00:00:00|2026-01-01T00:00:00|2026-01-01T01:00:00|gres/gpu=2|{nodes}"
        slot = lb.slot_of(datetime(2026, 1, 1).timestamp())
        for nodes, model in (("g[03-04]", "a100"), ("mixed1", "gpu"), ("None assigned", "gpu")):
            usage, _ = lb.aggregate([row(nodes)], [slot], NOW, config().is_preemptible, lambda: {"g03": "a100"})
            self.assertEqual(usage, {(slot, "ann", model): [7200, 0]})

    def test_non_preemptible_and_cpu_and_blank_user(self):
        usage, _ = self.agg(row(part="gpu"), row(job="2", tres="cpu=4"), row(job="3", user=""))
        self.assertEqual(usage[(AM, "ann", "a100")], [4 * 3600, 0])
        self.assertEqual(len(usage), 2)

    def test_untyped_gpu_is_called_gpu(self):
        usage, _ = self.agg(row(tres="cpu=1,gres/gpu=1"))
        self.assertIn((AM, "ann", "gpu"), usage)

    def test_a_job_array_is_one_submission_and_night_is_before_six(self):
        rows = [row(job=str(i), submit="2026-12-01T03:00:00") for i in range(50)]
        rows.append(row(job="99", submit="2026-12-01T07:00:00"))
        _, activity = self.agg(*rows)
        self.assertEqual((activity[(AM, "ann")].submits, activity[(AM, "ann")].night), (2, 1))

    def test_a_requeue_is_not_a_second_submission(self):
        _, activity = self.agg(row(submit="2026-12-01T03:00:00"),
                               row(submit="2026-12-01T05:00:00", start="2026-12-01T06:00:00"))
        self.assertEqual(activity[(AM, "ann")].submits, 1)

    def test_longest_is_the_run_length_so_far(self):
        _, activity = self.agg(row(start="2026-11-30T12:00:00", end="2026-12-01T18:00:00"))
        self.assertEqual(activity[(AM, "ann")].longest, 24 * 3600)
        self.assertEqual(activity[(AM + 1, "ann")].longest, 30 * 3600)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(lb.SCHEMA)

    def tearDown(self):
        self.conn.close()

    def fill(self, slot, hours, computed_at=NOW):
        """hours: {(user, gpu): gpu-hours}"""
        usage = {(slot, u, g): [round(h * 3600), 0] for (u, g), h in hours.items()}
        lb.store(self.conn, [slot], usage, {}, computed_at)

    def test_storing_a_slot_again_replaces_it(self):
        self.fill(AM, {("ann", "a100"): 5, ("bob", "a100"): 5})
        self.fill(AM, {("ann", "a100"): 7})
        self.assertEqual(self.conn.execute("SELECT COUNT(*), SUM(sec) FROM usage").fetchone(), (1, 7 * 3600))

    def test_due_slots_are_the_missing_and_the_hastily_computed(self):
        now = ts("2026-12-03T00:05:00")
        last = lb.slot_of(now) - 1
        self.assertEqual(lb.due_slots(self.conn, now, days=1), [last - 1, last])
        lb.store(self.conn, [last - 1], {}, {}, now + lb.SETTLE_S)
        lb.store(self.conn, [last], {}, {}, now)               # jobs submitted then may still be queued
        self.assertEqual(lb.due_slots(self.conn, now, days=1), [last])
        self.assertEqual(lb.due_slots(self.conn, now, days=2), [last - 3, last - 2, last])

    def test_chunks_are_contiguous_runs(self):
        self.assertEqual(lb.chunks([1, 2, 3, 7, 8], size=2), [[1, 2], [3], [7, 8]])

    def test_prune_drops_old_slots(self):
        old = AM - 2 * storage.HISTORY_DAYS - 10
        self.fill(old, {("ann", "a100"): 1})
        self.fill(AM, {("ann", "a100"): 1})
        storage.expire(self.conn, NOW)
        self.assertEqual(self.conn.execute("SELECT slot FROM usage").fetchall(), [(AM,)])

    def test_ranks_and_previous_ranks(self):
        end = AM + 6
        for s in range(end - 6, end):                       # current 3 days
            self.fill(s, {("ann", "a4000"): 20, ("bob", "h200"): 10, ("cat", "a100"): 0.1})
        for s in range(end - 12, end - 6):                  # the 3 days before
            self.fill(s, {("ann", "a4000"): 5, ("bob", "h200"): 10})
        rows = {r["u"]: r for r in lb.window(self.conn, end, 3, weigh)["rows"]}
        self.assertEqual((rows["ann"]["rank"]["hours"], rows["bob"]["rank"]["hours"]), (1, 2))
        self.assertEqual((rows["ann"]["prev"]["hours"], rows["bob"]["prev"]["hours"]), (2, 1))
        self.assertEqual((rows["bob"]["rank"]["power"], rows["ann"]["rank"]["power"]), (1, 2))
        self.assertEqual(rows["bob"]["rank"]["lux"], 1)
        self.assertNotIn("lux", rows["cat"]["rank"])        # under the minimum hours
        self.assertNotIn("hours", rows["cat"]["prev"])

    def test_equal_cards_tie_and_hours_decide(self):
        for s in range(AM, AM + 6):
            self.fill(s, {("ann", "b200"): 7.1, ("bob", "b200"): 9.3, ("cat", "b200"): 8.7})
        rows = lb.window(self.conn, AM + 6, 3, weigh)["rows"]
        self.assertEqual([(r["u"], r["lux"]) for r in sorted(rows, key=lambda r: r["rank"]["lux"])],
                         [("bob", weigh("b200")), ("cat", weigh("b200")), ("ann", weigh("b200"))])

    def test_heatmap_ends_with_the_last_whole_day(self):
        for s in range(AM, AM + 3):  # Dec 1 whole, Dec 2 morning only
            self.fill(s, {("ann", "a100"): 6})
        for clock in ("2026-12-02T01:00:00", "2026-12-02T13:00:00"):
            heat = lb.document(self.conn, ts(clock), config())["heat"]
            self.assertEqual((heat["last_day"], heat["users"]["Me"][-2:]), ("2026-12-01", [0, 12]))

    def test_previous_ranks_need_full_coverage(self):
        for s in range(AM, AM + 6):
            self.fill(s, {("ann", "a100"): 5})
        out = lb.window(self.conn, AM + 6, 3, weigh)
        self.assertFalse(out["has_prev"])
        self.assertTrue(out["covered"])
        self.assertFalse(lb.window(self.conn, AM + 6, 7, weigh)["covered"])


class TitleTest(unittest.TestCase):
    def row(self, u, **kw):
        base = dict(u=u, h=100.0, gpus={"a5000": 100.0}, spare=0.0, night=0, preempted=0, longest=3600,
                    submits=5, active_days=1, best_day=10.0, rank={"hours": 1}, prev={})
        return {**base, **kw}

    def test_single_holder_titles(self):
        rows = [self.row("ann", spare=50.0, night=3), self.row("bob", spare=60.0, preempted=9),
                self.row("tiny", h=1.0, spare=99.0, night=50)]
        got = lb.titles(rows, days=3, weigh=weigh)
        self.assertIn("spare", got["bob"])
        self.assertIn("night", got["ann"])
        self.assertIn("phoenix", got["bob"])
        self.assertNotIn("tiny", got)

    def test_rule_titles(self):
        rows = [self.row("full", active_days=7),
                self.row("burst", best_day=60.0),
                self.row("old", gpus={"gtx_1080_ti": 60.0, "a5000": 40.0}),
                self.row("star", rank={"hours": 5}, prev={"hours": 30})]
        got = lb.titles(rows, days=7, weigh=weigh)
        self.assertIn("streak", got["full"])
        self.assertNotIn("burst", got.get("burst", []))  # too easy in a short window
        self.assertIn("burst", lb.titles(rows, days=30, weigh=weigh)["burst"])
        self.assertIn("archaeologist", got["old"])
        self.assertIn("rising", got["star"])
        self.assertNotIn("streak", lb.titles(rows, days=3, weigh=weigh).get("full", []))


class PrivacyTest(unittest.TestCase):
    """Real usernames must not appear in what leaves the machine."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(lb.SCHEMA)
        self.users = ["ann", "bobsmith7", "cathyjones", "dkumar_x"]
        for s in range(AM, AM + 6):
            usage = {(s, u, "a100"): [3600 * (i + 5), 0] for i, u in enumerate(self.users)}
            lb.store(self.conn, [s], usage, {(s, u): lb.Activity(3, 1, 5, 90_000) for u in self.users}, NOW)

    def tearDown(self):
        self.conn.close()

    def doc(self, **kw):
        return lb.document(self.conn, lb.slot_bounds(AM + 6)[0], config(**kw))

    def test_aliases_are_the_default_and_no_username_leaks(self):
        text = json.dumps(self.doc())
        for user in self.users:
            self.assertNotRegex(text, rf"\b{user}\b")
        self.assertIn('"Me"', text)

    def test_order_does_not_give_the_usernames_away(self):
        listed = list(self.doc()["heat"]["users"])
        self.assertEqual(listed, sorted(listed))

    def test_ties_do_not_give_the_usernames_away(self):
        users = [f"user{i:02d}" for i in range(30)]
        lb.store(self.conn, [AM + 6], {(AM + 6, u, "a100"): [36_000, 0] for u in users}, {}, NOW)
        doc = lb.document(self.conn, lb.slot_bounds(AM + 7)[0], config())
        tied = [r["u"] for r in doc["windows"][0]["rows"] if r["h"] == 10]
        self.assertEqual(len(tied), 30)
        self.assertEqual(tied, sorted(tied))

    def test_an_alias_stays_the_same_between_runs(self):
        first, second = self.doc(), self.doc()
        self.assertEqual(set(first["heat"]["users"]), set(second["heat"]["users"]))
        self.assertEqual(len(first["heat"]["users"]), len(self.users))

    def test_real_names_only_when_asked_for(self):
        self.assertIn("bobsmith7", json.dumps(self.doc(real_names=True)))

    def test_a_cluster_that_hides_other_users_is_reported(self):
        self.assertFalse(self.doc()["only_me"])
        solo = sqlite3.connect(":memory:")
        solo.executescript(lb.SCHEMA)
        lb.store(solo, [AM], {(AM, "ann", "a100"): [3600, 0]}, {}, NOW)
        self.assertTrue(lb.document(solo, NOW, config())["only_me"])
        solo.close()


if __name__ == "__main__":
    unittest.main()
