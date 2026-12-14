"""The HTTP layer: it only translates requests into service calls and service errors into answers.

The unmarked tests use a stub service, so they prove the translation alone. The `integration`
tests run the central story through HTTP on a real service and PostgreSQL.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import get_args
from unittest.mock import create_autospec

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from layover.agent.steps import RefundStep
from layover.api import app as app_module
from layover.api.app import _HTTP_CODES, _SERVICE_ERRORS, _InternalErrorMiddleware, create_app
from layover.api.schemas import ErrorDetail
from layover.config import Mode, Settings
from layover.domain.refunds import RefundStatus
from layover.domain.scenarios import build_booking, list_scenarios
from layover.limits import TurnLimitReached
from layover.service import (
    ApprovalNotFound,
    ApprovalView,
    ConversationAwaitingApproval,
    ConversationBusy,
    ConversationNotFound,
    ConversationService,
    ConversationView,
    ModelStepView,
    ModeUnavailable,
    ScenarioNotFound,
    UsageView,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
ORIGIN = "http://localhost:3000"
SCENARIO = next(s for s in list_scenarios() if s.id == "delay-5h")


def _settings(**changes: object) -> Settings:
    """Settings that do not depend on the process environment (CORS origins included)."""
    changes.setdefault("cors_origins", [ORIGIN])
    return Settings(_env_file=None, **changes)


def _view(conversation_id: str = "c1") -> ConversationView:
    return ConversationView(
        id=conversation_id,
        scenario_id="delay-5h",
        mode=Mode.SCRIPTED,
        status="active",
        booking=build_booking("delay-5h", NOW),
        messages=[],
        pending_refund=None,
        suggested_messages=list(SCENARIO.suggested_messages),
        usage=UsageView(input_tokens=0, output_tokens=0, cost_usd=0.0, model_ms=0),
        steps=[],
    )


def _approval(request_id: str = "r1", status: RefundStatus = RefundStatus.APPROVED) -> ApprovalView:
    return ApprovalView(
        id=request_id,
        conversation_id="c1",
        tool_call_id="call-1",
        booking_code="LAY001",
        passenger_name="Helena Duarte",
        amount_cents=124_000,
        basis="DELAY",
        delay_minutes=300,
        article="Art. 21",
        recommendation="Approve: the delay is above four hours.",
        status=status,
        created_at=NOW,
        decided_at=NOW,
        decision_note=None,
        executed_at=None,
    )


@pytest.fixture
def stub() -> ConversationService:
    return create_autospec(ConversationService, instance=True)


@pytest.fixture
def client(stub: ConversationService) -> TestClient:
    return TestClient(create_app(_settings(), stub))


def _error(response, status: int, code: str) -> dict:
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str)
    return body["error"]


# --- the small routes -------------------------------------------------------------------------


def test_health(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_scenarios_lists_the_four_demo_cases(client: TestClient) -> None:
    response = client.get("/api/scenarios")

    assert response.status_code == 200
    assert [s["id"] for s in response.json()] == [s.id for s in list_scenarios()]
    assert len(response.json()) == 4
    assert response.json()[0]["suggested_messages"] == list(SCENARIO.suggested_messages)


def test_scenarios_carry_the_route_for_the_picker(client: TestClient) -> None:
    first = client.get("/api/scenarios").json()[0]

    assert (first["id"], first["origin"], first["destination"]) == ("delay-5h", "GRU", "REC")


def test_unknown_route_uses_the_error_shape(client: TestClient) -> None:
    _error(client.get("/api/nothing-here"), 404, "not_found")


# --- conversations ----------------------------------------------------------------------------


def test_create_conversation_answers_201_with_the_view(
    client: TestClient, stub: ConversationService
) -> None:
    stub.start.return_value = _view()

    response = client.post("/api/conversations", json={"scenario_id": "delay-5h"})

    assert response.status_code == 201
    assert response.json()["id"] == "c1"
    assert response.json()["status"] == "active"
    stub.start.assert_called_once_with("delay-5h", "testclient")


def test_create_conversation_with_an_unknown_scenario_is_404(
    client: TestClient, stub: ConversationService
) -> None:
    stub.start.side_effect = ScenarioNotFound("nope")

    _error(
        client.post("/api/conversations", json={"scenario_id": "nope"}), 404, "scenario_not_found"
    )


def test_create_conversation_without_a_scenario_is_422(
    client: TestClient, stub: ConversationService
) -> None:
    error = _error(client.post("/api/conversations", json={}), 422, "invalid_request")

    assert "scenario_id" in error["message"]
    stub.start.assert_not_called()


def test_get_conversation(client: TestClient, stub: ConversationService) -> None:
    stub.get.return_value = _view("abc")

    response = client.get("/api/conversations/abc")

    assert response.status_code == 200
    assert response.json()["id"] == "abc"
    stub.get.assert_called_once_with("abc")


def test_get_conversation_serializes_the_steps_by_kind(
    client: TestClient, stub: ConversationService
) -> None:
    view = _view("abc")
    view.steps = [
        ModelStepView(
            turn=1,
            duration_ms=900,
            input_tokens=812,
            output_tokens=64,
            tool_calls=["request_refund"],
            limited=False,
            cost_usd=0.00011,
        ),
        RefundStep(turn=1, duration_ms=2, amount_cents=124_000, outcome="executed"),
    ]
    stub.get.return_value = view

    steps = client.get("/api/conversations/abc").json()["steps"]

    assert [step["kind"] for step in steps] == ["model", "refund"]
    assert steps[0]["cost_usd"] == 0.00011
    assert steps[1]["node"] == "execute_refund"


def test_get_unknown_conversation_is_404(client: TestClient, stub: ConversationService) -> None:
    stub.get.side_effect = ConversationNotFound("abc")

    _error(client.get("/api/conversations/abc"), 404, "conversation_not_found")


def test_send_message_passes_the_text_to_the_service(
    client: TestClient, stub: ConversationService
) -> None:
    stub.send.return_value = _view("abc")

    response = client.post("/api/conversations/abc/messages", json={"text": "Olá"})

    assert response.status_code == 200
    stub.send.assert_called_once_with("abc", "Olá")


def test_send_message_accepts_exactly_1000_characters(
    client: TestClient, stub: ConversationService
) -> None:
    stub.send.return_value = _view("abc")

    response = client.post("/api/conversations/abc/messages", json={"text": "a" * 1000})

    assert response.status_code == 200


@pytest.mark.parametrize("text", ["", "a" * 1001])
def test_send_message_with_a_bad_length_is_422_and_never_reaches_the_service(
    client: TestClient, stub: ConversationService, text: str
) -> None:
    response = client.post("/api/conversations/abc/messages", json={"text": text})

    error = _error(response, 422, "invalid_request")
    assert "text" in error["message"]
    assert "aaaa" not in error["message"]  # never the submitted value
    stub.send.assert_not_called()


def test_send_message_without_a_text_is_422(client: TestClient, stub: ConversationService) -> None:
    _error(client.post("/api/conversations/abc/messages", json={}), 422, "invalid_request")
    stub.send.assert_not_called()


def test_send_message_to_an_unknown_conversation_is_404(
    client: TestClient, stub: ConversationService
) -> None:
    stub.send.side_effect = ConversationNotFound("abc")

    _error(
        client.post("/api/conversations/abc/messages", json={"text": "oi"}),
        404,
        "conversation_not_found",
    )


def test_send_message_while_a_refund_is_pending_is_409(
    client: TestClient, stub: ConversationService
) -> None:
    stub.send.side_effect = ConversationAwaitingApproval("abc")

    _error(
        client.post("/api/conversations/abc/messages", json={"text": "oi"}),
        409,
        "awaiting_approval",
    )


def test_send_message_while_another_request_runs_the_conversation_is_409_busy(
    client: TestClient, stub: ConversationService
) -> None:
    stub.send.side_effect = ConversationBusy("abc")

    error = _error(
        client.post("/api/conversations/abc/messages", json={"text": "oi"}),
        409,
        "conversation_busy",
    )

    assert (
        error["message"] == "Another request is running this conversation; try again in a moment."
    )


@pytest.mark.parametrize(
    ("method", "path", "body", "stub_call"),
    [
        ("get", "/api/conversations/abc", None, "get"),
        ("post", "/api/conversations/abc/messages", {"text": "oi"}, "send"),
        ("post", "/api/approvals/r1/decision", {"decision": "approve"}, "decide"),
    ],
)
def test_a_conversation_of_a_mode_the_server_does_not_run_is_503_mode_unavailable(
    client: TestClient,
    stub: ConversationService,
    method: str,
    path: str,
    body: dict | None,
    stub_call: str,
) -> None:
    getattr(stub, stub_call).side_effect = ModeUnavailable("live")

    response = client.request(method, path, json=body)

    _error(response, 503, "mode_unavailable")


def test_send_message_past_the_turn_limit_is_409_turn_limit_reached(
    client: TestClient, stub: ConversationService
) -> None:
    stub.send.side_effect = TurnLimitReached(12)

    error = _error(
        client.post("/api/conversations/abc/messages", json={"text": "oi"}),
        409,
        "turn_limit_reached",
    )

    assert "12" not in error["message"]  # the message never repeats what the client sent


# --- who the visitor is -----------------------------------------------------------------------


def _client_ip_seen(stub: ConversationService, headers: dict, **settings: object) -> str | None:
    """The `client_ip` the route gave `start` for a request with these headers."""
    stub.start.return_value = _view()
    app = create_app(_settings(**settings), stub)

    TestClient(app).post("/api/conversations", json={"scenario_id": "delay-5h"}, headers=headers)

    return stub.start.call_args.args[1]


def test_the_client_ip_is_the_connections_when_no_header_is_configured(
    stub: ConversationService,
) -> None:
    # Anyone can write these headers, so without a configuration none of them is believed.
    headers = {
        "x-forwarded-for": "1.1.1.1",
        "x-vercel-forwarded-for": "2.2.2.2",
        "x-real-ip": "3.3.3",
    }

    assert _client_ip_seen(stub, headers) == "testclient"


def test_the_client_ip_is_the_first_value_of_the_configured_header(
    stub: ConversationService,
) -> None:
    headers = {"X-Vercel-Forwarded-For": " 203.0.113.7 , 10.0.0.1", "X-Forwarded-For": "1.1.1.1"}

    seen = _client_ip_seen(stub, headers, client_ip_header="x-vercel-forwarded-for")

    assert seen == "203.0.113.7"


def test_the_configured_header_may_be_written_in_any_case(stub: ConversationService) -> None:
    seen = _client_ip_seen(
        stub, {"x-vercel-forwarded-for": "203.0.113.7"}, client_ip_header="X-Vercel-Forwarded-For"
    )

    assert seen == "203.0.113.7"


@pytest.mark.parametrize("value", [None, "", "   ", " , 10.0.0.1"])
def test_a_missing_or_empty_configured_header_falls_back_to_the_connection(
    stub: ConversationService, value: str | None
) -> None:
    headers = {} if value is None else {"x-vercel-forwarded-for": value}

    seen = _client_ip_seen(stub, headers, client_ip_header="x-vercel-forwarded-for")

    assert seen == "testclient"


def test_only_the_configured_header_is_read(stub: ConversationService) -> None:
    seen = _client_ip_seen(
        stub,
        {"x-forwarded-for": "1.1.1.1"},
        client_ip_header="x-vercel-forwarded-for",
    )

    assert seen == "testclient"


# --- approvals --------------------------------------------------------------------------------


def test_approvals_without_a_status_lists_all(
    client: TestClient, stub: ConversationService
) -> None:
    stub.list_approvals.return_value = [_approval()]

    response = client.get("/api/approvals")

    assert response.status_code == 200
    assert [a["id"] for a in response.json()] == ["r1"]
    stub.list_approvals.assert_called_once_with(None, 50)


@pytest.mark.parametrize("status", list(RefundStatus))
def test_approvals_status_is_the_lowercase_name(
    client: TestClient, stub: ConversationService, status: RefundStatus
) -> None:
    stub.list_approvals.return_value = []

    response = client.get("/api/approvals", params={"status": status.name.lower()})

    assert response.status_code == 200
    stub.list_approvals.assert_called_once_with(status, 50)


@pytest.mark.parametrize("status", ["bogus", "PENDING", ""])
def test_approvals_with_an_unknown_status_is_422(
    client: TestClient, stub: ConversationService, status: str
) -> None:
    error = _error(client.get("/api/approvals", params={"status": status}), 422, "invalid_request")

    assert "status" in error["message"]
    stub.list_approvals.assert_not_called()


@pytest.mark.parametrize("limit", [1, 50, 200])
def test_approvals_limit_is_passed_to_the_service(
    client: TestClient, stub: ConversationService, limit: int
) -> None:
    stub.list_approvals.return_value = []

    response = client.get("/api/approvals", params={"limit": limit, "status": "pending"})

    assert response.status_code == 200
    stub.list_approvals.assert_called_once_with(RefundStatus.PENDING, limit)


@pytest.mark.parametrize("limit", ["0", "-1", "201", "many", ""])
def test_approvals_limit_outside_1_to_200_is_422(
    client: TestClient, stub: ConversationService, limit: str
) -> None:
    error = _error(client.get("/api/approvals", params={"limit": limit}), 422, "invalid_request")

    assert "limit" in error["message"]
    stub.list_approvals.assert_not_called()


@pytest.mark.parametrize(("decision", "approved"), [("approve", True), ("reject", False)])
def test_decision_is_passed_to_the_service(
    client: TestClient, stub: ConversationService, decision: str, approved: bool
) -> None:
    stub.decide.return_value = _approval()

    response = client.post("/api/approvals/r1/decision", json={"decision": decision, "note": "ok"})

    assert response.status_code == 200
    assert response.json()["id"] == "r1"
    stub.decide.assert_called_once_with("r1", approved, "ok")


def test_decision_note_is_optional(client: TestClient, stub: ConversationService) -> None:
    stub.decide.return_value = _approval()

    client.post("/api/approvals/r1/decision", json={"decision": "approve"})

    stub.decide.assert_called_once_with("r1", True, None)


def test_decide_takes_a_note_of_500_characters_and_no_more(
    client: TestClient, stub: ConversationService
):
    """A rejection's note goes to the paid model on every later turn, so the API bounds it too."""
    stub.decide.return_value = _approval()
    url = "/api/approvals/r1/decision"

    assert client.post(url, json={"decision": "reject", "note": "x" * 500}).status_code == 200
    _error(client.post(url, json={"decision": "reject", "note": "x" * 501}), 422, "invalid_request")


