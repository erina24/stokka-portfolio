"""Internal Agent -> verified calculation -> atomic proposal persistence.

Public projection can run before commit; quota and stock decrement are external.
Both kinds retain agreed shortage/unknown candidates with explicit manual stock uses.
Unresolved expiry eligibility still retains diagnostics without adopting a plan.
All work stays within #93's request deadline. The caller must supply CurrentUser
from common authentication; household and actual member IDs never come from AI.
"""

from dataclasses import dataclass, field, replace
from functools import partial
from decimal import Context, Decimal, ROUND_CEILING, ROUND_HALF_EVEN, localcontext
import logging

from pydantic import ValidationError
from psycopg import Error as DriverError
from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError

from core.auth import CurrentUser
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from core.meal_deadline import MealDeadline, guard_meal_sql
from database import SessionLocal
from models import FamilyMember, Household, StockItem
from schemas.meal_proposals import (CalculationSnapshotV2, SnapshotAlternativeAudience, SnapshotAdditionalIngredient, SnapshotShortage, MealAlternativeToSave, MealItemToSave, MealProposalToSave,
                                    MealUnfilledSlot, SavedMealProposal, StockUseToSave)
from schemas.recipe_search import RecipeSearchRecipe
from services.meal_agent import MealAgentService
from services.meal_alternatives import (AlternativeAssignmentError, derive_alternative_recipients,
                                        alternative_matches, cooking_condition_failure, matched_dislike_tags,
                                        normal_meal_members)
from services.meal_agent_scope import _account, prepare_input
from services.meal_audience import age_group_counts
from services.meal_confirmation_display import build_ingredient_display
from services.meal_display import (MissingUnitMasterError, format_quantity,
                                   load_unit_names)
from services.meal_calculations import (calculate_shortage, calculate_stock_content, sum_amounts,
                                        three_day_water_reference_ml)
from services.meal_proposal_storage import MealProposalStore
from services.meal_stock_allocation import (AvailableStock, DishRequest, MealCalculation, MealRequest,
                                            calculate_plan, calculate_today)

logger = logging.getLogger(__name__)

_PACKAGES = frozenset({'can', 'bottle', 'pack', 'piece', 'bag', 'meal'})
_MEALS = ('breakfast', 'lunch', 'dinner')
_SLOTS = tuple((day, meal) for day in range(1, 4) for meal in _MEALS)


@dataclass(frozen=True)
class WaterCalculation:
    """Three-day drinking+cooking reference and separate cooking subtotal.

    Capacity comparison is in ml; this does not allocate/decrement water bottles
    or establish an unagreed conversion from cooking ml to physical packages.
    """

    reference_ml: Decimal
    stock_ml: Decimal | None
    reference_shortage_ml: Decimal | None
    cooking_water_ml: Decimal
    cooking_shortage_ml: Decimal | None
    known_ml: Decimal = Decimal(0)
    known_sources: int = 0


@dataclass(frozen=True)
class IntegratedMealProposal:
    # Private result: do not expose/log household snapshots through a public API.
    raw_agent: dict = field(repr=False)
    domain_status: str
    calculations: tuple[MealCalculation, ...] = ()
    water: tuple[WaterCalculation, ...] = ()
    saved: SavedMealProposal | None = None
    diagnostics: tuple[str, ...] = ()
    recipes: dict = field(default_factory=dict, repr=False)
    stock_unit_codes: dict = field(default_factory=dict, repr=False)
    unit_names: dict[str, str] = field(default_factory=dict, repr=False)
    member_count: int = 0
    member_age_groups: dict[str, str] = field(default_factory=dict, repr=False)
    presentation: object = field(default=None, repr=False)
    baby_stocks: tuple[dict, ...] | None = None
    request_id: str | None = None
    diagnostic_logged: bool = False
    failure_stage: str = 'unknown'
    failure_code: str = 'UNKNOWN_FAILURE'


@dataclass(frozen=True)
class ProposalCommitContext:
    """Provisional internal identifiers, valid only after the owner commits.

    This is NOT #41's return shape or transaction contract. No reservation ID,
    quota return value or shared exception behavior is inferred here.
    """

    household_id: int
    kind: str
    status: str
    plan_id: str
    suggestion_ids: tuple[str, ...]


