from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, TypeVar, Union

from .AADL_Objects import (
    Binding,
    Bus,
    Component,
    Connection,
    DAL,
    Device,
    DeviceType,
    Port,
    PortDirection,
    Process,
    Processor,
    SchedulingProtocol,
    System,
)
from .AGREE_Annex import AgreeContract, ClauseKind, ContractClause, Expression

T = TypeVar("T")

_IDENT_INVALID_RE = re.compile(r"[^A-Za-z0-9_]")
_IGNORED_ID_WORDS = {"result", "status", "agree", "proof", "verification", "summary"}


def _sanitize_ident(raw: str) -> str:
    """Convert an arbitrary label into a deterministic AADL-safe identifier."""
    cleaned = _IDENT_INVALID_RE.sub("_", raw.strip())
    if not cleaned:
        raise ValueError(f"Cannot derive a valid AADL identifier from '{raw}'.")
    if cleaned[0].isdigit():
        cleaned = f"id_{cleaned}"
    return cleaned


def _format_scalar(value: Any) -> Tuple[str, str]:
    """Return (agree_type, agree_literal) for a constant value."""
    # Check bool before int because bool is a subclass of int in Python.
    if isinstance(value, bool):
        return "bool", "true" if value else "false"
    if isinstance(value, int):
        return "int", str(value)
    if isinstance(value, float):
        normalized = 0.0 if value == 0.0 else value
        text = repr(normalized)
        if "." not in text and "e" not in text and "E" not in text:
            text = f"{text}.0"
        return "real", text
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        return "string", f'"{escaped}"'
    raise TypeError(f"Unsupported AGREE constant type: {type(value).__name__} ({value!r}).")


