# ADR 001 — A tool that returns a string does not have a schema

**Status:** accepted, 2026-08-24
**Supersedes nothing. Amends, with evidence, one convention in `shale` ADR 007.**

## Context

This estate ships five MCP servers now. `shale` (Track 7) wrote down the
conventions first and this repository adopts four of the five unchanged: the tool
surface mirrors the product rule, freshness travels inside the payload, semantic
errors are values while schema errors belong to the transport, and everything is
read-only.

The fifth convention is how a tool returns its payload. `shale`'s tools are
declared `-> str` and return `json.dumps(...)`. That is the obvious shape, it
works, and every MCP example on the internet does it.

Measured on `mcp` 2.0.0, it has a consequence nobody stated: **the response shape
never reaches the protocol.** A `-> str` tool advertises

```json
"outputSchema": {"properties": {"result": {"type": "string"}}, "required": ["result"]}
```

which is true and carries no information. The server cannot validate its own
response, the client cannot check one, and a field that changed name is
indistinguishable from a field that was never there.

A tool declared `-> SearchResponse`, where `SearchResponse` is a TypedDict,
advertises every field and its type, and the framework validates each response
against that schema before it goes out.

## Decision

Tool functions return typed objects. The response schema goes on the wire.

`build_server(structured=False)` still serves the string convention, because the
comparison is worth being able to run rather than assert — `bench/broken_case.py`
runs both — but it is not a supported mode.

## What it is worth, measured

The same edit — rename `search_corpus`'s `results` field to `matches`, leave
`SCHEMA_VERSION` at 1.0.0 — met four ways
(`.venv\Scripts\python.exe bench\broken_case.py`, 2026-08-24):

| convention | client | outcome |
|---|---|---|
| string output | reads the field it wants | **"I could not find anything in the corpus about that."** No error anywhere. |
| string output | verifies its contract | caught at the response, field named, meaning quoted |
| typed output | either | **caught by the SERVER**, before the payload reached the wire |
| typed output, field changes MEANING only | either | **not caught by anything** |

## The price, also measured

Typed output costs **+0.72 ms at p50** per call (4.14 ms vs 3.43 ms over stdio,
100 calls, `bench\results\latency.md`, 2026-08-24) and **nothing on the wire**:
15,237 bytes typed against 15,312 string. Across three runs the penalty measured
+0.46, +0.46 and +0.72 ms; call it well under a millisecond, not a precise figure.

That second number contradicts the first guess and the first version of the
benchmark, which counted the parsed object and appeared to show typed output
doubling the payload. `mcp` 2.0 sends **every** response twice — a text rendering
and structured content — and wraps a plain string return as
`{"result": "<the whole document>"}`. Both conventions ship it twice. The
measurement was wrong in the direction that flattered the conclusion, which is
the direction to check first.

## Alternatives considered

**Keep the estate's existing convention for consistency.** Rejected. Consistency
is a good reason to copy a convention and a bad reason to keep one that has been
measured to cost detection. The four conventions that hold are adopted verbatim;
this one is amended and the reason is on the record, which is what `PROTOCOL.md`
asks for when two documents disagree.

**Validate responses in the client only.** Rejected as the sole mechanism — it
puts the check on every consumer forever, and only consumers who wrote one are
protected. Kept as a second layer, because it is the only layer that survives a
server that does not describe its responses, and this estate has one of those
today.

## What would change this decision

If `mcp` stops generating output schemas from return annotations, or if a server
must serve a payload no schema can express, the string convention returns and the
client-side contract check becomes the only defence. It already exists, which is
why that is a degradation rather than a rewrite.

## Reported, not changed

`shale` is Track 7's repository and this track does not own it. The finding is
recorded here and in `OPEN_WORK.md`; the decision to move its three tools to
typed returns is its owner's.
