"""The caller's workspace favourites, as visible in their sidebar."""

from syna import permissions
from syna.favourites import router as favourites
from syna.mcp.tools import Arguments, Call, Id, Outcome, ToolError, _audit_write, _lines, tool


class Workspace(Arguments):
    workspace_id: Id


def _label(pin: favourites.FavouriteOut) -> str:
    level = f", level {pin.level_rank}" if pin.level_rank is not None else ""
    return f"{pin.title} [{pin.kind}{level}] target_id={pin.target_id}"


def _listed(pins: favourites.FavouritesOut) -> Outcome:
    return Outcome(
        pins.model_dump(mode="json"),
        _lines(
            "Favourites:",
            [f"- {_label(p)}" for p in pins.items],
            "No favourites in this workspace.",
        ),
    )


@tool(
    "list_favourites",
    Workspace,
    target="favourite",
    description="List your visible sidebar pins in one workspace, in their saved order.",
)
async def list_favourites(call: Call, args: Workspace) -> Outcome:
    access = await _access(call, args)
    pins = await favourites.list_favourites(access, call.principal, call.session)

    async def unchanged() -> None:
        if await favourites.list_favourites(access, call.principal, call.session) != pins:
            raise ToolError("server.busy", "The favourites changed. Read the list again.")

    call.authorization.guard(unchanged)
    return _listed(pins)


class Pin(Workspace, favourites.FavouriteTarget):
    pass


class PinOrder(Workspace, favourites.FavouriteOrder):
    pass


async def _access(call: Call, args: Workspace) -> permissions.WorkspaceAccess:
    return await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, permissions.Role.GUEST
    )


async def _audit_pins(call: Call, args: Workspace) -> None:
    await _audit_write(
        call, workspace_id=args.workspace_id, target_type="user", target_id=call.principal.user_id
    )


@tool(
    "add_favourite",
    Pin,
    target="favourite",
    writes=True,
    description=(
        "Pin a readable target to your workspace sidebar. Changing favourites requires a "
        "browser session."
    ),
)
async def add_favourite(call: Call, args: Pin) -> Outcome:
    pin, _ = await favourites.add_pin(call.session, call.principal, await _access(call, args), args)
    await _audit_pins(call, args)
    return Outcome(
        {"favourite": pin.model_dump(mode="json")},
        f"Pinned {_label(pin)}.",
    )


@tool(
    "remove_favourite",
    Pin,
    target="favourite",
    writes=True,
    description=(
        "Remove a pin from your workspace sidebar. Changing favourites requires a browser session."
    ),
)
async def remove_favourite(call: Call, args: Pin) -> Outcome:
    await favourites.remove_pin(
        call.session, call.principal, await _access(call, args), args.kind, args.target_id
    )
    await _audit_pins(call, args)
    return Outcome({"target_id": args.target_id}, f"Removed favourite {args.target_id}.")


@tool(
    "reorder_favourites",
    PinOrder,
    target="favourite",
    writes=True,
    description=(
        "Put the named pins first in your workspace sidebar. Changing favourites requires a "
        "browser session."
    ),
)
async def reorder_favourites(call: Call, args: PinOrder) -> Outcome:
    pins = await favourites.reorder_pins(
        call.session, call.principal, await _access(call, args), args
    )
    await _audit_pins(call, args)
    return _listed(pins)
