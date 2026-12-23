from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Union

# Either a raw AGREE expression string or a structured AST/predicate dict from the IR.
Expression = Union[str, Dict[str, Any]]


class ClauseKind(str, Enum):
    """Kind of contract clause in an AGREE annex."""
    ASSUME = "assume"
    GUARANTEE = "guarantee"
    LEMMA = "lemma"


@dataclass
class ContractClause:
    """A single traceable assumption, guarantee, or lemma in an AgreeContract."""
    clause_id: str
    kind: ClauseKind
    description: str
    expression: Expression
    traces_to: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.clause_id or not self.clause_id.strip():
            raise ValueError("ContractClause.clause_id cannot be empty.")

        if not isinstance(self.kind, ClauseKind):
            self.kind = ClauseKind(self.kind)

        if not self.description or not self.description.strip():
            raise ValueError(
                f"ContractClause '{self.clause_id}': description cannot be empty."
            )

        if isinstance(self.expression, str):
            if not self.expression.strip():
                raise ValueError(
                    f"ContractClause '{self.clause_id}': expression string cannot be empty."
                )
        elif not self.expression:
            raise ValueError(
                f"ContractClause '{self.clause_id}': expression predicate cannot be empty."
            )

    def to_dict(self) -> Dict[str, Any]:
        """Serialize clause to a plain dict for IR or Plane 2 export."""
        return {
            "clause_id": self.clause_id,
            "kind": self.kind.value,
            "description": self.description,
            "expression": self.expression,
            "traces_to": list(self.traces_to),
        }


@dataclass
class AgreeContract:
    """Structured AGREE assume-guarantee contract owned by a component."""
    owner_id: str
    assumptions: List[ContractClause] = field(default_factory=list)
    guarantees: List[ContractClause] = field(default_factory=list)
    lemmas: List[ContractClause] = field(default_factory=list)
    constants: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.owner_id or not self.owner_id.strip():
            raise ValueError("AgreeContract.owner_id cannot be empty.")

        self._validate_bucket(self.assumptions, ClauseKind.ASSUME, "assumptions")
        self._validate_bucket(self.guarantees, ClauseKind.GUARANTEE, "guarantees")
        self._validate_bucket(self.lemmas, ClauseKind.LEMMA, "lemmas")

        seen_ids = set()
        for clause in self.all_clauses:
            if clause.clause_id in seen_ids:
                raise ValueError(
                    f"AgreeContract '{self.owner_id}': duplicate clause_id '{clause.clause_id}'."
                )
            seen_ids.add(clause.clause_id)

    def _validate_bucket(
        self, clauses: List[ContractClause], expected_kind: ClauseKind, bucket_name: str
    ) -> None:
        for clause in clauses:
            if clause.kind != expected_kind:
                raise ValueError(
                    f"AgreeContract '{self.owner_id}': clause '{clause.clause_id}' "
                    f"with kind '{clause.kind.value}' does not belong in '{bucket_name}'."
                )

    @property
    def all_clauses(self) -> List[ContractClause]:
        """Return all assumptions, guarantees, and lemmas in this contract."""
        return [*self.assumptions, *self.guarantees, *self.lemmas]

    def add_clause(self, clause: ContractClause) -> None:
        """Append a clause into the matching list after checking ID uniqueness."""
        if any(c.clause_id == clause.clause_id for c in self.all_clauses):
            raise ValueError(
                f"AgreeContract '{self.owner_id}': duplicate clause_id '{clause.clause_id}'."
            )

        if clause.kind == ClauseKind.ASSUME:
            self.assumptions.append(clause)
        elif clause.kind == ClauseKind.GUARANTEE:
            self.guarantees.append(clause)
        else:
            self.lemmas.append(clause)

    def get_clause(self, clause_id: str) -> Optional[ContractClause]:
        """Look up a clause by its traceability ID."""
        for clause in self.all_clauses:
            if clause.clause_id == clause_id:
                return clause
        return None

    def untraced_clauses(self) -> List[ContractClause]:
        """Return clauses missing top-level requirement IDs (for GSN coverage checks)."""
        return [clause for clause in self.all_clauses if not clause.traces_to]

    def clauses_for_requirement(self, req_id: str) -> List[ContractClause]:
        """Return all clauses linked to a given top-level requirement ID."""
        return [clause for clause in self.all_clauses if req_id in clause.traces_to]

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the full contract for IR storage or Plane 2 traceability."""
        return {
            "owner_id": self.owner_id,
            "constants": dict(self.constants),
            "assumptions": [c.to_dict() for c in self.assumptions],
            "guarantees": [c.to_dict() for c in self.guarantees],
            "lemmas": [c.to_dict() for c in self.lemmas],
        }
