"""家庭とユーザーを読む・作る所(DB とのやりとり)

- SqlAccountRepository:本物の DB(ぱんさんの models/ の users・households)を使う
- InMemoryAccountRepository:テスト用の仮(DB がいらない)
- 決まり(DB設計 4-1・4-2):
  - firebase_uid は UNIQUE。同じ uid で2回呼んでも、家庭は増えない
  - 家庭とユーザーは1つのトランザクションで作る(どちらかだけ残らない)
  - 同時に2回届いて UNIQUE 違反になったら、もう一度探して返す
- 「家族の条件が入っているか」= 家族が1人以上いて、調理時間が入っている(DB設計 4-1)
  → 家族の表(family_members)ができるまでは、いつも False を返す
"""

from dataclasses import dataclass
from itertools import count
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import Household, User
from services.family_service import is_family_setup_complete


@dataclass(frozen=True)
class Account:
    user_id: int
    household_id: int
    family_setup_complete: bool


class AccountRepository(Protocol):
    def find_by_uid(self, firebase_uid: str) -> Account | None: ...

    def create_if_absent(self, firebase_uid: str, email: str | None) -> tuple[Account, bool]:
        """なければ作る。(Account, 新しく作ったか) を返す"""
        ...


def _family_setup_complete(household: Household) -> bool:
    # 家族が1人以上 かつ 調理時間あり(GET /v1/family の family_setup_complete と同じ決まり・#32)
    return is_family_setup_complete(household.cooking_time_minutes, len(household.family_members))


class SqlAccountRepository:
    """本物の DB を使う。セッションは database.get_db から受け取る"""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _find_user(self, firebase_uid: str) -> User | None:
        return self.db.scalars(select(User).where(User.firebase_uid == firebase_uid)).first()

    def _to_account(self, user: User) -> Account:
        return Account(user.id, user.household_id, _family_setup_complete(user.household))

    def find_by_uid(self, firebase_uid: str) -> Account | None:
        user = self._find_user(firebase_uid)
        return self._to_account(user) if user else None

    def create_if_absent(self, firebase_uid: str, email: str | None) -> tuple[Account, bool]:
        found = self._find_user(firebase_uid)
        if found:
            return self._to_account(found), False
        try:
            # 1つのトランザクションで、家庭 → ユーザーの順に作る
            household = Household()
            self.db.add(household)
            self.db.flush()  # household.id を決める
            user = User(firebase_uid=firebase_uid, household_id=household.id, email=email)
            self.db.add(user)
            self.db.commit()
        except IntegrityError:
            # 同じ人のリクエストが同時に届いて、先に作られていた → 作ったぶんは取り消して、先の物を返す
            self.db.rollback()
            found = self._find_user(firebase_uid)
            if found is None:
                raise
            return self._to_account(found), False
        self.db.refresh(user)
        return self._to_account(user), True


class InMemoryAccountRepository:
    """仮の実装(DB がいらないテスト用)"""

    def __init__(self) -> None:
        self._accounts: dict[str, Account] = {}
        self._user_ids = count(1)
        self._household_ids = count(1)

    def find_by_uid(self, firebase_uid: str) -> Account | None:
        return self._accounts.get(firebase_uid)

    def create_if_absent(self, firebase_uid: str, email: str | None) -> tuple[Account, bool]:
        found = self._accounts.get(firebase_uid)
        if found:
            return found, False
        account = Account(next(self._user_ids), next(self._household_ids), family_setup_complete=False)
        self._accounts[firebase_uid] = account
        return account, True
