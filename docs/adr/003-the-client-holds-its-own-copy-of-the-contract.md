# ADR 003 — The client holds its own copy of the contract, and a test compares them

**Status:** accepted, 2026-08-24

## Context

`expectations.py` duplicates the tool declarations in `corpus_server.py`. Every
instinct says import them instead. Importing would guarantee the two agree.

It would also destroy the thing being built. A real MCP consumer is a different
process, usually a different repository, frequently a different machine and a
different release cadence. If the client can only ever hold the server's current
opinion, it cannot detect that the server changed its opinion — which is the only
failure this repository exists to make visible.

The estate already runs a contract of exactly this shape.
`PROTOCOL.md` describes the Web Control ↔ orchestrator result file as
*"cross-repo, no compile-time warning on either side; both sides change together
or not at all."* That rule is enforced by memory. Memory is what fails.

## Decision

Three layers, each catching what the one before it cannot:

**1. A pinned surface digest, on the server.** `SURFACE_DIGEST` hashes every tool
name, its input schema, its required response fields **and the declared meaning
of each field**, together with `SCHEMA_VERSION`.
`test_the_surface_matches_its_pin` fails the moment any of that changes, and its
message says what to do: decide whether this was a MAJOR (a field changed name,
type or meaning) or a MINOR (a field was added), set `SCHEMA_VERSION`, then
update the pin. The digest cannot tell you which. It can only refuse to let the
question go unasked.

**2. A test comparing the two copies.** `test_both_sides_agree.py` asserts the
client's declaration is identical to the server's, today. That is the
compile-time warning the estate's cross-repo contract does not have, retrofitted
as a test that costs 0.1 s and therefore actually runs.

**3. Verification at runtime, in the client.** Version first — a response whose
major this client does not know is not worth field-checking, because the fields
may all be present and mean something else. Then every required field, reported
with its declared meaning so the message says what was lost, not just which key
was absent.

## Why the declared MEANING is in the hash

A rename is catchable by machine. A re-meaning is not: `score` can stop being a
hybrid score and start being a raw cosine with the same name, the same type and a
plausible value. `bench/broken_case.py` stage 4 runs exactly that and **nothing in
this repository detects it**, which is stated as a test rather than as a caveat.

Hashing the one-line declaration of what a field means does not detect it either.
What it does is make the declaration part of the versioned surface, so the moment
anybody writes the truth down the pin fires and forces the version decision. That
is the same defect trainproof met in public on 2026-08-20, where `skipped`
carried two different meanings under one name and only a person could tell them
apart.

## Consequences

- Two copies to keep in step, and a test that makes falling out of step a red
  build rather than a support ticket.
- The client can be pointed at any MCP server. Contracts are data
  (`Mapping[str, ToolContract]`), so verifying a different server is a different
  declaration, not different code.
- Verification costs **1.4 microseconds per response**, 0.04% of one call
  (`bench\bench.py`, 2026-08-24). The safety is free; the discipline is the cost.

## Alternatives considered

**Import the server's declaration.** Rejected — see Context. It removes the
failure mode instead of detecting it.

**A JSON Schema validation library on every response.** Rejected for now. It
checks shape more thoroughly than five required-field names, adds a dependency to
every consumer, and still cannot see a meaning change. The typed server already
gets full shape validation from the framework (ADR 001); this layer exists for
servers that do not.

**No versioning, just stay backwards compatible.** Rejected. It works until the
first time a field's meaning changes while its name and type stay the same.
