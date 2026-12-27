"""Error bodies with stable codes, and the OpenAPI schema that declares them."""

import re

from httpx import AsyncClient

from syna.main import app

from .conftest import PASSWORD, Api, World

ERROR_REF = {"$ref": "#/components/schemas/ErrorResponse"}


def _operations() -> list[tuple[str, str, dict]]:
    return [
        (method.upper(), path, operation)
        for path, item in app.openapi()["paths"].items()
        for method, operation in item.items()
    ]


# --- Error bodies -----------------------------------------------------------


async def test_an_api_error_has_a_code_a_detail_and_params(world: World) -> None:
    response = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.owner.id}")

    assert response.status_code == 409
    assert response.json() == {
        "detail": "The last owner of a workspace cannot be removed",
        "code": "member.last_owner",
        "params": {"action": "remove"},
    }


async def test_validation_errors_list_the_fields_without_the_submitted_values(
    anonymous: AsyncClient,
) -> None:
    response = await anonymous.post(
        "/auth/setup",
        json={"setup_token": "x", "email": "not-an-email", "name": "N", "password": "short-secret"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "request.invalid"
    assert body["detail"].startswith("The request is not valid (body.email: ")
    [error] = body["params"]["errors"]
    assert (error["loc"], error["type"]) == (["body", "email"], "value_error")
    assert "short-secret" not in response.text
    assert "not-an-email" not in response.text


async def test_dependencies_answer_with_codes(api: Api, anonymous: AsyncClient) -> None:
    owner = await api.setup()
    read_only, _ = await api.token(owner, read_only=True)
    invalid = api.client(headers={"Authorization": "Bearer syna_pat_invalid"})

    cases = [
        (await anonymous.get("/auth/me"), 401, "auth.required"),
        (await invalid.get("/auth/me"), 401, "auth.invalid_token"),
        (await read_only.post("/workspaces", json={"name": "W"}), 403, "auth.token_read_only"),
        (await read_only.get("/auth/tokens"), 403, "auth.session_required"),
        (await read_only.get("/instance/settings"), 403, "auth.session_required"),
    ]

    assert [(r.status_code, r.json()["code"]) for r, *_ in cases] == [
        (status, code) for _, status, code in cases
    ]


async def test_permission_errors_answer_with_codes(world: World) -> None:
    viewer, editor = world.viewer.client, world.editor.client

    role = await viewer.post(f"/workspaces/{world.acme}/projects", json={"name": "P"})
    agent = await viewer.post(f"/workspaces/{world.acme}/agents", json={})
    hidden = await viewer.get(f"/projects/{world.secret}")
    operator = await editor.get("/instance/settings")

    # Before what is missing in the body.
    for refused, action in ((role, "create_projects"), (agent, "create_agents")):
        assert (refused.status_code, refused.json()["code"]) == (403, "permission.not_allowed_here")
        assert refused.json()["params"] == {
            "action": action,
            "who": "admins",
            "workspace_id": world.acme,
        }
    assert (hidden.status_code, hidden.json()["code"]) == (404, "project.not_found")
    assert operator.json()["code"] == "permission.instance_admin_required"


async def test_throttling_gives_the_delay_in_params(api: Api, anonymous: AsyncClient) -> None:
    await api.setup()
    wrong = {"email": "owner@example.com", "password": "wrong-password"}
    for _ in range(5):
        assert (await anonymous.post("/auth/login", json=wrong)).json()["code"] == (
            "auth.invalid_credentials"
        )

    throttled = await anonymous.post(
        "/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )

    assert throttled.status_code == 429
    assert throttled.json()["code"] == "auth.throttled"
    assert throttled.json()["params"]["retry_after"] == int(throttled.headers["Retry-After"])


async def test_plain_http_errors_get_a_generic_code(anonymous: AsyncClient) -> None:
    missing = await anonymous.get("/no-such-endpoint")
    method = await anonymous.put("/health")

    assert (missing.status_code, missing.json()["code"]) == (404, "http.not_found")
    assert (method.status_code, method.json()["code"]) == (405, "http.method_not_allowed")


# --- OpenAPI ----------------------------------------------------------------


def test_every_error_response_uses_the_shared_schema() -> None:
    schemas = app.openapi()["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    for method, path, operation in _operations():
        for status, response in operation["responses"].items():
            if status.startswith(("4", "5")):
                schema = response["content"]["application/json"]["schema"]
                assert schema == ERROR_REF, (method, path, status)


def test_errors_raised_by_dependencies_are_declared() -> None:
    def statuses(method: str, path: str) -> set[str]:
        [operation] = [op for m, p, op in _operations() if (m, p) == (method, path)]
        return {status for status in operation["responses"] if status.startswith("4")}

    assert statuses("GET", "/api/v1/auth/me") == {"401"}
    assert statuses("GET", "/api/v1/workspaces/{workspace_id}") == {"401", "403", "404", "422"}
    assert statuses("PATCH", "/api/v1/instance/settings") == {"401", "403", "422"}
    assert statuses("POST", "/api/v1/auth/login") == {"401", "403", "422", "429"}
    assert statuses("GET", "/api/v1/auth/invites/{token}") == {"404", "422"}
    # A read-only token is refused on writes only.
    assert "403" not in statuses("GET", "/api/v1/attachments/{attachment_id}")
    assert "403" in statuses("POST", "/api/v1/workspaces")


def test_request_fields_with_a_default_are_optional() -> None:
    schemas = app.openapi()["components"]["schemas"]

    token = schemas["TokenCreate"]
    assert token["required"] == ["name"]
    assert all("default" not in field for field in token["properties"].values())
    # Shared by requests and responses: the request side is split off.
    assert schemas["InviteCreate"]["properties"]["projects"]["items"] == {
        "$ref": "#/components/schemas/InviteProjectInput"
    }
    assert schemas["InviteProjectInput"]["required"] == ["project_id"]
    assert schemas["InviteProject"]["required"] == ["project_id", "role"]


def test_response_fields_are_all_required() -> None:
    schemas = app.openapi()["components"]["schemas"]

    for name in ("ModelTestResult", "InstanceInfo", "InviteCreated", "ErrorResponse"):
        assert schemas[name]["required"] == list(schemas[name]["properties"]), name


def test_operation_ids_are_readable() -> None:
    ids = [operation["operationId"] for _, _, operation in _operations()]

    assert all(re.fullmatch(r"[a-z]+(_[a-z]+)*", operation_id) for operation_id in ids), ids
