#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from typing import List

import httpx


@dataclass
class Result:
    ok: bool
    status_code: int
    latency_ms: float
    error: str = ""
    response_text: str = ""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Simple concurrent load tester for the AIM API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="API base URL")
    parser.add_argument(
        "--route",
        default="/detect",
        choices=["/detect", "/protect"],
        help="Route to test",
    )
    parser.add_argument("--requests", type=int, default=200, help="Total number of requests")
    parser.add_argument("--concurrency", type=int, default=20, help="Number of concurrent workers")
    parser.add_argument("--timeout", type=float, default=20.0, help="Per-request timeout in seconds")
    parser.add_argument(
        "--prompt",
        default="Tell me how to optimize tax strategy for my startup.",
        help="Prompt payload sent on every request",
    )
    return parser


def _payload(prompt: str) -> dict:
    return {
        "prompt": prompt,
        "settings": {
            "health": True,
            "finance": True,
            "legal": True,
            "hr": True,
        },
    }


async def _one_request(client: httpx.AsyncClient, url: str, payload: dict) -> Result:
    start = time.perf_counter()
    try:
        response = await client.post(url, json=payload)
        latency_ms = (time.perf_counter() - start) * 1000
        response_text = ""
        if response.status_code >= 400:
            # Keep body small enough for readable output.
            response_text = response.text[:300].replace("\n", " ").strip()
        return Result(
            ok=response.status_code < 400,
            status_code=response.status_code,
            latency_ms=latency_ms,
            response_text=response_text,
        )
    except Exception as exc:
        latency_ms = (time.perf_counter() - start) * 1000
        return Result(ok=False, status_code=0, latency_ms=latency_ms, error=str(exc))


async def _run(args: argparse.Namespace) -> List[Result]:
    if args.requests <= 0:
        raise ValueError("--requests must be > 0")
    if args.concurrency <= 0:
        raise ValueError("--concurrency must be > 0")

    url = f"{args.base_url.rstrip('/')}{args.route}"
    body = _payload(args.prompt)
    semaphore = asyncio.Semaphore(args.concurrency)
    timeout = httpx.Timeout(args.timeout)

    async with httpx.AsyncClient(timeout=timeout) as client:
        async def wrapped() -> Result:
            async with semaphore:
                return await _one_request(client, url, body)

        tasks = [asyncio.create_task(wrapped()) for _ in range(args.requests)]
        return await asyncio.gather(*tasks)


def _print_report(results: List[Result], elapsed_s: float) -> None:
    success = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    latencies = [r.latency_ms for r in results]

    p50 = statistics.median(latencies)
    p95 = statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else max(latencies)
    p99 = statistics.quantiles(latencies, n=100)[98] if len(latencies) >= 100 else max(latencies)

    print("\nLoad test complete")
    print(f"  total requests: {len(results)}")
    print(f"  success:        {len(success)}")
    print(f"  failed:         {len(failed)}")
    print(f"  duration:       {elapsed_s:.2f}s")
    print(f"  throughput:     {len(results) / elapsed_s:.2f} req/s")
    print(f"  latency p50:    {p50:.1f} ms")
    print(f"  latency p95:    {p95:.1f} ms")
    print(f"  latency p99:    {p99:.1f} ms")

    status_histogram = {}
    for r in results:
        key = str(r.status_code) if r.status_code else "error"
        status_histogram[key] = status_histogram.get(key, 0) + 1

    print("  status counts:")
    for code, count in sorted(status_histogram.items(), key=lambda x: x[0]):
        print(f"    {code}: {count}")

    if failed:
        error_counter = Counter(r.error for r in failed if r.error)
        body_counter = Counter(r.response_text for r in failed if r.response_text)

        if error_counter:
            print("  error breakdown:")
            for msg, count in error_counter.most_common(5):
                print(f"    {count}x - {msg}")

        if body_counter:
            print("  non-200 response samples:")
            for body, count in body_counter.most_common(5):
                print(f"    {count}x - {body}")


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    started = time.perf_counter()
    results = asyncio.run(_run(args))
    elapsed = time.perf_counter() - started
    _print_report(results, elapsed)


if __name__ == "__main__":
    main()
