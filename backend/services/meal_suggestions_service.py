"""Public today/three-day projection + shared quota connection (#151).

Production reserves before AI and finalizes proposal/quota in one transaction.
Explicitly injected usage_runner is retained for isolated existing tests only.
"""

import asyncio
import json
import logging
from decimal import Decimal

from sqlalchemy import select

from core.auth import CurrentUser
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from core.meal_deadline import MealDeadline, MealWorkCancelled, guard_meal_sql
from models import FamilyMember, Household
from schemas.meal_suggestions import (AdditionalIngredient, MealWater, SuggestedAlternative,
                                      SuggestedMeal, SuggestedStockUse, TodayMealResponse)
from services.family_service import is_family_setup_complete
from services.mastra_client import MastraConnectionError, MastraResponseError, MastraTimeoutError
from services.meal_agent import MealAgentSettings
from services.meal_agent_scope import _account
from services.meal_audience import age_group_counts as _age_group_counts
from services.meal_display import (format_decimal, format_quantity, format_shortage_quantity,
                                   meal_display_name)
from services.meal_proposal_integration import MealProposalService
from services.meal_usage import MealUsageReservation
from schemas.meal_plans import (BabyStock, PlannedMeal, PlanShortage, PlanStockTotal,
                                PlannedAlternative, PlanWater, ThreeDayMealResponse, UnfilledSlot)


logger = logging.getLogger(__name__)


def _public_502_exception(result, *, kind):
    exception = ApiException(
        502,
        'AI_OUTPUT_INVALID',
        '提案内容を確認できませんでした。もう一度お試しください',
    )
    exception.request_id = getattr(result, 'request_id', None)
    exception.diagnostic_logged = getattr(result, 'diagnostic_logged', False)
    exception.stage = getattr(result, 'failure_stage', 'unknown')
    exception.internal_code = getattr(result, 'failure_code', 'UNKNOWN_FAILURE')
    exception.plan_saved = getattr(result, 'saved', None) is not None
    exception.kind = kind
    return exception


def _log_fixed_502(*, kind, mode, stage, internal_code, request_id, reservation, plan_saved):
    try:
        logger.warning(json.dumps({
            'event': 'meal_suggestion_502',
            'kind': kind,
            'mode': mode,
            'stage': stage,
            'internal_code': internal_code,
            'request_id': request_id,
            'reservation': reservation,
            'plan_saved': plan_saved,
        }, ensure_ascii=False))
    except Exception:
        pass


def build_today_response(result, *, kind='today'):
    """Project explicit code results before commit; never expose raw AI/private IDs."""
    if result.saved is None or result.domain_status != 'verified':
        if 'INPUT_CHANGED' in result.diagnostics:
            raise ApiException(409, 'STOCK_CONFLICT', '在庫や家族の条件が更新されています。もう一度お試しください')
        raise _public_502_exception(result, kind=kind)
    candidates = []
    for item, _ in zip(result.saved.items, result.calculations, strict=True):
        recipe = result.recipes[item.recipe_id]
        snapshot = item.calculation_snapshot
        if snapshot is None:
            raise ValueError('Verified today proposal is missing its calculation snapshot')
        additional = [AdditionalIngredient(name=row.name, quantity_text=row.quantity_text)
                      for row in snapshot.additional_ingredients]
        candidates.append(SuggestedMeal(
            suggestion_id=item.suggestion_id, recipe_id=item.recipe_id, recipe_name=recipe.name,
            servings=item.servings, cooking_minutes=recipe.cook_minutes, reason=item.reason,
            age_group_counts=item.age_group_counts or _age_group_counts(snapshot.member_ids, result.member_age_groups),
            nutrition_groups=[code for code, active in [('staple', recipe.has_staple),
                              ('protein', recipe.has_protein), ('vegetable', recipe.has_vegetable)] if active],
            no_fire=not recipe.uses_fire and not recipe.uses_microwave,
            no_cooking_water=not recipe.uses_cooking_water and recipe.cooking_water_ml == 0,
            stock_uses=[SuggestedStockUse(
                stock_id=use.stock_id, stock_version=use.stock_version, stock_name=use.stock_name,
                expires_on=use.expires_on, expiry_precision=use.expiry_precision, quantity=use.quantity,
                unit_code=result.stock_unit_codes[use.stock_id], calculation_status=use.calculation_status,
            ) for use in item.stock_uses],
            additional_ingredients=additional,
            alternatives=[SuggestedAlternative(
                member_ids=list(alt.member_ids), display_reason=alt.display_reason, recipe_id=alt.recipe_id,
                recipe_name=result.recipes[alt.recipe_id].name, servings=alt.servings,
                age_group_counts=alt.age_group_counts or _age_group_counts(alt.member_ids, result.member_age_groups),
            ) for alt in item.alternatives],
        ))
    water = result.water[0]
    if water.stock_ml is None:
        status = 'partial' if water.known_sources else 'unknown'
        message = 'ストックの水容量を確認してください'
    else:
        status = 'verified'
        missing = water.reference_shortage_ml
        message = ('水があと' + format_decimal(missing / Decimal('1000')) + 'L必要です'
                   if missing > 0 else '3日分の水の目安を満たしています')
    response = TodayMealResponse(
        status=result.saved.status, suggestions=candidates, member_count=result.member_count,
        water=MealWater(reference_period_days=3, reference_required_ml=water.reference_ml,
                        stock_available_ml=water.stock_ml, stock_known_ml=water.known_ml,
                        shortage_ml=water.reference_shortage_ml, calculation_status=status, message=message),
        message='今日のごはんの候補です' if candidates else '条件に合うレシピが見つかりませんでした',
    )
    response.model_dump_json()  # Validate JSON serialization before persistence commit.
    return response


