from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, SecretStr, ValidationError
from sdk_sample import NotesConnector
from syna_connector_sdk import (
    Capability,
    Checkpoint,
    Item,
    ItemDelete,
    ItemType,
    Manifest,
    is_compatible,
)


@pytest.mark.parametrize(
    ("target", "running", "expected"),
    [
        ("0.1.0", "0.1.0", True),
        ("0.1", "0.1.7", True),
        ("0.1.0", "0.2.0", False),
        ("0.2.0", "0.1.0", False),
        ("1.2.0", "1.4.1", True),
        ("1.5.0", "1.4.1", False),
        ("1.0.0", "2.0.0", False),
        ("latest", "1.0.0", False),
    ],
)
def test_compatibility_rule(target, running, expected):
    assert is_compatible(target, running) is expected


def test_item_accepts_the_documented_fields():
    item = Item(
        external_id="42",
        type=ItemType.ISSUE,
        title="Crash on start",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        labels=["bug"],
        metadata={"state": "open", "votes": 3},
    )
    assert item.type == "issue"
    assert item.body_format == "markdown"
    assert item.labels == ("bug",)


def test_item_rejects_core_owned_fields():
    with pytest.raises(ValidationError):
        Item(external_id="42", type="issue", level_rank=0)


def test_item_rejects_naive_timestamps_and_odd_types():
    with pytest.raises(ValidationError):
        Item(external_id="42", type="issue", updated_at=datetime(2026, 1, 1))
    with pytest.raises(ValidationError):
        Item(external_id="42", type="Pull Request")
    with pytest.raises(ValidationError):
        Item(external_id="", type="issue")


def test_checkpoint_snapshots_the_cursor():
    cursor = {"repos": {"a/b": "2026-01-01T00:00:00Z"}}
    checkpoint = Checkpoint(cursor)
    cursor["repos"]["a/b"] = "changed"
    assert checkpoint.cursor == {"repos": {"a/b": "2026-01-01T00:00:00Z"}}


def test_checkpoint_rejects_what_cannot_be_stored_as_json():
    with pytest.raises(TypeError):
        Checkpoint({"at": datetime(2026, 1, 1, tzinfo=UTC)})
    with pytest.raises(TypeError):
        Checkpoint(["not", "an", "object"])


def test_manifest_describes_both_forms():
    described = NotesConnector.manifest.describe()
    assert described["key"] == "notes"
    assert described["capabilities"] == ["actions", "discovery", "pull", "webhook"]
    assert described["config_schema"]["properties"]["notebooks"]["title"] == "Notebooks"
    token = described["secrets_schema"]["properties"]["token"]
    assert token["format"] == "password"
    assert token["writeOnly"] is True


def test_manifest_requires_secret_fields_to_be_masked():
    class Leaky(BaseModel):
        token: str

    with pytest.raises(ValidationError, match="SecretStr"):
        Manifest(
            key="leaky",
            name="Leaky",
            description="Keeps its token in clear.",
            version="1.0.0",
            secrets_model=Leaky,
            capabilities={Capability.PULL},
        )


def test_manifest_ties_discovery_to_a_config_field():
    class Secrets(BaseModel):
        token: SecretStr

    common = {
        "key": "x",
        "name": "X",
        "description": "X.",
        "version": "1",
        "secrets_model": Secrets,
    }
    with pytest.raises(ValidationError, match="go together"):
        Manifest(**common, capabilities={Capability.DISCOVERY})
    with pytest.raises(ValidationError, match="not a config field"):
        Manifest(**common, capabilities={Capability.DISCOVERY}, discovery_field="missing")


def test_items_are_not_restricted_unless_flagged():
    assert Item(external_id="1", type="note").restricted is False
    assert Item(external_id="1", type="note", restricted=True).restricted is True


def test_a_prefix_delete_needs_a_prefix():
    assert ItemDelete("42#", prefix=True).prefix is True
    assert ItemDelete("42#1") == ItemDelete("42#1", prefix=False)
    with pytest.raises(ValueError, match="non-empty prefix"):
        ItemDelete("", prefix=True)
