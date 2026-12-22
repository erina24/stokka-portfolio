"""Redis cache primitives for internal recipe search (Issue #21).

The caller must authenticate the household, obtain a DB master generation under
the agreed transaction/locking protocol, and record even cache hits in the
request ledger. The scoped-search adapter owns those responsibilities; this
module only handles cache keys, validated values, TTL, and Redis fallback.
"""

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import os
import re

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from core.meal_deadline import MealDeadline
from schemas.recipe_search import RecipeSearchCriteria, RecipeSearchResult

_TTL_SECONDS = 300
_SOCKET_TIMEOUT_SECONDS = 0.2
_MAX_VALUE_BYTES = 4 * 1024 * 1024
_NAMESPACE = re.compile(r'[A-Za-z0-9_-]{1,64}\Z')


def _namespace(value):
    if type(value) is not str or not _NAMESPACE.fullmatch(value):
        raise ValueError('A separate cache namespace is required for each environment/database')
    return value


@dataclass(frozen=True)
class RecipeSearchCacheQuery:
    """Trusted caller inputs, never an HTTP/model-provided household or generation.

    cooking_time_minutes is only a key component, not an implementation of #183
    filtering. The adapter must pass the same effective conditions to DB search.
    """

    household_id: int
    master_generation: int
    stock_subcategory_codes: list[str] | tuple[str, ...]
    mode: str = 'normal'
    cooking_time_minutes: int | None = None

    def __post_init__(self):
        for value, upper in ((self.household_id, 9223372036854775807),
                             (self.master_generation, 2147483647)):
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError('Household and master generation must be positive DB-range integers')
        if type(self.stock_subcategory_codes) not in (list, tuple):
            raise TypeError('Stock subcategory codes must be a list or tuple')
        criteria = RecipeSearchCriteria(stock_subcategory_codes=list(self.stock_subcategory_codes), mode=self.mode)
        object.__setattr__(self, 'stock_subcategory_codes', tuple(sorted(set(criteria.stock_subcategory_codes))))
        if self.cooking_time_minutes is not None and (
            type(self.cooking_time_minutes) is not int or self.cooking_time_minutes < 0
        ):
            raise ValueError('Cooking time must be a nonnegative integer or None')

    def key(self, namespace: str) -> str:
        conditions = json.dumps({
            'stock_subcategory_codes': self.stock_subcategory_codes, 'mode': self.mode,
            'cooking_time_minutes': self.cooking_time_minutes,
        }, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        digest = hashlib.sha256(conditions.encode('utf-8')).hexdigest()
        return (f'rs:{_namespace(namespace)}:recipe-search:v1:h:{self.household_id}'
                f':g:{self.master_generation}:q:{digest}')


def _validated_result(data) -> RecipeSearchResult:
    # Validate JSON rather than Python dicts: strict Decimal accepts its exact
    # JSON string representation, without introducing a float conversion.
    result = RecipeSearchResult.model_validate_json(json.dumps(data, ensure_ascii=False, allow_nan=False))
    ids = {r.id for r in result.recipes}
    candidates = set(result.candidate_ids)
    targets = {r.alternative_recipe_id for r in result.alternative_relations}
    pairs = {(r.recipe_id, r.alternative_recipe_id) for r in result.alternative_relations}
    if (len(ids) != len(result.recipes) or len(candidates) != len(result.candidate_ids)
            or ids != candidates | targets or len(pairs) != len(result.alternative_relations)
            or any(r.recipe_id not in candidates or r.recipe_id == r.alternative_recipe_id
                   for r in result.alternative_relations)):
        raise ValueError('Inconsistent cached recipe references')
    return result


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def _reject_non_integer(_value):
    # This contract has JSON integers and exact Decimal strings, no floats or
    # NaN/Infinity. Reject rather than round/repair a corrupted cached amount.
    raise ValueError('Unexpected JSON numeric representation')


class RecipeSearchCache:
    """Owns an optional Redis client; close it when the future caller shuts down.

    Redis failure is a cache miss, never an empty recipe result. A DB loader's
    exceptions propagate unchanged. No secrets, payloads or exception text are
    logged. A namespace is explicit so test/development databases cannot collide.
    """

    def __init__(self, client: redis.Redis | None, *, namespace: str):
        self.client = client
        self.namespace = _namespace(namespace)

    @classmethod
    def from_env(cls, *, namespace: str):
        _namespace(namespace)
        url = os.getenv('REDIS_URL')
        client = None
        if url and url.strip():
            try:
                client = redis.Redis.from_url(
                    url, decode_responses=False,
                    socket_timeout=_SOCKET_TIMEOUT_SECONDS, socket_connect_timeout=_SOCKET_TIMEOUT_SECONDS,
                    retry=Retry(NoBackoff(), 0), retry_on_error=[],
                )
            except (redis.RedisError, OSError, ValueError, TypeError):
                pass
        return cls(client, namespace=namespace)

    def get_or_load(self, query: RecipeSearchCacheQuery, loader: Callable[[], RecipeSearchResult],
                    *, deadline: MealDeadline) -> RecipeSearchResult:
        deadline.check()
        key = query.key(self.namespace)
        if self.client is not None:
            try:
                raw = self.client.get(key)
            except (redis.RedisError, OSError):
                raw = None
            deadline.check()
            if raw is not None:
                try:
                    if isinstance(raw, str):
                        raw = raw.encode('utf-8')
                    if type(raw) is not bytes or len(raw) > _MAX_VALUE_BYTES:
                        raise ValueError('Invalid cache value')
                    envelope = json.loads(raw, object_pairs_hook=_unique_object,
                                          parse_float=_reject_non_integer, parse_constant=_reject_non_integer)
                    if type(envelope) is not dict or set(envelope) != {'key', 'result'} or envelope['key'] != key:
                        raise ValueError('Cache scope mismatch')
                    value = _validated_result(envelope['result'])
                except (ValueError, TypeError, RecursionError):
                    pass
                else:
                    deadline.check()
                    return value
        deadline.check()
        loaded = loader()
        deadline.check()
        if not isinstance(loaded, RecipeSearchResult):
            raise TypeError('DB loader must return RecipeSearchResult')
        value = _validated_result(loaded.model_dump(mode='json'))
        deadline.check()
        if self.client is not None:
            encoded = json.dumps({'key': key, 'result': value.model_dump(mode='json')},
                                 ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
            deadline.check()
            if len(encoded) <= _MAX_VALUE_BYTES:
                try:
                    self.client.set(key, encoded, ex=_TTL_SECONDS)
                except (redis.RedisError, OSError):
                    pass
        deadline.check()
        return value

    def close(self):
        if self.client is not None:
            try:
                self.client.close()
            except (redis.RedisError, OSError):
                pass
