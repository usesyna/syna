"""What the automation screens need from the API: schemas, dry runs of unsaved rules, examples,
run history paging, placing living blocks, labels and block states."""

from syna.main import app


def _union_members(field: dict) -> dict:
    """The oneOf of a property, looking through an optional wrapper."""
    for option in field.get("anyOf", [field]):
        if "oneOf" in option:
            return option
    raise AssertionError(f"no union in {field}")


def test_rule_requests_and_responses_have_their_own_discriminated_models() -> None:
    schemas = app.openapi()["components"]["schemas"]
    seen = {}
    for name in ("AutomationRuleCreate", "AutomationRuleUpdate", "AutomationRuleOut"):
        for prop in ("trigger", "action"):
            union = _union_members(schemas[name]["properties"][prop])
            members = {option["$ref"] for option in union["oneOf"]}
            # Every variant the discriminator maps to is one the union offers.
            assert set(union["discriminator"]["mapping"].values()) == members, (name, prop)
            seen[name, prop] = members
    for prop in ("trigger", "action"):
        assert seen["AutomationRuleCreate", prop] == seen["AutomationRuleUpdate", prop]
        assert not seen["AutomationRuleCreate", prop] & seen["AutomationRuleOut", prop]
    # Requests take what is optional, responses always carry every field.
    request = schemas["RuleMemoryTrigger"]
    response = schemas["RuleMemoryTriggerOut"]
    assert "events" not in request.get("required", [])
    assert {"type", "events", "debounce_seconds"} <= set(response["required"])
    assert "RuleConditionsOut" in schemas
