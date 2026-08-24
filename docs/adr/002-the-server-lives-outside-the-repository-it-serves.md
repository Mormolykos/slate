# ADR 002 — The retrieval server lives outside `portfolio_agent`

**Status:** accepted, 2026-08-24

## Context

This server exposes `portfolio_agent`'s retrieval. The obvious place to put it is
inside `portfolio_agent`, next to `server.py`, importing `scoped_retrieve`
directly. One repository, one install, no path juggling.

That repository has a deploy gate. `evals/run_eval.py` computes a
`proof_fingerprint()` over the corpus, the questions, the prompt, the model and —
since 2026-08-22 — the whole answer path, collected **by glob**:

```python
ANSWER_PATH_GLOBS = (
    "llm.py", "embedder.py", "retrieve.py", "scoped_retrieve.py",
    "ingest.py", "vectorstore/*.py",
)
```

`refresh.py --deploy` refuses to ship a corpus whose fingerprint has no scored
proof in the ledger. The live agent is deployed today at **VERIFIED 26/26**,
fingerprint `3a4b14853f83`, and that run is the estate's scarcest resource: 26
authorised model calls against a quota deliberately isolated from production's.

A new module inside `vectorstore/` would be picked up by that glob — which is the
glob working exactly as designed; it exists so a backend nobody registers still
counts. The fingerprint would change, the ledger would no longer match, and the
next deploy would cost one authorised evaluation run to certify code that cannot
change an answer.

## Decision

`slate` is a separate repository. It puts `portfolio_agent` on `sys.path` and
imports `ScopedRetriever`. **Not one byte of `portfolio_agent` is modified.**

The path is `SLATE_AGENT_PATH`, defaulting to the checkout on this machine.

## Consequences

- The deployed proof still describes the deployed system. Nothing was spent.
- `tests/test_tools_do_not_change_retrieval.py` asserts the claim against the
  real 961-chunk index — chunk ids and scores, scoped and unscoped, across twelve
  real eval questions — rather than stating it. A second test greps this
  package's own source for `COS_WEIGHT`, `MIN_SIM` and friends, so a later change
  that starts re-ranking here fails immediately.
- The server depends on a sibling checkout being present. Tests skip cleanly when
  the index is absent, so the contract half of the suite still runs anywhere.
- Two dependency sets. The client needs `mcp` and nothing else; the server needs
  the retrieval stack. That split is real and the packaging says so
  (`slate[corpus]`).

## What this bought, concretely

An architectural rule fell out of a quota constraint, and it is the better rule
anyway: **a system that has been certified should be consumed, not edited.**
Exposing a capability over a protocol is additive; changing the capability is
not. Keeping them in different repositories makes the difference visible in
`git status` rather than in someone's memory.

## Alternatives considered

**Put it inside `portfolio_agent` and accept the eval run.** Rejected — paying 26
authorised model calls to certify a transport that provably cannot change an
answer is the wrong trade, and the deploy gate would have been right to demand it.

**Copy the retrieval code into this repository.** Rejected outright. Two rankers
drift, and the one being evaluated stops being the one being served — which is
the exact failure `proof_fingerprint()` was extended to catch on 2026-08-22.

**Query `corpus.sqlite` directly and rank here.** Same objection, with extra
steps.

## What would change this decision

If `portfolio_agent` grows a stable, importable package boundary — retrieval as
an installable distribution rather than a directory of modules — this becomes a
dependency instead of a path insert, and the reasoning survives unchanged.
