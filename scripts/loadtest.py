"""Light concurrency test: N parallel guest sessions hit key pages and PDF routes.

Usage: python scripts/loadtest.py http://127.0.0.1:8000 [parallel=50]
Reports status counts, 500 count and p50/p95 latency per route. Needs a running server
(start the server with TRUST_PROXY=1 so each simulated client gets its own rate-limit key).
"""
import http.cookiejar
import json
import re
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = sys.argv[1].rstrip("/")
N = int(sys.argv[2]) if len(sys.argv) > 2 else 50
PAGES = ["/", "/about", "/dashboard", "/test", "/d15", "/mosaic", "/simulation", "/privacy"]
PDFS = ["/download-report", "/download-unified-report"]
lat, codes, lock = {}, {}, threading.Lock()


def rec(route, dt, code):
    with lock:
        lat.setdefault(route, []).append(dt)
        codes[code] = codes.get(code, 0) + 1


def worker(idx=0):
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(route, data=None):
        t = time.perf_counter()
        try:
            r = op.open(urllib.request.Request(BASE + route, data=data, headers={"X-Forwarded-For": f"10.1.{idx // 250}.{idx % 250 + 1}"}), timeout=60)
            body = r.read()
            code = r.status
        except urllib.error.HTTPError as e:
            body, code = e.read(), e.code
        except Exception:
            body, code = b"", 0
        rec(route.split("?")[0], time.perf_counter() - t, code)
        return body

    for route in PAGES:
        call(route)
    page = call("/d15").decode("utf-8", "replace")
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', page)
    if m:
        form = urllib.parse.urlencode({"csrf_token": m.group(1), "disc_order": json.dumps(list(range(16)))}).encode()
        call("/submit-d15", form)
    for route in PDFS + ["/reports", "/unified-report", "/result"]:
        call(route)


threads = [threading.Thread(target=worker, args=(i,)) for i in range(N)]
t0 = time.perf_counter()
[t.start() for t in threads]
[t.join() for t in threads]
print(f"parallel={N} wall={time.perf_counter()-t0:.2f}s status_counts={dict(sorted(codes.items()))}")
allv = [x for v in lat.values() for x in v]
q = lambda v, p: sorted(v)[min(len(v) - 1, int(len(v) * p))] * 1000
print(f"ALL n={len(allv)} p50={q(allv,.5):.0f}ms p95={q(allv,.95):.0f}ms max={max(allv)*1000:.0f}ms")
for r, v in sorted(lat.items(), key=lambda kv: -q(kv[1], .95)):
    print(f"{r:28s} n={len(v):3d} p50={q(v,.5):6.0f}ms p95={q(v,.95):6.0f}ms")
sys.exit(1 if codes.get(500) or codes.get(0) else 0)