def _run_before_commit(db, context, deadline, callback):
    """Optional synchronous notification in our still-uncommitted transaction.

    A self-committing shared helper cannot be plugged into this point. Its actual
    owner/atomicity contract must first be reviewed. Never catch a boundary error
    and then adopt a result after a callback committed/rolled back our Session.
    """
    transaction = db.get_transaction()
    if transaction is None:
        raise RuntimeError('Proposal transaction is missing')
    commit_attempted = False

    def reject_commit(session):
        nonlocal commit_attempted
        commit_attempted = True
        raise RuntimeError('Internal proposal notification must not commit')

    event.listen(db, 'before_commit', reject_commit)
    try:
        deadline.check()
        callback(db, context, deadline)
        deadline.check()
        if commit_attempted or db.get_transaction() is not transaction or not transaction.is_active:
            raise RuntimeError('Internal proposal notification changed its transaction')
        db.flush()  # Any downstream writes still use the same SQL deadline.
        deadline.check()
    finally:
        event.remove(db, 'before_commit', reject_commit)


class _InvalidProposal(ValueError):
    """Only fixed internal diagnostic codes may be put in this exception."""

    def __init__(self, code: str, *, check: str | None = None):
        super().__init__(code)
        self.code = code
        self.check = check


def _eligible(recipe, payload):
    code = cooking_condition_failure(recipe, payload)
    if code is not None:
        raise _InvalidProposal(code)


def _dislikes(member, recipe):
    # Tag-code equality is the established minimum. Free-text/group matching is
    # unresolved: never claim that a nonmatching string/group has been checked.
    if any(d['tag_code'] is None for d in member['dislikes']):
        raise _InvalidProposal('FREE_TEXT_DISLIKE_MATCHING_PENDING', check='free_text_dislike_pending')
    return bool(matched_dislike_tags(member, recipe))


def _requests(selections, payload, ledger):
    recipes = {rid: RecipeSearchRecipe.model_validate(data) for rid, data in ledger['recipe_data'].items()}
    all_members = {m['member_ref']: m for m in payload['members']}
    members = {m['member_ref']: m for m in normal_meal_members(payload)}
    if not members and selections:
        raise _InvalidProposal('NO_NORMAL_MEAL_RECIPIENTS', check='no_positive_portion_recipients')
    requests = []
    for selected in selections:
        main = recipes[selected['recipe_id']]
        if not main.can_be_main_meal:
            raise _InvalidProposal('MAIN_MEAL_CONDITION_VIOLATION')
        _eligible(main, payload)
        expected = {ref for ref, member in members.items() if _dislikes(member, main)}
        assigned = set()
        alternatives = []
        for alt in selected['alternatives']:
            refs = alt['member_refs']
            ref_set = set(refs)
            duplicates = len(ref_set) != len(refs) or bool(ref_set & assigned)
            unexpected = ref_set - expected
            if duplicates or unexpected:
                check = 'recipient_duplicate' if duplicates else 'recipient_excess'
                if not duplicates and any(
                    all_members.get(ref, {}).get('age_group') == 'infant' for ref in unexpected
                ):
                    check = 'recipient_infant_assignment'
                raise _InvalidProposal('ALTERNATIVE_RECIPIENT_MISMATCH', check=check)
            recipe = recipes[alt['recipe_id']]
            _eligible(recipe, payload)
            if any(_dislikes(members[ref], recipe) for ref in refs):
                raise _InvalidProposal('ALTERNATIVE_DISLIKE_VIOLATION', check='alternative_still_disliked')
            relation_tag = ledger['relation_tags'].get((main.id, recipe.id))
            if any(not alternative_matches(members[ref], main, recipe, relation_tag, payload) for ref in refs):
                raise _InvalidProposal('ALTERNATIVE_RELATION_TAG_MISMATCH', check='alternative_relation_tag_mismatch')
            assigned.update(refs)
            alternatives.append(DishRequest(recipe, tuple(Decimal(members[ref]['portion']) for ref in refs)))
        if assigned != expected:
            raise _InvalidProposal('MISSING_INDIVIDUAL_ALTERNATIVE', check='recipient_missing')
        factors = tuple(Decimal(m['portion']) for ref, m in members.items() if ref not in assigned)
        if not factors:
            raise _InvalidProposal('MAIN_HAS_NO_RECIPIENTS', check='main_no_recipients')
        requests.append(MealRequest((DishRequest(main, factors), *alternatives)))
    return requests


