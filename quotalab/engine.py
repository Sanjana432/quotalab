"""Deterministic replay of per-client rate limiters."""
from collections import deque
import csv
from dataclasses import dataclass
from io import StringIO
import re


MAX_CSV_BYTES = 65536
MAX_ARRIVALS = 1200
MAX_TIME_MS = 86_400_000
CLIENT = re.compile(r"[A-Za-z0-9_.-]{1,32}")


@dataclass(frozen=True)
class Arrival:
    time_ms: int
    client: str


@dataclass(frozen=True)
class Quota:
    limit: int = 6
    window_ms: int = 10000
    burst_capacity: int = 6

    def __post_init__(self):
        for value, low, high, field in (
            (self.limit, 1, 100, "Requests per window"),
            (self.window_ms, 100, 60000, "Window in milliseconds"),
            (self.burst_capacity, 1, 100, "Bucket capacity"),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{field} must be a whole number from {low} to {high}.")


@dataclass(frozen=True)
class Decision:
    wait_ms: int

    def as_dict(self):
        return {
            "allowed": self.wait_ms == 0,
            "wait_ms": self.wait_ms,
            "retry_after_seconds": ceil_div(self.wait_ms, 1000) if self.wait_ms else None,
        }


def ceil_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


class TokenBucket:
    def __init__(self, quota):
        self.quota = quota
        # One whole token costs window_ms credits. Every elapsed millisecond
        # contributes limit credits, so the refill rate needs no float rounding.
        self.max_credits = quota.burst_capacity * quota.window_ms
        self.clients = {}

    def decide(self, arrival):
        now = arrival.time_ms
        credits, observed_at = self.clients.get(arrival.client, (self.max_credits, now))
        elapsed = now - observed_at
        credits = min(self.max_credits, credits + elapsed * self.quota.limit)
        deficit = self.quota.window_ms - credits
        if deficit <= 0:
            credits -= self.quota.window_ms
        self.clients[arrival.client] = credits, now
        return Decision(ceil_div(deficit, self.quota.limit) if deficit > 0 else 0)


class SlidingLog:
    def __init__(self, quota):
        self.quota = quota
        self.clients = {}

    def decide(self, arrival):
        now = arrival.time_ms
        accepted = self.clients.setdefault(arrival.client, deque())
        cutoff = now - self.quota.window_ms
        while accepted and accepted[0] <= cutoff:
            accepted.popleft()
        if len(accepted) == self.quota.limit:
            return Decision(accepted[0] + self.quota.window_ms - now)
        accepted.append(now)
        return Decision(0)


def parse_trace(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("The CSV trace must be UTF-8 and at most 64 KiB.")
    parser = csv.reader(StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    arrivals = []
    try:
        if next(parser, None) != ["arrival_ms", "client"]:
            raise ValueError("Start the CSV with the header arrival_ms,client.")
        for row in parser:
            if not row:
                continue
            line = parser.line_num
            if len(row) != 2:
                raise ValueError(f"Line {line} needs two fields.")
            raw_time, client = (field.strip() for field in row)
            if not re.fullmatch(r"[0-9]{1,8}", raw_time) or int(raw_time) > MAX_TIME_MS:
                raise ValueError(f"Line {line} needs an arrival time within the first 24 hours, in milliseconds.")
            if not CLIENT.fullmatch(client):
                raise ValueError(f"Line {line} needs a client label using letters, digits, dots, underscores or dashes.")
            arrival = Arrival(int(raw_time), client)
            if arrivals and arrival.time_ms < arrivals[-1].time_ms:
                raise ValueError(f"Line {line} goes back in time. Sort the rows by arrival_ms.")
            arrivals.append(arrival)
            if len(arrivals) > MAX_ARRIVALS:
                raise ValueError(f"Keep the trace to {MAX_ARRIVALS:,} requests or fewer.")
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV near line {parser.line_num}.") from exc
    if not arrivals:
        raise ValueError("Add at least one request.")
    return arrivals


SCENARIOS = {
    "burst": {
        "label": "Burst and refill",
        "summary": "An inventory sync sends several requests together, then resumes in smaller batches.",
        "times": {"inventory-sync": [0, 80, 160, 240, 320, 400, 480, 560, 640, 720,
                                     1800, 3400, 5100, 6800, 8500, 12500, 13000, 13800, 21000]},
    },
    "boundary": {
        "label": "Window boundary",
        "summary": "An import job retries on either side of the first rolling-window expiry.",
        "times": {"catalog-import": [0, 0, 0, 0, 0, 0, 7999, 8000, 9000, 9999, 10000,
                                     10000, 10001, 11000, 13000, 15999, 20000]},
    },
    "neighbor": {
        "label": "Noisy neighbor",
        "summary": "A busy tenant shares request timestamps with a quieter app. Each gets its own quota.",
        "times": {"bulk-uploader": list(range(0, 2500, 100)) + [5000, 5700, 6400, 15000],
                  "mobile-client": [0, 100, 800, 1700, 2300, 5000, 6400, 15000]},
    },
}


def scenario_arrivals(name):
    if not isinstance(name, str) or name not in SCENARIOS:
        raise ValueError("Choose a known trace preset.")
    entries = SCENARIOS[name]["times"]
    return sorted((Arrival(time, client) for client, times in entries.items() for time in times),
                  key=lambda arrival: arrival.time_ms)


def summarize(events):
    total = len(events)
    token = sum(event["token_bucket"]["allowed"] for event in events)
    sliding = sum(event["sliding_log"]["allowed"] for event in events)
    return {"total": total, "token_bucket": {"allowed": token, "blocked": total - token},
            "sliding_log": {"allowed": sliding, "blocked": total - sliding},
            "different": sum(event["token_bucket"]["allowed"] != event["sliding_log"]["allowed"]
                             for event in events)}


def compare(scenario="burst", limit=6, window_ms=10000, burst_capacity=6, trace_csv=None):
    quota = Quota(limit, window_ms, burst_capacity)
    arrivals = scenario_arrivals(scenario) if trace_csv is None else parse_trace(trace_csv)
    token = TokenBucket(quota)
    sliding = SlidingLog(quota)
    by_client = {}
    events = []
    for i, arrival in enumerate(arrivals, 1):
        event = {"id": i, "time_ms": arrival.time_ms, "client": arrival.client,
                 "token_bucket": token.decide(arrival).as_dict(),
                 "sliding_log": sliding.decide(arrival).as_dict()}
        events.append(event)
        by_client.setdefault(arrival.client, []).append(event)
    return {"trace": SCENARIOS[scenario]["label"] if trace_csv is None else "Imported trace",
            "policy": {"limit": limit, "window_ms": window_ms, "burst_capacity": burst_capacity},
            "summary": summarize(events), "clients": {client: summarize(rows) for client, rows in by_client.items()},
            "events": events}
