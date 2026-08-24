# ADR 004 — What crosses the boundary, and what the boundary costs

**Status:** accepted, 2026-08-24

## Context

The brief asked for the protocol boundary to be drawn in the open: what crosses
it, what stays server-side, and why. Two decisions needed making — where each
kind of failure is expressed, and whether the boundary is worth its price.

## Decision 1 — where each failure lives

Four kinds of thing can go wrong and they belong in four different places.

| kind | expressed as | why |
|---|---|---|
| the process will not start, or dies | transport error → `ServerUnavailable` | nothing about the request is wrong |
| the tool is not there, or takes different arguments | detected at **discovery** → `ToolNotFound` / `ContractViolation` | before a call is sent; a round trip that can only fail is one worth not making |
| the argument is the wrong type or out of range | **the schema**, checked locally, enforced by the framework | a range is expressible in JSON Schema, so every client sees it at discovery |
| the value is legal JSON and this service will not accept it | **a value** in a normal response: `error` + `hint` | an agent cannot read a stack trace, and only this service knows what a legal scope name is |

The fourth row is convention 3 from `shale` ADR 007, adopted unchanged. The third
row is where the line sits: `k` between 1 and 20 is in the schema; "is
`not-a-scope` a scope" is a value error carrying the legal set.

**And a fifth state that is none of these: an empty result.** `results: []` with
`error: null` means the corpus was searched and nothing cleared the similarity
floor. That is an answer. `error: "unknown scope"` with `results: []` means
nothing was searched. If those two collapse into one, a consumer cannot tell an
empty corpus from a broken call — the estate's NOT MEASURED rule, at a protocol
boundary. Both are asserted in `tests/test_tools.py`.

## Decision 2 — stdio, and what it costs

No port is bound. An stdio server is spawned by its client and speaks over pipes,
which removes a whole class of estate hazard: on 2026-08-22 a test server bound
`127.0.0.1:8099`, Docker held only the IPv6 address, the bind *succeeded*, and
every local IPv4 request to the live TTS server went to the test process for two
minutes.

The price is a process per session. Measured 2026-08-24, 100 calls per layer over
the 26 real eval questions, 0 model calls — `bench\results\latency.md`, which the
bench writes rather than anyone copying:

| | p50 |
|---|---|
| retrieval, in process | 2.04 ms |
| + response envelope | 2.29 ms |
| + MCP stdio, typed | 4.14 ms |
| discovery (`list_tools`, live session) | 1.12 ms |
| **cold start: spawn → initialize → discover** | **752 ms** |
| **then the first real answer** | **639 ms** |

**The boundary costs 1.85 ms at p50 — 91% of the retrieval it wraps.** Wrapping a
2 ms operation in a protocol nearly doubles it. That is not an argument against
the protocol; it is the number that says what the protocol is for. It buys a
capability any MCP client can consume, and it costs roughly one retrieval.

Across three runs the boundary measured 1.64, 1.72 and 1.85 ms — about ±10%, on a
machine also running a TTS container and two tracing backends. Quote it as
"roughly one retrieval", never as three decimal places.

The number that decides an architecture is the cold start. **1.4 seconds from
nothing to first answer**, of which the index load is only 188 ms — the rest is
Python startup, imports and the embedding model. An agent that spawns this server
per question pays that per question.

## Consequences

- Keep the session. `SlateClient` is a context manager over many calls, not a
  function per call, and every bench and test uses it that way.
- If a client cannot hold a session, the answer is a long-lived server behind
  streamable HTTP, not a faster import. The tools are already separated from the
  transport (`tool_*` functions, then `build_server`), so that is a wiring change.
- At 961 chunks the in-process path is 1.89 ms and the protocol path is 3.81 ms.
  Both are far below anything a person notices, and the model call that follows
  is three orders of magnitude larger. Optimising here would be measuring the
  wrong thing.

## What would change this decision

A client that needs concurrent sessions, or a server holding an index too large
to load per process. Both point at streamable HTTP with the server outliving its
clients — and both are visible in the same benchmark rather than in an opinion.