def _escape_agree_string(text: str) -> str:
    """Escape a human-readable clause description for an AGREE string literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ").strip()


def _render_expression(expr: Expression) -> str:
    """Deterministically render a raw AGREE string or structured IR predicate dict."""
    if isinstance(expr, str):
        return " ".join(expr.strip().split())

    if "op" in expr and "args" in expr and isinstance(expr["args"], list):
        op = str(expr["op"]).strip()
        rendered_args = [_render_expression(arg) if isinstance(arg, (str, dict)) else _format_scalar(arg)[1] for arg in expr["args"]]
        if op.lower() == "not" and len(rendered_args) == 1:
            return f"(not {rendered_args[0]})"
        if op.lower() == "abs" and len(rendered_args) == 1:
            return f"abs({rendered_args[0]})"
        if op.lower() == "if" and len(rendered_args) == 3:
            return f"(if {rendered_args[0]} then {rendered_args[1]} else {rendered_args[2]})"
        return "(" + f" {op} ".join(rendered_args) + ")"

    if "var" in expr:
        return str(expr["var"]).strip()

    # Fallback: deterministic canonical representation for unrecognized AST dicts.
    return json.dumps(expr, sort_keys=True, separators=(",", ":"))


_TIME_UNITS_PER_MS = (("ms", 1), ("us", 10**3), ("ns", 10**6), ("ps", 10**9))

# Common shorthand -> classifier in the OSATE Base_Types package.
_BASE_TYPE_ALIASES = {
    "bool": "Boolean", "boolean": "Boolean",
    "int": "Integer", "integer": "Integer",
    "float": "Float", "real": "Float", "double": "Float_64",
    "float32": "Float_32", "float_32": "Float_32",
    "float64": "Float_64", "float_64": "Float_64",
    **{f"int{n}": f"Integer_{n}" for n in (8, 16, 32, 64)},
    **{f"integer_{n}": f"Integer_{n}" for n in (8, 16, 32, 64)},
    **{f"uint{n}": f"Unsigned_{n}" for n in (8, 16, 32, 64)},
    **{f"unsigned_{n}": f"Unsigned_{n}" for n in (8, 16, 32, 64)},
}


def _format_time(value_ms: float) -> str:
    """Render milliseconds as an AADL Time, which only accepts whole numbers of a unit."""
    exact = Decimal(str(value_ms))
    for unit, per_ms in _TIME_UNITS_PER_MS:
        scaled = exact * per_ms
        if scaled == scaled.to_integral_value():
            return f"{int(scaled)} {unit}"
    raise ValueError(f"Time {value_ms} ms is finer than AADL's 1 ps resolution.")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# 1. Archetype Templates (Factory / Builder Layer)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TimingSpec:
    """Timing bounds for a periodic schedulable software unit."""
    period_ms: float
    deadline_ms: float
    wcet_ms: float

    def __post_init__(self) -> None:
        if not (0 < self.wcet_ms <= self.deadline_ms <= self.period_ms):
            raise ValueError(
                f"Invalid TimingSpec: expected 0 < wcet ({self.wcet_ms}) "
                f"<= deadline ({self.deadline_ms}) <= period ({self.period_ms})."
            )


@dataclass(frozen=True)
class FeedSpec:
    """Input feed descriptor used to stamp out redundant channels."""
    name: str
    data_type: str
    bound_min: Optional[float] = None
    bound_max: Optional[float] = None

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("FeedSpec.name cannot be empty.")
        if not self.data_type or not self.data_type.strip():
            raise ValueError("FeedSpec.data_type cannot be empty.")
        if (
            self.bound_min is not None
            and self.bound_max is not None
            and self.bound_min > self.bound_max
        ):
            raise ValueError(
                f"FeedSpec '{self.name}': bound_min ({self.bound_min}) "
                f"cannot exceed bound_max ({self.bound_max})."
            )


@dataclass
class ArchetypeBundle:
    """Pre-wired AADL subcomponents, connections, bindings, and contracts."""
    archetype_name: str
    instance_name: str
    components: List[Component]
    connections: List[Connection]
    bindings: List[Binding]
    contracts: List[AgreeContract]
    exposed_ports: Dict[str, Port] = field(default_factory=dict)

    def apply_to(self, system: System) -> System:
        """Attach stamped-out objects into a parent System while checking name collisions."""
        existing_comp_names = {c.name for c in system.subcomponents}
        for comp in self.components:
            if comp.name in existing_comp_names:
                raise ValueError(
                    f"Component name collision in System '{system.name}': '{comp.name}'."
                )
            system.subcomponents.append(comp)
            existing_comp_names.add(comp.name)

        existing_conn_names = {c.name for c in system.connections}
        for conn in self.connections:
            if conn.name in existing_conn_names:
                raise ValueError(
                    f"Connection name collision in System '{system.name}': '{conn.name}'."
                )
            system.connections.append(conn)
            existing_conn_names.add(conn.name)

        system.bindings.extend(self.bindings)
        return system


class ArchetypeTemplate(ABC):
    """Abstract base class for reusable, pre-verified avionics pattern builders."""

    def __init__(
        self,
        name: str,
        traces_to: Optional[List[str]] = None,
        id_prefix: Optional[str] = None,
    ) -> None:
        if not name or not name.strip():
            raise ValueError("Archetype name cannot be empty.")
        self.name = name.strip()
        raw_prefix = id_prefix if (id_prefix and id_prefix.strip()) else self.name
        self.id_prefix = _sanitize_ident(raw_prefix).upper()
        self.traces_to: List[str] = list(traces_to) if traces_to else []

    @property
    @abstractmethod
    def archetype_name(self) -> str:
        """Return the canonical archetype identifier."""

    @abstractmethod
    def build(self) -> ArchetypeBundle:
        """Construct pre-wired Component, Connection, Binding, and AgreeContract objects."""


class SimplexArchetype(ArchetypeTemplate):
    """
    Stamps out a Simplex control pattern:
      - Unverified advanced controller (bound to non-actuator coprocessor)
      - Verified safety controller (bound to actuator-owning processor)
      - Verified gatekeeper switching to the safety controller on envelope violation
    """

    def __init__(
        self,
        name: str,
        state_type: str,
        command_type: str,
        envelope_bounds: Dict[str, Tuple[float, float]],
        command_delta_max: float,
        timing: TimingSpec,
        safety_processor: Processor,
        advanced_processor: Processor,
        safety_dal: DAL = DAL.A,
        advanced_dal: DAL = DAL.D,
        advanced_timing: Optional[TimingSpec] = None,
        enforce_hw_isolation: bool = True,
        traces_to: Optional[List[str]] = None,
        id_prefix: Optional[str] = None,
    ) -> None:
        super().__init__(name, traces_to=traces_to, id_prefix=id_prefix)
        if not envelope_bounds:
            raise ValueError("SimplexArchetype requires at least one envelope bound.")
        for signal, (low, high) in envelope_bounds.items():
            if low > high:
                raise ValueError(
                    f"Envelope bound '{signal}': min ({low}) cannot exceed max ({high})."
                )
        if command_delta_max <= 0:
            raise ValueError("command_delta_max must be > 0.")
        if safety_dal < advanced_dal:
            raise ValueError(
                f"Simplex safety_dal ({safety_dal.name}) must be at least as strict as "
                f"advanced_dal ({advanced_dal.name})."
            )
        if enforce_hw_isolation:
            if not safety_processor.owns_actuators:
                raise ValueError(
                    f"Safety processor '{safety_processor.name}' must have owns_actuators=True."
                )
            if advanced_processor.owns_actuators:
                raise ValueError(
                    f"Advanced processor '{advanced_processor.name}' cannot own actuators."
                )

        self.state_type = state_type
        self.command_type = command_type
        self.envelope_bounds = dict(envelope_bounds)
        self.command_delta_max = float(command_delta_max)
        self.timing = timing
        self.advanced_timing = advanced_timing or timing
        self.safety_processor = safety_processor
        self.advanced_processor = advanced_processor
        self.safety_dal = safety_dal
        self.advanced_dal = advanced_dal

    @property
    def archetype_name(self) -> str:
        return "Simplex"

    def build(self) -> ArchetypeBundle:
        adv_name = f"{self.name}_AdvCtrl"
        safe_name = f"{self.name}_SafeCtrl"
        gk_name = f"{self.name}_Gatekeeper"

        # Ports
        adv_state_in = Port("state_in", PortDirection.IN, self.state_type)
        adv_cmd_out = Port("adv_cmd_out", PortDirection.OUT, self.command_type)

        safe_state_in = Port("state_in", PortDirection.IN, self.state_type)
        safe_cmd_out = Port("safe_cmd_out", PortDirection.OUT, self.command_type)

        gk_state_in = Port("state_in", PortDirection.IN, self.state_type)
        gk_adv_in = Port("adv_cmd_in", PortDirection.IN, self.command_type)
        gk_safe_in = Port("safe_cmd_in", PortDirection.IN, self.command_type)
        gk_cmd_out = Port("cmd_out", PortDirection.OUT, self.command_type)

        # Constants sorted deterministically
        constants: Dict[str, Any] = {
            "COMMAND_DELTA_MAX": self.command_delta_max,
            "DEADLINE_MS": float(self.timing.deadline_ms),
        }
        in_envelope_terms: List[str] = []
        for signal, (low, high) in sorted(self.envelope_bounds.items()):
            sig_key = _sanitize_ident(signal).upper()
            min_const = f"{sig_key}_MIN"
            max_const = f"{sig_key}_MAX"
            constants[min_const] = float(low)
            constants[max_const] = float(high)
            in_envelope_terms.append(
                f"(state_in.{_sanitize_ident(signal)} >= {min_const} and "
                f"state_in.{_sanitize_ident(signal)} <= {max_const})"
            )
        in_envelope_expr = " and ".join(in_envelope_terms)

        # Contracts
        adv_contract = AgreeContract(
            owner_id=adv_name,
            constants=dict(constants),
            assumptions=[
                ContractClause(
                    clause_id=f"A-{self.id_prefix}-ADV-01",
                    kind=ClauseKind.ASSUME,
                    description="State input is provided each period to the advanced controller.",
                    expression="true",
                    traces_to=list(self.traces_to),
                )
            ],
        )

        safe_contract = AgreeContract(
            owner_id=safe_name,
            constants=dict(constants),
            assumptions=[
                ContractClause(
                    clause_id=f"A-{self.id_prefix}-SAFE-01",
                    kind=ClauseKind.ASSUME,
                    description="Certified safety controller receives valid state feed.",
                    expression=in_envelope_expr,
                    traces_to=list(self.traces_to),
                )
            ],
            guarantees=[
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-SAFE-01",
                    kind=ClauseKind.GUARANTEE,
                    description="Safety controller output remains within safe command delta.",
                    expression="abs(safe_cmd_out) <= COMMAND_DELTA_MAX",
                    traces_to=list(self.traces_to),
                )
            ],
        )

        gk_contract = AgreeContract(
            owner_id=gk_name,
            constants=dict(constants),
            assumptions=[
                ContractClause(
                    clause_id=f"A-{self.id_prefix}-GK-01",
                    kind=ClauseKind.ASSUME,
                    description="Backup safety command stays within safe command delta.",
                    expression="abs(safe_cmd_in) <= COMMAND_DELTA_MAX",
                    traces_to=list(self.traces_to),
                )
            ],
            guarantees=[
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-GK-01",
                    kind=ClauseKind.GUARANTEE,
                    description="Switch to safe command when state leaves safety envelope.",
                    expression=f"(not ({in_envelope_expr})) => (cmd_out = safe_cmd_in)",
                    traces_to=list(self.traces_to),
                ),
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-GK-02",
                    kind=ClauseKind.GUARANTEE,
                    description="Reject advanced command exceeding max command delta.",
                    expression="(abs(adv_cmd_in) > COMMAND_DELTA_MAX) => (cmd_out = safe_cmd_in)",
                    traces_to=list(self.traces_to),
                ),
            ],
            lemmas=[
                ContractClause(
                    clause_id=f"L-{self.id_prefix}-GK-01",
                    kind=ClauseKind.LEMMA,
                    description="Gatekeeper output always satisfies maximum command delta.",
                    expression="abs(cmd_out) <= COMMAND_DELTA_MAX",
                    traces_to=list(self.traces_to),
                )
            ],
        )

        # Processes
        adv_proc = Process(
            name=adv_name,
            dal_level=self.advanced_dal,
            is_verified=False,
            period_ms=self.advanced_timing.period_ms,
            deadline_ms=self.advanced_timing.deadline_ms,
            wcet_ms=self.advanced_timing.wcet_ms,
            bound_processor=self.advanced_processor,
            ports=[adv_state_in, adv_cmd_out],
            contracts=[adv_contract],
        )
        safe_proc = Process(
            name=safe_name,
            dal_level=self.safety_dal,
            is_verified=True,
            period_ms=self.timing.period_ms,
            deadline_ms=self.timing.deadline_ms,
            wcet_ms=self.timing.wcet_ms,
            bound_processor=self.safety_processor,
            ports=[safe_state_in, safe_cmd_out],
            contracts=[safe_contract],
        )
        gk_proc = Process(
            name=gk_name,
            dal_level=self.safety_dal,
            is_verified=True,
            period_ms=self.timing.period_ms,
            deadline_ms=self.timing.deadline_ms,
            wcet_ms=self.timing.wcet_ms,
            bound_processor=self.safety_processor,
            ports=[gk_state_in, gk_adv_in, gk_safe_in, gk_cmd_out],
            contracts=[gk_contract],
        )

        connections = [
            Connection(f"{self.name}_adv_to_gk", adv_cmd_out, gk_adv_in),
            Connection(f"{self.name}_safe_to_gk", safe_cmd_out, gk_safe_in),
        ]
        bindings = [
            Binding(adv_proc, self.advanced_processor),
            Binding(safe_proc, self.safety_processor),
            Binding(gk_proc, self.safety_processor),
        ]

        return ArchetypeBundle(
            archetype_name=self.archetype_name,
            instance_name=self.name,
            components=[adv_proc, safe_proc, gk_proc],
            connections=connections,
            bindings=bindings,
            contracts=[adv_contract, safe_contract, gk_contract],
            exposed_ports={
                "adv_state_in": adv_state_in,
                "safe_state_in": safe_state_in,
                "gk_state_in": gk_state_in,
                "cmd_out": gk_cmd_out,
            },
        )


class ComMonArchetype(ArchetypeTemplate):
    """
    Stamps out a Command-Monitor (COM-MON) pair:
      - Command channel computes control outputs
      - Independent monitor channel checks bounds/disagreement and forces safe output on fault
    """

    def __init__(
        self,
        name: str,
        state_type: str,
        command_type: str,
        max_abs_cmd: float,
        max_disagreement: float,
        command_timing: TimingSpec,
        monitor_timing: TimingSpec,
        command_processor: Processor,
        monitor_processor: Processor,
        dal_level: DAL = DAL.A,
        require_independent_processors: bool = True,
        traces_to: Optional[List[str]] = None,
        id_prefix: Optional[str] = None,
    ) -> None:
        super().__init__(name, traces_to=traces_to, id_prefix=id_prefix)
        if max_abs_cmd <= 0:
            raise ValueError("max_abs_cmd must be > 0.")
        if max_disagreement < 0:
            raise ValueError("max_disagreement must be >= 0.")
        if require_independent_processors and command_processor.name == monitor_processor.name:
            raise ValueError(
                f"COM-MON '{name}' requires distinct processors for command and monitor channels."
            )

        self.state_type = state_type
        self.command_type = command_type
        self.max_abs_cmd = float(max_abs_cmd)
        self.max_disagreement = float(max_disagreement)
        self.command_timing = command_timing
        self.monitor_timing = monitor_timing
        self.command_processor = command_processor
        self.monitor_processor = monitor_processor
        self.dal_level = dal_level

    @property
    def archetype_name(self) -> str:
        return "COM-MON"

    def build(self) -> ArchetypeBundle:
        com_name = f"{self.name}_Command"
        mon_name = f"{self.name}_Monitor"

        com_state_in = Port("state_in", PortDirection.IN, self.state_type)
        com_cmd_out = Port("cmd_out", PortDirection.OUT, self.command_type)

        mon_state_in = Port("state_in", PortDirection.IN, self.state_type)
        mon_cmd_in = Port("cmd_in", PortDirection.IN, self.command_type)
        mon_ref_in = Port("ref_cmd_in", PortDirection.IN, self.command_type)
        mon_cmd_out = Port("cmd_out", PortDirection.OUT, self.command_type)
        mon_fault_out = Port("fault_flag_out", PortDirection.OUT, "Base_Types::Boolean")

        constants: Dict[str, Any] = {
            "MAX_ABS_CMD": self.max_abs_cmd,
            "MAX_DISAGREEMENT": self.max_disagreement,
        }

        com_contract = AgreeContract(
            owner_id=com_name,
            constants=dict(constants),
            guarantees=[
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-COM-01",
                    kind=ClauseKind.GUARANTEE,
                    description="Command channel output magnitude stays within MAX_ABS_CMD.",
                    expression="abs(cmd_out) <= MAX_ABS_CMD",
                    traces_to=list(self.traces_to),
                )
            ],
        )

        mon_contract = AgreeContract(
            owner_id=mon_name,
            constants=dict(constants),
            assumptions=[
                ContractClause(
                    clause_id=f"A-{self.id_prefix}-MON-01",
                    kind=ClauseKind.ASSUME,
                    description="Independent reference command stays within MAX_ABS_CMD.",
                    expression="abs(ref_cmd_in) <= MAX_ABS_CMD",
                    traces_to=list(self.traces_to),
                )
            ],
            guarantees=[
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-MON-01",
                    kind=ClauseKind.GUARANTEE,
                    description="Assert fault when command disagrees with reference or exceeds bound.",
                    expression=(
                        "(abs(cmd_in - ref_cmd_in) > MAX_DISAGREEMENT or "
                        "abs(cmd_in) > MAX_ABS_CMD) => fault_flag_out"
                    ),
                    traces_to=list(self.traces_to),
                ),
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-MON-02",
                    kind=ClauseKind.GUARANTEE,
                    description="Pass zero safe command whenever fault flag is asserted.",
                    expression="fault_flag_out => (cmd_out = 0.0)",
                    traces_to=list(self.traces_to),
                ),
            ],
            lemmas=[
                ContractClause(
                    clause_id=f"L-{self.id_prefix}-MON-01",
                    kind=ClauseKind.LEMMA,
                    description="Monitored output magnitude never exceeds MAX_ABS_CMD.",
                    expression="abs(cmd_out) <= MAX_ABS_CMD",
                    traces_to=list(self.traces_to),
                )
            ],
        )

        com_proc = Process(
            name=com_name,
            dal_level=self.dal_level,
            is_verified=True,
            period_ms=self.command_timing.period_ms,
            deadline_ms=self.command_timing.deadline_ms,
            wcet_ms=self.command_timing.wcet_ms,
            bound_processor=self.command_processor,
            ports=[com_state_in, com_cmd_out],
            contracts=[com_contract],
        )
        mon_proc = Process(
            name=mon_name,
            dal_level=self.dal_level,
            is_verified=True,
            period_ms=self.monitor_timing.period_ms,
            deadline_ms=self.monitor_timing.deadline_ms,
            wcet_ms=self.monitor_timing.wcet_ms,
            bound_processor=self.monitor_processor,
            ports=[mon_state_in, mon_cmd_in, mon_ref_in, mon_cmd_out, mon_fault_out],
            contracts=[mon_contract],
        )

        connections = [Connection(f"{self.name}_com_to_mon", com_cmd_out, mon_cmd_in)]
        bindings = [
            Binding(com_proc, self.command_processor),
            Binding(mon_proc, self.monitor_processor),
        ]

        return ArchetypeBundle(
            archetype_name=self.archetype_name,
            instance_name=self.name,
            components=[com_proc, mon_proc],
            connections=connections,
            bindings=bindings,
            contracts=[com_contract, mon_contract],
            exposed_ports={
                "com_state_in": com_state_in,
                "mon_state_in": mon_state_in,
                "mon_ref_in": mon_ref_in,
                "cmd_out": mon_cmd_out,
                "fault_flag_out": mon_fault_out,
            },
        )


class TmrVoterArchetype(ArchetypeTemplate):
    """
    Stamps out a Triple Modular Redundancy (TMR) pattern:
      - Three redundant input processing channels
      - A verified median/consensus voter that masks single-channel faults
    """

    def __init__(
        self,
        name: str,
        feeds: List[FeedSpec],
        output_type: str,
        max_skew: float,
        channel_timing: TimingSpec,
        voter_timing: TimingSpec,
        channel_processors: List[Processor],
        voter_processor: Processor,
        dal_level: DAL = DAL.A,
        require_distinct_processors: bool = True,
        traces_to: Optional[List[str]] = None,
        id_prefix: Optional[str] = None,
    ) -> None:
        super().__init__(name, traces_to=traces_to, id_prefix=id_prefix)
        if len(feeds) != 3:
            raise ValueError(f"TMR '{name}' requires exactly 3 feeds (got {len(feeds)}).")
        if len(channel_processors) != 3:
            raise ValueError(
                f"TMR '{name}' requires exactly 3 channel processors "
                f"(got {len(channel_processors)})."
            )
        if require_distinct_processors and len({p.name for p in channel_processors}) < 3:
            raise ValueError(
                f"TMR '{name}' requires 3 distinct channel processors to avoid common-mode faults."
            )
        if max_skew < 0:
            raise ValueError("max_skew must be >= 0.")

        self.feeds = list(feeds)
        self.output_type = output_type
        self.max_skew = float(max_skew)
        self.channel_timing = channel_timing
        self.voter_timing = voter_timing
        self.channel_processors = list(channel_processors)
        self.voter_processor = voter_processor
        self.dal_level = dal_level

    @property
    def archetype_name(self) -> str:
        return "TMR-Voter"

    def build(self) -> ArchetypeBundle:
        voter_name = f"{self.name}_Voter"
        components: List[Component] = []
        connections: List[Connection] = []
        bindings: List[Binding] = []
        contracts: List[AgreeContract] = []
        exposed_ports: Dict[str, Port] = {}

        voter_in_ports: List[Port] = []

        for idx, (feed, proc) in enumerate(zip(self.feeds, self.channel_processors), start=1):
            ch_name = f"{self.name}_Ch{idx}_{_sanitize_ident(feed.name)}"
            raw_in = Port("raw_in", PortDirection.IN, feed.data_type)
            sample_out = Port("sample_out", PortDirection.OUT, self.output_type)
            voter_in = Port(f"ch{idx}_in", PortDirection.IN, self.output_type)
            voter_in_ports.append(voter_in)

            ch_constants: Dict[str, Any] = {}
            ch_guarantees: List[ContractClause] = []
            if feed.bound_min is not None and feed.bound_max is not None:
                ch_constants["SAMPLE_MIN"] = float(feed.bound_min)
                ch_constants["SAMPLE_MAX"] = float(feed.bound_max)
                ch_guarantees.append(
                    ContractClause(
                        clause_id=f"G-{self.id_prefix}-CH{idx}-01",
                        kind=ClauseKind.GUARANTEE,
                        description=f"Channel {idx} ({feed.name}) sample stays within physical range.",
                        expression="(sample_out >= SAMPLE_MIN and sample_out <= SAMPLE_MAX)",
                        traces_to=list(self.traces_to),
                    )
                )
            else:
                ch_guarantees.append(
                    ContractClause(
                        clause_id=f"G-{self.id_prefix}-CH{idx}-01",
                        kind=ClauseKind.GUARANTEE,
                        description=f"Channel {idx} ({feed.name}) publishes valid converted sample.",
                        expression="true",
                        traces_to=list(self.traces_to),
                    )
                )

            ch_contract = AgreeContract(
                owner_id=ch_name,
                constants=ch_constants,
                guarantees=ch_guarantees,
            )
            ch_proc = Process(
                name=ch_name,
                dal_level=self.dal_level,
                is_verified=True,
                period_ms=self.channel_timing.period_ms,
                deadline_ms=self.channel_timing.deadline_ms,
                wcet_ms=self.channel_timing.wcet_ms,
                bound_processor=proc,
                ports=[raw_in, sample_out],
                contracts=[ch_contract],
            )
            components.append(ch_proc)
            contracts.append(ch_contract)
            connections.append(Connection(f"{self.name}_ch{idx}_to_voter", sample_out, voter_in))
            bindings.append(Binding(ch_proc, proc))
            exposed_ports[f"ch{idx}_raw_in"] = raw_in

        voted_out = Port("voted_out", PortDirection.OUT, self.output_type)
        disagree_out = Port("disagreement_fault_out", PortDirection.OUT, "Base_Types::Boolean")
        voter_ports = [*voter_in_ports, voted_out, disagree_out]

        voter_contract = AgreeContract(
            owner_id=voter_name,
            constants={"MAX_SKEW": self.max_skew},
            assumptions=[
                ContractClause(
                    clause_id=f"A-{self.id_prefix}-VOTER-01",
                    kind=ClauseKind.ASSUME,
                    description="At least two of three redundant channels agree within MAX_SKEW.",
                    expression=(
                        "(abs(ch1_in - ch2_in) <= MAX_SKEW) or "
                        "(abs(ch1_in - ch3_in) <= MAX_SKEW) or "
                        "(abs(ch2_in - ch3_in) <= MAX_SKEW)"
                    ),
                    traces_to=list(self.traces_to),
                )
            ],
            guarantees=[
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-VOTER-01",
                    kind=ClauseKind.GUARANTEE,
                    description="Voted output lies between the minimum and maximum agreeing inputs.",
                    expression=(
                        "(voted_out = ch1_in or voted_out = ch2_in or voted_out = ch3_in)"
                    ),
                    traces_to=list(self.traces_to),
                ),
                ContractClause(
                    clause_id=f"G-{self.id_prefix}-VOTER-02",
                    kind=ClauseKind.GUARANTEE,
                    description="Assert disagreement fault when any channel diverges past MAX_SKEW.",
                    expression=(
                        "(abs(ch1_in - ch2_in) > MAX_SKEW or "
                        "abs(ch1_in - ch3_in) > MAX_SKEW or "
                        "abs(ch2_in - ch3_in) > MAX_SKEW) => disagreement_fault_out"
                    ),
                    traces_to=list(self.traces_to),
                ),
            ],
            lemmas=[
                ContractClause(
                    clause_id=f"L-{self.id_prefix}-VOTER-01",
                    kind=ClauseKind.LEMMA,
                    description="Single-channel outlier is masked by consensus voting.",
                    expression=(
                        "((abs(ch1_in - ch2_in) <= MAX_SKEW) and "
                        "(abs(ch1_in - ch3_in) > MAX_SKEW)) => "
                        "(abs(voted_out - ch1_in) <= MAX_SKEW)"
                    ),
                    traces_to=list(self.traces_to),
                )
            ],
        )

        voter_proc = Process(
            name=voter_name,
            dal_level=self.dal_level,
            is_verified=True,
            period_ms=self.voter_timing.period_ms,
            deadline_ms=self.voter_timing.deadline_ms,
            wcet_ms=self.voter_timing.wcet_ms,
            bound_processor=self.voter_processor,
            ports=voter_ports,
            contracts=[voter_contract],
        )

        components.append(voter_proc)
        contracts.append(voter_contract)
        bindings.append(Binding(voter_proc, self.voter_processor))
        exposed_ports["voted_out"] = voted_out
        exposed_ports["disagreement_fault_out"] = disagree_out

        return ArchetypeBundle(
            archetype_name=self.archetype_name,
            instance_name=self.name,
            components=components,
            connections=connections,
            bindings=bindings,
            contracts=contracts,
            exposed_ports=exposed_ports,
        )


# ---------------------------------------------------------------------------
# 2. Deterministic AADL Emitter
# ---------------------------------------------------------------------------

class AadlEmitter:
    """
    Traverses a System graph and renders deterministic AADL v2 text
    with embedded `annex agree {** ... **};` blocks.
    """

    _COMPONENT_RANK = {
        Processor: 0,
        Bus: 1,
        Device: 2,
        Process: 3,
        System: 4,
    }

    def __init__(self, emit_custom_properties: bool = False) -> None:
        self.emit_custom_properties = emit_custom_properties

    def emit(self, system: System) -> str:
        """Render a self-contained deterministic .aadl package for the root System."""
        pkg_name = f"{_sanitize_ident(system.name)}_Pkg"
        port_owner_map = self._index_ports(system)
        self._check_case_insensitive_collisions(system)

        self._data_types, imports = self._resolve_data_types(system)
        lines: List[str] = [
            f"-- Deterministic AADL model generated for {system.name}",
            f"package {pkg_name}",
            "public",
            f"  with {', '.join(imports)};",
            "",
        ]
        self._emit_library(system, lines)

        # Emit declarations for all non-root components in canonical order.
        emitted_ids: Set[int] = set()
        self._collect_and_emit_subcomponents(system, lines, emitted_ids, port_owner_map)

        # Emit root system type + implementation.
        self._emit_system(system, lines, port_owner_map)

        lines.extend([f"end {pkg_name};", ""])
        return "\n".join(lines)

    @staticmethod
    def _walk(root: Component) -> List[Component]:
        """Return the root and every nested component once, in declaration order."""
        found: List[Component] = []
        visited: Set[int] = set()

        def visit(comp: Component) -> None:
            if id(comp) in visited:
                return
            visited.add(id(comp))
            found.append(comp)
            if isinstance(comp, System):
                for sub in comp.subcomponents:
                    visit(sub)

        visit(root)
        return found

    def _resolve_data_types(self, system: System) -> Tuple[Dict[str, str], List[str]]:
        """
        Map each port data type to a classifier that resolves in the emitted package.
        Unqualified names that are not base types are declared locally by _emit_library:
        as a record when contracts read fields of the port, otherwise as a real number.
        """
        self._record_fields: Dict[str, Set[str]] = {}
        names: Set[str] = set()
        for comp in self._walk(system):
            text = " ".join(
                _render_expression(c.expression) for k in comp.contracts for c in k.all_clauses
            )
            for port in comp.ports:
                names.add(port.data_type)
                pattern = rf"(?<![\w.]){re.escape(_sanitize_ident(port.name))}\.([A-Za-z]\w*)"
                fields = set(re.findall(pattern, text))
                if fields:
                    self._record_fields.setdefault(port.data_type, set()).update(fields)
            if isinstance(comp, System):
                names.update(p.data_type for bus in comp.buses for p in bus.ports)

        resolved: Dict[str, str] = {}
        imports = {"Base_Types"}
        self._local_types: Dict[str, str] = {}
        for name in sorted(names):
            if "::" in name:
                resolved[name] = name
                imports.add(name.rsplit("::", 1)[0])
                continue
            base = _BASE_TYPE_ALIASES.get(name.strip().lower())
            if base is not None:
                if name in self._record_fields:
                    raise ValueError(f"Contracts read fields of '{name}', which is not a record.")
                resolved[name] = f"Base_Types::{base}"
                continue
            ident = _sanitize_ident(name)
            clash = next((n for n, i in self._local_types.items() if i.lower() == ident.lower()), None)
            if clash is not None:
                raise ValueError(f"Data types '{clash}' and '{name}' share one AADL identifier.")
            self._local_types[name] = ident
            resolved[name] = f"{ident}.impl" if name in self._record_fields else ident
        return resolved, sorted(imports)

    def _emit_library(self, system: System, lines: List[str]) -> None:
        """Declare the data types and AGREE functions that the model refers to."""
        for name, ident in sorted(self._local_types.items()):
            fields = sorted(self._record_fields.get(name, ()))
            if not fields:
                lines.extend(
                    [f"  data {ident} extends Base_Types::Float_64", f"  end {ident};", ""]
                )
                continue
            lines.extend([f"  data {ident}", f"  end {ident};", ""])
            lines.extend([f"  data implementation {ident}.impl", "    subcomponents"])
            lines.extend(f"      {f}: data Base_Types::Float_64;" for f in fields)
            lines.extend([f"  end {ident}.impl;", ""])

        uses_abs = any(
            re.search(r"(?<![\w.:])abs\s*\(", _render_expression(clause.expression))
            for comp in self._walk(system)
            for contract in comp.contracts
            for clause in contract.all_clauses
        )
        if uses_abs:
            # AGREE has no built-in abs.
            lines.extend(
                [
                    "  annex agree {**",
                    "    fun abs(x : real) : real = if x < 0.0 then -x else x;",
                    "  **};",
                    "",
                ]
            )

    def emit_files(self, system: System, output_dir: Union[str, Path]) -> List[Path]:
        """Write deterministic UTF-8 LF .aadl file(s) and return their sorted paths."""
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"{_sanitize_ident(system.name)}.aadl"
        aadl_text = self.emit(system)
        target.write_bytes(aadl_text.encode("utf-8"))
        return [target]

    def _index_ports(self, root: System) -> Dict[int, Tuple[Optional[str], str]]:
        """Map id(Port) -> (owning_component_name_or_None_for_root, sanitized_port_name)."""
        index: Dict[int, Tuple[Optional[str], str]] = {}
        visited: Set[int] = set()

        def visit(comp: Component, is_root: bool) -> None:
            if id(comp) in visited:
                return
            visited.add(id(comp))
            owner = None if is_root else _sanitize_ident(comp.name)
            for p in comp.ports:
                index[id(p)] = (owner, _sanitize_ident(p.name))
            if isinstance(comp, System):
                for bus in comp.buses:
                    b_owner = _sanitize_ident(bus.name)
                    for p in bus.ports:
                        index[id(p)] = (b_owner, _sanitize_ident(p.name))
                for sub in comp.subcomponents:
                    visit(sub, is_root=False)

        visit(root, is_root=True)
        return index

    def _check_case_insensitive_collisions(self, root: System) -> None:
        """AADL identifiers are case-insensitive; reject collisions that break traceability."""
        seen: Dict[str, str] = {}

        def check_name(raw: str) -> None:
            norm = _sanitize_ident(raw).lower()
            if norm in seen and seen[norm] != raw:
                raise ValueError(
                    f"Case-insensitive AADL identifier collision: '{seen[norm]}' vs '{raw}'."
                )
            seen[norm] = raw

        def walk(comp: Component) -> None:
            check_name(comp.name)
            if isinstance(comp, System):
                for bus in comp.buses:
                    check_name(bus.name)
                for sub in comp.subcomponents:
                    walk(sub)

        walk(root)

    def _collect_and_emit_subcomponents(
        self,
        sys_obj: System,
        lines: List[str],
        emitted_ids: Set[int],
        port_owner_map: Dict[int, Tuple[Optional[str], str]],
    ) -> None:
        for bus in sorted(sys_obj.buses, key=lambda b: b.name):
            if id(bus) not in emitted_ids:
                emitted_ids.add(id(bus))
                self._emit_bus_type(bus, lines)

        ordered_subs = sorted(
            sys_obj.subcomponents,
            key=lambda c: (self._COMPONENT_RANK.get(type(c), 99), c.name),
        )
        for sub in ordered_subs:
            if isinstance(sub, System):
                self._collect_and_emit_subcomponents(sub, lines, emitted_ids, port_owner_map)
                if id(sub) not in emitted_ids:
                    emitted_ids.add(id(sub))
                    self._emit_system(sub, lines, port_owner_map)
            elif id(sub) not in emitted_ids:
                emitted_ids.add(id(sub))
                if isinstance(sub, Processor):
                    self._emit_processor(sub, lines)
                elif isinstance(sub, Device):
                    self._emit_device(sub, lines)
                elif isinstance(sub, Process):
                    self._emit_process(sub, lines)
                else:
                    raise TypeError(f"Unsupported AADL component type: {type(sub).__name__}.")

    def _emit_ports(self, ports: List[Port], lines: List[str], indent: str = "    ") -> None:
        if not ports:
            return
        lines.append(f"{indent}features")
        for p in sorted(ports, key=lambda x: x.name):
            direction_map = {
                PortDirection.IN: "in",
                PortDirection.OUT: "out",
                PortDirection.IN_OUT: "in out",
            }
            aadl_dir = direction_map[p.direction]
            lines.append(f"{indent}  {_sanitize_ident(p.name)}: {aadl_dir} data port {self._data_types[p.data_type]};")

    def _emit_agree_annex(self, comp: Component, lines: List[str], indent: str = "    ") -> None:
        if not comp.contracts:
            return

        # Merge contracts deterministically by owner_id, sorting constants and clauses.
        constants: Dict[str, Any] = {}
        assumptions: List[ContractClause] = []
        guarantees: List[ContractClause] = []

        for contract in sorted(comp.contracts, key=lambda c: c.owner_id):
            for k, v in sorted(contract.constants.items()):
                if k in constants and constants[k] != v:
                    raise ValueError(
                        f"Component '{comp.name}' has conflicting AGREE constant '{k}'."
                    )
                constants[k] = v
            assumptions.extend(contract.assumptions)
            guarantees.extend(contract.guarantees)

        assumptions.sort(key=lambda c: c.clause_id)
        guarantees.sort(key=lambda c: c.clause_id)
        if not (constants or assumptions or guarantees):
            return

        lines.append(f"{indent}annex agree {{**")
        for const_name in sorted(constants):
            agree_type, agree_val = self._format_constant(comp, const_name, constants[const_name])
            lines.append(f"{indent}  const {const_name} : {agree_type} = {agree_val};")

        for clause in assumptions:
            self._emit_clause("assume", clause, lines, f"{indent}  ")
        for clause in guarantees:
            self._emit_clause("guarantee", clause, lines, f"{indent}  ")
        lines.append(f"{indent}**}};")

    @staticmethod
    def _format_constant(comp: Component, name: str, value: Any) -> Tuple[str, str]:
        if isinstance(value, str):
            raise TypeError(
                f"Component '{comp.name}': AGREE has no string type, so constant '{name}' "
                "cannot be emitted."
            )
        return _format_scalar(value)

    def _emit_lemmas(self, sys_obj: System, lines: List[str], indent: str = "    ") -> None:
        """
        Emit lemmas in the system implementation, the only place AGREE accepts them.
        Subcomponent lemmas are rewritten in terms of the subcomponent, so AGREE checks
        that they follow from the subcomponent guarantees.
        """
        constants: Dict[str, Tuple[str, str]] = {}
        clauses: List[ContractClause] = [k for c in sys_obj.contracts for k in c.lemmas]

        for sub in sys_obj.subcomponents:
            if isinstance(sub, System):
                continue  # Emitted in its own implementation.
            owner = _sanitize_ident(sub.name)
            ports = {_sanitize_ident(p.name) for p in sub.ports}
            for contract in sub.contracts:
                for lemma in contract.lemmas:

                    def qualify(match: "re.Match[str]") -> str:
                        word = match.group(0)
                        if word in ports:
                            return f"{owner}.{word}"
                        if word in contract.constants:
                            name = f"{owner}_{word}"
                            constants[name] = self._format_constant(
                                sub, word, contract.constants[word]
                            )
                            return name
                        return word

                    text = re.sub(
                        r"(?<![\w.:])[A-Za-z]\w*(?!\w|::)", qualify, _render_expression(lemma.expression)
                    )
                    clauses.append(
                        ContractClause(
                            lemma.clause_id, lemma.kind, lemma.description, text, lemma.traces_to
                        )
                    )

        if not clauses:
            return
        taken = {_sanitize_ident(c.name).lower() for c in (*sys_obj.subcomponents, *sys_obj.connections)}
        clash = sorted(n for n in constants if n.lower() in taken)
        if clash:
            raise ValueError(f"System '{sys_obj.name}': lemma constants clash with names: {clash}.")

        lines.append(f"{indent}annex agree {{**")
        for name in sorted(constants):
            agree_type, agree_val = constants[name]
            lines.append(f"{indent}  const {name} : {agree_type} = {agree_val};")
        for clause in sorted(clauses, key=lambda c: c.clause_id):
            self._emit_clause("lemma", clause, lines, f"{indent}  ")
        lines.append(f"{indent}**}};")

    def _emit_clause(self, keyword: str, clause: ContractClause, lines: List[str], indent: str) -> None:
        if clause.traces_to:
            traces = ", ".join(sorted(clause.traces_to))
            lines.append(f"{indent}-- traces_to: {traces}")
        desc = _escape_agree_string(f"{clause.clause_id}: {clause.description}")
        expr_text = _render_expression(clause.expression)
        lines.append(f'{indent}{keyword} "{desc}" : {expr_text};')

    def _emit_bus_type(self, bus: Bus, lines: List[str]) -> None:
        type_name = f"{_sanitize_ident(bus.name)}_Bus"
        lines.append(f"  -- bus_type: {bus.bus_type.name}")
        lines.append(f"  bus {type_name}")
        self._emit_ports(bus.ports, lines)
        lines.extend([f"  end {type_name};", ""])

    def _emit_processor(self, proc: Processor, lines: List[str]) -> None:
        type_name = f"{_sanitize_ident(proc.name)}_Proc"
        lines.append(
            f"  -- dal: {proc.dal_level.name} | is_verified: {proc.is_verified} | "
            f"clock_mhz: {proc.clock_mhz} | owns_actuators: {proc.owns_actuators}"
        )
        lines.append(f"  processor {type_name}")
        self._emit_ports(proc.ports, lines)
        lines.append("    properties")
        lines.append(f"      Scheduling_Protocol => ({proc.scheduling_protocol.name});")
        if self.emit_custom_properties:
            lines.append(f"      Custom_Props::Owns_Actuators => {'true' if proc.owns_actuators else 'false'};")
            lines.append(f"      Custom_Props::DAL => \"{proc.dal_level.name}\";")
        self._emit_agree_annex(proc, lines)
        lines.extend([f"  end {type_name};", ""])

    def _emit_device(self, dev: Device, lines: List[str]) -> None:
        type_name = f"{_sanitize_ident(dev.name)}_Dev"
        lines.append(
            f"  -- dal: {dev.dal_level.name} | is_verified: {dev.is_verified} | "
            f"device_type: {dev.device_type.name} | rate_hz: {dev.rate_hz} | trusted: {dev.trusted}"
        )
        lines.append(f"  device {type_name}")
        self._emit_ports(dev.ports, lines)
        if self.emit_custom_properties:
            lines.append("    properties")
            lines.append(f"      Custom_Props::Trusted => {'true' if dev.trusted else 'false'};")
            lines.append(f"      Custom_Props::DAL => \"{dev.dal_level.name}\";")
        self._emit_agree_annex(dev, lines)
        lines.extend([f"  end {type_name};", ""])

    def _emit_process(self, proc: Process, lines: List[str]) -> None:
        type_name = f"{_sanitize_ident(proc.name)}_Process"
        lines.append(
            f"  -- dal: {proc.dal_level.name} | is_verified: {proc.is_verified}"
        )
        lines.append(f"  process {type_name}")
        self._emit_ports(proc.ports, lines)
        if self.emit_custom_properties:
            lines.append("    properties")
            lines.append(f"      Custom_Props::DAL => \"{proc.dal_level.name}\";")
        self._emit_agree_annex(proc, lines)
        lines.extend([f"  end {type_name};", ""])

        # Execution time only applies to threads, so each process holds one periodic thread.
        thread_name = f"{_sanitize_ident(proc.name)}_Thread"
        wcet = _format_time(proc.wcet_ms)
        lines.extend(
            [
                f"  thread {thread_name}",
                "    properties",
                "      Dispatch_Protocol => Periodic;",
                f"      Period => {_format_time(proc.period_ms)};",
                f"      Deadline => {_format_time(proc.deadline_ms)};",
                f"      Compute_Execution_Time => {wcet} .. {wcet};",
                f"  end {thread_name};",
                "",
                f"  process implementation {type_name}.impl",
                "    subcomponents",
                f"      worker: thread {thread_name};",
                f"  end {type_name}.impl;",
                "",
            ]
        )

    def _emit_system(
        self,
        sys_obj: System,
        lines: List[str],
        port_owner_map: Dict[int, Tuple[Optional[str], str]],
    ) -> None:
        base_name = _sanitize_ident(sys_obj.name)
        type_name = f"{base_name}_Sys"

        lines.append(
            f"  -- dal: {sys_obj.dal_level.name} | is_verified: {sys_obj.is_verified}"
        )
        lines.append(f"  system {type_name}")
        self._emit_ports(sys_obj.ports, lines)
        self._emit_agree_annex(sys_obj, lines)
        lines.extend([f"  end {type_name};", ""])

        lines.append(f"  system implementation {type_name}.impl")
        if sys_obj.subcomponents or sys_obj.buses:
            lines.append("    subcomponents")
            for bus in sorted(sys_obj.buses, key=lambda b: b.name):
                b_id = _sanitize_ident(bus.name)
                lines.append(f"      {b_id}: bus {b_id}_Bus;")
            for sub in sorted(
                sys_obj.subcomponents,
                key=lambda c: (self._COMPONENT_RANK.get(type(c), 99), c.name),
            ):
                s_id = _sanitize_ident(sub.name)
                if isinstance(sub, Processor):
                    lines.append(f"      {s_id}: processor {s_id}_Proc;")
                elif isinstance(sub, Device):
                    lines.append(f"      {s_id}: device {s_id}_Dev;")
                elif isinstance(sub, Process):
                    lines.append(f"      {s_id}: process {s_id}_Process.impl;")
                elif isinstance(sub, System):
                    lines.append(f"      {s_id}: system {s_id}_Sys.impl;")

        if sys_obj.connections:
            lines.append("    connections")
            for conn in sorted(sys_obj.connections, key=lambda c: c.name):
                src_ref = self._resolve_port_ref(conn.name, conn.source, port_owner_map)
                dst_ref = self._resolve_port_ref(conn.name, conn.destination, port_owner_map)
                lines.append(f"      {_sanitize_ident(conn.name)}: port {src_ref} -> {dst_ref};")

        if sys_obj.bindings:
            lines.append("    properties")
            ordered_bindings = sorted(
                sys_obj.bindings,
                key=lambda b: (
                    0 if isinstance(b.source, Process) else 1,
                    b.source.name,
                    b.target.name,
                ),
            )
            for b in ordered_bindings:
                src_id = _sanitize_ident(b.source.name)
                tgt_id = _sanitize_ident(b.target.name)
                if isinstance(b.source, Process) and isinstance(b.target, Processor):
                    lines.append(
                        f"      Actual_Processor_Binding => (reference ({tgt_id})) applies to {src_id};"
                    )
                elif isinstance(b.source, Connection) and isinstance(b.target, Bus):
                    lines.append(
                        f"      Actual_Connection_Binding => (reference ({tgt_id})) applies to {src_id};"
                    )

        self._emit_lemmas(sys_obj, lines)
        lines.extend([f"  end {type_name}.impl;", ""])

    def _resolve_port_ref(
        self,
        conn_name: str,
        port: Port,
        port_owner_map: Dict[int, Tuple[Optional[str], str]],
    ) -> str:
        entry = port_owner_map.get(id(port))
        if entry is None:
            raise ValueError(
                f"Connection '{conn_name}': port '{port.name}' does not belong to any "
                "component or bus in the System graph."
            )
        owner, p_name = entry
        return f"{owner}.{p_name}" if owner else p_name


# ---------------------------------------------------------------------------
# 3. Proof Result & Hard Gate
# ---------------------------------------------------------------------------

class VerificationGateError(RuntimeError):
    """Raised when Plane 2 execution is attempted without a passing AGREE proof."""

    def __init__(self, result: CompositionalProofResult) -> None:
        self.result = result
        summary = (
            f"Plane 2 hard gate blocked execution: "
            f"failed_clauses={result.failed_clauses}, "
            f"counterexamples={len(result.counterexamples)}, "
            f"error={result.error_message!r}"
        )
        super().__init__(summary)


@dataclass
class CompositionalProofResult:
    """Hard verification gate output from OSATE/AGREE."""
    passed: bool
    proved_clauses: List[str] = field(default_factory=list)
    failed_clauses: List[str] = field(default_factory=list)
    counterexamples: List[Dict[str, Any]] = field(default_factory=list)
    artifact_hashes: Dict[str, str] = field(default_factory=dict)
    raw_output: str = ""
    raw_stderr: str = ""
    return_code: int = -1
    command: Tuple[str, ...] = ()
    expected_clauses: List[str] = field(default_factory=list)
    error_message: Optional[str] = None

    def assert_passed(self) -> None:
        """Enforce the Plane 2 hard gate; fail closed if any anomaly exists."""
        if (
            not self.passed
            or self.failed_clauses
            or self.counterexamples
            or self.return_code != 0
            or self.error_message is not None
        ):
            raise VerificationGateError(self)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize proof result for audit trails and GSN evidence packages."""
        return {
            "passed": self.passed,
            "proved_clauses": list(self.proved_clauses),
            "failed_clauses": list(self.failed_clauses),
            "counterexamples": list(self.counterexamples),
            "artifact_hashes": dict(self.artifact_hashes),
            "return_code": self.return_code,
            "command": list(self.command),
            "expected_clauses": list(self.expected_clauses),
            "error_message": self.error_message,
        }


