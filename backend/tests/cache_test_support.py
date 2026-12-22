"""Per-test recipe cache isolation for standard unittest discovery."""

from os import environ
from unittest import mock
from uuid import uuid4

from services.recipe_search_cache import RecipeSearchCache


def isolate_recipe_search_cache(test_case):
    app_env = mock.patch.dict(environ, {"APP_ENV": f"test-{uuid4().hex}"})
    app_env.start()
    test_case.addCleanup(app_env.stop)

    caches = {}

    def cache_for_namespace(namespace):
        if namespace not in caches:
            caches[namespace] = RecipeSearchCache.from_env(namespace=namespace)
        return caches[namespace]

    factory = mock.patch(
        "services.meal_agent_scope._recipe_search_cache_for_namespace",
        side_effect=cache_for_namespace,
    )
    factory.start()
    test_case.addCleanup(factory.stop)
    test_case.addCleanup(lambda: [cache.close() for cache in caches.values()])
