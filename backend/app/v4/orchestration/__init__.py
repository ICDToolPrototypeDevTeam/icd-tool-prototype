# -*- coding: utf-8 -*-
"""Standalone fastest-three orchestration kernel (F3-03, not yet wired into the
production pipeline / Step 4).

Public API:

* :mod:`contracts`      immutable value objects, enums, cancellation exception (stdlib only)
* :mod:`cancellation`   cooperative :class:`CancelToken` (stdlib only)
* :mod:`race_state`     pure single-case race state machine (stdlib only)
* :mod:`quotas`         whole-group atomic quota accounting (stdlib only)
* :mod:`scheduler`      worker pool, FIFO admission, timers, cancellation, ledger wiring
* :mod:`shared_scheduler` opt-in process-shared pool: task quota groups + per-ledger scopes (stdlib only)
* :mod:`ledger`         thread-safe call ledger with atomic JSON persistence

Nothing in this package imports FastAPI, Pydantic, openpyxl, provider SDKs,
concrete LLM clients or parsers.
"""
from __future__ import annotations

from app.v4.orchestration.cancellation import CancelToken, cancel_requested, raise_if_cancelled
from app.v4.orchestration.contracts import (
    MAX_TARGET_SUCCESSES,
    CallCancelled,
    CallState,
    CancelledError,
    CaseDecision,
    CaseRaceResult,
    DecisionReason,
    ErrorCategory,
    Failure,
    InvokeFn,
    RacePolicy,
    RaceRequest,
    race_revision,
    target_for_candidates,
)
from app.v4.orchestration.ledger import (
    FrozenCaseError,
    InvalidTransitionError,
    JudgeLedger,
    LedgerError,
    LedgerSchemaError,
    UnknownCallError,
    UnsupportedSchemaVersion,
    load_ledger,
)
from app.v4.orchestration.quotas import QuotaManager
from app.v4.orchestration.race_state import RaceState
from app.v4.orchestration.scheduler import JudgeScheduler
from app.v4.orchestration.shared_scheduler import (
    JudgeTaskGroup,
    JudgeTaskScope,
    ProcessJudgeScheduler,
    get_process_judge_scheduler,
)

__all__ = [
    "CallCancelled",
    "CallState",
    "CancelToken",
    "CancelledError",
    "CaseDecision",
    "CaseRaceResult",
    "DecisionReason",
    "ErrorCategory",
    "Failure",
    "FrozenCaseError",
    "InvalidTransitionError",
    "InvokeFn",
    "JudgeLedger",
    "JudgeScheduler",
    "JudgeTaskGroup",
    "JudgeTaskScope",
    "LedgerError",
    "LedgerSchemaError",
    "MAX_TARGET_SUCCESSES",
    "ProcessJudgeScheduler",
    "QuotaManager",
    "RacePolicy",
    "RaceRequest",
    "RaceState",
    "UnknownCallError",
    "UnsupportedSchemaVersion",
    "cancel_requested",
    "get_process_judge_scheduler",
    "load_ledger",
    "race_revision",
    "raise_if_cancelled",
    "target_for_candidates",
]