@pytest.mark.parametrize("body", [{}, {"decision": "maybe"}, {"decision": "APPROVE"}])
def test_decision_other_than_approve_or_reject_is_422(
    client: TestClient, stub: ConversationService, body: dict
) -> None:
    _error(client.post("/api/approvals/r1/decision", json=body), 422, "invalid_request")
    stub.decide.assert_not_called()


def test_decision_on_an_unknown_request_is_404(
    client: TestClient, stub: ConversationService
) -> None:
    stub.decide.side_effect = ApprovalNotFound("r1")

    _error(
        client.post("/api/approvals/r1/decision", json={"decision": "approve"}),
        404,
        "approval_not_found",
    )


# --- CORS, schema, lifetime -------------------------------------------------------------------


def test_cors_allows_the_configured_origin(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": ORIGIN})

    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-credentials" not in response.headers


def test_cors_does_not_allow_another_origin(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": "https://evil.example"})

    assert "access-control-allow-origin" not in response.headers


def test_cors_preflight_allows_post_with_content_type(client: TestClient) -> None:
    response = client.options(
        "/api/conversations",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "POST" in response.headers["access-control-allow-methods"]


def test_cors_origins_come_from_the_settings(stub: ConversationService) -> None:
    app = create_app(_settings(cors_origins=["https://web.example"]), stub)

    with TestClient(app) as client:
        allowed = client.get("/health", headers={"Origin": "https://web.example"})
        refused = client.get("/health", headers={"Origin": ORIGIN})

    assert allowed.headers["access-control-allow-origin"] == "https://web.example"
    assert "access-control-allow-origin" not in refused.headers


def test_openapi_describes_the_views_and_the_error_body(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    for name in (
        "ConversationView",
        "MessageView",
        "PendingRefundView",
        "UsageView",
        "ApprovalView",
        "ErrorBody",
    ):
        assert name in schemas


ERROR_REF = "#/components/schemas/ErrorBody"
DOCUMENTED_ERRORS = {
    ("post", "/api/conversations"): {"404", "422"},
    ("get", "/api/conversations/{conversation_id}"): {"404", "503"},
    ("post", "/api/conversations/{conversation_id}/messages"): {"404", "409", "422", "503"},
    ("get", "/api/approvals"): {"422"},
    ("post", "/api/approvals/{request_id}/decision"): {"404", "422", "503"},
}


def test_openapi_documents_the_error_body_on_every_error_status(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()

    for (method, path), statuses in DOCUMENTED_ERRORS.items():
        responses = spec["paths"][path][method]["responses"]
        for status in statuses:
            schema = responses[status]["content"]["application/json"]["schema"]
            assert schema == {"$ref": ERROR_REF}, (method, path, status)
        # Whatever else a route documents as an error uses the same body.
        for status, response in responses.items():
            if status.startswith(("4", "5")):
                assert response["content"]["application/json"]["schema"] == {"$ref": ERROR_REF}


def test_openapi_lists_the_running_status_and_every_error_code(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    assert schemas["ConversationView"]["properties"]["status"]["enum"] == [
        "active",
        "awaiting_approval",
        "running",
    ]
    assert set(schemas["ErrorDetail"]["properties"]["code"]["enum"]) == set(
        get_args(ErrorDetail.model_fields["code"].annotation)
    )


# --- trouble the service does not name ----------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        psycopg.OperationalError("server closed the connection: secret detail"),
        psycopg.InterfaceError("the connection is closed"),
        PoolTimeout("pool"),
    ],
)
def test_database_trouble_is_503_in_the_error_shape_with_cors(
    stub: ConversationService, failure: Exception
) -> None:
    stub.get.side_effect = failure
    client = TestClient(create_app(_settings(), stub), raise_server_exceptions=False)

    response = client.get("/api/conversations/c1", headers={"Origin": ORIGIN})

    error = _error(response, 503, "service_unavailable")
    assert error["message"] == "The database is not answering; try again in a moment."
    assert response.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.parametrize(
    "failure",
    [
        psycopg.ProgrammingError("relation does not exist: secret detail"),
        psycopg.DataError("value too long: secret detail"),
        psycopg.IntegrityError("duplicate key: secret detail"),
    ],
)
def test_a_database_bug_is_500_not_503(
    stub: ConversationService, failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    # These are bugs on our side, not an outage: the visitor is not told "no database".
    stub.get.side_effect = failure
    client = TestClient(create_app(_settings(), stub), raise_server_exceptions=False)

    response = client.get("/api/conversations/c1", headers={"Origin": ORIGIN})

    error = _error(response, 500, "internal_error")
    assert "secret detail" not in error["message"]
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "secret detail" in caplog.text


def test_any_other_failure_is_500_in_the_error_shape_with_cors(
    stub: ConversationService, caplog: pytest.LogCaptureFixture
) -> None:
    stub.get.side_effect = RuntimeError("secret detail")
    client = TestClient(create_app(_settings(), stub), raise_server_exceptions=False)

    response = client.get("/api/conversations/c1", headers={"Origin": ORIGIN})

    error = _error(response, 500, "internal_error")
    assert "secret detail" not in error["message"]
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "secret detail" in caplog.text  # the cause is logged, not sent


def test_a_failure_after_the_response_started_is_not_answered_a_second_time() -> None:
    sent: list[dict] = []

    async def app(scope, receive, send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("late failure")

    async def record(message) -> None:
        sent.append(message)

    async def no_body():
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {"type": "http", "method": "GET", "path": "/stream"}

    with pytest.raises(RuntimeError, match="late failure"):
        asyncio.run(_InternalErrorMiddleware(app)(scope, no_body, record))

    # The status line is out, so no 500 can follow it: the failure goes on, nothing is added.
    assert [m["type"] for m in sent] == ["http.response.start"]


def test_the_error_code_type_lists_every_code_the_api_can_emit() -> None:
    declared = set(get_args(ErrorDetail.model_fields["code"].annotation))
    emitted = {code for _, code, _ in _SERVICE_ERRORS.values()}
    emitted |= set(_HTTP_CODES.values())
    # the validation handler, the HTTP fallback, and the database and catch-all handlers
    emitted |= {"invalid_request", "http_error", "service_unavailable", "internal_error"}

    assert emitted <= declared
    assert declared <= emitted  # and nothing is declared that no handler can send


def test_openapi_has_no_default_validation_error_schemas(client: TestClient) -> None:
    text = client.get("/openapi.json").text

    assert "HTTPValidationError" not in text
    assert "ValidationError" not in text


def test_a_wrong_method_is_405_in_the_error_shape_with_the_allow_header(
    client: TestClient,
) -> None:
    response = client.put("/health")

    _error(response, 405, "method_not_allowed")
    assert response.headers["allow"] == "GET"


def test_a_service_passed_in_is_not_closed_by_the_app(stub: ConversationService) -> None:
    with TestClient(create_app(_settings(), stub)) as client:
        client.get("/health")

    stub.close.assert_not_called()


def test_without_a_service_the_app_builds_one_and_closes_it_on_shutdown(
    monkeypatch: pytest.MonkeyPatch, stub: ConversationService
) -> None:
    built: list[Settings] = []

    def fake_build(settings: Settings) -> ConversationService:
        built.append(settings)
        return stub

    monkeypatch.setattr(app_module, "build_service", fake_build)
    settings = _settings()
    stub.get.return_value = _view("abc")

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/conversations/abc").status_code == 200
        stub.close.assert_not_called()

    assert built == [settings]
    stub.close.assert_called_once_with()


def test_app_from_env_reads_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_CORS_ORIGINS", "https://env.example")
    monkeypatch.setattr(
        app_module,
        "build_service",
        lambda settings: create_autospec(ConversationService, instance=True),
    )

    with TestClient(app_module.app_from_env()) as client:
        response = client.get("/health", headers={"Origin": "https://env.example"})

    assert response.headers["access-control-allow-origin"] == "https://env.example"


# --- the central story, only through HTTP -----------------------------------------------------


@pytest.fixture
def live_client(service: ConversationService, settings: Settings) -> Iterator[TestClient]:
    """The app on a real service (closed by the `service` fixture, not by the app)."""
    with TestClient(create_app(settings, service)) as client:
        yield client


def _pause(client: TestClient) -> tuple[str, str]:
    """A `delay-5h` conversation taken to the pause; returns (conversation id, request id)."""
    created = client.post("/api/conversations", json={"scenario_id": "delay-5h"})
    assert created.status_code == 201
    conversation_id = created.json()["id"]
    view = created.json()
    for line in created.json()["suggested_messages"]:
        response = client.post(
            f"/api/conversations/{conversation_id}/messages", json={"text": line}
        )
        assert response.status_code == 200
        view = response.json()
        if view["status"] == "awaiting_approval":
            break  # the first line already asks for the refund: a second one would be a 409
    assert view["status"] == "awaiting_approval"
    return conversation_id, view["pending_refund"]["request_id"]


@pytest.mark.integration
def test_the_whole_story_runs_through_http(live_client: TestClient) -> None:
    client = live_client

    conversation_id, request_id = _pause(client)

    pending = client.get("/api/approvals", params={"status": "pending"}).json()
    assert [(a["id"], a["conversation_id"]) for a in pending] == [(request_id, conversation_id)]
    assert pending[0]["amount_cents"] == 124_000

    decided = client.post(
        f"/api/approvals/{request_id}/decision", json={"decision": "approve", "note": "ok"}
    )
    assert decided.status_code == 200

    view = client.get(f"/api/conversations/{conversation_id}").json()
    assert view["status"] == "active"
    assert view["pending_refund"] is None
    assert view["booking"]["status"] == "REFUNDED"
    assert view["messages"][-1]["role"] == "agent"
    assert client.get("/api/approvals", params={"status": "pending"}).json() == []
    executed = client.get("/api/approvals", params={"status": "executed"}).json()
    assert [a["id"] for a in executed] == [request_id]
    assert executed[0]["status"] == "EXECUTED"


@pytest.mark.integration
def test_a_message_while_a_refund_is_pending_is_409(live_client: TestClient) -> None:
    conversation_id, _ = _pause(live_client)

    response = live_client.post(
        f"/api/conversations/{conversation_id}/messages", json={"text": "E agora?"}
    )

    _error(response, 409, "awaiting_approval")
    assert live_client.get(f"/api/conversations/{conversation_id}").json()["status"] == (
        "awaiting_approval"
    )


@pytest.mark.integration
def test_deciding_twice_answers_200_and_pays_once(
    live_client: TestClient, service: ConversationService
) -> None:
    _, request_id = _pause(live_client)
    url = f"/api/approvals/{request_id}/decision"

    first = live_client.post(url, json={"decision": "approve"})
    second = live_client.post(url, json={"decision": "approve"})

    assert first.status_code == second.status_code == 200
    assert second.json()["status"] == "EXECUTED"
    executed = service.list_approvals(RefundStatus.EXECUTED)
    assert [a.id for a in executed] == [request_id]
    assert second.json()["executed_at"] == first.json()["executed_at"]


@pytest.mark.integration
def test_unknown_ids_are_404_on_a_real_service(live_client: TestClient) -> None:
    _error(live_client.get("/api/conversations/nope"), 404, "conversation_not_found")
    _error(
        live_client.post("/api/approvals/nope/decision", json={"decision": "approve"}),
        404,
        "approval_not_found",
    )
    _error(
        live_client.post("/api/conversations", json={"scenario_id": "nope"}),
        404,
        "scenario_not_found",
    )
