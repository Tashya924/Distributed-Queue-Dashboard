import time
import random
import uuid
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import httpx

try:
    from db.redis import get_redis_client
except ImportError as e:
    print(f"Failed to import project modules: {e}")
    sys.exit(1)

def run_benchmarks():
    print("--- Distributed Queue System Benchmarks ---")
    
    # Check Redis Connection
    try:
        r = get_redis_client()
        r.ping()
    except Exception as e:
        print(f"Redis connection failed: {e}. Please ensure Redis is running.")
        return

    print("Connections successful! Proceeding with benchmarks...")

    # 1. Redis Operation Latency Benchmark
    def benchmark_redis_latency(iterations=1000):
        start = time.perf_counter()
        for i in range(iterations):
            r.set(f"bench_key_{i}", "value")
        for i in range(iterations):
            r.get(f"bench_key_{i}")
        end = time.perf_counter()
        latency = (end - start) / (iterations * 2) * 1000
        return latency

    # 2. End-to-End API Insert & Process Latency
    def benchmark_api_inserts(iterations=100):
        start = time.perf_counter()
        with httpx.Client(base_url="http://127.0.0.1:8001") as client:
            for i in range(iterations):
                task_key = f"bench_task_{uuid.uuid4()}"
                payload = {
                    "type": "benchmark",
                    "payload": {"duration_seconds": 0.001},
                    "task_key": task_key
                }
                client.post("/api/tasks/", json=payload)
        end = time.perf_counter()
        rate = iterations / (end - start)
        return rate

    redis_latency = benchmark_redis_latency()
    print(f"-> Redis Operation Latency: {redis_latency:.4f} ms per operation")
    
    try:
        api_rate = benchmark_api_inserts()
        print(f"-> API Task Insertion Rate: {api_rate:.2f} tasks/sec")
    except httpx.ConnectError:
        print("-> API Task Insertion Rate: Failed to connect to API on port 8001.")
        api_rate = 0.0
        
    # Queue wait latency & execution time
    try:
        with httpx.Client(base_url="http://127.0.0.1:8001") as client:
            resp = client.get("/api/tasks/")
            if resp.status_code == 200:
                tasks = resp.json()
                completed = [t for t in tasks if t['status'] == 'SUCCESS' and t['started_at'] and t['created_at']]
                if completed:
                    wait_times = []
                    for t in completed:
                        try:
                            # format: 2026-07-02T11:19:26.196233
                            created = datetime.fromisoformat(t['created_at'])
                            started = datetime.fromisoformat(t['started_at'])
                            wait_times.append((started - created).total_seconds() * 1000)
                        except Exception:
                            pass
                    if wait_times:
                        p95_wait = sorted(wait_times)[int(len(wait_times)*0.95)]
                        print(f"-> Queue Wait Latency (p95): {p95_wait:.2f} ms")
                    else:
                        print("-> Queue Wait Latency (p95): N/A")
                        p95_wait = 0.0
                else:
                    print("-> Queue Wait Latency (p95): N/A")
                    p95_wait = 0.0
            else:
                p95_wait = 0.0
    except Exception as e:
        print(f"Failed to fetch tasks: {e}")
        p95_wait = 0.0

    print(f"\n[RESULTS] {api_rate:.2f}|{p95_wait:.2f}|{redis_latency:.4f}")

if __name__ == "__main__":
    run_benchmarks()
