"""How to connect an agent: the configuration the "Connect an agent" screen shows."""

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.instance import settings as instance_settings
from syna.mcp.server import mcp_url

router = APIRouter(tags=["mcp"])

TOKEN_PLACEHOLDER = "<personal access token>"


class McpClientConfig(BaseModel):
    enabled: bool = Field(description="Whether the MCP server is switched on for this instance.")
    url: str = Field(description="The address agents connect to.")
    transport: Literal["streamable-http"]
    authorization: str = Field(description="The header every request carries.")
    note: str
    config: dict[str, Any] = Field(
        description="An `mcpServers` entry to paste into the configuration of an MCP client."
    )


@router.get("/mcp/client-config")
async def get_mcp_client_config(_: PrincipalDep, session: SessionDep) -> McpClientConfig:
    """What an MCP client needs to connect: the server address and how to authenticate."""
    settings = await instance_settings.get_settings(session)
    url = mcp_url()
    return McpClientConfig(
        enabled=settings.mcp_enabled,
        url=url,
        transport="streamable-http",
        authorization=f"Bearer {TOKEN_PLACEHOLDER}",
        note=(
            "Create a personal access token in your account settings and put it in place of "
            f"{TOKEN_PLACEHOLDER}. The agent reaches what the token allows: choose its "
            "workspace, projects, highest level and read-only or read-write access."
        ),
        config={
            "mcpServers": {
                "syna": {
                    "type": "http",
                    "url": url,
                    "headers": {"Authorization": f"Bearer {TOKEN_PLACEHOLDER}"},
                }
            }
        },
    )
