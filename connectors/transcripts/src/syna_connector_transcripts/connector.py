"""The meeting transcripts connector."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    ConnectorError,
    Context,
    Event,
    InvalidConfigurationError,
    ItemEvent,
    ItemUpsert,
    Manifest,
    PermissionLostError,
    RateLimitedError,
    TransientError,
    UnsupportedOperationError,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
)

from . import fathom, fireflies, generic
from .config import MIN_SECRET_LENGTH, TranscriptsConfig, TranscriptsSecrets
from .meeting import Meeting, meeting_item
from .version import __version__

#: How far back every sync reads again: a transcript is ready some time after the meeting.
OVERLAP = timedelta(days=3)
#: Longest stretch of time asked of a provider at once, with the position saved after each.
WINDOW = timedelta(days=90)
#: Where the history of a provider starts when no date is chosen.
FIRST_DATE = datetime(2016, 1, 1, tzinfo=UTC)

NAMES = {"fathom": "Fathom", "fireflies": "Fireflies"}

type TranscriptsContext = Context[TranscriptsConfig, TranscriptsSecrets]


def utcnow() -> datetime:
    return datetime.now(UTC)


class TranscriptsConnector(Connector[TranscriptsConfig, TranscriptsSecrets]):
    manifest = Manifest(
        key="transcripts",
        name="Meeting transcripts",
        description="Imports meeting transcripts, summaries and action items as readable items.",
        version=__version__,
        config_model=TranscriptsConfig,
        secrets_model=TranscriptsSecrets,
        capabilities={Capability.PULL, Capability.WEBHOOK},
    )

    async def check(self, ctx: TranscriptsContext) -> CheckResult:
        provider = ctx.config.provider
        if provider == "generic":
            if len(self._secret(ctx)) < MIN_SECRET_LENGTH:
                return CheckResult.failure(
                    "The connection has no secret yet.",
                    fix=f"Save a secret of at least {MIN_SECRET_LENGTH} characters, and use "
                    "the same one in the tool that sends the transcripts.",
                )
            how = (
                "Send the secret in the Authorization header, as 'Bearer <secret>'."
                if ctx.config.authentication == "bearer"
                else "Sign the body of each request with HMAC-SHA256 using the secret and send "
                "the hexadecimal result in the X-Syna-Signature header."
            )
            return CheckResult.success(f"Ready to receive transcripts as JSON. {how}")

        name = NAMES[provider]
        if provider == "fathom":
            await self._fathom(ctx, f"{fathom.API}/meetings", {"created_after": _stamp(utcnow())})
            who = "Connected to Fathom."
        else:
            data = await self._graphql(ctx, fireflies.USER_QUERY)
            account = (data.get("user") or {}).get("name") or "the account"
            who = f"Connected to Fireflies as {account}."
        notes = ["Meetings of the account can be read."]
        if ctx.secrets.webhook_secret is None:
            notes.append(
                f"Save the webhook secret to receive new meetings from {name} as they are ready."
            )
        return CheckResult.success(" ".join([who, *notes]))

    async def pull(self, ctx: TranscriptsContext) -> AsyncIterator[Event]:
        if ctx.config.provider == "generic":
            # Nothing here can list what was sent: a full sync would remove every transcript.
            raise UnsupportedOperationError(
                "The generic provider only receives transcripts that another tool sends; "
                "there is nothing to synchronize."
            )
        first = (
            datetime.combine(ctx.config.start_date, datetime.min.time(), UTC)
            if ctx.config.start_date
            else FIRST_DATE
        )
        until = ctx.cursor.get("until")
        start = max(first, datetime.fromisoformat(until) - OVERLAP) if until else first
        now = utcnow()
        read = self._read_fathom if ctx.config.provider == "fathom" else self._read_fireflies
        cursor: dict[str, Any] = dict(ctx.cursor)
        while start < now:
            end = min(start + WINDOW, now)
            async for meeting in read(ctx, start, end):
                yield ItemUpsert(meeting_item(meeting))
            cursor["until"] = end.isoformat()
            yield Checkpoint(cursor)
            start = end

    async def _read_fathom(
        self, ctx: TranscriptsContext, start: datetime, end: datetime
    ) -> AsyncIterator[Meeting]:
        params = {
            # The ends of a stretch are one second wider than asked: no meeting falls between.
            "created_after": _stamp(start - timedelta(seconds=1)),
            "created_before": _stamp(end),
            "include_transcript": "true",
            "include_summary": "true",
            "include_action_items": "true",
        }
        try:
            async for response in ctx.paginate(
                f"{fathom.API}/meetings",
                params=params,
                headers=_fathom_headers(ctx),
                next_page=_next_cursor,
            ):
                for record in response.json().get("items") or []:
                    meeting = _parsed(ctx, fathom.parse_meeting, record)
                    if meeting:
                        yield meeting
        except AuthenticationError:
            raise _rejected_key("fathom") from None

    async def _read_fireflies(
        self, ctx: TranscriptsContext, start: datetime, end: datetime
    ) -> AsyncIterator[Meeting]:
        skip = 0
        while True:
            variables = {
                "from": _stamp(start),
                "to": _stamp(end),
                "limit": fireflies.PAGE_SIZE,
                "skip": skip,
            }
            data = await self._graphql(ctx, fireflies.LIST_QUERY, variables)
            records = data.get("transcripts") or []
            for record in records:
                meeting = _parsed(ctx, fireflies.parse_transcript, record)
                if meeting:
                    yield meeting
            if len(records) < fireflies.PAGE_SIZE:
                return
            skip += len(records)

    async def handle_webhook(
        self, ctx: TranscriptsContext, request: WebhookRequest
    ) -> WebhookResult:
        provider = ctx.config.provider
        secret = self._secret(ctx)
        if provider == "generic":
            limit = ctx.config.max_payload_bytes
            if len(request.body) > limit:
                raise WebhookRejectedError(
                    f"The request is larger than the limit of {limit} bytes.",
                    fix="Send a shorter transcript or raise the size limit of the connection.",
                    status_code=413,
                )
            generic.authenticate(ctx.config, request, secret)
            meeting = generic.parse_payload(request.json())
            return WebhookResult(
                events=[ItemUpsert(meeting_item(meeting))], delivery_id=generic.delivery_id(request)
            )

        if provider == "fathom":
            delivery_id = fathom.verify(request, secret)
            try:
                found = fathom.parse_meeting(request.json())
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise WebhookRejectedError(
                    "The request does not look like a Fathom meeting.", status_code=400
                ) from exc
            # Without a transcript, the meeting is read by a later sync, once it is ready.
            events: list[ItemEvent] = [ItemUpsert(meeting_item(found))] if found else []
            return WebhookResult(events=events, delivery_id=delivery_id)

        fireflies.verify(request, secret)
        try:
            delivery = fireflies.parse_delivery(request.json())
        except (KeyError, TypeError, AttributeError) as exc:
            raise WebhookRejectedError(
                "The request does not look like a Fireflies event.", status_code=400
            ) from exc
        if delivery is None:
            return WebhookResult()
        transcript_id, delivery_id = delivery
        # The event names the transcript and nothing else: its content is read from Fireflies.
        data = await self._graphql(
            ctx, fireflies.ONE_QUERY, {"id": transcript_id}, tolerate={"object_not_found"}
        )
        found = _parsed(ctx, fireflies.parse_transcript, (data or {}).get("transcript"))
        events = [ItemUpsert(meeting_item(found))] if found else []
        return WebhookResult(events=events, delivery_id=delivery_id)

    def _secret(self, ctx: TranscriptsContext) -> str:
        secret = ctx.secrets.webhook_secret
        return secret.get_secret_value() if secret else ""

    def _key(self, ctx: TranscriptsContext) -> str:
        key = ctx.secrets.api_key
        if key is None:
            raise InvalidConfigurationError(
                f"{NAMES[ctx.config.provider]} needs an API key to read meetings.",
                fix="Create an API key in your account and save it in the connection.",
            )
        return key.get_secret_value()

    async def _fathom(
        self, ctx: TranscriptsContext, url: str, params: dict[str, Any]
    ) -> httpx.Response:
        try:
            return await ctx.request("GET", url, params=params, headers=_fathom_headers(ctx))
        except AuthenticationError:
            raise _rejected_key("fathom") from None

    async def _graphql(
        self,
        ctx: TranscriptsContext,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        tolerate: set[str] = frozenset(),
    ) -> dict[str, Any]:
        """Run a Fireflies query. Errors listed in ``tolerate`` give an empty answer."""
        try:
            response = await ctx.request(
                "POST",
                fireflies.API,
                json={"query": query, "variables": variables or {}},
                headers={"Authorization": f"Bearer {self._key(ctx)}"},
                # A query only reads, so it is safe to send again.
                retries=3,
                allow=(400, 403, 404),
            )
        except AuthenticationError:
            raise _rejected_key("fireflies") from None
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise TransientError(
                "Fireflies sent an answer that could not be read.",
                fix="Nothing to do: the sync is retried on its own.",
            )
        errors = body.get("errors") or []
        if errors:
            if all(error.get("code") in tolerate for error in errors):
                return {}
            raise _graphql_error(errors[0], response)
        return body.get("data") or {}


def _fathom_headers(ctx: TranscriptsContext) -> dict[str, str]:
    key = ctx.secrets.api_key
    if key is None:
        raise InvalidConfigurationError(
            "Fathom needs an API key to read meetings.",
            fix="Create an API key under Settings, API Access in Fathom and save it here.",
        )
    return {"X-Api-Key": key.get_secret_value()}


def _next_cursor(response: httpx.Response) -> dict[str, str] | None:
    following = response.json().get("next_cursor")
    return {"cursor": following} if following else None


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parsed(ctx: TranscriptsContext, parse: Any, record: Any) -> Meeting | None:
    """A meeting of a provider record. One malformed record never stops the others."""
    if record is None:
        return None
    try:
        return parse(record)
    except (KeyError, TypeError, AttributeError, ValueError):
        ctx.logger.warning("A meeting was skipped because the provider sent it in an unknown form")
        return None


def _rejected_key(provider: str) -> AuthenticationError:
    name = NAMES[provider]
    where = (
        "Settings, API Access in Fathom"
        if provider == "fathom"
        else "Integrations, Fireflies API in Fireflies"
    )
    return AuthenticationError(
        f"{name} rejected the API key: it is wrong or it was revoked.",
        fix=f"Create a new API key under {where} and save it in the connection.",
    )


def _graphql_error(error: dict[str, Any], response: httpx.Response) -> ConnectorError:
    code = error.get("code")
    message = str(error.get("message") or "no reason given").rstrip(".")
    if code in ("auth_failed", "unauthenticated"):
        return _rejected_key("fireflies")
    if code == "too_many_requests":
        retry = response.headers.get("retry-after", "")
        return RateLimitedError(retry_after=float(retry) if retry.isdigit() else None)
    if code in (
        "forbidden",
        "account_cancelled",
        "paid_required",
        "require_elevated_privilege",
        "feature_disabled",
    ):
        return PermissionLostError(
            f"Fireflies did not allow this request: {message}.",
            fix="Check the plan and the role of the account that owns the API key.",
        )
    return ConnectorError(f"Fireflies answered with an error: {message}.")
