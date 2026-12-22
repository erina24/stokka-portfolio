"""Isolated cache primitives; no real Redis, DB, authentication or AI calls."""

from decimal import Decimal
import json
import os
import unittest
from unittest.mock import Mock, patch

from redis.exceptions import ConnectionError, TimeoutError as RedisTimeoutError

from core.meal_deadline import MealDeadline, MealWorkCancelled
from schemas.recipe_search import RecipeSearchResult
from services.recipe_search_cache import RecipeSearchCache, RecipeSearchCacheQuery


def result():
    return RecipeSearchResult.model_validate_json(json.dumps({
        'candidate_ids': ['1'], 'alternative_relations': [], 'recipes': [{
            'id': '1', 'code': 'R001', 'name': '登録料理', 'servings': 1, 'cook_minutes': 10,
            'steps': ['確認する'], 'can_be_main_meal': True, 'cooking_method': '非加熱',
            'uses_fire': False, 'uses_microwave': False, 'uses_cooking_water': False,
            'cooking_water_ml': 0, 'has_staple': True, 'has_protein': False, 'has_vegetable': False,
            'note': None, 'ingredients': [{
                'id': '2', 'name': '材料', 'from_stock': True, 'category_major_code': 'staple',
                'category_minor_code': 'rice', 'amount': '0.010', 'unit_code': None,
            }], 'tags': [{'code': 'rice', 'name': 'ごはん', 'kind': 'ingredient', 'group_code': None}],
        }],
    }))


def query(**changes):
    return RecipeSearchCacheQuery(**({'household_id': 1, 'master_generation': 1,
                                     'stock_subcategory_codes': ['rice']} | changes))


class MemoryRedis:
    """Small Redis test double that exercises expiry, not a production fallback."""

    def __init__(self):
        self.values = {}
        self.now = 0

    def get(self, key):
        value, expires = self.values.get(key, (None, self.now))
        return value if expires > self.now else None

    def set(self, key, value, *, ex):
        self.values[key] = (value, self.now + ex)

    def close(self):
        pass


class RecipeSearchCacheTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.get.return_value = None
        self.cache = RecipeSearchCache(self.client, namespace='test')
        self.loader = Mock(side_effect=result)
        self.q = query()
        self.deadline = MealDeadline(10)

    def load(self, **changes):
        return self.cache.get_or_load(changes.get('query', self.q), self.loader,
                                      deadline=changes.get('deadline', self.deadline))

    def encoded(self):
        self.load()
        return self.client.set.call_args.args[1]

    def test_normalizes_only_order_and_duplicate_codes(self):
        a = query(stock_subcategory_codes=['future_food', 'rice', 'rice'])
        b = query(stock_subcategory_codes=['rice', 'future_food'])
        self.assertEqual(a.key('test'), b.key('test'))
        self.assertEqual(a.stock_subcategory_codes, ('future_food', 'rice'))

    def test_original_code_collection_cannot_mutate_the_key(self):
        codes = ['rice']
        q = query(stock_subcategory_codes=codes)
        codes.append('other')
        self.assertEqual(q.key('test'), self.q.key('test'))

    def test_every_search_scope_and_condition_changes_the_key(self):
        original = self.q.key('test')
        for changes in ({'household_id': 2}, {'master_generation': 2}, {'mode': 'no_fire'},
                        {'mode': 'no_cooking_water'}, {'stock_subcategory_codes': []},
                        {'cooking_time_minutes': 0}, {'cooking_time_minutes': 10}):
            with self.subTest(changes=changes):
                self.assertNotEqual(query(**changes).key('test'), original)
        self.assertNotEqual(self.q.key('another-db'), original)
        self.assertNotEqual(query(cooking_time_minutes=10).key('test'),
                            query(cooking_time_minutes=20).key('test'))

    def test_accepts_numeric_boundaries_without_string_or_bool_coercion(self):
        query(household_id=9223372036854775807, master_generation=2147483647, cooking_time_minutes=0)
        for name, values in [('household_id', [0, -1, True, '1', 9223372036854775808]),
                             ('master_generation', [0, -1, True, '1', 2147483648]),
                             ('cooking_time_minutes', [-1, True, '10', 1.5])]:
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises((ValueError, TypeError)):
                    query(**{name: value})

    def test_invalid_conditions_are_rejected_without_trimming_or_correction(self):
        for changes in ({'stock_subcategory_codes': 'rice'}, {'stock_subcategory_codes': [1]},
                        {'stock_subcategory_codes': ['']}, {'stock_subcategory_codes': ['  ']},
                        {'stock_subcategory_codes': ['x' * 31]}, {'mode': 'unknown'}, {'mode': None}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, TypeError)):
                query(**changes)
        self.assertNotEqual(query(stock_subcategory_codes=[' rice']).key('test'), self.q.key('test'))

    def test_namespace_is_required_and_cannot_inject_key_segments(self):
        for value in ('', 'a:b', 'a/b', 'x' * 65, None):
            with self.subTest(value=value), self.assertRaises((ValueError, TypeError)):
                RecipeSearchCache(self.client, namespace=value)

    def test_scoped_namespace_separates_environment_and_database_identity(self):
        from services.meal_agent_scope import _cache_namespace

        db = Mock()
        db.get_bind.return_value.url.render_as_string.return_value = (
            "postgresql+psycopg://user:***@db-host/first"
        )
        with patch.dict(os.environ, {"APP_ENV": "test-a"}):
            first = _cache_namespace(db)
        with patch.dict(os.environ, {"APP_ENV": "test-b"}):
            different_environment = _cache_namespace(db)
        with patch.dict(os.environ, {"APP_ENV": "test-a"}):
            db.get_bind.return_value.url.render_as_string.return_value = (
                "postgresql+psycopg://user:***@db-host/second"
            )
            different_database = _cache_namespace(db)

        self.assertNotEqual(first, different_environment)
        self.assertNotEqual(first, different_database)
        self.assertNotIn("db-host", first)

    def test_miss_loads_once_and_saves_with_exact_300_second_ttl(self):
        self.assertEqual(self.load(), result())
        self.loader.assert_called_once_with()
        self.client.set.assert_called_once()
        self.assertEqual(self.client.set.call_args.args[0], self.q.key('test'))
        self.assertEqual(self.client.set.call_args.kwargs, {'ex': 300})

    def test_hit_preserves_decimal_null_text_and_returns_fresh_objects(self):
        self.client.get.return_value = self.encoded()
        self.loader.reset_mock()
        first = self.load()
        self.assertEqual(first.recipes[0].ingredients[0].amount, Decimal('0.010'))
        self.assertIsNone(first.recipes[0].ingredients[0].unit_code)
        self.assertIsNone(first.recipes[0].tags[0].group_code)
        self.assertIsNone(first.recipes[0].note)
        self.assertEqual(first.recipes[0].name, '登録料理')
        first.recipes.clear()
        self.assertEqual(self.load(), result())
        self.loader.assert_not_called()

    def test_zero_results_are_cached_and_expire_at_300_seconds(self):
        client = MemoryRedis()
        cache = RecipeSearchCache(client, namespace='test')
        loader = Mock(return_value=RecipeSearchResult(candidate_ids=[], recipes=[], alternative_relations=[]))
        for instant, expected_calls in ((0, 1), (299, 1), (300, 2)):
            client.now = instant
            self.assertEqual(cache.get_or_load(self.q, loader, deadline=self.deadline).candidate_ids, [])
            self.assertEqual(loader.call_count, expected_calls)

    def test_other_household_generation_conditions_and_namespace_never_hit(self):
        client = MemoryRedis()
        cache = RecipeSearchCache(client, namespace='test')
        loader = Mock(side_effect=result)
        cache.get_or_load(self.q, loader, deadline=self.deadline)
        for q in (query(household_id=2), query(master_generation=2), query(cooking_time_minutes=10)):
            cache.get_or_load(q, loader, deadline=self.deadline)
        RecipeSearchCache(client, namespace='another-db').get_or_load(self.q, loader, deadline=self.deadline)
        self.assertEqual(loader.call_count, 5)

    def test_envelope_from_another_scope_is_rejected_even_under_the_requested_key(self):
        self.client.get.return_value = self.encoded()
        self.loader.reset_mock()
        self.load(query=query(household_id=2))
        self.loader.assert_called_once_with()

    def test_bad_json_utf8_duplicate_fields_and_nonfinite_values_fall_back(self):
        for raw in (b'{', b'\xff', b'null', b'[]', b'{"key":1,"key":2}',
                    b'{"result":NaN}', b'{}', 123, b'x' * (4 * 1024 * 1024 + 1)):
            with self.subTest(raw_type=type(raw).__name__, size=len(raw) if isinstance(raw, bytes) else 0):
                self.client.get.return_value = raw
                self.loader.reset_mock()
                self.assertEqual(self.load(), result())
                self.loader.assert_called_once_with()

    def test_invalid_schema_and_reference_integrity_fall_back(self):
        valid = json.loads(self.encoded())
        invalid = []
        for update in ({'candidate_ids': ['999']}, {'candidate_ids': ['1', '1']},
                       {'recipes': []}, {'recipes': valid['result']['recipes'] * 2},
                       {'alternative_relations': [{'recipe_id': '1', 'alternative_recipe_id': '999',
                                                    'dislike_tag_code': None}]}):
            invalid.append(valid | {'result': valid['result'] | update})
        wrong_type = json.loads(json.dumps(valid))
        wrong_type['result']['recipes'][0]['servings'] = '1'
        invalid.extend([wrong_type, valid | {'unexpected': True}])
        # Decimal values are persisted as strings. Corrupt JSON numbers must
        # not pass through a Python float and silently lose precision.
        encoded_number = json.dumps(valid).replace('"0.010"', '0.01000000000000000000000000001')
        self.client.get.return_value = encoded_number.encode()
        self.loader.reset_mock()
        self.assertEqual(self.load(), result())
        self.loader.assert_called_once_with()
        for value in invalid:
            with self.subTest(value=value):
                self.client.get.return_value = json.dumps(value).encode()
                self.loader.reset_mock()
                self.assertEqual(self.load(), result())
                self.loader.assert_called_once_with()

    def test_direct_alternatives_and_nullable_material_amount_round_trip(self):
        data = result().model_dump(mode='json')
        alternative = json.loads(json.dumps(data['recipes'][0]))
        alternative['id'] = '3'
        alternative['ingredients'][0]['amount'] = None
        data['recipes'].append(alternative)
        data['alternative_relations'] = [{'recipe_id': '1', 'alternative_recipe_id': '3',
                                         'dislike_tag_code': 'milk'}]
        self.loader.side_effect = None
        self.loader.return_value = RecipeSearchResult.model_validate_json(json.dumps(data))
        self.client.get.return_value = self.encoded()
        self.assertEqual(self.load(), self.loader.return_value)
        self.assertIsNone(self.load().recipes[1].ingredients[0].amount)

    def test_redis_read_connection_and_timeout_errors_fall_back_once(self):
        for error in (ConnectionError('private connection'), RedisTimeoutError('private timeout'), OSError('private')):
            with self.subTest(error=type(error).__name__):
                self.client.get.side_effect = error
                self.loader.reset_mock()
                self.assertEqual(self.load(), result())
                self.loader.assert_called_once_with()

    def test_redis_write_failure_does_not_replace_a_valid_db_result(self):
        self.client.set.side_effect = ConnectionError('private redis address')
        self.assertEqual(self.load(), result())
        self.loader.assert_called_once_with()

    def test_loader_failure_is_not_cached_retried_or_changed_to_empty(self):
        error = RuntimeError('synthetic db failure')
        self.loader.side_effect = error
        with self.assertRaises(RuntimeError) as caught:
            self.load()
        self.assertIs(caught.exception, error)
        self.loader.assert_called_once_with()
        self.client.set.assert_not_called()

    def test_invalid_loader_result_is_not_cached(self):
        for value in (None, {}, result().model_copy(update={'candidate_ids': ['999']})):
            self.loader.side_effect = None
            self.loader.return_value = value
            with self.subTest(value_type=type(value).__name__), self.assertRaises((ValueError, TypeError)):
                self.load()
            self.client.set.assert_not_called()

    def test_no_client_uses_only_loader(self):
        cache = RecipeSearchCache(None, namespace='test')
        self.assertEqual(cache.get_or_load(self.q, self.loader, deadline=self.deadline), result())
        self.loader.assert_called_once_with()

    def test_oversized_db_result_is_returned_without_cache_write(self):
        loaded = result()
        loaded.recipes[0].note = 'x' * (4 * 1024 * 1024)
        self.loader.side_effect = None
        self.loader.return_value = loaded
        self.assertEqual(self.load(), loaded)
        self.client.set.assert_not_called()

    def test_close_connection_failure_is_safe(self):
        self.client.close.side_effect = ConnectionError('private redis address')
        self.cache.close()

    def test_cancelled_deadline_starts_neither_redis_nor_loader(self):
        self.deadline.cancel()
        with self.assertRaises(MealWorkCancelled):
            self.load()
        self.client.get.assert_not_called()
        self.loader.assert_not_called()

    def test_expired_deadline_starts_neither_redis_nor_loader(self):
        clock = Mock(return_value=0)
        deadline = MealDeadline(1, clock=clock)
        clock.return_value = 2
        with self.assertRaises(TimeoutError):
            self.load(deadline=deadline)
        self.client.get.assert_not_called()
        self.loader.assert_not_called()

    def test_redis_timeout_after_deadline_does_not_start_db_fallback(self):
        clock = Mock(return_value=0)
        deadline = MealDeadline(1, clock=clock)
        def fail(_key):
            clock.return_value = 2
            raise RedisTimeoutError('synthetic')
        self.client.get.side_effect = fail
        with self.assertRaises(TimeoutError):
            self.load(deadline=deadline)
        self.loader.assert_not_called()

    def test_late_cache_hit_is_not_adopted(self):
        encoded = self.encoded()
        self.loader.reset_mock()
        clock = Mock(return_value=0)
        deadline = MealDeadline(1, clock=clock)
        def late(_key):
            clock.return_value = 2
            return encoded
        self.client.get.side_effect = late
        with self.assertRaises(TimeoutError):
            self.load(deadline=deadline)
        self.loader.assert_not_called()

    def test_late_loader_result_is_neither_cached_nor_adopted(self):
        clock = Mock(return_value=0)
        deadline = MealDeadline(1, clock=clock)
        def late():
            clock.return_value = 2
            return result()
        self.loader.side_effect = late
        with self.assertRaises(TimeoutError):
            self.load(deadline=deadline)
        self.client.set.assert_not_called()

    def test_deadline_is_checked_after_json_validation_and_cache_write(self):
        encoded = self.encoded()
        self.client.reset_mock()
        self.client.get.return_value = encoded
        clock = Mock(return_value=0)
        deadline = MealDeadline(1, clock=clock)
        from services import recipe_search_cache as module
        original = module._validated_result
        def late(data):
            value = original(data)
            clock.return_value = 2
            return value
        with patch.object(module, '_validated_result', side_effect=late), self.assertRaises(TimeoutError):
            self.load(deadline=deadline)
        clock.return_value = 0
        self.client.get.return_value = None
        self.client.set.side_effect = lambda *_args, **_kwargs: setattr(clock, 'return_value', 2)
        with self.assertRaises(TimeoutError):
            self.load(deadline=deadline)

    def test_from_env_uses_existing_url_with_bounded_timeouts_and_no_retry(self):
        with patch.dict('os.environ', {'REDIS_URL': 'redis://cache.example:6379/0'}), \
                patch('services.recipe_search_cache.redis.Redis.from_url', return_value=self.client) as factory:
            cache = RecipeSearchCache.from_env(namespace='test')
        kwargs = factory.call_args.kwargs
        self.assertEqual(factory.call_args.args, ('redis://cache.example:6379/0',))
        self.assertEqual((kwargs['socket_timeout'], kwargs['socket_connect_timeout']), (0.2, 0.2))
        self.assertEqual(kwargs['retry'].get_retries(), 0)
        self.assertEqual(cache.get_or_load(self.q, self.loader, deadline=self.deadline), result())
        cache.close()
        self.client.close.assert_called_once_with()

    def test_missing_url_or_factory_failure_bypasses_cache_without_secret_output(self):
        for environment in ({}, {'REDIS_URL': ''}, {'REDIS_URL': 'redis://private-invalid'}):
            with self.subTest(configured=bool(environment)), patch.dict('os.environ', environment, clear=True), \
                    patch('services.recipe_search_cache.redis.Redis.from_url', side_effect=ValueError('private')):
                cache = RecipeSearchCache.from_env(namespace='test')
                self.assertEqual(cache.get_or_load(self.q, self.loader, deadline=self.deadline), result())
                cache.close()


if __name__ == '__main__':
    unittest.main()
