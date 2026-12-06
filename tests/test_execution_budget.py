"""Test cumulative execution budgets independently of subprocess startup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from mcp_ynab.execution_budget import ExecutionBudget, elicit_with_budget


@pytest.mark.asyncio
async def test_standalone_elicitation_forwards_without_a_timer(monkeypatch):
    def unexpected_timeout(*args, **kwargs):
        pytest.fail("standalone elicitation must not install a Code Mode deadline")

    monkeypatch.setattr(asyncio, "timeout", unexpected_timeout)
    ctx = SimpleNamespace(elicit=AsyncMock(return_value="answer"))
    assert await elicit_with_budget(ctx, message="choose") == "answer"
    ctx.elicit.assert_awaited_once_with(message="choose")


@pytest.mark.asyncio
async def test_execution_budget_resumes_without_reset():
    budget = ExecutionBudget(0.3, 1)
    ctx = SimpleNamespace(elicit=AsyncMock(side_effect=lambda **kwargs: None))
    with pytest.raises(TimeoutError):
        async with budget.timer:
            await asyncio.sleep(0.2)
            await budget.elicit(ctx)
            assert 0 < budget.remaining_execution < 0.15
            await asyncio.sleep(0.2)
    assert budget.phase == "execution"


@pytest.mark.asyncio
async def test_form_completion_timestamp_controls_charge_and_resume(monkeypatch):
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "time", lambda: 10.0)
    budget = ExecutionBudget(5, 2)
    async with budget.timer:

        async def respond(**kwargs):
            # First read is timely; any second read crosses the form deadline.
            ticks = iter([11.875])
            monkeypatch.setattr(loop, "time", lambda: next(ticks, 12.125))
            return "accepted"

        result = await budget.elicit(SimpleNamespace(elicit=respond))
        assert result == "accepted"
        assert budget.remaining_confirmation == 0.125
        assert budget.phase == "execution"
        assert budget.timer.when() == 16.875


@pytest.mark.asyncio
async def test_late_form_response_is_rejected_in_confirmation_phase(monkeypatch):
    loop = asyncio.get_running_loop()
    now = 10.0
    monkeypatch.setattr(loop, "time", lambda: now)
    budget = ExecutionBudget(5, 2)
    async with budget.timer:

        async def respond(**kwargs):
            nonlocal now
            now = 12.0  # Exactly at the deadline is late; no real sleep required.
            return "late acceptance"

        with pytest.raises(TimeoutError):
            await budget.elicit(SimpleNamespace(elicit=respond))
        assert budget.phase == "confirmation"
        assert budget.remaining_confirmation == 0.0
        assert budget.timer.when() == 12.0


@pytest.mark.asyncio
async def test_cancel_suppression_does_not_authorize_response():
    budget = ExecutionBudget(1, 1)
    entered = asyncio.Event()

    async def respond(**kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return "late acceptance"

    async def run():
        async with budget.timer:
            return await budget.elicit(SimpleNamespace(elicit=respond))

    task = asyncio.create_task(run())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
