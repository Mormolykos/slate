"""What the protocol boundary costs, measured rather than guessed.

    .venv\\Scripts\\python.exe bench\\bench.py [--repeats 30]

Zero model calls. Retrieval is local (model2vec static embeddings, numpy, BM25),
so this is safe to run as often as you like and costs nothing but time.

Four layers of the same query, so the cost of each boundary is separable:

    1. retriever      ScopedRetriever.top_k, in process
    2. tool function  + the response envelope and the freshness block
    3. MCP typed      + JSON-RPC over stdio to a subprocess, structured output
    4. MCP text       the same, with the estate's current string-return convention

Plus the two numbers people forget: what discovery costs, and what a COLD server
costs — because an stdio server is spawned per client session and pays the index
and embedding-model load every time.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from slate import corpus_server as server  # noqa: E402
from slate.client import SlateClient, corpus_server_spec, run  # noqa: E402
from slate.contract import verify_response  # noqa: E402
from slate.expectations import CORPUS_TOOLS, WRITTEN_AGAINST  # noqa: E402

AGENT = server.agent_path()
QUESTIONS_FILE = AGENT / "evals" / "questions.jsonl"


def questions() -> list[str]:
    rows = []
    for line in QUESTIONS_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line)["question"])
    return rows


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    idx = min(int(len(ordered) * p), len(ordered) - 1)
    return ordered[idx]


def report(label: str, ms: list[float]) -> dict:
    return {
        "label": label,
        "n": len(ms),
        "p50": statistics.median(ms),
        "p95": pct(ms, 0.95),
        "mean": statistics.fmean(ms),
    }


def line(row: dict) -> str:
    return (
        f"| {row['label']:<34} | {row['n']:>4} | {row['p50']:>8.3f} | "
        f"{row['p95']:>8.3f} | {row['mean']:>8.3f} |"
    )


async def measure_mcp(structured: bool, qs: list[str], repeats: int) -> tuple[list[float], int]:
    env = {} if structured else {"SLATE_OUTPUT_MODE": "text"}
    spec = corpus_server_spec(**env)
    ms: list[float] = []
    wire = 0
    async with SlateClient(spec, contracts=CORPUS_TOOLS) as c:
        await c.call("search_corpus", {"query": qs[0], "k": 6})  # warm the index
        for i in range(repeats):
            q = qs[i % len(qs)]
            t0 = time.perf_counter()
            await c.call("search_corpus", {"query": q, "k": 6})
            ms.append((time.perf_counter() - t0) * 1000)
        wire = await _wire_bytes(c, qs[0])
    return ms, wire


async def _wire_bytes(client: SlateClient, query: str) -> int:
    """What actually crosses the pipe, not what the client hands back.

    Counting the parsed dict was the first version of this measurement and it was
    wrong in a way that flattered the conclusion. mcp 2.0 ships EVERY response
    twice — a text rendering and structured content — including a plain string
    tool, whose return it wraps as `{"result": "<the whole document>"}`. So the
    two conventions cost the same on the wire, which is the opposite of what the
    parsed-object measurement implied.
    """
    raw = await client._session.call_tool("search_corpus", {"query": query, "k": 6})
    total = 0
    for block in raw.content or []:
        total += len(getattr(block, "text", "") or "")
    structured = getattr(raw, "structured_content", None)
    if isinstance(structured, dict):
        total += len(json.dumps(structured))
    return total


async def measure_cold_start(rounds: int = 3) -> tuple[list[float], list[float]]:
    """Spawn, discover, and get one real answer — from nothing, several times."""
    spawn, first = [], []
    for _ in range(rounds):
        t0 = time.perf_counter()
        client = SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS)
        await client.__aenter__()
        t1 = time.perf_counter()
        await client.call("search_corpus", {"query": "what is trainproof", "k": 6})
        t2 = time.perf_counter()
        await client.__aexit__(None, None, None)
        spawn.append((t1 - t0) * 1000)
        first.append((t2 - t1) * 1000)
    return spawn, first


async def measure_discovery(rounds: int = 20) -> list[float]:
    ms = []
    async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
        for _ in range(rounds):
            t0 = time.perf_counter()
            await c.discover()
            ms.append((time.perf_counter() - t0) * 1000)
    return ms


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=30)
    ap.add_argument("--write", action="store_true",
                    help="also write bench/results/latency.md, so the recorded "
                         "numbers are output rather than a hand copy of it")
    args = ap.parse_args()

    out: list[str] = []

    def say(line: str = "") -> None:
        print(line)
        out.append(line)

    qs = questions()
    say(f"slate bench — {len(qs)} real eval questions, {args.repeats} timed calls per layer")
    say(f"measured {time.strftime('%Y-%m-%d %H:%M:%S')} local, 0 model calls\n")

    # 1. the retriever itself
    r = server._get_retriever()
    r.top_k(qs[0], k=6)
    direct = []
    for i in range(args.repeats):
        q = qs[i % len(qs)]
        t0 = time.perf_counter()
        r.top_k(q, k=6)
        direct.append((time.perf_counter() - t0) * 1000)

    # 2. the tool function: envelope, freshness block, truncation
    tool = []
    for i in range(args.repeats):
        q = qs[i % len(qs)]
        t0 = time.perf_counter()
        payload = server.tool_search_corpus(q, None, 6)
        tool.append((time.perf_counter() - t0) * 1000)
    payload_bytes = len(json.dumps(payload))

    # 3 and 4. over the wire
    typed_ms, typed_bytes = run(measure_mcp(True, qs, args.repeats))
    text_ms, text_bytes = run(measure_mcp(False, qs, args.repeats))

    rows = [
        report("1. retriever, in process", direct),
        report("2. + response envelope", tool),
        report("3. + MCP stdio, typed output", typed_ms),
        report("4. + MCP stdio, string output", text_ms),
    ]

    say("| layer                              |    n |  p50 ms |  p95 ms | mean ms |")
    say("|------------------------------------|------|---------|---------|---------|")
    for row in rows:
        say(line(row))

    boundary = rows[2]["p50"] - rows[1]["p50"]
    say(
        f"\nthe protocol boundary costs {boundary:.3f} ms at p50 "
        f"({boundary / rows[0]['p50'] * 100:.0f}% of the retrieval it wraps)"
    )
    safety = rows[2]["p50"] - rows[3]["p50"]
    say(
        f"advertising and validating the response shape costs {safety:+.3f} ms at p50 "
        f"and {typed_bytes - text_bytes:+,} bytes on the wire"
    )
    say(
        f"payload {payload_bytes:,} bytes as an object; on the wire "
        f"{typed_bytes:,} typed vs {text_bytes:,} string. BOTH ship it twice — "
        f"mcp 2.0 sends a text rendering AND structured content for every tool, "
        f"wrapping even a plain string as {{\"result\": ...}}"
    )

    # discovery
    disc = run(measure_discovery())
    say(f"\ndiscovery (list_tools on a live session): p50 {statistics.median(disc):.3f} ms")

    # cold start
    spawn, first = run(measure_cold_start())
    say(
        f"cold start: spawn+initialize+discover {statistics.median(spawn):.0f} ms, "
        f"then {statistics.median(first):.0f} ms for the first answer "
        f"(index load {server.load_ms():.0f} ms in THIS process)"
    )
    say(
        "  ^ a stdio server is spawned per client session and pays that every time.\n"
        "    It is the number that decides between stdio and a long-lived server."
    )

    # what the safety costs
    good = server.tool_search_corpus(qs[0], None, 6)
    contract = CORPUS_TOOLS["search_corpus"]
    checks = []
    for _ in range(2000):
        t0 = time.perf_counter()
        verify_response(good, contract, WRITTEN_AGAINST)
        checks.append((time.perf_counter() - t0) * 1e6)
    say(
        f"\ncontract verification: {statistics.median(checks):.1f} microseconds per response "
        f"({statistics.median(checks) / 1000 / rows[2]['p50'] * 100:.3f}% of one call)"
    )
    if args.write:
        target = REPO / "bench" / "results" / "latency.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        header = [
            "# slate — measured latency",
            "",
            "GENERATED by `python bench/bench.py --repeats N --write`. Do not edit by",
            "hand: a hand-copied results file is a claim about a run nobody can repeat.",
            "",
            "```",
        ]
        target.write_text("\n".join(header + out + ["```", ""]), encoding="utf-8")
        print(f"\nwrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
