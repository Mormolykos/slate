# slate

**An MCP client that verifies what it is told, and one retrieval server worth
consuming.**

Track 3 of the interview-grade architecture build (`Desktop\ai_portfolio\BRIEF.md`).
Built 2026-08-24. Local only — nothing is pushed, published or deployed.

This estate already ships five MCP **servers**. What it had never built is the
**client**, which is where the protocol boundary actually gets explained: what
crosses it, what stays behind it, and what happens when the two sides stop
agreeing.

---

## What runs

```
.venv\Scripts\python.exe -m pytest                     113 tests, ~22 s, 0 model calls
.venv\Scripts\python.exe bench\mcp_smoke.py            every protocol path, live
.venv\Scripts\python.exe bench\broken_case.py          the planted fault, four ways
.venv\Scripts\python.exe bench\bench.py --repeats 100  the numbers
.venv\Scripts\python.exe -m slate.cli doctor           contract + corpus freshness
```

**No port is bound.** The server speaks stdio and is spawned by its client.

### The server — `python -m slate.corpus_server`

Three read-only tools over the deployed portfolio corpus (961 chunks,
107 sources, hybrid 0.65 cosine + 0.35 BM25):

| tool | what it answers |
|---|---|
| `list_scopes()` | which page scopes exist and how deep each one is |
| `search_corpus(query, scope=None, k=6)` | ranked passages with document id, public URL, score and what the retriever did |
| `get_document(document_id)` | every chunk of one document, in order |

It **does not rank anything itself.** `ScopedRetriever` is imported from
`portfolio_agent` and called. `tests/test_tools_do_not_change_retrieval.py`
asserts chunk ids and scores match the deployed retriever exactly, scoped and
unscoped, across twelve real eval questions — which is what keeps the live
agent's `VERIFIED 26/26` proof describing the system it is deployed on. ADR 002.

### The client — `slate.client.SlateClient`

```python
async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
    payload = await c.call("search_corpus", {"query": "what is trainproof"})
```

Nothing in it names a tool at import time. `discover()` asks the server what it
has and every later call is checked against what the **server** said it accepts.

It distinguishes eight failures, each with a `remedy` line, because an agent's
next move differs for every one of them: `ServerUnavailable`, `ToolNotFound`,
`ArgumentMismatch`, `CallTimeout`, `ToolFailed`, `MalformedResponse`,
`ContractViolation`, `ToolReportedError`.

### The claim layer — `python -m slate.claims_server`

The step missing between "retrieved some text" and "these two papers disagree".
Without it, contradiction detection is a model asked to compare two sentences,
which is the thing that manufactures false disagreement.

A `Claim` is therefore not a sentence. It is a sentence plus the conditions under
which it was asserted — population, intervention, outcome measure, conditions,
methodology, measurement — and two claims are comparable only when those line up.
**`None` on any axis means NOT RECORDED, never "not applicable"**, and an opposed
pair with any axis unrecorded returns `INSUFFICIENT_INFORMATION` rather than a
contradiction.

| tool | what it does |
|---|---|
| `claim_relations()` | the eight verdicts and when each applies |
| `record_claim(source_path, quote, ...)` | locates the quote in the real file, or **refuses** |
| `compare_claims(left, right)` | the verdict, both quotes, and the reason |

`CONTRADICTS` is the narrowest verdict, not the default. It requires the same
subject, predicate and object, every comparability axis recorded *and equal*, and
opposite polarity. Everything short of that is `DIFFERENT_CONDITION`,
`DIFFERENT_SCOPE`, `QUALIFIES`, `SUPERSEDES` or `INSUFFICIENT_INFORMATION`.

Two rules exist because a working scientist trips them:

- **A registered prediction against its own result is `QUALIFIES`, never a
  contradiction.** Otherwise every honest pre-registration contradicts its own
  paper, and the practice that most deserves credit scores worst.
- **A source withdrawing its own earlier claim is `SUPERSEDES`**, reported with
  the withdrawn side first — a correction, never two papers disagreeing.

Nothing in the layer calls a model. Every verdict is a pure function of two
dataclasses, which is what makes it arguable: you can point at the step.

#### Run over a real case

`voxbench`'s pitch-direction result: a registered prediction, a contaminated
run, two defensible F0 corrections that give opposite answers, and a withdrawal.
Five quotes, anchored by `locate()` in `PREREGISTRATION.md` and `PAPER_DRAFT.md`
on disk. Ten pairs, **zero contradictions reported**.

