"""Transactional versioning for the recipe data returned by internal search."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from models import AppSetting

RECIPE_MASTER_GENERATION_KEY = "recipe_master_generation"
MAX_RECIPE_MASTER_GENERATION = 2_147_483_647


def read_recipe_master_generation(session: Session) -> int | None:
    """Lock the generation through the caller's search, or return None to bypass cache."""
    # Seed updates conflict with this shared lock and cannot publish a new generation early.
    value = session.scalar(
        select(AppSetting.value)
        .where(AppSetting.key == RECIPE_MASTER_GENERATION_KEY)
        .with_for_update(read=True)
    )
    if type(value) is not int or not 1 <= value <= MAX_RECIPE_MASTER_GENERATION:
        return None
    return value


def bump_recipe_master_generation(session: Session) -> int:
    """Increment atomically with recipe-master writes; initialize only on first seed."""
    statement = insert(AppSetting).values(
        key=RECIPE_MASTER_GENERATION_KEY,
        value=1,
        note="Internal recipe-search cache generation",
    )
    statement = statement.on_conflict_do_update(
        index_elements=[AppSetting.key],
        set_={"value": AppSetting.value + 1, "updated_at": func.now()},
        where=AppSetting.value.between(1, MAX_RECIPE_MASTER_GENERATION - 1),
    ).returning(AppSetting.value)
    generation = session.scalar(statement)
    if generation is None:
        raise RuntimeError(
            "recipe_master_generation is invalid or exhausted; the seed transaction must be rolled back"
        )
    return generation