def _amount(row):
    if row['expiry_type'] == 'estimated':
        return None, 'ESTIMATED_EXPIRY_POLICY_PENDING'
    if row['expires_on'] is None or row['expiry_type'] is None:
        return None, 'EXPIRY_ELIGIBILITY_PENDING'
    if row['quantity_type'] == 'bulk':
        return None, 'BULK_AMOUNT_UNKNOWN'
    return Decimal(row['quantity']), None


def _stocks(rows):
    result = []
    for row in rows:
        amount, reason = _amount(row)
        result.append(AvailableStock(str(row['stock_id']), row['code'], row['unit_code'],
                                     amount, row['expires_on'], reason))
    return result


def _water(rows, meals, payload):
    amounts = []
    for row in rows:
        if row['stockpile_group_code'] != 'water':
            continue
        amount, _ = _amount(row)
        amounts.append(calculate_stock_content(row['quantity'], row['content_amount'])
                       if amount is not None and row['content_unit'] == 'ml' else None)
    stock = sum_amounts(amounts)
    reference = three_day_water_reference_ml(len(payload['members']))
    cooking = ([sum_amounts(m.cooking_water_ml for m in meals)] if payload['kind'] == 'three_days'
               else [m.cooking_water_ml for m in meals] or [Decimal('0')])
    cooking = [value.to_integral_value(rounding=ROUND_CEILING) for value in cooking]
    known = sum_amounts(value for value in amounts if value is not None)
    return tuple(WaterCalculation(reference, stock, calculate_shortage(reference, stock), amount,
                                  Decimal('0') if amount == 0 else calculate_shortage(amount, stock), known,
                                  sum(value is not None for value in amounts))
                 for amount in cooking)


def _baby_stocks(rows, payload):
    if not any(member['age_group'] == 'infant' for member in payload['members']):
        return None
    groups = {}
    # Select by registered major category; never enumerate baby subcategories
    # or convert their packaging counts into meal/milk requirements.
    for row in rows:
        if row['category_major_code'] != 'baby':
            continue
        key = row['code'], row['unit_code']
        amount = row['quantity'] if row['quantity_type'] == 'count' else None
        if key not in groups:
            groups[key] = amount
        elif groups[key] is None or amount is None:
            groups[key] = None
        else:
            groups[key] += amount
    return tuple(dict(subcategory_code=code, quantity=groups[(code, unit)], unit_code=unit)
                 for code, unit in sorted(groups, key=lambda pair: (pair[0], pair[1] or '')))


def _calculation_snapshot(selected, calc, payload, capture, uses, water):
    assigned = {ref for alt in selected['alternatives'] for ref in alt['member_refs']}
    members = tuple(capture['member_ids'][m['member_ref']] for m in payload['members']
                    if m['member_ref'] not in assigned and Decimal(m['portion']) > 0)
    unknown = {use.stock_id for use in uses if use.quantity is None}
    additional, shortages = build_ingredient_display(calc, capture['_recipes'], unknown, capture['_unit_names'])
    # Today has an independent water assessment per candidate. A plan's shared
    # water shortfall is not guessed into per-meal shortages.
    if payload['kind'] == 'today' and water.cooking_shortage_ml is not None and water.cooking_shortage_ml > 0:
        additional.append(SnapshotAdditionalIngredient(name='調理用の水',
            quantity_text=format_quantity(water.cooking_shortage_ml, 'ml')))
        shortages.append(SnapshotShortage(name='調理用の水', missing_quantity=water.cooking_shortage_ml,
                                          unit_code='ml', calculation_status='verified'))
    age_groups = {capture['member_ids'][m['member_ref']]: m['age_group'] for m in payload['members']}
    alternatives = tuple(SnapshotAlternativeAudience(
        recipe_id=alt['recipe_id'],
        age_group_counts=age_group_counts(tuple(capture['member_ids'][ref] for ref in alt['member_refs']), age_groups),
    ) for alt in selected['alternatives'])
    return CalculationSnapshotV2(schema_version=2, member_ids=members,
                                 age_group_counts=age_group_counts(members, age_groups), alternatives=alternatives,
                                 additional_ingredients=tuple(additional), shortages=tuple(shortages),
                                 cooking_water_ml=calc.cooking_water_ml)