The load-bearing pair is *correction A* against *correction B* →
`different_condition`, naming `conditions` as the axis. The paper spends a page
arguing exactly that: the two corrections disagree, and the disagreement is about
which F0-cleaning rule was applied, not about direction. The layer reaches the
same judgement from structure alone.

#### The defect this found

An earlier run over five papers in this estate returned two contradictions and
**both were false**. One was my input. The other was the code: comparability was
decided from subject and object alone, so `discrimination improves-with window-
length` and `discrimination insufficient-for window-length` — two true sentences
one paragraph apart — compared as one assertion with opposite polarity. The
predicate is now part of comparability, and differently worded predicates are
refused rather than assumed equal. `tests/test_claims.py` carries it as a named
regression.

---

## The deliberately broken case

Rename `search_corpus`'s `results` field to `matches`. Leave `SCHEMA_VERSION` at
1.0.0. It is the smallest change a person makes without thinking, and it is the
shape of hazard `PROTOCOL.md` already records for this estate's Web Control
result files: two programs, one implicit agreement, nothing that fails at build
time when it drifts.

`bench\broken_case.py` runs it live, four ways:

| convention | client | outcome |
|---|---|---|
| string output | reads the field it wants | **"I could not find anything in the corpus about that."** No error anywhere. |
| string output | verifies its contract | caught at the response, field named, declared meaning quoted |
| typed output | either | **caught by the server**, before the payload reached the wire |
| typed output, meaning changes only | either | **not caught by anything** |

The fourth row is the honest limit and it is asserted as a test, not written as a
caveat. `score` keeps its name, its type and a plausible value and becomes a raw
cosine instead of a hybrid score: 0.6700 → 0.4983. Every guard passes.

Three layers came out of it, and they catch different things (ADR 003):

1. **A pinned surface digest**, hashing tool names, argument schemas, required
   response fields *and the declared meaning of each field*. Change any of them
   and the test fails, telling you to decide MAJOR or MINOR and say so.
2. **A test comparing the client's copy of the contract with the server's** —
   the compile-time warning the estate's cross-repo contracts do not have.
3. **Runtime verification in the client**, version first, then required fields
   reported with their meanings.

---

## Numbers

Measured 2026-08-24, 100 calls per layer over the 26 real eval questions, **zero
model calls**. Regenerate: `python bench\bench.py --repeats 100 --write` →
`bench\results\latency.md` (written by the bench, never copied by hand).

| layer | p50 | p95 |
|---|---|---|
| 1. retriever, in process | 2.038 ms | 2.635 ms |
| 2. + response envelope | 2.293 ms | 3.103 ms |
| 3. + MCP stdio, typed output | 4.144 ms | 5.197 ms |
| 4. + MCP stdio, string output | 3.425 ms | 4.717 ms |

- **The protocol boundary costs 1.85 ms at p50 — 91% of the retrieval it wraps.**
  Across three runs: 1.64, 1.72, 1.85 ms. Quote it as "roughly one retrieval".
- **Advertising and validating the response shape costs +0.72 ms and nothing on
  the wire** (15,237 bytes typed vs 15,312 string). Both conventions ship the
  payload twice — mcp 2.0 sends a text rendering *and* structured content for
  every tool, wrapping even a plain string as `{"result": ...}`.
- **Contract verification costs 1.4 microseconds per response**, 0.03% of a call.
  The safety is free; the discipline is the cost.
- **Cold start: 752 ms to spawn, initialize and discover, then 639 ms for the
  first answer.** The index load is only 188 ms of that; the rest is Python
  startup, imports and the embedding model. **An agent that spawns this server
  per question pays 1.4 s per question.** That is the number that chooses stdio
  or a long-lived server, and it is why the client is a session.

---

## Two things found by accident, worth more than the planted fault

**1. My own client committed the defect it was written to catch.** mcp 2.0 gives
every tool structured content, including a tool that returns a string — it wraps
it as `{"result": "<the string>"}`. A client that prefers structured content
unconditionally therefore sees a one-field object where the author sent a JSON
document, and every field it wanted reads as absent. I only noticed because the
demonstration produced the right answer for the wrong reason. Structured content
is now trusted only when the server actually advertised a response shape.

