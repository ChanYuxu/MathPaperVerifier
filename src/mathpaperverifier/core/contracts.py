"""Public contracts. Component results never assign a run's acceptance status."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol
import hashlib
import json


CONTRACT = "mpv-component/1"
POLICY = "mpv-paper/2"


class ContractError(ValueError):
    pass


class Interrupted(RuntimeError):
    pass


class DependencyUnavailable(ContractError):
    pass


class ProcessFailure(ContractError):
    pass


class RevisionRequired(ContractError):
    def __init__(self, category, message, *, details=None):
        super().__init__(message)
        self.category = category
        self.details = details or {}


class MergeConflict(RevisionRequired):
    """A branch needs a new candidate on the current integration baseline."""


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ContractError(message)


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def digest_without(record, field):
    """Hash exactly the other fields, leaving the original evidence intact."""
    return digest({key: value for key, value in record.items() if key != field})


def manifest_hashes(inputs):
    return {key: item["manifest"]["sha256"] for key, item in inputs.items()}


def receipt_pointer(record):
    """A particular published attempt, bound to its complete manifest."""
    return {"attempt": record["attempt"], "manifest_sha256": record["manifest"]["sha256"]}


def index_by_id(rows):
    """Lookup only, last entry wins. Keep policy.unique at validation boundaries."""
    return {row["id"]: row for row in rows}


def parse_json(text: str) -> Any:
    def pairs(values):
        result = {}
        for key, value in values:
            require(key not in result, f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ContractError(f"Invalid number: {value}")))


def load_json(path: Path) -> Any:
    packed_type = path.parent.name == "lean-bodies" and path.name.endswith(".json.gz")
    if path.name == "lean-catalogue.json.gz" or packed_type:
        import gzip
        with gzip.open(path, "rb") as stream:
            raw = stream.read()
        if packed_type:
            require(raw.endswith(b"\n") and hashlib.sha256(raw[:-1]).hexdigest() == path.name[:-8],
                    "The expanded Lean type does not match its content address.")
        text = raw.decode("utf-8")
        del raw
    else:
        text = path.read_text(encoding="utf-8")
    return parse_json(text)


def write_json(path: Path, value: Any) -> None:
    import os
    import uuid
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_bytes(canonical(value) + b"\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class ComponentInfo:
    id: str
    version: str
    capabilities: tuple[str, ...]
    contract: str = CONTRACT
    synthetic: bool = False


@dataclass(frozen=True)
class Task:
    id: str
    component: str
    stage: int
    dependencies: tuple[str, ...] = ()
    role: str | None = None
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def capability(self):
        return self.options.get("capability", "agent" if self.role else self.component)

    def json(self) -> dict:
        return asdict(self)


@dataclass
class Result:
    data: dict[str, Any]
    outcome: str = "complete"
    session_id: str | None = None
    usage: dict[str, int | None] = field(default_factory=dict)
    synthetic: bool = False
    message: str = ""
    rework_category: str | None = None
    retry_self: bool = False
    origin: dict[str, Any] | None = None
    continuation: dict[str, Any] | None = None
    reused_items: list[dict[str, Any]] = field(default_factory=list)
    additional_sessions: list[str] = field(default_factory=list)
    # Earlier contributors are neither new workers nor token observations.
    prior_producers: list[str] = field(default_factory=list)

    def validate(self) -> None:
        require(self.outcome in {"complete", "needs_revision", "blocked"}, "Invalid component outcome.")
        require(isinstance(self.data, dict), "Component data must be an object.")
        require(isinstance(self.message, str), "Component message must be text.")
        require(type(self.synthetic) is bool, "Synthetic flag must be boolean.")
        require(self.origin is None or isinstance(self.origin, dict), "Invalid inherited evidence provenance.")
        require(self.continuation is None or isinstance(self.continuation, dict), "Invalid author continuation.")
        require(isinstance(self.reused_items, list), "Invalid per-item evidence provenance.")
        require(isinstance(self.prior_producers, list)
                and all(isinstance(s, str) and s.strip() for s in self.prior_producers)
                and len(set(self.prior_producers)) == len(self.prior_producers),
                "Invalid prior producer lineage.")
        require(self.rework_category in {None, "inventory", "statement", "proof", "citation", "literature",
                                         "backtranslation"}, "Invalid rework category.")
        require(self.rework_category is None or self.outcome == "needs_revision", "Only a revision request can select rework.")
        require(type(self.retry_self) is bool and (not self.retry_self or self.outcome == "needs_revision"), "Invalid controller retry.")
        if self.session_id is not None:
            require(isinstance(self.session_id, str) and bool(self.session_id.strip()), "Empty session ID.")
        require(isinstance(self.additional_sessions, list)
                and all(isinstance(item, str) and item.strip() and item != self.session_id for item in self.additional_sessions)
                and len(set(self.additional_sessions)) == len(self.additional_sessions)
                and (not self.additional_sessions or self.session_id and not self.continuation and not self.origin),
                "Invalid identities for parallel worker sessions.")
        for key, value in self.usage.items():
            require(isinstance(key, str) and (value is None or type(value) is int and value >= 0),
                    "Usage must contain nonnegative observed counters or null.")
        canonical(asdict(self))


@dataclass
class Context:
    run: Path
    work: Path
    attempt: str
    config: dict
    inputs: dict[str, dict]
    cancelled: Callable[[], bool]
    emit: Callable[[str, dict], None]
    audit_workspace: str | None = None
    written_history: dict = field(default_factory=dict)


class Component(Protocol):
    info: ComponentInfo

    def execute(self, task: Task, context: Context) -> Result: ...