def _persistence_data(selections, meals, water, payload, capture):
    rows = {str(r['stock_id']): r for r in capture['stocks']}
    items = []
    for index, (selected, calc) in enumerate(zip(selections, meals, strict=True), 1):
        amounts = {use.stock_id: use.amount for use in calc.stock_usage_totals}
        recipes = capture['_recipes']
        for dish in calc.dishes:
            ingredients = {i.id: i for i in recipes[dish.recipe_id].ingredients}
            for ingredient in dish.ingredients:
                if ingredient.from_stock and ingredient.issues:
                    code = ingredients[ingredient.ingredient_id].category_minor_code
                    for sid, row in rows.items():
                        if row['code'] == code:
                            amounts[sid] = None  # Bind stock without claiming usable quantity, in either kind.
        uses = []
        for sid, amount in sorted(amounts.items(), key=lambda pair: int(pair[0])):
            if amount is not None and amount != amount.to_integral_value():
                if payload['kind'] != 'today':
                    raise _InvalidProposal('PACKAGE_CONVERSION_PENDING')
                amount = None  # Unagreed non-package conversion stays manual.
            row = rows[sid]
            uses.append(StockUseToSave(stock_id=sid, stock_version=row['version'],
                                      stock_name=row['stock_name'], quantity=int(amount) if amount is not None else None,
                                      calculation_status='verified' if amount is not None else 'unknown',
                                      expires_on=row['expires_on'], expiry_precision=row['expiry_precision'],
                                      unit_id=str(row['unit_id']) if row['unit_id'] is not None else None))
        alternatives = tuple(MealAlternativeToSave(
            recipe_id=alt['recipe_id'], servings=dish.target_portions, display_reason='苦手な人はこちら',
            member_ids=tuple(capture['member_ids'][ref] for ref in alt['member_refs']),
        ) for alt, dish in zip(selected['alternatives'], calc.dishes[1:], strict=True))
        location = ({'rank': index} if payload['kind'] == 'today'
                    else {'day': selected['day'], 'meal': selected['meal']})
        items.append(MealItemToSave(recipe_id=selected['recipe_id'], servings=calc.dishes[0].target_portions,
                                    reason=selected['reason'], alternatives=alternatives,
                                    stock_uses=tuple(uses),
                                    calculation_snapshot=_calculation_snapshot(
                                        selected, calc, payload, capture, uses,
                                        water[index - 1] if payload['kind'] == 'today' else water[0]),
                                    **location))
    three_days = payload['kind'] == 'three_days'
    cooking = water[0].cooking_water_ml if three_days else None
    if cooking is not None and cooking != cooking.to_integral_value():
        raise _InvalidProposal('COOKING_WATER_ROUNDING_PENDING')
    filled = {(s['day'], s['meal']) for s in selections} if three_days else set()
    # NO_SELECTION states only the observed empty slot; it does not invent a
    # shortage/dislike reason. This is not the final public reason-code contract.
    missing = tuple(MealUnfilledSlot(day=d, meal=m, reason_code='NO_SELECTION')
                    for d, m in _SLOTS if (d, m) not in filled) if three_days else ()
    status = 'not_found' if not items else ('partial' if three_days and len(items) < 9 else 'success')
    return MealProposalToSave(kind=payload['kind'], mode=payload['mode'], status=status,
                              items=tuple(items), unfilled_slots=missing,
                              cooking_water_ml=int(cooking) if cooking is not None else None)


