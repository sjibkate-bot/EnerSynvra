"""Enervelo posting engine: automatic accounting instructions (AAI).

Business events in, balanced immutable journals out, with versioned rules,
maker-checker approval, idempotency, period locks, reversals and a fail-closed
exception queue.
"""

from .chart import ChartOfAccounts, PeriodCalendar
from .engine import Outcome, PostingEngine, PostingResult
from .errors import GovernanceError, PostingError
from .ledger import InMemoryLedger
from .models import Account, AccountRef, AccountType, Journal, PostingEvent, PostingRule, RuleLine, Side
from .rules import RuleBook
from .simulator import simulate, simulate_rule

__all__ = [
    "Account", "AccountRef", "AccountType", "ChartOfAccounts", "GovernanceError", "InMemoryLedger",
    "Journal", "Outcome", "PeriodCalendar", "PostingEngine", "PostingError", "PostingEvent",
    "PostingResult", "PostingRule", "RuleBook", "RuleLine", "Side", "simulate", "simulate_rule",
]
