from drive_fakes import CONFIG, ROOT, SECRETS, changes, children, drive, export, file, folder
from syna_connector_google_drive import GoogleDriveConnector
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = GoogleDriveConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        source = drive()
        children(
            source, ROOT, [folder("1PoliciesFolder", "Policies"), file("1DocWelcome", "Welcome")]
        )
        children(source, "1PoliciesFolder", [file("1DocLeave", "Leave", parent="1PoliciesFolder")])
        export(source, "1DocWelcome", "# Welcome")
        export(source, "1DocLeave", "# Leave")
        changes(source, "start-1", [])
        return source