**2. `portfolio_agent` — reported, not fixed.** 630 of 961 indexed chunks (65.6%)
carry the fallback URL `https://tts.bedvibe.studio/portfolio/`, including 465
chunks from 44 site pages that each have a real URL of their own
(`ingest.py:350`, `ingest.py:365`). `server.py:356` then collapses the visitor-
facing evidence list with `key = c.public_url or c.source_file` — so two
different documents sharing that fallback become **one** source entry.

Measured against the deployed index on 2026-08-24: **25 of 26 eval questions lose
at least one distinct source document from the evidence list; 63 documents across
the set.** Answer quality is unaffected — the model still receives every chunk —
but a visitor sees one source where the answer drew on four, on a public surface
whose job is to make the case.

Not fixed here. `ingest.py` and `server.py` are `portfolio_agent`'s and are in the
deployed answer path; changing either invalidates the `VERIFIED 26/26` proof and
costs an authorised evaluation run. Owner's call. Not verified against a live
answer, because that would spend a production model call.

---

## Honest limits

- **On GitHub, not on PyPI.** No package is published and no version is released.
- **The workflows have never run anywhere but this machine.** Every number is
  local, on Windows, with a TTS container and two tracing backends also running.
- **Registered in 1 of the 5 `.mcp.json` config files** — `web\.mcp.json` only, as
  `slate` and `slate-claims`. It therefore works in one client and not the others,
  which is the hazard `PROTOCOL.md` records. The remaining four are the owner's
  approval, not this track's; the block to add is at the end of this file.
- **The claim layer matches axes by string equality.** "4 speakers" and "four
  speakers" are one population to a reader and two conditions to `compare()`.
  A narrowing — one population being a subset of another — is not recognised
  either, and comes back `DIFFERENT_CONDITION` instead of `QUALIFIES`. Both are
  asserted as tests in `TestHonestLimits`, not written as caveats.
- **Filling the axes is the unsolved half.** `compare()` is deterministic and
  tested; deciding what a paper's population and measurement actually *were* is
  still a human reading the paper. The layer refuses to guess, which is correct
  and is also the reason it does not yet run unattended over a corpus.
- **A meaning change passes every check here.** ADR 003, and the test that says so.
- **The server needs a sibling checkout.** `SLATE_AGENT_PATH`, defaulting to
  `Desktop\portfolio_agent`. Tests that need the index skip cleanly without it.
- **Cold start touches the network.** `model2vec` revision-checks Hugging Face on
  load even with the model cached. Offline it falls back to the cache; that path
  has not been tested here.
- **Zero model calls were made by any part of this track**, and no Gemini key of
  any kind was read.

---

## Registering it with an MCP client — owner's decision

Not done. All five config files change together or the tool works in one client
and not another (`PROTOCOL.md`):
`web\.mcp.json`, `BedVibeLanding\.mcp.json`,
`.gemini\antigravity-ide\mcp_config.json`, `.gemini\config\mcp_config.json`,
`.cursor\mcp.json`.

```json
"slate-corpus": {
  "command": "C:\\Users\\User\\Desktop\\slate\\.venv\\Scripts\\python.exe",
  "args": ["-m", "slate.corpus_server"],
  "env": {
    "PYTHONPATH": "C:\\Users\\User\\Desktop\\slate\\src",
    "SLATE_AGENT_PATH": "C:\\Users\\User\\Desktop\\portfolio_agent"
  }
}
```

---

## Layout

```
src/slate/
  corpus_server.py   the three tools, the typed responses, the declared contract
  claims.py          claims, comparability axes, the eight relations, compare()
  claims_server.py   record_claim / compare_claims / claim_relations over MCP
  client.py          discovery, argument checking, deadlines, verification
  contract.py        versions, a JSON Schema subset, the surface digest
  expectations.py    the client's own copy of the contract — a copy on purpose
  errors.py          eight failures, each with a remedy
  cli.py             doctor / scopes / search / document, all through the client
tests/               113 tests
bench/
  bench.py           the numbers, and --write regenerates results/latency.md
  broken_case.py     the planted fault, four ways
  mcp_smoke.py       every protocol path against a real subprocess
docs/adr/            001 output schemas · 002 why it lives outside · 003 the
                     contract copy · 004 the boundary and its price
```

Conventions are `shale` ADR 007's, adopted rather than re-invented — with one
amended on evidence, which is ADR 001 and is reported to its owner rather than
changed there.
