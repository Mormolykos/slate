"""slate — an MCP client, and one retrieval server worth consuming.

Track 3 of the interview-grade architecture build (`ai_portfolio\\BRIEF.md`).

    from slate.client import SlateClient, corpus_server_spec, run
    from slate.expectations import CORPUS_TOOLS

    async def main():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            return await c.call("search_corpus", {"query": "what is trainproof"})

    run(main())
"""

from __future__ import annotations

__version__ = "0.1.0"
