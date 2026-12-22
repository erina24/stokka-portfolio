"""Per-request connection to #151; no quota policy or usage-table writes here.

reserve owns a short clean Session. finalize uses the proposal's Session: the
shared complete/release performs the ONE root commit for both proposal and quota.
Failure cleanup always uses a NEW Session after the proposal worker has stopped.
"""

from core.auth import CurrentUser
from core.meal_deadline import MealDeadline, guard_meal_sql
from services import usage_service
from services.meal_agent import run_meal_worker
from services.meal_agent_scope import _account


class MealUsageReservation:
    def __init__(self, session_factory, *, kind: str):
        if kind not in ('today', 'three_days'):
            raise ValueError('Invalid server suggestion kind')
        self.session_factory = session_factory
        self.kind = kind
        self.household_id = None
        self.reservation_id = None
        self.finished = False
        self.state = 'none'

    async def reserve(self, user: CurrentUser, deadline: MealDeadline):
        if not isinstance(user, CurrentUser):
            raise TypeError('Authenticated CurrentUser is required')
        await run_meal_worker(self._reserve, user, deadline, deadline=deadline)

    def _reserve(self, user, deadline):
        with self.session_factory() as db, guard_meal_sql(db, deadline):
            account = _account(db, user.uid)
            self.household_id = account.household_id
            deadline.check()
            # #151 commits and releases the family lock before returning int.
            self.reservation_id = usage_service.reserve(
                db, self.household_id, 'recipe', suggestion_kind=self.kind,
            )
            self.state = 'reserved'

    def finalize(self, db, context, deadline):
        """Only after proposal flush + public response validation, before success.

        Mark completion immediately after the shared helper returns. A subsequent
        timeout/disconnect cannot undo a committed proposal or completed quota.
        Unexpected commit errors can be ambiguous; cleanup deletes RESERVED rows
        only, so a successful but unacknowledged commit is never uncounted.
        """
        if (self.finished or self.reservation_id is None or context.household_id != self.household_id
                or context.kind != self.kind or context.status not in ('success', 'partial', 'not_found')):
            raise ValueError('Reservation does not match the prepared proposal')
        deadline.check()
        try:
            if context.status == 'not_found':
                usage_service.release(db, self.household_id, 'recipe', self.reservation_id)
            else:
                usage_service.complete(db, self.household_id, 'recipe', self.reservation_id)
            self.state = 'commit_pending'
            self.finished = False
        except BaseException:
            # Shared complete only explicitly rolls back its invalid-reservation
            # case; generic SQL/commit failures still need caller cleanup.
            self.state = 'unknown'
            db.rollback()
            raise

    async def cleanup(self):
        if self.finished or self.reservation_id is None:
            return
        # The generation deadline may already be cancelled. Cleanup has its own
        # bounded budget and cannot commit a failed proposal's pending changes.
        deadline = MealDeadline(10)
        try:
            await run_meal_worker(self._release, deadline, deadline=deadline, cancel_on_interrupt=False)
        except Exception:
            self.state = 'unknown'
            raise

    def confirm_commit(self, *, outcome: str):
        if outcome not in ('completed', 'released'):
            raise ValueError('Invalid reservation commit outcome')
        if self.state != 'commit_pending':
            raise ValueError('Reservation is not waiting for commit confirmation')
        self.state = outcome
        self.finished = True

    def _release(self, deadline):
        with self.session_factory() as db, guard_meal_sql(db, deadline):
            released = usage_service.release(db, self.household_id, 'recipe', self.reservation_id)
            if released:
                self.finished = True
                self.state = 'released'
            else:
                # A missing RESERVED row may mean an earlier commit succeeded
                # but became ambiguous. Do not report it as definitely released.
                self.finished = False
                self.state = 'unknown'