def build_three_day_response(result):
    if result.saved is None or result.domain_status != 'verified':
        # Reuse the same verified-failure mapping, without adopting a bad plan.
        return build_today_response(result, kind='three_days')
    plan = result.saved
    meals, shortages, totals = [], [], {}
    for item, calculation in zip(plan.items, result.calculations, strict=True):
        recipe = result.recipes[item.recipe_id]
        snapshot = item.calculation_snapshot
        if snapshot is None:
            raise ValueError('Verified three-day proposal is missing its calculation snapshot')
        meals.append(PlannedMeal(
            day=item.day, meal=item.meal, suggestion_id=item.suggestion_id, recipe_id=item.recipe_id,
            recipe_name=recipe.name, servings=item.servings,
            age_group_counts=item.age_group_counts or _age_group_counts(snapshot.member_ids, result.member_age_groups),
            alternatives=[PlannedAlternative(
                member_ids=list(a.member_ids), display_reason=a.display_reason,
                recipe_id=a.recipe_id, recipe_name=result.recipes[a.recipe_id].name, servings=a.servings,
                age_group_counts=a.age_group_counts or _age_group_counts(a.member_ids, result.member_age_groups),
            ) for a in item.alternatives],
            nutrition_groups=[code for code, active in [('staple', recipe.has_staple),
                              ('protein', recipe.has_protein), ('vegetable', recipe.has_vegetable)] if active],
            no_fire=not recipe.uses_fire and not recipe.uses_microwave,
            no_cooking_water=not recipe.uses_cooking_water and recipe.cooking_water_ml == 0,
            cooking_water_ml=calculation.cooking_water_ml,
        ))
        for use in item.stock_uses:
            unit = result.stock_unit_codes[use.stock_id]
            value = totals.get(use.stock_id)
            if value is None:
                totals[use.stock_id] = dict(stock_id=use.stock_id, stock_name=use.stock_name,
                                           expires_on=use.expires_on, quantity=use.quantity, unit_code=unit,
                                           calculation_status=use.calculation_status)
            else:
                if (value['stock_name'], value['expires_on'], value['unit_code']) != (use.stock_name, use.expires_on, unit):
                    raise ValueError('Inconsistent stock snapshots within one plan')
                value['quantity'] = (None if value['quantity'] is None or use.quantity is None
                                     else value['quantity'] + use.quantity)
                if value['quantity'] is None:
                    value['calculation_status'] = 'unknown'
        for shortage in snapshot.shortages:
            unknown = shortage.calculation_status == 'unknown'
            label = f'{item.day}日目 {meal_display_name(item.meal)}: {shortage.name}'
            message = (label + 'は量を確認し、調理後に残量を更新してください' if unknown else
                       label + 'があと' + format_shortage_quantity(
                           shortage.missing_quantity, shortage.unit_code, result.unit_names)
                       + '必要です')
            # Snapshot display rows retain the same per-meal grouping as detail;
            # stock IDs/physical consumption are supplied separately and unchanged.
            shortages.append(PlanShortage(kind='ingredient', stock_id=None, stock_name=None, expires_on=None,
                                          missing_quantity=shortage.missing_quantity, unit_code=shortage.unit_code,
                                          calculation_status=shortage.calculation_status, message=message))
    water = result.water[0]
    if water.stock_ml is None:
        # Cooking demand was computed from registered recipes even if all
        # water-stock capacities are unknown. Do not infer this from a zero alone.
        status = 'partial' if water.known_sources or result.calculations else 'unknown'
        message = 'ストックの水容量を確認してください'
    else:
        status = 'verified'
        missing = water.reference_shortage_ml
        message = ('水があと' + format_decimal(missing / Decimal('1000')) + 'L必要です'
                   if missing > 0 else '3日分の水の目安を満たしています')
    if water.cooking_shortage_ml is not None and water.cooking_shortage_ml > 0:
        message += '。調理用の水があと' + format_quantity(water.cooking_shortage_ml, 'ml') + '必要です'
    response = ThreeDayMealResponse(
        status=plan.status, plan_id=plan.plan_id, mode=plan.mode, requested_meals=9, planned_meals=len(meals),
        member_count=result.member_count, meals=meals,
        stock_usage_totals=[PlanStockTotal(**totals[sid]) for sid in sorted(totals, key=int)], shortages=shortages,
        water=PlanWater(reference_period_days=3, reference_required_ml=water.reference_ml, stock_available_ml=water.stock_ml,
                        stock_known_ml=water.known_ml, shortage_ml=water.reference_shortage_ml,
                        cooking_required_ml=water.cooking_water_ml, cooking_known_ml=water.cooking_water_ml,
                        calculation_status=status, message=message),
        baby_stocks=None if result.baby_stocks is None else [BabyStock(**row) for row in result.baby_stocks],
        unfilled_slots=[UnfilledSlot(day=s.day, meal=s.meal, reason_code=s.reason_code) for s in plan.unfilled_slots],
        message='9食の提案です' if len(meals) == 9 else (f'{len(meals)}食まで組めました' if meals else
                                                        '条件に合うレシピが見つかりませんでした'),
    )
    response.model_dump_json()  # All projection errors precede proposal/quota commit.
    return response


