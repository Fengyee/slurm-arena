import json
import sqlite3
import unittest

from slurm_arena import accuracy, forecast, status, storage
from tests.test_forecast import HOUR, NOW, config, job


class AccuracyTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript(accuracy.SCHEMA)

    def waiting(self, job_id="7", in_hours=2.0, by="slurm", now=NOW, why="queue", **kw):
        return job(id=job_id, why=why, eta={"by": by, "at": now + in_hours * HOUR}, **kw)

    def round(self, now, active=(), done=()):
        return accuracy.check(self.conn, now, list(active), None if done is None else list(done))

    def rows(self):
        return self.conn.execute("SELECT job, by, at, started, gone FROM guesses ORDER BY job, by").fetchall()

    def outcomes(self, *hours_late, by="similar"):
        """Past guesses, each two hours ahead; None never started."""
        for i, late in enumerate(hours_late):
            made = int(NOW - 1000 * HOUR + i * HOUR)
            at = made + 2 * HOUR
            started, gone = (None, at + HOUR) if late is None else (at + int(late * HOUR), None)
            self.conn.execute("INSERT INTO guesses VALUES (?, ?, ?, ?, ?, ?, ?)", (f"p{i}", by, made, at, at + 2 * HOUR, started, gone))

    def test_the_first_estimate_is_the_one_that_counts(self):
        self.round(NOW, [self.waiting()])
        self.round(NOW + HOUR, [self.waiting(in_hours=9)])
        self.round(NOW + 2 * HOUR, [self.waiting(in_hours=1, by="similar", now=NOW + 2 * HOUR)])  # another source has its own
        began = NOW + 5 * HOUR
        self.round(NOW + 6 * HOUR, [job(state="RUNNING", start=began)])
        self.assertEqual([r[:4] for r in self.rows()], [("7", "similar", NOW + 3 * HOUR, began), ("7", "slurm", NOW + 2 * HOUR, began)])
        self.round(NOW + 7 * HOUR, [self.waiting()])  # preempted, and in line again
        self.assertEqual(len(self.rows()), 2)

    def test_a_job_that_came_and_went_between_two_rounds(self):
        self.round(NOW, [self.waiting()])
        self.round(NOW + HOUR, [], None)  # accounting is down
        self.assertIsNone(self.rows()[0][3])
        self.round(NOW + HOUR, [], [{"id": "7", "job": "7", "state": "COMPLETED", "start": NOW + 60, "ended": NOW + 90}])
        self.assertEqual(self.rows()[0][3], NOW + 60)

    def test_a_job_cancelled_in_line(self):
        for start in (None, NOW + HOUR, NOW + 3 * HOUR):  # nothing, or on some versions its end
            for ended, kept in ((NOW + HOUR, 0), (NOW + 3 * HOUR, 1)):  # before its time says nothing; after, it was late
                if start not in (None, ended):
                    continue
                self.conn.execute("DELETE FROM guesses")
                self.round(NOW, [self.waiting()])
                found = self.round(ended + 60, [], [{"id": "7", "job": "7", "state": "CANCELLED", "start": start, "ended": ended}])
                self.assertEqual((found["n"], [r[3:] for r in self.rows()]), (kept, [(None, ended)] * kept))

    def test_a_job_i_put_on_hold_says_nothing(self):
        self.round(NOW, [self.waiting()])
        self.round(NOW + HOUR, [{**self.waiting(why="held"), "eta": None}])
        self.assertEqual(self.rows(), [])

    def test_a_start_i_asked_for_is_not_an_estimate(self):
        self.round(NOW, [self.waiting(by="begin")])
        self.assertEqual(self.rows(), [])

    def test_a_sweep_has_one_vote(self):
        self.round(NOW, [self.waiting(str(i), in_hours=9 - i) for i in range(5)] + [self.waiting("50_[3-9]", name="array")])
        self.assertEqual([r[0] for r in self.rows()], ["4", "50"])  # the one expected first, as on the page
        self.round(NOW + HOUR, [self.waiting(str(i)) for i in range(5)] + [self.waiting("50_[4-9]", name="array")],
                   [{"id": "91", "job": "50_2", "state": "FAILED", "start": NOW - HOUR, "ended": NOW + 60},
                    {"id": "92", "job": "50_3", "state": "FAILED", "start": NOW + 300, "ended": NOW + 600}])
        self.assertEqual([(r[0], r[3]) for r in self.rows()], [("4", None), ("50", NOW + 300)])
        self.round(NOW + 2 * HOUR, [job(id="4", state="RUNNING", start=NOW + HOUR), self.waiting("1", now=NOW + 2 * HOUR)])
        self.assertEqual([r[0] for r in self.rows()], ["1", "4", "50"])  # then the next one is followed

    def test_score(self):
        self.outcomes(0.5, -1, 0.1, 3)
        self.assertEqual(self.round(NOW), {"n": 4})  # too few to say
        self.conn.execute("DELETE FROM guesses")
        self.outcomes(0.5, -1, 0.1, 3, 1)
        found = self.round(NOW)
        self.assertEqual({k: found[k] for k in ("n", "within", "later", "sooner", "lead", "band")},
                         {"n": 5, "within": HOUR, "later": 3, "sooner": 1, "lead": 2 * HOUR, "band": [4, 5]})
        self.assertEqual(found["by"]["similar"]["n"], 5)

    def test_still_waiting_past_its_time_is_late_not_missing(self):
        self.outcomes(0, 0, 0, 0)
        self.round(NOW, [self.waiting()])
        self.assertEqual(self.round(NOW + HOUR, [self.waiting()])["n"], 4)
        found = self.round(NOW + 3 * HOUR, [self.waiting()])
        self.assertEqual((found["n"], found["later"], found["within"]), (5, 1, 0))
        self.assertEqual(self.round(NOW + 3 * HOUR)["n"], 4)  # it left unseen: nobody knows
        self.conn.execute("DELETE FROM guesses")
        self.outcomes(*[None] * 6)
        self.assertIsNone(self.round(NOW)["within"])  # no number is better than a flattering one

    def test_the_page_gets_totals_and_old_guesses_go(self):
        self.outcomes(1, 1, 1, 1, 1)
        self.conn.executescript(forecast.SCHEMA)
        done = [{"id": "8", "job": "8", "state": "FAILED", "start": NOW - 60, "ended": NOW, "exit": "1:0", "name": "x"}]
        doc = status.build(config(), self.conn, NOW, [job(start=NOW + HOUR)], done, None, lambda name: {})
        self.assertEqual(doc["record"]["n"], 5)
        self.assertNotIn("p0", json.dumps(doc))
        self.assertEqual(set(doc["failed"][0]), {"id", "state", "ended", "exit", "name"})
        storage.expire(self.conn, NOW + 60 * 86_400)
        self.assertEqual([r[0] for r in self.rows()], ["7"])


if __name__ == "__main__":
    unittest.main()