def run_plane2_gate(result: CompositionalProofResult, plane2_action: Callable[[], T]) -> T:
    """Execute Plane 2 (Ada/SPARK) callable strictly if the AGREE proof gate passed."""
    result.assert_passed()
    return plane2_action()


# ---------------------------------------------------------------------------
# 4. Deterministic OSATE / AGREE Runner
# ---------------------------------------------------------------------------

CommandBuilder = Callable[[Path, List[Path], str], List[str]]
OutputParser = Callable[[str], Tuple[List[str], List[str], List[Dict[str, Any]]]]


def default_agree_output_parser(
    stdout: str,
) -> Tuple[List[str], List[str], List[Dict[str, Any]]]:
    """
    Parse AGREE verification results and counterexample traces.
    Supports either structured JSON output or common line-oriented text logs.
    """
    stripped = stdout.strip()
    if stripped.startswith("{"):
        try:
            payload = json.loads(stripped)
            proved = sorted(set(payload.get("proved_clauses", [])))
            failed = sorted(set(payload.get("failed_clauses", [])))
            counterexamples = list(payload.get("counterexamples", []))
            proved = [c for c in proved if c not in failed]
            return proved, failed, counterexamples
        except json.JSONDecodeError:
            pass

    pass_tokens = {"PASS", "PASSED", "PROVED", "VALID"}
    fail_tokens = {"FAIL", "FAILED", "INVALID", "FALSIFIED", "UNKNOWN", "TIMEOUT"}

    bracket_re = re.compile(
        r"^\s*\[(?P<status>PASS|PASSED|PROVED|VALID|FAIL|FAILED|INVALID|FALSIFIED|UNKNOWN|TIMEOUT)\]\s*"
        r"(?:(?:assume|guarantee|lemma)\s+)?\"?(?P<id>[A-Za-z][A-Za-z0-9_.\-]*)"
    )
    suffix_re = re.compile(
        r"^\s*(?:(?:assume|guarantee|lemma)\s+)?\"?(?P<id>[A-Za-z][A-Za-z0-9_.\-]*)"
        r"(?:\s*:[^\"\\]*)?\"?\s*[:\-]+\s*"
        r"(?P<status>PASS(?:ED)?|PROVED|VALID|FAIL(?:ED)?|INVALID|FALSIFIED|UNKNOWN|TIMEOUT)\s*$"
    )
    cex_header_re = re.compile(
        r"^\s*Counterexample(?:\s+for\s+\"?(?P<id>[A-Za-z0-9_.\-]+)\"?)?\s*:?\s*$",
        re.IGNORECASE,
    )
    step_re = re.compile(r"^\s*(?:Step|k)\s*=?\s*(?P<step>\d+)\s*:?\s*(?P<rest>.*)$", re.IGNORECASE)
    assign_re = re.compile(r"^\s*(?P<var>[A-Za-z_][A-Za-z0-9_.]*)\s*(?:=|:=)\s*(?P<val>[^;,]+?)\s*;?\s*$")

    proved_set: Set[str] = set()
    failed_set: Set[str] = set()
    counterexamples: List[Dict[str, Any]] = []

    current_cex: Optional[Dict[str, Any]] = None
    current_step: Optional[Dict[str, Any]] = None

    def flush_cex() -> None:
        nonlocal current_cex, current_step
        if current_cex is not None:
            if current_step is not None:
                current_cex["steps"].append(current_step)
                current_step = None
            counterexamples.append(current_cex)
            current_cex = None

    for line in stdout.splitlines():
        cex_match = cex_header_re.match(line)
        if cex_match:
            flush_cex()
            current_cex = {
                "clause_id": cex_match.group("id"),
                "steps": [],
            }
            continue

        if current_cex is not None:
            step_match = step_re.match(line)
            if step_match:
                if current_step is not None:
                    current_cex["steps"].append(current_step)
                current_step = {"step": int(step_match.group("step")), "assignments": {}}
                rest = step_match.group("rest").strip()
                if rest:
                    for pair in rest.split(","):
                        kv = assign_re.match(pair)
                        if kv:
                            current_step["assignments"][kv.group("var")] = kv.group("val").strip()
                continue

            assign_match = assign_re.match(line)
            if assign_match:
                if current_step is None:
                    current_step = {"step": 0, "assignments": {}}
                current_step["assignments"][assign_match.group("var")] = assign_match.group("val").strip()
                continue

            if not line.strip():
                flush_cex()
                continue

        match = bracket_re.match(line) or suffix_re.match(line)
        if match:
            flush_cex()
            clause_id = match.group("id").strip()
            status = match.group("status").upper()
            if clause_id.lower() in _IGNORED_ID_WORDS:
                continue
            if status in pass_tokens:
                proved_set.add(clause_id)
            elif status in fail_tokens:
                failed_set.add(clause_id)

    flush_cex()

    # Fail-closed: if a clause ever appears in both sets, treat it as failed.
    proved_set -= failed_set
    return sorted(proved_set), sorted(failed_set), counterexamples


