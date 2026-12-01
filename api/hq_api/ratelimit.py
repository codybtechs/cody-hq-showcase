"""Per-IP token buckets, in process memory (the service runs one worker; nginx adds its own limit_req in front)."""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Tuple


class RateLimiter:
    def __init__(self, per_minute: int, burst: int, clock: Callable[[], float] = time.monotonic, max_keys: int = 4096) -> None:
        self.rate = per_minute / 60.0
        self.burst = float(burst)
        self.clock = clock
        self.max_keys = max_keys
        self.lock = threading.Lock()
        self.buckets: Dict[str, Tuple[float, float]] = {}

    def take(self, key: str) -> float:
        """0.0 if the request may go ahead, else the seconds to wait before retrying."""
        now = self.clock()
        with self.lock:
            tokens, last = self.buckets.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1.0:
                self.buckets[key] = (tokens - 1.0, now)
                allowed = 0.0
            else:
                self.buckets[key] = (tokens, now)
                allowed = (1.0 - tokens) / self.rate if self.rate > 0 else 60.0
            if len(self.buckets) > self.max_keys:                       # forget the idlest half; a flood of keys cannot grow memory
                for k, _ in sorted(self.buckets.items(), key=lambda kv: kv[1][1])[: self.max_keys // 2]:
                    self.buckets.pop(k, None)
            return allowed
