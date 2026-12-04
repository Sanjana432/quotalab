from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from threading import Thread
import unittest

from quotalab.__main__ import Workshop
from quotalab.engine import Quota, compare, parse_trace


def trace(times):
    return "arrival_ms,client\n" + "".join(f"{ms},demo\n" for ms in times)


class ReplayTests(unittest.TestCase):
    def test_bucket_refills_fractional_tokens_without_rounding_down(self):
        result = compare(limit=3, window_ms=1000, burst_capacity=1, trace_csv=trace([0, 333, 334, 667, 668]))
        bucket = [row["token_bucket"] for row in result["events"]]
        self.assertEqual([row["allowed"] for row in bucket], [True, False, True, False, True])
        self.assertEqual([row["wait_ms"] for row in bucket], [0, 1, 0, 1, 0])

    def test_sliding_window_expiry_and_rows_at_same_time(self):
        result = compare(limit=3, window_ms=1000, trace_csv=trace([0, 0, 10, 999, 1000, 1000, 1000]))
        decisions = [row["sliding_log"] for row in result["events"]]
        self.assertEqual([row["allowed"] for row in decisions], [True, True, True, False, True, True, False])
        self.assertEqual(decisions[3]["wait_ms"], 1)
        self.assertEqual(decisions[-1]["wait_ms"], 10)

    def test_retry_after_rounds_up_and_denials_do_not_spend_budget(self):
        rows = compare(limit=1, window_ms=10000, burst_capacity=1,
                       trace_csv=trace([0, 2500, 9999, 10000]))["events"]
        for policy in ("token_bucket", "sliding_log"):
            self.assertEqual(rows[1][policy], {"allowed": False, "wait_ms": 7500, "retry_after_seconds": 8})
            self.assertEqual(rows[2][policy]["retry_after_seconds"], 1)
            self.assertEqual(rows[3][policy], {"allowed": True, "wait_ms": 0, "retry_after_seconds": None})

    def test_interleaved_workload_preserves_independent_client_decisions(self):
        result = compare("neighbor")
        mobile = [row for row in result["events"] if row["client"] == "mobile-client"]
        alone = compare(trace_csv=trace(row["time_ms"] for row in mobile))["events"]
        for key in ("token_bucket", "sliding_log"):
            self.assertEqual([row[key] for row in mobile], [row[key] for row in alone])
            own = result["clients"]["mobile-client"][key]
            self.assertEqual(own["allowed"] + own["blocked"], len(mobile))
        self.assertGreater(result["summary"]["different"], 0)

    def test_sliding_window_ceiling_holds_at_every_accepted_timestamp(self):
        policy = Quota(limit=4, window_ms=1000, burst_capacity=9)
        fixture = trace(range(0, 15000, 17))
        rows = compare(limit=policy.limit, window_ms=policy.window_ms, burst_capacity=policy.burst_capacity,
                       trace_csv=fixture)["events"]
        accepted = [row["time_ms"] for row in rows if row["sliding_log"]["allowed"]]
        for now in accepted:
            self.assertLessEqual(sum(now - policy.window_ms < earlier <= now for earlier in accepted), policy.limit)

    def test_empty_malformed_and_descending_traces_are_rejected(self):
        for text in ("", "arrival_ms,client", "time,id\n0,job", "arrival_ms,client\n2,a\n1,b",
                     "arrival_ms,client\n1,client name", "arrival_ms,client\n-1,job",
                     "arrival_ms,client\n90000000,job", 'arrival_ms,client\n0,"unterminated'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_trace(text)

    def test_settings_must_be_bounded_integers(self):
        for kwargs in ({"limit": True}, {"limit": 101}, {"window_ms": 99}, {"burst_capacity": "5"}):
            with self.subTest(settings=kwargs), self.assertRaises(ValueError):
                Quota(**kwargs)


class LocalHTTPTests(unittest.TestCase):
    def test_dashboard_and_json_replay(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Workshop) as server:
            thread = Thread(target=lambda: server.serve_forever(poll_interval=.02), daemon=True)
            thread.start()
            try:
                with_request = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    with_request.request("GET", "/")
                    page = with_request.getresponse()
                    self.assertEqual(page.status, 200)
                    self.assertIn(b"Run comparison", page.read())
                    with_request.request("POST", "/api/compare", json.dumps({"scenario": "boundary"}),
                                         {"Content-Type": "application/json"})
                    replay = with_request.getresponse()
                    self.assertEqual(replay.status, 200)
                    self.assertEqual(json.loads(replay.read())["trace"], "Window boundary")
                    with_request.request("POST", "/api/compare", json.dumps({"target": "unsupported"}),
                                         {"Content-Type": "application/json"})
                    invalid = with_request.getresponse()
                    self.assertEqual(invalid.status, 400)
                    invalid.read()
                finally:
                    with_request.close()
            finally:
                server.shutdown()
                thread.join(timeout=1)
