from abc import ABC
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import List, Optional, Union

from .AGREE_Annex import AgreeContract


class BusType(IntEnum):
    CAN = 1
    UART = 2
    ETHERNET = 3
    SPI = 4


class SchedulingProtocol(IntEnum):
    # TODO: Verify this is correct
    # Rate Monotonic Scheduling: shorter periods get higher static priority.
    RMS = 1
    # Strict time-and-space partitioning for mixed-criticality avionics.
    ARINC653 = 2


class DeviceType(IntEnum):
    """Distinguishes physical inputs (Sensors) from physical outputs (Actuators)."""
    SENSOR = 1
    ACTUATOR = 2


class PortDirection(Enum):
    IN = "in"
    OUT = "out"
    IN_OUT = "in_out"


class DAL(IntEnum):
    """
    Development Assurance Levels (DO-178C / DO-254 / ARP4754A).
    Higher integer values represent higher criticality.
    """
    E = 1  # No Effect
    D = 2  # Minor
    C = 3  # Major
    B = 4  # Hazardous / Severe-Major
    A = 5  # Catastrophic

    @property
    def failure_condition(self) -> str:
        descriptions = {
            DAL.E: "No Effect",
            DAL.D: "Minor",
            DAL.C: "Major",
            DAL.B: "Hazardous",
            DAL.A: "Catastrophic",
        }
        return descriptions[self]

    @classmethod
    def from_string(cls, value: str) -> "DAL":
        """Parse strings like 'DAL_A', 'Level A', or 'A' safely."""
        cleaned = value.strip().upper().replace("DAL_", "").replace("LEVEL ", "")
        try:
            return cls[cleaned]
        except KeyError:
            raise ValueError(
                f"Invalid DAL value: '{value}'. Expected A, B, C, D, or E."
            )


@dataclass
class Port:
    name: str
    direction: PortDirection
    data_type: str


class ConnectionLevel(Enum):
    """Where a connection runs relative to the System that owns it."""
    PEER = "peer"  # Between two subcomponents: OUT -> IN.
    DOWN = "down"  # From the System's own input to a subcomponent: IN -> IN.
    UP = "up"      # From a subcomponent to the System's own output: OUT -> OUT.


@dataclass
class Connection:
    name: str
    source: Port
    destination: Port
    level: ConnectionLevel = ConnectionLevel.PEER

    def __post_init__(self):
        # A System's input is a source for what is inside it, and its output a destination.
        if self.level == ConnectionLevel.DOWN:
            if self.source.direction == PortDirection.OUT:
                raise ValueError(
                    f"Connection '{self.name}': system port '{self.source.name}' cannot be OUT "
                    "when connecting down."
                )
        elif self.source.direction == PortDirection.IN:
            raise ValueError(
                f"Connection '{self.name}': source port '{self.source.name}' cannot be IN."
            )
        if self.level == ConnectionLevel.UP:
            if self.destination.direction == PortDirection.IN:
                raise ValueError(
                    f"Connection '{self.name}': system port '{self.destination.name}' cannot be IN "
                    "when connecting up."
                )
        elif self.destination.direction == PortDirection.OUT:
            raise ValueError(
                f"Connection '{self.name}': destination port '{self.destination.name}' cannot be OUT."
            )
        if self.source.data_type != self.destination.data_type:
            raise TypeError(
                f"Connection '{self.name}': type mismatch "
                f"({self.source.data_type} -> {self.destination.data_type})."
            )


@dataclass
class Bus:
    name: str
    bus_type: BusType
    ports: List[Port] = field(default_factory=list)


class Component(ABC):
    """Abstract base class representing a generic AADL component."""
    
    def __new__(cls, *args, **kwargs):
        if cls is Component:
            raise TypeError("Cannot instantiate abstract class Component directly.")
        return super().__new__(cls)
    
    def __init__(
        self,
        name: str,
        dal_level: DAL,
        is_verified: bool,
        ports: Optional[List[Port]] = None,
        contracts: Optional[List[AgreeContract]] = None,
    ):
        self.name = name
        self.dal_level = dal_level
        self.is_verified = is_verified
        self.ports: List[Port] = ports if ports is not None else []
        self.contracts: List[AgreeContract] = contracts if contracts is not None else []