class MealSuggestionsService:
    def __init__(self, *, integration=None, usage_runner=None):
        self.integration = integration or MealProposalService()
        self.usage_runner = usage_runner

    def _require_family(self, user, deadline):
        with self.integration.session_factory() as db, guard_meal_sql(db, deadline):
            account = _account(db, user.uid)
            household = db.get(Household, account.household_id)
            member = db.scalar(select(FamilyMember.id).where(FamilyMember.household_id == account.household_id).limit(1))
            if not is_family_setup_complete(household.cooking_time_minutes, int(member is not None)):
                raise ApiException(409, 'FAMILY_NOT_CONFIGURED', '家族の条件を入力してください')

    async def generate(self, user: CurrentUser, *, max_results: int = 3):
        if type(max_results) is not int or not 1 <= max_results <= 3:
            raise ValueError('Invalid candidate limit')
        return await self._generate(user, kind='today', mode='normal', max_results=max_results,
                                    result_builder=build_today_response)

    async def generate_plan(self, user: CurrentUser, *, mode: str):
        if mode not in ('normal', 'no_fire', 'no_cooking_water'):
            raise ValueError('Invalid server plan mode')
        return await self._generate(user, kind='three_days', mode=mode, max_results=3,
                                    result_builder=build_three_day_response)

    async def _generate(self, user, *, kind, mode, max_results, result_builder):
        if not isinstance(user, CurrentUser):
            raise ValueError('Authenticated CurrentUser is required')
        # Whole public boundary also covers family checks and shared reservation work
        # and JSON projection. The Agent retains its own cooperative SQL guards.
        deadline = None
        reservation = None
        diagnostic = None
        plan_saved = 'unknown'
        request_id = None
        try:
            settings = MealAgentSettings.from_env()
            deadline = MealDeadline(settings.total_seconds)
            async with asyncio.timeout(deadline.remaining()):
                await asyncio.to_thread(self._require_family, user, deadline)
                deadline.check()
                if self.usage_runner is None:
                    reservation = MealUsageReservation(self.integration.session_factory, kind=kind)
                    await reservation.reserve(user, deadline)
                    deadline.check()

                async def operation():
                    nonlocal request_id, plan_saved
                    options = dict(max_results=max_results, result_builder=result_builder,
                                   parent_deadline=deadline)
                    if reservation is not None:
                        options['transaction_finalizer'] = reservation.finalize
                    result = await self.integration.generate(user, kind=kind, mode=mode, **options)
                    request_id = getattr(result, 'request_id', request_id)
                    deadline.check()
                    if result.presentation is None:
                        return result_builder(result)
                    return result.presentation

                response = (await operation() if self.usage_runner is None
                            else await self.usage_runner(user, operation))
                if reservation is not None:
                    plan_saved = getattr(response, 'status', None) != 'not_found'
                if reservation is not None and reservation.state == 'commit_pending':
                    reservation.confirm_commit(
                        outcome='released' if getattr(response, 'status', None) == 'not_found'
                        else 'completed',
                    )
                if reservation is not None and not reservation.finished:
                    raise RuntimeError('Proposal was not finalized with shared quota')
                deadline.check()
                response.model_dump_json()
                deadline.check()
                return response
        except ApiException as error:
            if error.code in ('MEAL_AGENT_DISABLED', 'MEAL_AGENT_NOT_READY'):
                raise ApiException(503, 'AI_SERVICE_UNAVAILABLE', '現在、食事提案を利用できません') from None
            if error.status_code == 502:
                request_id = getattr(error, 'request_id', request_id)
                plan_saved = getattr(error, 'plan_saved', plan_saved)
                diagnostic = {
                    'kind': kind,
                    'mode': mode,
                    'stage': getattr(error, 'stage', 'unknown'),
                    'internal_code': getattr(error, 'internal_code', 'UNKNOWN_FAILURE'),
                    'request_id': request_id,
                    'plan_saved': plan_saved,
                }
            raise
        except (TimeoutError, MastraTimeoutError):
            raise ApiException(504, 'AI_SERVICE_UNAVAILABLE', '食事提案がタイムアウトしました') from None
        except MastraResponseError as error:
            public_error = ApiException(502, 'AI_OUTPUT_INVALID', '提案の形式を確認できませんでした')
            public_error.request_id = getattr(error, 'request_id', request_id)
            public_error.stage = getattr(error, 'stage', 'mastra_response')
            public_error.internal_code = getattr(error, 'internal_code', 'MASTRA_RESPONSE_ERROR')
            public_error.plan_saved = False
            plan_saved = False
            diagnostic = {
                'kind': kind,
                'mode': mode,
                'stage': public_error.stage,
                'internal_code': public_error.internal_code,
                'request_id': public_error.request_id,
                'plan_saved': plan_saved,
            }
            raise public_error from None
        except MastraConnectionError:
            raise ApiException(503, 'AI_SERVICE_UNAVAILABLE', '現在、食事提案を利用できません') from None
        except MealWorkCancelled:
            raise asyncio.CancelledError from None
        except Exception:
            raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None
        finally:
            if deadline is not None:
                deadline.cancel()
            if reservation is not None:
                try:
                    await reservation.cleanup()
                except Exception:
                    # Never leak raw SQL or replace the primary 409/429/AI error.
                    # An unreleased reserved row stops consuming a slot at its
                    # existing shared expiry; it is never marked completed here.
                    logger.error('Meal reservation cleanup failed')
            if diagnostic is not None:
                diagnostic['reservation'] = (
                    reservation.state if reservation is not None else 'none'
                )
                _log_fixed_502(
                    kind=diagnostic['kind'],
                    mode=diagnostic['mode'],
                    stage=diagnostic['stage'],
                    internal_code=diagnostic['internal_code'],
                    request_id=diagnostic['request_id'],
                    reservation=diagnostic['reservation'],
                    plan_saved=diagnostic['plan_saved'],
                )
