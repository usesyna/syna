"""The connector interface: subclass ``Connector`` and implement what the manifest declares."""

import inspect
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Self, get_type_hints

from pydantic import BaseModel, ConfigDict, Field

from .context import Context
from .errors import ConnectorError, UnsupportedOperationError
from .items import Event
from .manifest import Capability, Manifest
from .webhooks import WebhookRequest, WebhookResult

_ACTION_ATTRIBUTE = "__syna_action__"


class CheckResult(BaseModel):
    """Outcome of ``check``, shown to the admin as it is."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    message: str = Field(description="What was verified or what is wrong, in plain language.")
    fix: str | None = Field(default=None, description="What the admin should do about it.")

    @classmethod
    def success(cls, message: str = "The connection works.") -> Self:
        return cls(ok=True, message=message)

    @classmethod
    def failure(cls, message: str, *, fix: str | None = None) -> Self:
        return cls(ok=False, message=message, fix=fix)

    @classmethod
    def from_error(cls, error: ConnectorError) -> Self:
        """What the engine shows when ``check`` raises instead of returning."""
        return cls(ok=False, message=error.message, fix=error.fix)


class Resource(BaseModel):
    """Something the admin can choose to import: a repository, a project, a channel."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(description="Value stored in the configuration field named by the manifest.")
    name: str
    description: str | None = None
    url: str | None = None


class Estimate(BaseModel):
    """Approximate size of a first sync with the current configuration."""

    model_config = ConfigDict(frozen=True)

    items: int = Field(ge=0)
    note: str | None = Field(default=None, description="What the number covers or leaves out.")


@dataclass(frozen=True)
class Target:
    """The existing object of the source an action changes, as the connection imported it.

    Syna looks for the imported item it names and runs the action only for a caller who can
    read that item. Give its ``external_id`` when the input carries it, otherwise ``metadata``
    values the item has (all of them must match) or its ``title``, with its ``type`` when
    other items of the connection carry the same values. Text other than the external id is
    compared without regard to case.
    """

    external_id: str | None = None
    metadata: Mapping[str, Any] | None = None
    title: str | None = None
    type: str | None = None

    def __post_init__(self) -> None:
        if self.external_id is None and not self.metadata and self.title is None:
            raise ValueError("A target needs an external id, metadata or a title to match")


#: Reads the input of an action and returns the object it changes, several equivalent ways
#: to find it, or None when this input creates something.
Targets = Callable[[Any], Target | Sequence[Target] | None]


