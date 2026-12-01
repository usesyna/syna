"""A workspace capture address: mail sent to it becomes items of the connection.

The connector calls nothing and receives nothing by itself. Syna receives the mail
(through its inbound webhook or the mailbox it polls, see ``syna.capture.inbound``),
finds the connection by the token of the address, and writes each message through the
routing rules of the connection like any other item.
"""

from syna_connector_sdk import CheckResult, Connector, Context, Manifest, NoSecrets

from .config import EmailConfig
from .version import __version__


class EmailConnector(Connector[EmailConfig, NoSecrets]):
    manifest = Manifest(
        key="email",
        name="E-mail capture address",
        version=__version__,
        description="Keeps the mail sent to a private address of the workspace as items.",
        config_model=EmailConfig,
        capabilities=frozenset(),
    )

    async def check(self, ctx: Context[EmailConfig, NoSecrets]) -> CheckResult:
        return CheckResult.success(
            "Ready: mail sent to the capture address of this connection is kept as items."
        )
