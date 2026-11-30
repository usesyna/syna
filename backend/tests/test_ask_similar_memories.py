import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from .ask_support import ask
from .conftest import World
from .search_support import install_embeddings, note, run_jobs

RENEWAL_FEES = {
    ("Atlas", "March"): 1200,
    ("Atlas", "June"): 1500,
    ("Atlas", "October"): 1800,
    ("Beacon", "March"): 1400,
    ("Beacon", "June"): 1600,
}


@pytest.fixture
async def renewal_notes(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> dict[tuple[str, str], str]:
    install_embeddings(monkeypatch)
    notes = {}
    for (vendor, month), fee in RENEWAL_FEES.items():
        item = await note(
            db,
            world.owner,
            world.general,
            "Vendor renewal meeting",
            f"At the {month} meeting, {vendor} agreed to a renewal fee of {fee} euros.",
            level_rank=0,
        )
        notes[vendor, month] = str(item.id)
    await run_jobs()
    return notes


@pytest.mark.parametrize(("vendor", "month"), list(RENEWAL_FEES))
async def test_ask_ranks_the_matching_renewal_meeting_first(
    world: World, renewal_notes: dict[tuple[str, str], str], vendor: str, month: str
) -> None:
    turn = await ask(
        world.viewer.client,
        f"What renewal fee did {vendor} agree to in {month}?",
        workspace_id=world.acme,
        mode="sources_only",
    )

    assert turn["sources"]
    first = turn["sources"][0]
    assert first["item_id"] == renewal_notes[vendor, month]
    assert f"{RENEWAL_FEES[vendor, month]} euros" in first["excerpt"]
