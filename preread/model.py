"""Value types shared across preread. No I/O, no dependencies."""

from dataclasses import dataclass

PASS = "pass"
FLAG = "flag"

BLOCKING = "blocking"
NIT = "nit"

# Why a block earned meeting time. Ordered by precedence: a block that trips
# several triggers reports the most specific one.
DISAGREEMENT = "disagreement"
CONVERGENCE = "convergence"
NEGLECT = "neglect"


@dataclass(frozen=True)
class Verdict:
    """One reviewer's judgement of one block. Every block gets exactly one."""

    id: int
    block_id: str
    reviewer_id: str
    kind: str
    severity: str | None = None
    body: str = ""

    @property
    def is_blocking(self) -> bool:
        return self.kind == FLAG and self.severity == BLOCKING


@dataclass(frozen=True)
class Response:
    """The author's reply to a flag. Never clears it on its own."""

    verdict_id: int
    body: str = ""


@dataclass(frozen=True)
class Acceptance:
    """The flagger's second key. accepted=False is an explicit disagreement."""

    verdict_id: int
    accepted: bool


@dataclass(frozen=True)
class AgendaItem:
    block_id: str
    reason: str
    flaggers: tuple[str, ...]
