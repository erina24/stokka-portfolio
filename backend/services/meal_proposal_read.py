"""Internal saved-proposal reader shared by the public GET projection.

Reads include expired proposals and cooking state without choosing an HTTP policy.
No AI, quota, family-age inference, stock reallocation or persistence is performed.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select, text

from core.auth import CurrentUser
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from models import CookLog
from schemas.meal_proposals import SavedMealProposal
from services.meal_agent_scope import _account
from services.meal_proposal_storage import MealProposalStore


@dataclass(frozen=True)
class MealCookingState:
    suggestion_id: str
    is_cooked: bool
    cooked_at: datetime | None


@dataclass(frozen=True)
class RetrievedMealProposal:
    proposal: SavedMealProposal | None = field(repr=False)
    cooking_states: tuple[MealCookingState, ...] = ()


class MealProposalReadService:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from database import SessionLocal
            session_factory = SessionLocal
        self.session_factory = session_factory

    def get_latest(self, user: CurrentUser, *, kind: str, mode: str) -> RetrievedMealProposal:
        with self.read_snapshot(user, kind=kind, mode=mode) as (_, result):
            return result

    @contextmanager
    def read_snapshot(self, user: CurrentUser, *, kind: str, mode: str):
        if not isinstance(user, CurrentUser):
            raise TypeError('Authenticated CurrentUser is required')
        if kind not in ('today', 'three_days') or mode not in ('normal', 'no_fire', 'no_cooking_water'):
            raise ValueError('Invalid internal plan kind/mode')
        try:
            with self.session_factory() as db:
                # All rows (including cooking state) come from a single MVCC snapshot.
                db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                account = _account(db, user.uid)
                proposal = MealProposalStore(db, account.household_id).get_latest(
                    kind=kind, mode=mode, lock_household=False)
                if proposal is None:
                    yield db, RetrievedMealProposal(None)
                    return
                ids = [int(item.suggestion_id) for item in proposal.items]
                rows = db.execute(select(CookLog.suggestion_id, CookLog.cooked_at).where(
                    CookLog.household_id == account.household_id, CookLog.suggestion_id.in_(ids),
                ).order_by(CookLog.id)).all() if ids else ()
                cooked = {}
                for sid, cooked_at in rows:
                    cooked.setdefault(str(sid), cooked_at)
                states = tuple(MealCookingState(item.suggestion_id, item.suggestion_id in cooked,
                                                cooked.get(item.suggestion_id)) for item in proposal.items)
                yield db, RetrievedMealProposal(proposal, states)
        except ApiException:
            raise
        except Exception:
            # Includes invalid persisted data, driver errors and Session.close failures.
            raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None