class AgreeRunner:
    """
    Executes OSATE/AGREE in an isolated, stripped, deterministic environment,
    records SHA-256 hashes of inputs and raw outputs, and returns a
    fail-closed CompositionalProofResult.
    """

    def __init__(
        self,
        osate_executable: Union[str, Path],
        *,
        java_home: Optional[Union[str, Path]] = None,
        safe_path: str = "/usr/bin:/bin",
        timeout_sec: float = 300.0,
        command_builder: Optional[CommandBuilder] = None,
        output_parser: Optional[OutputParser] = None,
        extra_args: Tuple[str, ...] = (),
        require_clause_coverage: bool = True,
    ) -> None:
        self.osate_executable = Path(osate_executable)
        self.java_home = Path(java_home) if java_home else None
        self.safe_path = safe_path
        self.timeout_sec = timeout_sec
        self.command_builder = command_builder
        self.output_parser = output_parser or default_agree_output_parser
        self.extra_args = extra_args
        self.require_clause_coverage = require_clause_coverage

    def _build_deterministic_env(self, home_dir: Path, tmp_dir: Path) -> Dict[str, str]:
        """Construct a minimal, deterministic process environment."""
        env: Dict[str, str] = {
            "PATH": self.safe_path,
            "HOME": str(home_dir),
            "TMPDIR": str(tmp_dir),
            "TEMP": str(tmp_dir),
            "TMP": str(tmp_dir),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "SOURCE_DATE_EPOCH": "0",
            "_JAVA_OPTIONS": (
                "-Duser.timezone=UTC -Dfile.encoding=UTF-8 "
                "-Duser.language=en -Duser.country=US"
            ),
        }
        if self.java_home is not None:
            env["JAVA_HOME"] = str(self.java_home)
            env["PATH"] = f"{self.java_home / 'bin'}:{self.safe_path}"
        return env

    def _default_command_builder(
        self,
        workspace_dir: Path,
        aadl_files: List[Path],
        target_impl: str,
    ) -> List[str]:
        """
        Default OSATE headless CLI invocation skeleton.
        Override `command_builder` if your OSATE/AGREE build uses custom plugin flags.
        """
        cmd = [
            str(self.osate_executable),
            "-nosplash",
            "-data",
            str(workspace_dir),
            "--target",
            target_impl,
        ]
        for path in aadl_files:
            cmd.extend(["--aadl", str(path)])
        cmd.extend(self.extra_args)
        return cmd

    def _finalize_hashes(
        self,
        aadl_hashes: Dict[str, str],
        cmd: List[str],
        env: Dict[str, str],
        raw_stdout: bytes,
        raw_stderr: bytes,
    ) -> Dict[str, str]:
        hashes: Dict[str, str] = {}
        for key in sorted(aadl_hashes):
            hashes[key] = aadl_hashes[key]
        hashes["command"] = _sha256_bytes(
            json.dumps(cmd, separators=(",", ":")).encode("utf-8")
        )
        # Exclude ephemeral temp directory names from env hash so reruns match byte-for-byte.
        stable_env = {
            k: v for k, v in env.items() if k not in {"HOME", "TMPDIR", "TEMP", "TMP"}
        }
        hashes["env"] = _sha256_bytes(
            json.dumps(stable_env, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        hashes["stdout"] = _sha256_bytes(raw_stdout)
        hashes["stderr"] = _sha256_bytes(raw_stderr)
        manifest_payload = "\n".join(f"{k}:{hashes[k]}" for k in sorted(hashes))
        hashes["manifest"] = _sha256_bytes(manifest_payload.encode("utf-8"))
        return hashes

    def _collect_expected_clauses(self, system: System) -> List[str]:
        """Collect guarantee and lemma IDs on the root System and verified subcomponents."""
        ids: Set[str] = set()
        visited: Set[int] = set()

        def walk(comp: Component, is_root: bool) -> None:
            if id(comp) in visited:
                return
            visited.add(id(comp))
            if is_root or comp.is_verified:
                for contract in comp.contracts:
                    for clause in (*contract.guarantees, *contract.lemmas):
                        ids.add(clause.clause_id)
            if isinstance(comp, System):
                for sub in comp.subcomponents:
                    walk(sub, is_root=False)

        walk(system, is_root=True)
        return sorted(ids)

    def verify_files(
        self,
        aadl_files: List[Union[str, Path]],
        target_impl: str,
        expected_clauses: Optional[List[str]] = None,
    ) -> CompositionalProofResult:
        """Hash inputs, execute OSATE/AGREE in isolation, and return CompositionalProofResult."""
        sorted_sources = sorted((Path(p).resolve() for p in aadl_files), key=lambda p: p.name)
        expected = sorted(set(expected_clauses)) if expected_clauses else []

        if not sorted_sources:
            return CompositionalProofResult(
                passed=False,
                expected_clauses=expected,
                error_message="No .aadl input files supplied.",
            )

        with tempfile.TemporaryDirectory(prefix="agree_gate_") as root_tmp:
            root_path = Path(root_tmp)
            staging_dir = root_path / "inputs"
            workspace_dir = root_path / "workspace"
            home_dir = root_path / "home"
            tmp_dir = root_path / "tmp"
            for d in (staging_dir, workspace_dir, home_dir, tmp_dir):
                d.mkdir(parents=True, exist_ok=True)

            staged_files: List[Path] = []
            aadl_hashes: Dict[str, str] = {}
            for src in sorted_sources:
                dest = staging_dir / src.name
                raw = src.read_bytes()
                dest.write_bytes(raw)
                staged_files.append(dest)
                aadl_hashes[f"aadl:{src.name}"] = _sha256_bytes(raw)

            env = self._build_deterministic_env(home_dir=home_dir, tmp_dir=tmp_dir)
            builder = self.command_builder or self._default_command_builder
            cmd = builder(workspace_dir, staged_files, target_impl)

            raw_stdout = b""
            raw_stderr = b""
            return_code = -1
            error_msg: Optional[str] = None

            if not self.osate_executable.exists():
                error_msg = f"OSATE/AGREE executable not found: '{self.osate_executable}'."
            else:
                try:
                    completed = subprocess.run(
                        cmd,
                        cwd=staging_dir,
                        env=env,
                        capture_output=True,
                        text=False,
                        timeout=self.timeout_sec,
                        shell=False,
                        check=False,
                    )
                    raw_stdout = completed.stdout or b""
                    raw_stderr = completed.stderr or b""
                    return_code = completed.returncode
                except subprocess.TimeoutExpired as exc:
                    raw_stdout = exc.stdout or b""
                    raw_stderr = exc.stderr or b""
                    error_msg = f"OSATE/AGREE timed out after {self.timeout_sec}s."
                except OSError as exc:
                    error_msg = f"Failed to execute OSATE/AGREE: {exc}"

            artifact_hashes = self._finalize_hashes(
                aadl_hashes=aadl_hashes,
                cmd=cmd,
                env=env,
                raw_stdout=raw_stdout,
                raw_stderr=raw_stderr,
            )

            stdout_text = raw_stdout.decode("utf-8", errors="replace")
            stderr_text = raw_stderr.decode("utf-8", errors="replace")

            proved, failed, counterexamples = self.output_parser(stdout_text)

            if error_msg is None and return_code != 0:
                error_msg = f"OSATE/AGREE exited with non-zero status {return_code}."

            if error_msg is None and self.require_clause_coverage and expected:
                missing = sorted(set(expected) - set(proved))
                if missing:
                    error_msg = f"Expected clauses not proved: {missing}"

            if error_msg is None and not proved:
                error_msg = "No proved clauses parsed from AGREE output (fail-closed)."

            passed = (
                error_msg is None
                and return_code == 0
                and len(proved) > 0
                and len(failed) == 0
                and len(counterexamples) == 0
            )

            return CompositionalProofResult(
                passed=passed,
                proved_clauses=proved,
                failed_clauses=failed,
                counterexamples=counterexamples,
                artifact_hashes=artifact_hashes,
                raw_output=stdout_text,
                raw_stderr=stderr_text,
                return_code=return_code,
                command=tuple(cmd),
                expected_clauses=expected,
                error_message=error_msg,
            )

    def verify_system(
        self,
        system: System,
        emitter: Optional[AadlEmitter] = None,
        output_dir: Optional[Union[str, Path]] = None,
    ) -> CompositionalProofResult:
        """Emit deterministic .aadl file(s) from a System and run the AGREE proof gate."""
        active_emitter = emitter or AadlEmitter()
        expected = self._collect_expected_clauses(system)
        target_impl = f"{_sanitize_ident(system.name)}_Pkg::{_sanitize_ident(system.name)}_Sys.impl"

        if output_dir is not None:
            aadl_paths = active_emitter.emit_files(system, output_dir)
            return self.verify_files(aadl_paths, target_impl=target_impl, expected_clauses=expected)

        with tempfile.TemporaryDirectory(prefix="aadl_emit_") as emit_tmp:
            aadl_paths = active_emitter.emit_files(system, emit_tmp)
            return self.verify_files(aadl_paths, target_impl=target_impl, expected_clauses=expected)