class MealProposalService:
    def __init__(self, *, session_factory=SessionLocal):
        self.session_factory = session_factory

    async def generate(self, user: CurrentUser, *, kind: str, mode: str, max_results: int = 3, result_builder=None,
                       parent_deadline=None, before_commit=None, transaction_finalizer=None):
        if type(max_results) is not int or not 1 <= max_results <= 3:
            raise ValueError('Invalid internal candidate limit')
        if before_commit is not None and transaction_finalizer is not None:
            raise ValueError('A notification and a committing finalizer cannot share transaction ownership')
        try:
            processor = self._integrate if (max_results == 3 and result_builder is None
                                            and before_commit is None and transaction_finalizer is None) else partial(
                self._integrate, max_results=max_results, result_builder=result_builder, before_commit=before_commit,
                transaction_finalizer=transaction_finalizer)
            args = {'kind': kind, 'mode': mode}
            if parent_deadline is not None:
                args['parent_deadline'] = parent_deadline
            return await MealAgentService(session_factory=self.session_factory,
                                          result_processor=processor).generate(user, **args)
        except (SQLAlchemyError, DriverError):
            raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None

    def get_latest(self, user: CurrentUser, *, kind: str, mode: str):
        if not isinstance(user, CurrentUser):
            raise TypeError('Authenticated CurrentUser is required')
        try:
            with self.session_factory() as db:
                account = _account(db, user.uid)
                return MealProposalStore(db, account.household_id).get_latest(kind=kind, mode=mode)
        except (SQLAlchemyError, DriverError):
            raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None

    def _integrate(self, user, account, payload, capture, ledger, raw, deadline: MealDeadline,
                   *, max_results=3, result_builder=None, before_commit=None, transaction_finalizer=None,
                   request_id=None):
        calculations, water = (), ()
        # Boundary metadata is independent of whether a diagnostic sink ran.
        failure_stage, failure_code = 'domain_validation', 'DOMAIN_VALIDATION_FAILED'
        try:
            with self.session_factory() as db:
                with guard_meal_sql(db, deadline):
                    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
                        # Serialize this family's proposal replacement and recheck the
                        # server-derived snapshot under locks. No public expiry policy.
                        db.scalar(select(Household.id).where(Household.id == account.household_id).with_for_update())
                        db.scalars(select(FamilyMember.id).where(FamilyMember.household_id == account.household_id)
                                   .order_by(FamilyMember.id).with_for_update(read=True)).all()
                        db.scalars(select(StockItem.id).where(StockItem.household_id == account.household_id)
                                   .order_by(StockItem.id).with_for_update(read=True)).all()
                        current = {}
                        checked, data = prepare_input(db, user.uid, kind=payload['kind'], mode=payload['mode'],
                                                      deadline=deadline, capture=current, as_of=capture['as_of'])
                        if checked.household_id != account.household_id or data != payload or current != capture:
                            raise _InvalidProposal('INPUT_CHANGED')
                        selections = raw['formatted']['selections']
                        if payload['kind'] == 'today':
                            selections = selections[:max_results]
                        if payload['kind'] == 'three_days':
                            selections = sorted(selections, key=lambda s: (s['day'], _MEALS.index(s['meal'])))
                        selections = derive_alternative_recipients(selections, payload, ledger, deadline=deadline)
                        requests = _requests(selections, payload, ledger)
                        failure_stage, failure_code = 'calculation', 'CALCULATION_FAILED'
                        deadline.check()
                        stocks = _stocks(capture['stocks'])
                        calculations = (calculate_today(requests, stocks, whole_package_units=_PACKAGES)
                                        if payload['kind'] == 'today' else
                                        calculate_plan(requests, stocks, whole_package_units=_PACKAGES).meals)
                        if payload['kind'] == 'three_days':
                            # A non-package fractional MATERIAL allocation is
                            # not an agreed physical bag/box count. Recalculate
                            # with those lots unknown rather than carry invented
                            # fractional packages into later meals or round them.
                            unresolved = {use.stock_id for meal in calculations for use in meal.stock_usage_totals
                                          if use.amount != use.amount.to_integral_value()}
                            if unresolved:
                                uncertain = [replace(stock, available_amount=None,
                                                     unknown_reason='PACKAGE_CONSUMPTION_UNKNOWN')
                                             if stock.stock_id in unresolved else stock for stock in stocks]
                                calculations = calculate_plan(requests, uncertain, whole_package_units=_PACKAGES).meals
                        water = _water(capture['stocks'], calculations, payload)
                        deadline.check()
                        issues = tuple(dict.fromkeys(issue.code for meal in calculations for dish in meal.dishes
                                                     for ingredient in dish.ingredients for issue in ingredient.issues))
                        policy_pending = any(issue.reason and issue.reason.endswith('_PENDING')
                                             for meal in calculations for dish in meal.dishes
                                             for ingredient in dish.ingredients for issue in ingredient.issues)
                        if policy_pending:
                            return IntegratedMealProposal(raw, 'calculation_unknown', calculations, water,
                                                           diagnostics=issues, request_id=request_id,
                                                           failure_stage=failure_stage,
                                                           failure_code='CALCULATION_POLICY_PENDING')
                        # 12/4–5 agreement: shortage/unknown selections remain
                        # candidates, with explicit shortage/manual quantities.
                        # The cumulative calculator still prevents over-allocation.
                        failure_stage, failure_code = 'persistence_validation', 'PERSISTENCE_REPRESENTATION_INVALID'
                        recipes = {rid: RecipeSearchRecipe.model_validate(data)
                                   for rid, data in ledger['recipe_data'].items()}
                        recipe_unit_codes = {
                            ingredient.unit_code for recipe in recipes.values() for ingredient in recipe.ingredients
                            if ingredient.unit_code is not None
                        }
                        unit_names = load_unit_names(db, recipe_unit_codes)
                        persistence_capture = dict(capture, _recipes=recipes, _unit_names=unit_names)
                        to_save = _persistence_data(selections, calculations, water, payload, persistence_capture)
                        deadline.check()
                        failure_stage, failure_code = 'persistence', 'PERSISTENCE_VALIDATION_FAILED'
                        saved = MealProposalStore(db, account.household_id).replace_latest(to_save)
                        integrated = IntegratedMealProposal(
                            raw, 'verified', calculations, water, saved, recipes=recipes,
                            stock_unit_codes={str(row['stock_id']): row['unit_code'] for row in capture['stocks']},
                            unit_names=unit_names,
                            member_count=len(payload['members']),
                            member_age_groups={
                                capture['member_ids'][member['member_ref']]: member['age_group']
                                for member in payload['members']
                            },
                            baby_stocks=_baby_stocks(capture['stocks'], payload),
                            request_id=request_id)
                        failure_stage, failure_code = 'public_projection', 'PUBLIC_PROJECTION_FAILED'
                        presentation = result_builder(integrated) if result_builder is not None else None
                        failure_stage, failure_code = 'persistence', 'PERSISTENCE_VALIDATION_FAILED'
                        if before_commit is not None or transaction_finalizer is not None:
                            context = ProposalCommitContext(
                                account.household_id, saved.kind, saved.status, saved.plan_id,
                                tuple(item.suggestion_id for item in saved.items))
                            if before_commit is not None:
                                _run_before_commit(db, context, deadline, before_commit)
                            else:
                                # All proposal writes and public JSON validation
                                # precede the shared helper's final root commit.
                                db.flush()
                                deadline.check()
                                transaction_finalizer(db, context, deadline)
                                if db.in_transaction():
                                    raise RuntimeError('Proposal finalizer must close its transaction')
                        deadline.check()
                # Remove connection listeners before commit releases it. A
                # commit already in flight cannot be preempted by Python cancellation.
                deadline.check()
                if transaction_finalizer is None:
                    db.commit()
                elif hasattr(transaction_finalizer, 'confirm_commit'):
                    transaction_finalizer.confirm_commit(
                        outcome='released' if context.status == 'not_found' else 'completed'
                    )
                elif getattr(transaction_finalizer, '__self__', None) is not None and hasattr(
                        transaction_finalizer.__self__, 'confirm_commit'):
                    transaction_finalizer.__self__.confirm_commit(
                        outcome='released' if context.status == 'not_found' else 'completed'
                    )
                deadline.check()
        except (_InvalidProposal, AlternativeAssignmentError) as error:
            diagnostic_logged = error.check is not None
            if error.check is not None:
                try:
                    logger.warning(
                        'Meal proposal domain validation failed: code=%s check=%s request_id=%s',
                        error.code,
                        error.check,
                        request_id,
                    )
                except Exception:
                    # A diagnostic sink must not replace the validation result.
                    pass
            status = 'calculation_unknown' if str(error).endswith('_PENDING') else 'validation_failed'
            return IntegratedMealProposal(
                raw, status, calculations, water, diagnostics=(str(error),),
                request_id=request_id, diagnostic_logged=diagnostic_logged,
                failure_stage=failure_stage, failure_code=error.code)
        except ValidationError:
            return IntegratedMealProposal(raw, 'validation_failed', calculations, water,
                                           diagnostics=('PERSISTENCE_REPRESENTATION_INVALID',),
                                           request_id=request_id,
                                           failure_stage=failure_stage, failure_code=failure_code)
        except MissingUnitMasterError:
            raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None
        except (SQLAlchemyError, DriverError):
            raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None
        return replace(integrated, presentation=presentation)
