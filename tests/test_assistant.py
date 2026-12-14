"""F12: the assistant answers from read-only tools, cites them, and stays in the firm."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.assistant import services
from apps.assistant.models import AssistantQuestion
from apps.assistant.tasks import forget_assistant_questions
from apps.assistant.tools import Sources, customer_balance, find_customer, tools_for
from core.context import company_context
from tests.test_faults import Shop, api_for, error_code

ASK = "assistant-ask"
SETTINGS = "assistant-settings"


def text(value: str) -> Any:
    return SimpleNamespace(type="text", text=value)


def call(name: str, args: dict[str, Any], call_id: str = "t1") -> Any:
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=args)


def reply(*blocks: Any, stop: str | None = None) -> Any:
    uses_tool = any(block.type == "tool_use" for block in blocks)
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop or ("tool_use" if uses_tool else "end_turn"),
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
    )


class FakeClaude:
    """Plays the model: each step sees the request and returns a response."""

    def __init__(self, *steps: Callable[[dict[str, Any]], Any]) -> None:
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **request: Any) -> Any:
        self.requests.append(request)
        return self.steps.pop(0)(request)

    def tool_result(self, index: int = -1) -> Any:
        last = self.requests[index]["messages"][-1]["content"][0]
        return json.loads(last["content"])


@pytest.fixture
def shop(db, settings) -> Shop:
    settings.ANTHROPIC_API_KEY = "test-key"
    shop = Shop()
    response = api_for(shop.owner).patch(reverse(SETTINGS), {"enabled": True}, format="json")
    assert response.status_code == 200, response.data
    return shop


def use(monkeypatch, fake: FakeClaude) -> FakeClaude:
    monkeypatch.setattr(services, "make_client", lambda: fake)
    return fake


def ask(user, question: str = "Acik arizalar?", **body: Any) -> Any:
    return api_for(user).post(reverse(ASK), {"question": question, **body}, format="json")


def test_it_answers_from_a_tool_and_cites_the_record(shop, monkeypatch):
    fault = shop.report()
    fake = use(
        monkeypatch,
        FakeClaude(
            lambda r: reply(call("list_faults", {"status": "open", "technician_name": None})),
            lambda r: reply(text("Bir acik ariza var [S1].")),
        ),
    )

    response = ask(shop.owner)

    assert response.status_code == 200, response.data
    assert response.data["answer"] == "Bir acik ariza var [S1]."
    assert response.data["sources"] == [
        {"key": "S1", "type": "fault", "id": str(fault["id"]), "label": fault["reference"]}
    ]
    faults = fake.tool_result()["faults"]
    assert [row["reference"] for row in faults] == [fault["reference"]]
    assert response.data["remaining"] == services.monthly_limit() - 1


def test_it_returns_only_the_sources_the_answer_cites(shop, monkeypatch):
    shop.report()
    use(
        monkeypatch,
        FakeClaude(
            lambda r: reply(call("list_faults", {"status": "open", "technician_name": None})),
            lambda r: reply(text("Arizalar listelendi [S9].")),
        ),
    )

    assert ask(shop.owner).data["sources"] == []


def test_a_technician_reads_only_their_customers(shop, monkeypatch):
    shop.report()
    fake = use(
        monkeypatch,
        FakeClaude(
            lambda r: reply(call("list_faults", {"status": "open", "technician_name": None})),
            lambda r: reply(text("Yok.")),
        ),
    )

    assert ask(shop.outsider).status_code == 200
    assert fake.tool_result()["faults"] == []


def test_another_firms_records_are_never_read(shop, monkeypatch):
    Shop("b").report()
    fake = use(
        monkeypatch,
        FakeClaude(
            lambda r: reply(call("list_faults", {"status": "open", "technician_name": None})),
            lambda r: reply(text("Yok.")),
        ),
    )

    assert ask(shop.owner).status_code == 200
    assert fake.tool_result()["faults"] == []


def test_the_tools_offered_follow_the_role(shop, monkeypatch):
    fake = use(monkeypatch, FakeClaude(lambda r: reply(text("Tamam."))))
    ask(shop.owner)
    names = {tool["name"] for tool in fake.requests[0]["tools"]}
    assert {"list_faults", "customer_balance", "planned_maintenance"} <= names

    fake = use(monkeypatch, FakeClaude(lambda r: reply(text("Tamam."))))
    ask(shop.accountant)
    names = {tool["name"] for tool in fake.requests[0]["tools"]}
    assert names == {tool.name for tool in tools_for(shop.accountant)}
    assert names != {tool.name for tool in tools_for(shop.owner)}


def test_an_unknown_tool_is_reported_as_an_error(shop, monkeypatch):
    fake = use(
        monkeypatch,
        FakeClaude(
            lambda r: reply(call("delete_everything", {})),
            lambda r: reply(text("Yapamam.")),
        ),
    )

    assert ask(shop.owner).status_code == 200
    result = fake.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True


def test_a_refusal_gets_a_plain_answer(shop, monkeypatch):
    use(monkeypatch, FakeClaude(lambda r: reply(text(""), stop="refusal")))

    assert ask(shop.owner).data["answer"] == services.REFUSED


def test_it_stops_after_the_round_limit(shop, monkeypatch):
    steps = [
        lambda r, n=n: reply(call("today_summary", {}, call_id=f"t{n}"))
        for n in range(services.MAX_ROUNDS)
    ]
    fake = use(monkeypatch, FakeClaude(*steps))

    assert ask(shop.owner).data["answer"] == services.TOO_LONG
    assert len(fake.requests) == services.MAX_ROUNDS


def test_history_is_sent_starting_with_a_user_turn(shop, monkeypatch):
    fake = use(monkeypatch, FakeClaude(lambda r: reply(text("Tamam."))))
    history = [
        {"role": "assistant", "content": "Merhaba"},
        {"role": "user", "content": "Bugun ne var?"},
        {"role": "assistant", "content": "Iki bakim."},
    ]

    assert ask(shop.owner, history=history).status_code == 200
    roles = [m["role"] for m in fake.requests[0]["messages"]]
    assert roles == ["user", "assistant", "user"]


def test_it_is_not_set_up_without_a_key(shop, settings):
    settings.ANTHROPIC_API_KEY = ""

    response = ask(shop.owner)

    assert error_code(response) == "ASSISTANT_NOT_SET_UP"


def test_it_is_off_until_the_firm_turns_it_on(db, settings):
    settings.ANTHROPIC_API_KEY = "test-key"
    shop = Shop()

    assert error_code(ask(shop.owner)) == "ASSISTANT_OFF"


def test_the_monthly_limit_stops_questions(shop, monkeypatch, settings):
    settings.ASSISTANT_MONTHLY_QUESTIONS = 1
    use(monkeypatch, FakeClaude(lambda r: reply(text("Tamam."))))
    assert ask(shop.owner).status_code == 200

    assert error_code(ask(shop.owner)) == "ASSISTANT_LIMIT_REACHED"
    settings_row = api_for(shop.owner).get(reverse(SETTINGS)).data
    assert settings_row["used_this_month"] == 1
    assert settings_row["monthly_limit"] == 1


def test_only_the_owner_and_admin_switch_it(shop):
    for user in (shop.ops, shop.tech, shop.accountant):
        response = api_for(user).patch(reverse(SETTINGS), {"enabled": False}, format="json")
        assert response.status_code == 403
    response = api_for(shop.admin).patch(reverse(SETTINGS), {"enabled": False}, format="json")
    assert response.status_code == 200
    assert response.data["enabled"] is False


def test_everyone_may_ask(shop, monkeypatch):
    for user in (shop.admin, shop.ops, shop.tech, shop.accountant):
        use(monkeypatch, FakeClaude(lambda r: reply(text("Tamam."))))
        assert ask(user).status_code == 200


def test_the_balance_tool_reads_the_customer_account(shop):
    sources = Sources()
    with company_context(shop.company.id):
        found = find_customer(shop.owner, sources, {"name": shop.customer.legal_name})
        balance = customer_balance(
            shop.owner, sources, {"customer_id": found["customers"][0]["customer_id"]}
        )
        missing = customer_balance(shop.owner, sources, {"customer_id": "not-an-id"})

    assert balance["customer"] == shop.customer.legal_name
    assert [row["currency"] for row in balance["balances"]] == ["TRY"]
    assert "error" in missing


def test_old_questions_are_forgotten(shop, monkeypatch):
    use(monkeypatch, FakeClaude(lambda r: reply(text("Tamam."))))
    ask(shop.owner)
    with company_context(shop.company.id):
        AssistantQuestion.objects.update(created_at=timezone.now() - timedelta(days=31))

    forget_assistant_questions.call()

    with company_context(shop.company.id):
        row = AssistantQuestion.objects.get()
    assert (row.question, row.answer, row.forgotten) == ("", "", True)
    assert row.input_tokens == 100