class Processor(Component):
    """Represents a physical compute unit and hardware isolation boundary."""

    def __init__(
        self,
        name: str,
        dal_level: DAL,
        is_verified: bool,
        clock_mhz: float,
        scheduling_protocol: SchedulingProtocol,
        owns_actuators: bool,
        ports: Optional[List[Port]] = None,
        contracts: Optional[List[AgreeContract]] = None,
    ):
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.clock_mhz = clock_mhz
        self.scheduling_protocol = scheduling_protocol
        self.owns_actuators = owns_actuators


class Process(Component):
    """Schedulable software unit (Process / Thread)."""

    def __init__(
        self,
        name: str,
        dal_level: DAL,
        is_verified: bool,
        period_ms: float,
        deadline_ms: float,
        wcet_ms: float,
        bound_processor: Optional[Processor] = None,
        ports: Optional[List[Port]] = None,
        contracts: Optional[List[AgreeContract]] = None,
    ):
        if not (0 < wcet_ms <= deadline_ms <= period_ms):
            raise ValueError(
                f"Process '{name}' has invalid timing: "
                f"expected 0 < wcet ({wcet_ms}) <= deadline ({deadline_ms}) <= period ({period_ms})."
            )
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.period_ms = period_ms
        self.deadline_ms = deadline_ms
        self.wcet_ms = wcet_ms
        self.bound_processor = bound_processor


class Device(Component):
    """Physical hardware endpoint (Sensor or Actuator)."""

    def __init__(
        self,
        name: str,
        dal_level: DAL,
        is_verified: bool,
        device_type: DeviceType,
        rate_hz: float,
        trusted: bool,
        ports: Optional[List[Port]] = None,
        contracts: Optional[List[AgreeContract]] = None,
    ):
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.device_type = device_type
        self.rate_hz = rate_hz
        self.trusted = trusted


@dataclass
class Binding:
    """Maps a logical element (Process or Connection) to physical hardware (Processor or Bus)."""
    source: Union[Process, Connection]
    target: Union[Processor, Bus]

    def __post_init__(self):
        valid_sw_to_hw = isinstance(self.source, Process) and isinstance(self.target, Processor)
        valid_conn_to_bus = isinstance(self.source, Connection) and isinstance(self.target, Bus)
        if not (valid_sw_to_hw or valid_conn_to_bus):
            raise TypeError(
                f"Invalid binding: cannot bind {type(self.source).__name__} "
                f"to {type(self.target).__name__}."
            )


class System(Component):
    """Top-level container where subcomponents, wiring, and AGREE proofs live."""

    def __init__(
        self,
        name: str,
        dal_level: DAL,
        is_verified: bool,
        ports: Optional[List[Port]] = None,
        contracts: Optional[List[AgreeContract]] = None,
        subcomponents: Optional[List[Component]] = None,
        connections: Optional[List[Connection]] = None,
        buses: Optional[List[Bus]] = None,
        bindings: Optional[List[Binding]] = None,
    ):
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.subcomponents: List[Component] = subcomponents if subcomponents is not None else []
        self.connections: List[Connection] = connections if connections is not None else []
        self.buses: List[Bus] = buses if buses is not None else []
        self.bindings: List[Binding] = bindings if bindings is not None else []

    def check_connection_levels(self) -> None:
        """Check that DOWN and UP connections join this System's ports to a subcomponent."""
        own = {id(p) for p in self.ports}
        inner = {id(p) for sub in self.subcomponents for p in sub.ports}
        for conn in self.connections:
            if conn.level == ConnectionLevel.PEER:
                continue
            outer_end, inner_end = conn.source, conn.destination
            if conn.level == ConnectionLevel.UP:
                outer_end, inner_end = inner_end, outer_end
            if id(outer_end) not in own or id(inner_end) not in inner:
                raise ValueError(
                    f"Connection '{conn.name}': a '{conn.level.value}' connection must join a port "
                    f"of System '{self.name}' to a port of one of its subcomponents."
                )
