"""Contract machinery: versions, argument validation, and surface digests.

Nothing here knows about the corpus. It is the part that would be identical for
any MCP server this estate ever exposes, which is why it is separate from
`corpus_server.py` — and why the client can import it without importing the
server it talks to.

Three jobs:

1. **Version comparison.** MAJOR means "a field changed name, type or meaning";
   MINOR means "a field was added". A client accepts any minor of the major it
   was written against and refuses everything else, rather than guessing.

2. **A JSON Schema subset validator**, standard library only. Enough to check
   arguments against the schema a server advertises at discovery: type, required,
   properties, enum, minimum/maximum, and rejection of unknown properties. Not a
   general implementation and it says so — a dependency for this would be a
   dependency in every consumer of the client.

3. **The surface digest.** A stable hash over tool names, their input schemas,
   their declared response fields and the declared MEANING of each field. This is
   the thing a test pins, so that changing the contract without changing the
   version fails at build time on the side that made the change.

Why the meaning is in the hash: a rename is catchable by machine, a re-meaning is
not. `score` can stop being a hybrid score and start being a raw cosine without
one byte of the shape changing. Hashing the one-line declaration of what a field
means does not detect that either — but it makes the declaration part of the
versioned surface, so the moment anyone writes the truth down the pin fires and
forces the version bump. That is the same shape of defect trainproof met in
public on 2026-08-20, where `skipped` carried two different meanings under one
name.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse_version(version: str) -> tuple[int, int, int]:
    m = _SEMVER.match(version.strip())
    if not m:
        raise ValueError(f"not a semantic version: {version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def major_of(version: str) -> int:
    return parse_version(version)[0]


def version_is_acceptable(advertised: str, written_against: str) -> bool:
    """True when a client written against `written_against` may use `advertised`.

    Same major, and the advertised minor is at least the one the client knows.
    An OLDER minor is refused: the client may depend on a field that minor added.
    """
    a_major, a_minor, _ = parse_version(advertised)
    c_major, c_minor, _ = parse_version(written_against)
    return a_major == c_major and a_minor >= c_minor


# --------------------------------------------------------------------------
# JSON Schema subset
# --------------------------------------------------------------------------

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
    "null": (type(None),),
}


def validate_arguments(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> list[str]:
    """Check `arguments` against an advertised input schema. Returns problems.

    An empty list means "nothing this validator understands is wrong", which is
    deliberately weaker than "valid" — the server remains the authority. The
    point of checking locally is to catch the cheap, common mistakes (unknown
    argument, wrong type, out of range) without a round trip, and to name the
    field when they happen.
    """
    problems: list[str] = []
    properties = schema.get("properties") or {}
    required = schema.get("required") or []

    for name in required:
        if name not in arguments:
            problems.append(f"missing required argument {name!r}")

    for name, value in arguments.items():
        spec = properties.get(name)
        if spec is None:
            known = ", ".join(sorted(properties)) or "none"
            problems.append(f"unknown argument {name!r} (this tool accepts: {known})")
            continue
        problems.extend(_check_value(name, value, spec))

    return problems


def _check_value(name: str, value: Any, spec: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []

    # `str | None` on a Python signature is advertised as anyOf, not as a type
    # list. Without this branch the validator would silently accept anything for
    # every optional argument — a checker that passes everything is worse than
    # no checker, because it is believed.
    branches = spec.get("anyOf")
    if branches:
        for branch in branches:
            if not _check_value(name, value, branch):
                return []
        allowed = "|".join(str(b.get("type", "?")) for b in branches)
        return [f"argument {name!r} should be {allowed}, got {type(value).__name__}"]

    declared = spec.get("type")
    types: Iterable[str]
    if declared is None:
        types = ()
    elif isinstance(declared, str):
        types = (declared,)
    else:
        types = declared

    if types:
        # bool is a subclass of int in Python; JSON Schema does not agree.
        ok = False
        for t in types:
            allowed = _JSON_TYPES.get(t)
            if allowed is None:
                ok = True  # a type we do not model: do not invent a failure
                break
            if t in ("integer", "number") and isinstance(value, bool):
                continue
            if isinstance(value, allowed):
                ok = True
                break
        if not ok:
            got = type(value).__name__
            problems.append(f"argument {name!r} should be {'|'.join(types)}, got {got}")
            return problems

    if "enum" in spec and value not in spec["enum"]:
        allowed = ", ".join(repr(v) for v in spec["enum"])
        problems.append(f"argument {name!r} must be one of: {allowed}")
    if "minimum" in spec and isinstance(value, (int, float)) and value < spec["minimum"]:
        problems.append(f"argument {name!r} must be >= {spec['minimum']}, got {value}")
    if "maximum" in spec and isinstance(value, (int, float)) and value > spec["maximum"]:
        problems.append(f"argument {name!r} must be <= {spec['maximum']}, got {value}")
    return problems


# --------------------------------------------------------------------------
# The declared surface
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolContract:
    """What one tool promises, from the point of view of whoever consumes it."""

    name: str
    input_schema: Mapping[str, Any]
    required_response_fields: tuple[str, ...]
    field_meanings: Mapping[str, str]

    def canonical(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "input_schema": _canonical(self.input_schema),
            "required_response_fields": sorted(self.required_response_fields),
            "field_meanings": {k: self.field_meanings[k] for k in sorted(self.field_meanings)},
        }


def _canonical(obj: Any) -> Any:
    """Ordering-independent form, so a dict literal reshuffle is not a change."""
    if isinstance(obj, Mapping):
        return {k: _canonical(obj[k]) for k in sorted(obj)}
    if isinstance(obj, (list, tuple)):
        return [_canonical(v) for v in obj]
    return obj


def surface_digest(version: str, contracts: Iterable[ToolContract]) -> str:
    """A short, stable hash of the whole tool surface at one version.

    Includes the version, so bumping it is itself a change — the pin has to be
    updated either way, and updating it is the moment a human decides whether
    this was a MAJOR or a MINOR.
    """
    payload = {
        "schema_version": version,
        "tools": [c.canonical() for c in sorted(contracts, key=lambda c: c.name)],
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def verify_response(
    payload: Mapping[str, Any],
    contract: ToolContract,
    written_against: str,
) -> list[str]:
    """Check one response against the contract. Returns violations, not booleans.

    Order matters: the version is checked FIRST. A response whose major version
    this client does not know is not worth field-checking — the fields may be
    perfectly present and mean something else.
    """
    violations: list[str] = []
    advertised = payload.get("schema_version")
    if not isinstance(advertised, str):
        return [
            f"{contract.name}: response carries no schema_version; this client "
            f"was written against {written_against} and cannot tell what it received"
        ]
    try:
        if not version_is_acceptable(advertised, written_against):
            violations.append(
                f"{contract.name}: server speaks schema {advertised}, this client "
                f"was written against {written_against}"
            )
            return violations
    except ValueError as exc:
        return [f"{contract.name}: {exc}"]

    for field in contract.required_response_fields:
        if field not in payload:
            violations.append(
                f"{contract.name}: response declares schema {advertised} but is "
                f"missing required field {field!r} "
                f"({contract.field_meanings.get(field, 'no declared meaning')})"
            )
    return violations
