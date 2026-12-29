"""Where financial operations with another system would go, kept apart from configuration on purpose.

Retrieving configuration can be repeated, stopped halfway and tried again without harm. Booking a loan or paying one
out can't. So the two share nothing: an Adapter (base.py) has no method that writes, no configuration task can reach
this module, and nothing here runs. What the LOS already does with an LMS (applications/lms.py) is unchanged and
isn't part of this.

`execute` refuses every operation. Enabling one isn't a setting: it takes code that meets REQUIRED for that system,
reviewed and tested against it (docs/integrations/DECISIONS.md lists what is missing)."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal

OPERATIONS = {
    "verify_customer": ("Look up a customer", False), "read_balance": ("Read an account’s balance", False), "verify_buyout": ("Confirm the figures of a loan being settled", False),
    "create_loan_account": ("Create a loan account", True), "disburse": ("Pay out a loan", True), "create_schedule": ("Create a repayment schedule", True), "close_loan": ("Close a loan", True), "post_to_ledger": ("Post to the general ledger", True)}
REQUIRED = (
    "The system’s own approved specification of the operation, and a test environment to prove it against",
    "The institution’s written authorisation, and who may start and who may approve it",
    "A key on every request that makes a repeated delivery do nothing",
    "A way to ask what became of a request whose answer was lost, before anything is sent again",
    "A daily reconciliation of what we sent against what the system recorded",
)


class NotEnabled(Exception):
    """Raised for every operation in this version."""


@dataclass(frozen=True)
class Instruction:
    """What an operation needs before it could be sent. `idempotency_key` is made once and kept, not per attempt."""

    operation: str
    idempotency_key: str
    application_id: str
    requested_by: str
    approved_by: str
    amount: Decimal | None = None
    currency: str | None = None


class TransactionGateway(ABC):
    """The contract a system's transactional adapter would implement."""

    @abstractmethod
    def submit(self, instruction: Instruction) -> str:
        """Sends it once and returns the system's own reference."""

    @abstractmethod
    def outcome(self, idempotency_key: str) -> str:
        """`done`, `failed` or `unknown`, by asking the system. `unknown` is never sent again."""

    @abstractmethod
    def recorded(self, day) -> list:
        """What the system recorded that day, for reconciliation."""


def execute(instruction: Instruction):
    raise NotEnabled(f"{OPERATIONS.get(instruction.operation, (instruction.operation,))[0]}: transactions with other systems aren’t part of this version.")


def described():
    return [{"operation": key, "label": label, "financial": financial, "enabled": False} for key, (label, financial) in OPERATIONS.items()]
