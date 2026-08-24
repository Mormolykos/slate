"""The deliberately broken case: a tool schema changed without a version bump.

    .venv\\Scripts\\python.exe bench\\broken_case.py

The brief asked for one planted fault, diagnosed and fixed. This runs it live,
four ways, and the interesting part is that the four do not all end the same way.

The fault is always the same edit — one field of `search_corpus`'s response is
renamed from `results` to `matches`, and `SCHEMA_VERSION` is left at 1.0.0. It is
the smallest change a person makes without thinking, and it is exactly the shape
of the cross-repo hazard `PROTOCOL.md` already records for this estate's Web
Control result files: two programs, one implicit agreement, nothing that fails at
build time when it drifts.

    stage 1  text output   + naive client      the answer is WRONG and nothing errors
    stage 2  text output   + contract client   caught by the client, field named
    stage 3  typed output  + any client        caught by the SERVER, before the wire
    stage 4  a field that keeps its name and type and changes MEANING
             — invisible to every one of the above

Stage 4 is the one to remember. It is why the version field still has to exist
after the machinery is in place.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from slate.client import SlateClient, corpus_server_spec, run  # noqa: E402
from slate.errors import ContractViolation, ToolFailed  # noqa: E402
from slate.expectations import CORPUS_TOOLS  # noqa: E402

QUERY = "what is trainproof"
RULE = "-" * 78


def _headline(payload: dict) -> str:
    """What a naive consumer does with the payload: read the field it wants."""
    hits = payload.get("results", [])
    if not hits:
        return "I could not find anything in the corpus about that."
    return f"{len(hits)} passages, best: {hits[0]['document_id']}"


async def stage1_text_naive() -> None:
    print(RULE)
    print("STAGE 1  string output + a client that just reads the field it wants")
    spec = corpus_server_spec(SLATE_OUTPUT_MODE="text", SLATE_BREAK="rename_results")
    async with SlateClient(spec, contracts=CORPUS_TOOLS, verify=False) as c:
        tool = c.tools["search_corpus"]
        print(f"  server advertises outputSchema : {tool.output_schema}")
        print(f"  advertises a response shape?   : {tool.advertises_response_shape}")
        print(f"  tool description says          : Schema {c.server_speaks('search_corpus')}")
        payload = await c.call("search_corpus", {"query": QUERY, "k": 3}, verify=False)
        print(f"  transport error?               : no")
        print(f"  valid JSON?                    : yes, {len(payload)} top-level fields")
        print(f"  fields actually returned       : {sorted(payload)[:6]} ...")
        print(f"  THE ANSWER                     : {_headline(payload)}")
        print("  ^ wrong, confident, and no component reported a fault.")


async def stage2_text_verified() -> None:
    print(RULE)
    print("STAGE 2  string output + the client checking its declared contract")
    spec = corpus_server_spec(SLATE_OUTPUT_MODE="text", SLATE_BREAK="rename_results")
    async with SlateClient(spec, contracts=CORPUS_TOOLS) as c:
        for w in c.warnings:
            print(f"  discovery warning              : {w}")
        try:
            await c.call("search_corpus", {"query": QUERY, "k": 3})
            print("  NOT CAUGHT — this is a bug in the check")
        except ContractViolation as exc:
            print(f"  CAUGHT at response verification: {exc.message}")
            print(f"  remedy                         : {exc.remedy}")


async def stage3_typed() -> None:
    print(RULE)
    print("STAGE 3  typed output — the same edit, one layer earlier")
    spec = corpus_server_spec(SLATE_BREAK="rename_results")
    async with SlateClient(spec, contracts=CORPUS_TOOLS) as c:
        tool = c.tools["search_corpus"]
        required = sorted((tool.output_schema or {}).get("required") or [])
        print(f"  server advertises required     : {required}")
        try:
            await c.call("search_corpus", {"query": QUERY, "k": 3})
            print("  NOT CAUGHT")
        except ToolFailed as exc:
            lines = [ln.strip() for ln in exc.message.splitlines() if ln.strip()]
            print(f"  CAUGHT by the SERVER           : {lines[0][:120]}")
            for extra in lines[1:4]:
                print(f"                                   {extra[:120]}")
            print("  ^ the broken payload never reached the wire. The framework "
                  "validated\n    the response against the schema it advertised.")


async def stage4_meaning() -> None:
    print(RULE)
    print("STAGE 4  the field keeps its name, its type and its plausibility")
    good = corpus_server_spec()
    bad = corpus_server_spec(SLATE_BREAK="score_becomes_cosine")
    async with SlateClient(good, contracts=CORPUS_TOOLS) as c:
        ok = await c.call("search_corpus", {"query": QUERY, "k": 3})
    async with SlateClient(bad, contracts=CORPUS_TOOLS) as c:
        drift = await c.call("search_corpus", {"query": QUERY, "k": 3})
    print(f"  contract check                 : passed (nothing is missing)")
    print(f"  schema_version                 : {drift['schema_version']} — unchanged")
    print("  scores, hybrid  -> cosine      :")
    for a, b in zip(ok["results"], drift["results"]):
        print(f"    {a['document_id'][:44]:<46} {a['score']:.4f} -> {b['score']:.4f}")
    print("  Same shape, same names, same types, different quantity. No test in")
    print("  this repository can see it, and neither can the protocol. Only a")
    print("  human bumping SCHEMA_VERSION makes it visible to a consumer — which")
    print("  is what the pinned surface digest exists to force.")


async def main() -> int:
    print("THE PLANTED FAULT: search_corpus renames `results` -> `matches`,")
    print("SCHEMA_VERSION stays 1.0.0. Four ways of meeting the same edit.\n")
    await stage1_text_naive()
    await stage2_text_verified()
    await stage3_typed()
    await stage4_meaning()
    print(RULE)
    print("Detection moved from NOWHERE to the server's own output validation.")
    print("The client check still earns its place: it is the only layer that")
    print("survives a server which does not describe its responses — and the")
    print("estate's other MCP server is exactly that server today.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main()))
