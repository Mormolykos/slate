"""The failure taxonomy for one MCP call.

Why a taxonomy and not one exception: the caller of this client is usually an
agent, and an agent's next move is different for every one of these. "The tool
you want does not exist on this server" and "the server took too long" and "the
server answered in a shape I was not written for" all arrive as *some* Python
exception if you do not separate them, and an agent handed one exception type
retries the same call forever.

Every error carries a `remedy` — one sentence saying what a caller should do
differently. That is the same rule the estate's MCP servers already follow for
their payloads (shale ADR 007, convention 3): an agent cannot read a stack
trace.
"""

from __future__ import annotations


class SlateError(Exception):
    """Base for every failure this client distinguishes."""

    remedy = "Report the failure; do not retry blindly."

    def __init__(self, message: str, *, remedy: str | None = None):
        super().__init__(message)
        self.message = message
        if remedy is not None:
            self.remedy = remedy

    def as_dict(self) -> dict[str, str]:
        return {"error_type": type(self).__name__, "error": self.message, "remedy": self.remedy}

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.message}  [{self.remedy}]"


class ServerUnavailable(SlateError):
    """The server process could not be started, or died during the session."""

    remedy = "Check the server command and its environment; this is not a bad request."


class ToolNotFound(SlateError):
    """The tool is not in the surface the server advertised.

    This is what a renamed or withdrawn tool looks like from the outside. It is
    detected at DISCOVERY, before any call is sent.
    """

    remedy = "Re-read list_tools; the server's tool surface is not what this client expects."


class ArgumentMismatch(SlateError):
    """The arguments do not satisfy the schema the server advertised.

    Caught locally, before the call goes out. A round trip that can only fail is
    a round trip worth not making, and the local failure names the field.
    """

    remedy = "Fix the arguments to match the advertised input schema."


class CallTimeout(SlateError):
    """The server did not answer inside the deadline."""

    remedy = "Retry once with a longer deadline; if it repeats, the server is the problem."


class ToolFailed(SlateError):
    """The server returned a protocol-level tool error (isError=True)."""

    remedy = "Read the server's message; the call was rejected, not answered."


class MalformedResponse(SlateError):
    """The payload was not JSON, or not a JSON object."""

    remedy = "Treat the server as broken for this call; do not parse the text by hand."


class ContractViolation(SlateError):
    """The response does not match the contract this client was written against.

    The important one. A response can be perfectly valid JSON, arrive with
    isError=False, and still be unusable because a field this client depends on
    was renamed, removed or retyped. Without this check the missing field reads
    as an absent value, and an absent value reads as "nothing was found" — a
    confident wrong answer several steps from the change that caused it.
    """

    remedy = (
        "Do not use the payload. The server's schema and this client's expectations "
        "have diverged; one of them has to be updated deliberately."
    )


class ToolReportedError(SlateError):
    """The server answered normally and said it could not do the thing.

    Distinct from an empty result ON PURPOSE. "I looked and found nothing" and
    "I could not look" are different states and must not collapse into each
    other — the same rule this estate applies to NOT MEASURED everywhere else.
    """

    remedy = "The request was understood and refused; change the request, not the transport."

    def __init__(self, message: str, *, hint: str | None = None, payload: dict | None = None):
        super().__init__(message)
        self.hint = hint
        self.payload = payload or {}
        if hint:
            self.remedy = hint
