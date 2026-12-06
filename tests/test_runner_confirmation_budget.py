"""Exercise confirmation budgets through the real Code Mode worker and mocked SDK."""

import asyncio
from types import SimpleNamespace

import pytest

from mcp_ynab import server
from mcp_ynab.state import Preferences

DELETE = 'await ynab.write.delete_transaction(budget_id="b", transaction_id="first")'
YES = SimpleNamespace(action="accept", data=SimpleNamespace(confirm=True))


@pytest.fixture
def api(monkeypatch, mock_ynab_apis):
    prefs = Preferences(code_mode_enabled=True, code_mode_mutations_enabled=True)
    monkeypatch.setattr(server, "ynab_resources", SimpleNamespace(preferences=prefs))
    tx = mock_ynab_apis.transactions
    tx.get_transaction_by_id.return_value.data.transaction = SimpleNamespace(amount=-1000)
    return tx


@pytest.mark.asyncio
async def test_wait_can_outlast_execution_budget(api):
    async def respond(**kwargs):
        await asyncio.sleep(0.7)
        return YES

    result = await server.execute(
        "return " + DELETE, ctx=SimpleNamespace(elicit=respond), timeout=0.5
    )
    assert result["ok"], result
    assert result["result"] == "Transaction first deleted from budget b."
    api.delete_transaction.assert_called_once_with("b", "first")


@pytest.mark.asyncio
async def test_expired_form_cannot_authorize_pending_delete(api):
    server.ynab_resources.preferences.code_mode_confirmation_timeout_s = 0.05

    async def late(**kwargs):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return YES

    result = await server.execute("return " + DELETE, ctx=SimpleNamespace(elicit=late))
    assert result["phase"] == "confirmation", result
    assert result["effective_timeout_s"] == 0.05
    assert result["pending_mutation_sent"] is False
    api.delete_transaction.assert_not_called()


@pytest.mark.asyncio
async def test_prompts_share_one_confirmation_budget(api):
    server.ynab_resources.preferences.code_mode_confirmation_timeout_s = 0.3

    async def respond(**kwargs):
        await asyncio.sleep(0.2)
        return YES

    result = await server.execute(
        DELETE + "\nreturn " + DELETE.replace("first", "second"),
        ctx=SimpleNamespace(elicit=respond),
    )
    assert result["phase"] == "confirmation", result
    assert result["pending_mutation_sent"] is False
    api.delete_transaction.assert_called_once_with("b", "first")


@pytest.mark.asyncio
async def test_external_cancellation_during_form(api):
    entered = asyncio.Event()

    async def respond(**kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return YES

    call = asyncio.create_task(
        server.execute("return " + DELETE, ctx=SimpleNamespace(elicit=respond))
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=3)
    finally:
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
    api.delete_transaction.assert_not_called()