@dataclass(frozen=True)
class Action:
    """A write-back operation offered by a connector."""

    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    target: Targets | None = None

    def targets(self, payload: BaseModel) -> tuple[Target, ...]:
        """How to find the object ``payload`` changes in what the connection imported.

        Empty when the action creates something. Several targets are alternatives: one of
        them finds the object.
        """
        found = self.target(payload) if self.target is not None else None
        if found is None:
            return ()
        return (found,) if isinstance(found, Target) else tuple(found)

    def describe(self) -> dict[str, Any]:
        """JSON description with the schemas of the input and the output."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_model.model_json_schema(),
            "output_schema": self.output_model.model_json_schema(),
        }


def action[F: Callable[..., Awaitable[BaseModel]]](
    *, description: str, name: str | None = None, target: Targets | None = None
) -> Callable[[F], F]:
    """Declare a connector method as an action.

    The method takes ``(self, ctx, input)`` and returns its output; the pydantic models are
    read from the annotations of ``input`` and of the return value. The name defaults to the
    method name.

    An action that changes an existing object (comments on it, moves it) declares
    ``target``: a function of the input returning the :class:`Target` that finds the object
    among the imported items. Syna refuses the action, before calling the connector, to a
    caller who cannot read that item.
    """

    def decorate(method: F) -> F:
        hints = get_type_hints(method)
        parameters = list(inspect.signature(method).parameters)
        input_model = hints.get(parameters[2]) if len(parameters) == 3 else None
        output_model = hints.get("return")
        for model in (input_model, output_model):
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                raise TypeError(
                    f"Action {method.__qualname__} must be declared as "
                    "'async def name(self, ctx, input: InputModel) -> OutputModel'"
                )
        spec = Action(name or method.__name__, description, input_model, output_model, target)
        setattr(method, _ACTION_ATTRIBUTE, spec)
        return method

    return decorate


class Connector[ConfigT: BaseModel, SecretsT: BaseModel](ABC):
    """Base class of every connector.

    A connector is stateless: one instance serves every connection, and all that differs
    between two calls arrives in the context. Set ``manifest`` and implement ``check`` plus
    the operations matching the declared capabilities; the class refuses to be defined when
    the two disagree.
    """

    manifest: ClassVar[Manifest]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "manifest" not in vars(cls):
            return
        implemented = {
            Capability.PULL: cls.pull is not Connector.pull,
            Capability.WEBHOOK: cls.handle_webhook is not Connector.handle_webhook,
            Capability.DISCOVERY: cls.discover is not Connector.discover,
            Capability.ACTIONS: bool(cls.actions()),
        }
        for capability, present in implemented.items():
            if present != (capability in cls.manifest.capabilities):
                raise TypeError(
                    f"{cls.__name__}: the manifest "
                    f"{'does not declare' if present else 'declares'} the "
                    f"'{capability}' capability but the connector "
                    f"{'implements' if present else 'does not implement'} it"
                )

    @abstractmethod
    async def check(self, ctx: Context[ConfigT, SecretsT]) -> CheckResult:
        """Verify that the credentials and the configuration work, with the fewest requests.

        Return ``CheckResult.failure(message, fix=...)`` naming exactly what is wrong, or let
        a ``ConnectorError`` propagate: the engine reports it the same way.
        """

    async def discover(self, ctx: Context[ConfigT, SecretsT]) -> list[Resource]:
        """List what the credentials can import, so the admin can scope the connection.

        Called during setup, when the field the result fills may still be empty.
        """
        raise UnsupportedOperationError(f"{self.manifest.name} cannot list what to import.")

    async def estimate(self, ctx: Context[ConfigT, SecretsT]) -> Estimate | None:
        """Approximate number of items a first sync would import, or None when unknown."""
        return None

    def pull(self, ctx: Context[ConfigT, SecretsT]) -> AsyncIterator[Event]:
        """Yield what changed since ``ctx.cursor``, as an async generator.

        Contract with the engine:

        - Yield ``ItemUpsert`` and ``ItemDelete`` as changes are read, and a ``Checkpoint``
          whenever everything yielded so far is complete (typically after each page). The
          engine persists the cursor only at checkpoints and may stop or crash anywhere.
        - The next run starts from the last persisted cursor and may see again what followed
          it, so emitting an item twice must be harmless: same object, same external id.
        - End with a checkpoint. Raising a ``ConnectorError`` after some checkpoints keeps
          the progress they recorded; sync what can be synced before raising.
        - An empty ``ctx.cursor`` asks for a full sync: yield every item in scope. When a
          full sync ends without error, the engine removes the items of the connection that
          were not yielded, which is how deletions reach sources that do not report them.
        """
        raise UnsupportedOperationError(f"{self.manifest.name} cannot be synchronized.")

    async def authenticate_webhook(
        self, ctx: Context[ConfigT, SecretsT], request: WebhookRequest
    ) -> str | None:
        """Verify the signature and return a delivery ID for deduplication before handling."""
        return None

    async def handle_webhook(
        self, ctx: Context[ConfigT, SecretsT], request: WebhookRequest
    ) -> WebhookResult:
        """Authenticate a request pushed by the source and translate it into item events.

        Verify the signature or the shared secret before reading the payload, and raise
        ``WebhookRejectedError`` when it does not match. Return the delivery identifier so
        the engine can ignore a request it has already processed.
        """
        raise UnsupportedOperationError(f"{self.manifest.name} does not receive webhooks.")

    @classmethod
    def actions(cls) -> tuple[Action, ...]:
        """Actions declared with ``@action``, in definition order."""
        found: dict[str, Action] = {}
        for klass in reversed(cls.__mro__):
            for member in vars(klass).values():
                spec = getattr(member, _ACTION_ATTRIBUTE, None)
                if isinstance(spec, Action):
                    found[spec.name] = spec
        return tuple(found.values())

    async def run_action(
        self, ctx: Context[ConfigT, SecretsT], name: str, data: Mapping[str, Any] | BaseModel
    ) -> BaseModel:
        """Validate ``data`` against the input model of the action and run it.

        Raises ``pydantic.ValidationError`` when the input does not fit the model.
        """
        for klass in type(self).__mro__:
            for attribute, member in vars(klass).items():
                spec = getattr(member, _ACTION_ATTRIBUTE, None)
                if isinstance(spec, Action) and spec.name == name:
                    payload = spec.input_model.model_validate(data)
                    result = await getattr(self, attribute)(ctx, payload)
                    return spec.output_model.model_validate(result)
        raise UnsupportedOperationError(f"{self.manifest.name} has no action named '{name}'.")
