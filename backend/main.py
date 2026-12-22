import psycopg
import redis
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from config import require_env
from core.cors import register_cors
from core.errors import register_error_handlers

app = FastAPI()
register_error_handlers(app)
register_cors(app)

DATABASE_URL = require_env("DATABASE_URL")
REDIS_URL = require_env("REDIS_URL")

# Preserve fail-fast setting validation before importing DB-backed routes.
from routers import (  # noqa: E402
    billing,
    billing_webhook,
    family,
    food_tags,
    internal_recipes,
    me,
    meal_suggestions,
    meal_plans,
    photo_scan,
    recipe_completion,
    recipe_detail,
    shopping_lists,
    stock_options,
    stock_tags,
    stock_templates,
    stocks,
)

app.include_router(me.router)
app.include_router(meal_suggestions.router)
app.include_router(meal_plans.router)
app.include_router(stocks.router)
app.include_router(stock_tags.router)
app.include_router(stock_options.router)
app.include_router(internal_recipes.router)
app.include_router(stock_templates.router)
app.include_router(family.router)
app.include_router(billing.router)
app.include_router(billing_webhook.router)
app.include_router(food_tags.router)
app.include_router(recipe_completion.router)
app.include_router(recipe_detail.router)
app.include_router(photo_scan.router)
app.include_router(shopping_lists.router)


@app.get("/health")
def health():
    checks = {}

    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=3) as connection:
            connection.execute("SELECT 1")
        checks["postgres"] = "ok"
    except Exception:
        checks["postgres"] = "error"

    try:
        client = redis.Redis.from_url(
            REDIS_URL,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        client.ping()
        client.close()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "error"

    is_healthy = all(result == "ok" for result in checks.values())
    return JSONResponse(
        status_code=200 if is_healthy else 503,
        content={"status": "ok" if is_healthy else "error", **checks},
    )
