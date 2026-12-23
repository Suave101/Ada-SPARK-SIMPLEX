from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from enum import IntEnum, Enum

from AGREE_Annex import AgreeContract

class BusType(IntEnum):
    CAN = 1
    UART = 2
    Ethernet = 3

class SchedulingProtocol(IntEnum):
    # TODO: Verify this is correct
    # Rate Monotonic Scheduling: Static-priority scheduling where tasks with shorter periods get higher priority.
    RMS = 1
    # Strict time-and-space partitioning standard used in avionics so mixed-criticality software can share a processor without interfering with each other.
    ARINC653 = 2

class DeviceType(IntEnum):
    """Distinguishes whether the device brings physical measurements into the system or applies commands out to the physical world."""
    # TODO: Verify this is correct
    Sensor = 1
    Actuator = 2

class DAL(IntEnum):
    """
    Development Assurance Levels (DO-178C / DO-254 / ARP4754A)
    Higher integer valuyes represent higher criticality.
    """
    # TODO: Review the certification stuff (eg. DO-178C)
    E = 1 # No Effect
    D = 2 # Minor
    C = 3 # Major
    B = 4 # Hazardous / Severe-Major
    A = 5 # Catastrophic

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
            raise ValueError(f"Invalid DAL value: '{value}'. Expected A, B, C, D, or E.")

@dataclass
class Port:
    name: str
    direction: str
    data_type: str

@dataclass
class Connection:
    name: str
    ports: List[Port]
    # TODO: Determine directionallity logic

@dataclass
class Bus:
    name: str
    bus_type: BusType
    ports: List[Port]

@dataclass
class Binding:
    # TODO: Make binding class
    def __post_init__(self):
        raise NotImplementedError("TODO: Make binding class")

class Component(ABC):
    """Abstract base class representing a generic AADL component."""
    def __init__(self,
                 name: str,
                 dal_level: DAL,
                 is_verified: bool,
                 ports: Optional[List[Port]],
                 contracts: Optional[List[AgreeContract]]
                 ):
        self.name = name
        self.dal_level = dal_level
        self.is_verified = is_verified
        self.ports = ports
        self.contract = contracts
        
class Processor(Component, ABC):
    """Represents a physical compute unit and defines the hardware boundary for isolation and execution."""
    def __init__(self,
                 name: str,
                 dal_level: DAL,
                 is_verified: bool,
                 ports: Optional[List[Port]],
                 contracts: Optional[List[AgreeContract]],
                 clock_mhz: int,
                 scheduling_protocol: SchedulingProtocol,
                 has_actuators: bool):
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.clock_mhz = clock_mhz
        self.has_actuators = has_actuators
        self.scheduling_protocol = scheduling_protocol

class Process(Component, ABC):
    def __init__(self,
                 name: str,
                 dal_level: DAL,
                 is_verified: bool,
                 ports: Optional[List[Port]],
                 contracts: Optional[List[AgreeContract]],
                 period_ms: int,
                 deadline_ms: int,
                 wcet_ms: int,
                 bound_processor: Processor):
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.period_ms = period_ms
        self.deadline_ms = deadline_ms
        self.wcet_ms = wcet_ms
        self.bound_processor = bound_processor

class Device(Component, ABC):
    def __init__(self,
                 name: str,
                 dal_level: DAL,
                 is_verified: bool,
                 ports: Optional[List[Port]],
                 contracts: Optional[List[AgreeContract]],
                 device_type: DeviceType,
                 rate_hz: int,
                 trusted: bool
                 ):
        super().__init__(name, dal_level, is_verified, ports, contracts)
        self.device_type = device_type
        self.rate_hz = rate_hz
        self.trusted = trusted

class System(Component, ABC):
    def __init__(self,
                 name: str,
                 dal_level: DAL,
                 is_verified: bool,
                 ports: Optional[List[Port]],
                 contracts: Optional[List[AgreeContract]],
                 subcomponents: Optional[List[Component]],
                 connections: Optional[List[Connection]],
                 buses: Optional[List[Bus]],
                 bindings: Optional[List[Binding]]):
        super().__init__(name, dal_level, is_verified, ports, contracts)
