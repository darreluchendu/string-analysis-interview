"""In-process request metrics for ``GET /metrics`` (Prometheus text format).

Counters and a latency histogram keyed by method/route/status. Labels never
carry user data: paths are normalised to a fixed set of known routes, so
random URLs cannot inflate metric cardinality.
"""

import threading
from collections import Counter

# Known routes keep their label; anything else (404s, scanners) collapses to
# "other" so cardinality stays bounded.
_KNOWN_PATHS = frozenset({"/", "/analyze", "/health", "/metrics", "/docs", "/openapi.json"})

# Latency histogram bucket bounds, in milliseconds.
LATENCY_BUCKETS_MS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000)


class MetricsCollector:
    """Thread-safe request counter + per-route latency histogram."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: Counter[tuple[str, str, str]] = Counter()
        self._counts: Counter[str] = Counter()
        self._sum_ms: dict[str, float] = {}
        self._buckets: dict[str, Counter[int]] = {}

    def observe(self, method: str, path: str, status: int, elapsed_ms: float) -> None:
        route = path if path in _KNOWN_PATHS else "other"
        with self._lock:
            self._requests[(method, route, str(status))] += 1
            self._counts[route] += 1
            self._sum_ms[route] = self._sum_ms.get(route, 0.0) + elapsed_ms
            buckets = self._buckets.setdefault(route, Counter())
            for bound in LATENCY_BUCKETS_MS:
                if elapsed_ms <= bound:
                    buckets[bound] += 1

    def render(self) -> str:
        """Prometheus text exposition of everything observed so far."""
        with self._lock:
            requests = dict(self._requests)
            counts = dict(self._counts)
            sums = dict(self._sum_ms)
            buckets = {route: dict(b) for route, b in self._buckets.items()}

        lines = [
            "# HELP sa_http_requests_total HTTP requests by method, route and status.",
            "# TYPE sa_http_requests_total counter",
        ]
        for (method, route, status), count in sorted(requests.items()):
            labels = f'method="{method}",route="{route}",status="{status}"'
            lines.append(f"sa_http_requests_total{{{labels}}} {count}")

        lines += [
            "# HELP sa_http_request_duration_ms Request duration in milliseconds.",
            "# TYPE sa_http_request_duration_ms histogram",
        ]
        for route in sorted(counts):
            route_buckets = buckets.get(route, {})
            for bound in LATENCY_BUCKETS_MS:
                hits = route_buckets.get(bound, 0)
                lines.append(
                    f'sa_http_request_duration_ms_bucket{{route="{route}",le="{bound}"}} {hits}'
                )
            lines.append(
                f'sa_http_request_duration_ms_bucket{{route="{route}",le="+Inf"}} {counts[route]}'
            )
            lines.append(f'sa_http_request_duration_ms_count{{route="{route}"}} {counts[route]}')
            lines.append(
                f'sa_http_request_duration_ms_sum{{route="{route}"}} {sums.get(route, 0.0):.6f}'
            )

        return "\n".join(lines) + "\n"
