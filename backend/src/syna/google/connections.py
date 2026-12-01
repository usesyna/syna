"""Google connections that sign in with the Google account their owner connected in Syna.

A personal connection of a connector listed in :data:`SCOPES` may choose the sign-in method
``account``: nothing is stored in the connection, and each time it runs the engine hands
the connector the OAuth sign-in of the owner's grant (:func:`credentials`), with the client
that issued it. Disconnecting the Google account, or a grant without the scope the
connector needs, stops the connection at once with a problem the owner can fix.
"""

from typing import Any

from syna_connector_google_calendar import ACCOUNT
from syna_connector_google_calendar import SCOPE as CALENDAR_SCOPE
from syna_connector_sdk import AuthenticationError, InvalidConfigurationError

from syna.connections.models import Connection, ConnectionScope
from syna.db import SessionLocal
from syna.google import accounts, configured

# The connectors that can sign in with the owner's Google account, with the scope each needs.
SCOPES = {"google_calendar": CALENDAR_SCOPE}

__all__ = ["ACCOUNT", "CALENDAR_SCOPE", "SCOPES", "credentials"]


async def credentials(connection: Connection) -> tuple[dict[str, Any], dict[str, str]] | None:
    """The configuration and secrets a connection runs with when it signs in with the
    Google account of its owner; None for any other connection."""
    scope = SCOPES.get(connection.connector_key)
    if scope is None or (connection.config or {}).get("auth") != ACCOUNT:
        return None
    if connection.scope is not ConnectionScope.PERSONAL or connection.owner_id is None:
        raise InvalidConfigurationError(
            "Only a personal connection can sign in with the Google account of its owner.",
            fix="Choose the sign-in method 'service_account' for a connection shared by a team.",
        )
    if not configured():
        raise InvalidConfigurationError(
            "Google sign-in is not set up on this server.",
            fix=(
                "Ask the administrator of Syna to set up the Google OAuth client, or choose "
                "the sign-in method 'oauth' or 'service_account'."
            ),
        )
    async with SessionLocal() as session:
        account = await accounts.account_with(session, connection.owner_id, scope)
        if account is None:
            raise AuthenticationError(
                "Your Google account is not connected in Syna with access to your calendar.",
                fix=(
                    "Open Settings, You, Profile, choose Allow calendar access next to your "
                    "Google account and accept every permission Google asks for, then retry."
                ),
            )
        config, secrets = accounts.connector_credentials(account)
    return {**connection.config, **config}, secrets
