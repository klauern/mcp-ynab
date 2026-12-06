"""Test cumulative execution budgets independently of subprocess startup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from mcp_ynab.execution_budget import ExecutionBudget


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
