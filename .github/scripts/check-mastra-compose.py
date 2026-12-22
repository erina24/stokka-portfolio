"""Validate the meal-agent Compose wiring without reading the developer's .env."""

import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]
ENV = {
    key: os.environ[key]
    for key in ("PATH", "HOME", "DOCKER_CONFIG", "SYSTEMROOT")
    if key in os.environ
}
ENV.update(
    POSTGRES_PASSWORD="dummy-postgres",
    MEAL_CONTEXT_SIGNING_KEY="dummy-signing-key",
    MASTRA_INTERNAL_TOKEN="dummy-internal-token",
    OPENROUTER_API_KEY="dummy-openrouter",
    STRIPE_SECRET_KEY="dummy-stripe",
    STRIPE_WEBHOOK_SECRET="dummy-stripe-webhook",
)


def services(*options, **overrides):
    result = subprocess.run(
        ["docker", "compose", "--env-file", os.devnull, *options, "config", "--format", "json"],
        cwd=ROOT,
        env={**ENV, **overrides},
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    return json.loads(result.stdout)["services"]


def check_compose():
    default = services()
    assert set(default) == {"postgres", "redis", "backend", "frontend"}
    assert default["backend"]["environment"]["MEAL_AGENT_ENABLED"] == "0"
    assert services(MEAL_AGENT_ENABLED="")["backend"]["environment"]["MEAL_AGENT_ENABLED"] == "0"
    profile_only = services("--profile", "meal-agent")
    assert profile_only["backend"]["environment"]["MEAL_AGENT_ENABLED"] == "0"

    enabled = services("--profile", "meal-agent", MEAL_AGENT_ENABLED="1")
    assert set(enabled) == {*default, "mastra"}
    backend = enabled["backend"]
    mastra = enabled["mastra"]
    assert set(backend["depends_on"]) == {"postgres", "redis"}
    assert not mastra.get("depends_on")
    assert not mastra.get("ports")
    assert mastra.get("profiles") == ["meal-agent"]
    assert Path(mastra["build"]["context"]) == ROOT / "mastra"
    assert "/health/ready" in " ".join(mastra["healthcheck"]["test"])
    assert backend["environment"]["MEAL_AGENT_ENABLED"] == "1"
    assert (
        backend["environment"]["MASTRA_GENERATE_URL"]
        == "http://mastra:4111/internal/v1/meal-proposals"
    )
    assert backend["environment"]["MEAL_TOTAL_TIMEOUT_SECONDS"] == "240"
    assert (
        mastra["environment"]["BACKEND_RECIPE_SEARCH_URL"]
        == "http://backend:8000/internal/v1/recipes/search"
    )
    assert mastra["environment"]["PORT"] == "4111"
    default_model = "openrouter/google/gemma-4-26b-a4b-it"
    assert mastra["environment"]["MEAL_AGENT_MODEL"] == default_model, "unset model must use the default"
    for supplied, expected in (
        ("", default_model),
        ("openrouter/example/test-model", "openrouter/example/test-model"),
        ("   ", "   "),
    ):
        configured = services("--profile", "meal-agent", MEAL_AGENT_MODEL=supplied)
        assert configured["mastra"]["environment"]["MEAL_AGENT_MODEL"] == expected
    for service in ("backend", "mastra"):
        assert enabled[service]["environment"]["MEAL_AGENT_TIMEOUT_SECONDS"] == "220"

    for value in ("development", "production", "", "invalid-log-env"):
        configured = services("--profile", "meal-agent", LOG_ENV=value)
        for service in ("backend", "mastra"):
            assert configured[service]["environment"]["LOG_ENV"] == (value or "production")
        assert "LOG_ENV" not in configured["frontend"]["environment"]
    assert enabled["backend"]["environment"]["LOG_ENV"] == "production"
    assert enabled["mastra"]["environment"]["LOG_ENV"] == "production"

    secret_recipients = {
        "MEAL_CONTEXT_SIGNING_KEY": {"backend"},
        "MASTRA_INTERNAL_TOKEN": {"backend", "mastra"},
        "OPENROUTER_API_KEY": {"backend", "mastra"},
        "STRIPE_SECRET_KEY": {"backend"},
        "STRIPE_WEBHOOK_SECRET": {"backend"},
    }
    for key, expected in secret_recipients.items():
        actual = set()
        for name, service in enabled.items():
            env = service.get("environment", {})
            if key in env:
                actual.add(name)
                assert env[key] == ENV[key], (key, name)
            assert ENV[key] not in service.get("build", {}).get("args", {}).values(), (key, name)
            assert all(
                value != ENV[key] for field, value in env.items() if field.startswith("NEXT_PUBLIC_")
            )
        assert actual == expected, key


if __name__ == "__main__":
    check_compose()
    print("Mastra Compose configuration checks passed (dummy values only).")
