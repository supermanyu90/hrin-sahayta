"""Keeps the suite hermetic.

`Settings` reads `.env`, which is exactly right for running the application and
exactly wrong for running its tests. The moment a real key landed in `.env`,
the suite started constructing real adapters and calling Google: runtime went
from 10 seconds to 113, five tests failed on configuration they never set, and
an ordinary `pytest -q` was spending money.

Environment variables take precedence over `.env` in pydantic-settings, so
blanking them here masks whatever the developer has configured. Tests that
want a provider still pass it explicitly — `Settings(anthropic_api_key="x")` —
and those init arguments outrank both.

The rule this enforces: a test run means the same thing on a laptop with every
key configured and on a CI box with none.
"""

from __future__ import annotations

import contextlib
import os

import pytest

#: Anything that would make a test reach Google or Firestore is blanked.
_MASKED = (
    "GOOGLE_CLOUD_PROJECT",
    "APPS_SCRIPT_URL",
    "APPS_SCRIPT_SECRET",
    "COUNSELLOR_PASSCODE",
    "LENDER_DEMO_EMAIL",
    "COUNSELLOR_EMAIL",
)


@pytest.fixture(autouse=True, scope="session")
def _hermetic_environment() -> None:
    """Blank provider configuration for the whole session, before any import."""
    # "" rather than unset: an empty value still beats the .env entry, where
    # deleting the variable would let .env show through again.
    for name in _MASKED:
        os.environ[name] = ""
    os.environ["CASE_STORE"] = "memory"

    # Any Settings built during collection must not survive with .env values.
    from backend.config import reset_settings_cache

    reset_settings_cache()


@pytest.fixture(autouse=True)
def _no_accidental_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test reaches for a provider SDK.

    A hang is the worst way to learn this: the suite retried a 503 with backoff
    for nearly two minutes before anyone could see what was wrong.
    """

    class _refuse:
        def __init__(self, *args, **kwargs):  # pragma: no cover - only runs on a mistake
            raise AssertionError(
                "A test tried to construct a real provider client. Tests must use the "
                "offline implementations or stub the SDK — see tests/conftest.py."
            )

    for module, attr in (("anthropic", "AsyncAnthropic"), ("google.genai", "Client")):
        # raising=False covers an SDK that is not installed in this environment.
        with contextlib.suppress(ImportError, AttributeError, ModuleNotFoundError):
            monkeypatch.setattr(f"{module}.{attr}", _refuse, raising=False)
