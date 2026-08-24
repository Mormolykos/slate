"""An MCP client that discovers a server's tools at runtime and survives them.

    async with SlateClient(CORPUS_SERVER, contracts=CORPUS_TOOLS) as c:
        payload = await c.call("search_corpus", {"query": "what is trainproof"})

What makes this a client and not a call list: nothing here names a tool at import
time. `discover()` asks the server what it has, keeps the advertised input schemas,
and every later call is checked against what the SERVER said it accepts, not
against what this file assumed. A tool that disappears fails at discovery with its
name in the message; a tool that changes its arguments fails before a request is
sent.

The four boundaries it defends, in the order they bite:

1. **Transport.** The process may not start, or may die mid-session.
2. **Surface.** The tool may not be there, or may not take these arguments.
3. **Deadline.** The server may simply never answer.
4. **Contract.** The reply may be valid JSON, arrive with isError false, and
   still not be the thing this client was written to read.

Only the fourth is interesting, and only the fourth is invisible without work.
The first three announce themselves. A renamed response field announces nothing:
the client reads a key that is now absent, gets `None`, and reports "nothing was
found" — which is a confident wrong answer, several steps from the change that
caused it. `docs/adr/001` and `bench/broken_case.py`.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Mapping

from .contract import (
    ToolContract,
    validate_arguments,
    verify_response,
    version_is_acceptable,
)
from .errors import (
    ArgumentMismatch,
    CallTimeout,
    ContractViolation,
    MalformedResponse,
    ServerUnavailable,
    ToolFailed,
    ToolNotFound,
    ToolReportedError,
)
from .expectations import CORPUS_TOOLS, WRITTEN_AGAINST

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_SCHEMA_IN_DESCRIPTION = re.compile(r"Schema\s+(\d+\.\d+\.\d+)")


@dataclass(frozen=True)
class ServerSpec:
    """How to start one MCP server. Command, not URL — stdio binds no port."""

    name: str
    command: str
    args: tuple[str, ...]
    env: Mapping[str, str] = field(default_factory=dict)
    cwd: str | None = None

    def with_env(self, **extra: str) -> "ServerSpec":
        merged = dict(self.env)
        merged.update(extra)
        return ServerSpec(self.name, self.command, self.args, merged, self.cwd)


def corpus_server_spec(**env: str) -> ServerSpec:
    """The retrieval server in this repo, started with this interpreter."""
    return ServerSpec(
        name="slate-corpus",
        command=sys.executable,
        args=("-m", "slate.corpus_server"),
        env=env,
        cwd=REPO,
    )


@dataclass
class DiscoveredTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None

    @property
    def advertises_response_shape(self) -> bool:
        """Does the server's own schema say anything about the response body?

        A tool returning a JSON string advertises `{"result": {"type": "string"}}`,
        which is true and useless: the protocol cannot then tell a renamed field
        from a present one. See docs/adr/001.
        """
        if not self.output_schema:
            return False
        props = self.output_schema.get("properties") or {}
        return set(props) != {"result"}

    def declared_response_fields(self) -> set[str]:
        if not self.advertises_response_shape or not self.output_schema:
            return set()
        return set(self.output_schema.get("required") or [])


class SlateClient:
    """One session against one MCP server."""

    def __init__(
        self,
        spec: ServerSpec,
        *,
        contracts: Mapping[str, ToolContract] | None = None,
        written_against: str = WRITTEN_AGAINST,
        timeout: float = 20.0,
        verify: bool = True,
    ):
        self.spec = spec
        self.contracts = dict(contracts or CORPUS_TOOLS)
        self.written_against = written_against
        self.timeout = timeout
        self.verify = verify
        self.tools: dict[str, DiscoveredTool] = {}
        self.warnings: list[str] = []
        self._session = None
        self._stack = None

    # -- lifecycle ---------------------------------------------------------

    async def __aenter__(self) -> "SlateClient":
        from contextlib import AsyncExitStack  # noqa: PLC0415

        from mcp import ClientSession, StdioServerParameters  # noqa: PLC0415
        from mcp.client.stdio import stdio_client  # noqa: PLC0415

        env = dict(os.environ)
        env.update(self.spec.env)
        # PYTHONPATH so the server module resolves without an install step.
        src = os.path.join(REPO, "src")
        env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")

        self._stack = AsyncExitStack()
        try:
            params = StdioServerParameters(
                command=self.spec.command,
                args=list(self.spec.args),
                env=env,
                cwd=self.spec.cwd,
            )
            read, write = await self._stack.enter_async_context(stdio_client(params))
            self._session = await self._stack.enter_async_context(ClientSession(read, write))
            await self._session.initialize()
        except Exception as exc:  # noqa: BLE001 - every start failure is one class
            await self._stack.aclose()
            raise ServerUnavailable(f"{self.spec.name}: could not start ({exc})") from exc
        await self.discover()
        return self

    async def __aexit__(self, *exc_info) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:  # noqa: BLE001 - teardown of a dead pipe is not news
                pass
        self._stack = None
        self._session = None

    # -- discovery ---------------------------------------------------------

    async def discover(self) -> dict[str, DiscoveredTool]:
        """Ask the server what it has. Nothing is assumed before this returns."""
        if self._session is None:
            raise ServerUnavailable("no session; use the client as an async context manager")
        listing = await self._session.list_tools()
        self.tools = {}
        for t in listing.tools:
            self.tools[t.name] = DiscoveredTool(
                name=t.name,
                description=t.description or "",
                input_schema=dict(t.input_schema or {}),
                output_schema=dict(t.output_schema) if getattr(t, "output_schema", None) else None,
            )
        if self.verify:
            self._check_surface()
        return self.tools

    def _check_surface(self) -> None:
        """Compare what the server advertises against what this client expects.

        Runs once, at discovery, so a drift is found before it can be mistaken
        for an empty result. Missing tools and missing arguments are hard
        failures; a server that declines to describe its response shape is a
        warning, because that is a convention difference and not a defect.
        """
        for name, contract in self.contracts.items():
            tool = self.tools.get(name)
            if tool is None:
                raise ToolNotFound(
                    f"{self.spec.name}: expected tool {name!r}; server advertises "
                    f"{sorted(self.tools) or 'nothing'}"
                )

            advertised_props = set((tool.input_schema.get("properties") or {}))
            wanted_props = set((contract.input_schema.get("properties") or {}))
            missing_args = wanted_props - advertised_props
            if missing_args:
                raise ContractViolation(
                    f"{name}: this client passes {sorted(missing_args)}, which the "
                    f"server no longer accepts (it takes {sorted(advertised_props)})"
                )

            advertised_required = set(tool.input_schema.get("required") or [])
            unexpected_required = advertised_required - wanted_props
            if unexpected_required:
                raise ContractViolation(
                    f"{name}: server now requires {sorted(unexpected_required)}, "
                    f"which this client never sends"
                )

            if not tool.advertises_response_shape:
                self.warnings.append(
                    f"{name}: the server does not advertise its response shape "
                    f"(outputSchema is an opaque string), so a renamed or dropped "
                    f"field cannot be detected until a response is verified"
                )
                continue

            declared = tool.declared_response_fields()
            missing = set(contract.required_response_fields) - declared
            if missing:
                raise ContractViolation(
                    f"{name}: server's advertised response schema is missing "
                    f"{sorted(missing)}, which this client requires "
                    f"({'; '.join(contract.field_meanings.get(f, '?') for f in sorted(missing))})"
                )

    # -- calling -----------------------------------------------------------

    async def call(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
        verify: bool | None = None,
    ) -> dict[str, Any]:
        if self._session is None:
            raise ServerUnavailable("no session; use the client as an async context manager")
        if name not in self.tools:
            raise ToolNotFound(
                f"{self.spec.name}: no tool named {name!r}; available: {sorted(self.tools)}"
            )

        args = dict(arguments or {})
        problems = validate_arguments(self.tools[name].input_schema, args)
        if problems:
            raise ArgumentMismatch(f"{name}: " + "; ".join(problems))

        deadline = self.timeout if timeout is None else timeout
        try:
            result = await asyncio.wait_for(
                self._session.call_tool(name, args, read_timeout_seconds=deadline),
                timeout=deadline + 1.0,
            )
        except asyncio.TimeoutError as exc:
            raise CallTimeout(f"{name}: no answer within {deadline:.1f}s") from exc
        except Exception as exc:  # noqa: BLE001
            if _looks_like_timeout(exc):
                raise CallTimeout(f"{name}: no answer within {deadline:.1f}s") from exc
            raise ServerUnavailable(f"{name}: transport failed ({exc})") from exc

        payload = self._payload(name, result)
        do_verify = self.verify if verify is None else verify
        if do_verify:
            contract = self.contracts.get(name)
            if contract is not None:
                violations = verify_response(payload, contract, self.written_against)
                if violations:
                    raise ContractViolation("; ".join(violations))

        err = payload.get("error")
        if err:
            raise ToolReportedError(f"{name}: {err}", hint=payload.get("hint"), payload=payload)
        return payload

    def _payload(self, name: str, result: Any) -> dict[str, Any]:
        if getattr(result, "is_error", False):
            text = _first_text(result)
            raise ToolFailed(f"{name}: server rejected the call: {text[:400]}")

        # FOUND BY ACCIDENT, while demonstrating this exact failure in someone
        # else's server. mcp 2.0 gives EVERY tool structured content, including a
        # tool that returns a string: it wraps it as `{"result": "<the string>"}`.
        # A client that prefers structured_content unconditionally therefore sees
        # a one-field object where the server author sent a JSON document, and
        # every field it wanted reads as absent. That is the same confident-wrong
        # -answer failure this whole repository is about, committed by the client
        # written to catch it.
        #
        # So structured content is trusted only when the server actually
        # ADVERTISED a response shape. If the tool's outputSchema is the opaque
        # `{result: string}` wrapper, the text block is the real payload.
        tool = self.tools.get(name)
        if tool is None or tool.advertises_response_shape:
            structured = getattr(result, "structured_content", None)
            if isinstance(structured, dict):
                return structured

        text = _first_text(result)
        if not text:
            raise MalformedResponse(f"{name}: server returned an empty body")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise MalformedResponse(f"{name}: body is not JSON ({exc})") from exc
        if not isinstance(parsed, dict):
            raise MalformedResponse(f"{name}: body is {type(parsed).__name__}, expected an object")
        return parsed

    # -- convenience -------------------------------------------------------

    def server_speaks(self, name: str) -> str | None:
        """The schema version the tool's DESCRIPTION advertises, if any.

        Convention 4 of the estate's MCP style: the version is in the description
        as well as in the payload, so a client that only reads `list_tools` — a
        model choosing which tool to call, for instance — still sees it.
        """
        desc = self.tools.get(name, DiscoveredTool(name, "", {}, None)).description
        m = _SCHEMA_IN_DESCRIPTION.search(desc)
        return m.group(1) if m else None

    def version_ok(self, name: str) -> bool:
        advertised = self.server_speaks(name)
        if advertised is None:
            return False
        return version_is_acceptable(advertised, self.written_against)


def _first_text(result: Any) -> str:
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            return text
    return ""


def _looks_like_timeout(exc: BaseException) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return "timed out" in text or "timeout" in text


def run(coro):
    """Run one coroutine. The CLI and the benches are synchronous programs."""
    return asyncio.run(coro)
