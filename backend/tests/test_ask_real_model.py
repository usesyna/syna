"""Ask against five similar memories with the real models, opt in with ``-m real_model``.

The default run and CI exclude it. It reads the provider key from the environment or
the developer's .env, and is skipped when there is none. Unlike the stubbed tests, the
embedding and chat models are the real ones, so it scores retrieval and source
selection as well as the answer.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import router as ask_router
from syna.llm import config as llm_config

from .ask_support import ask
from .conftest import World
from .search_support import note, run_jobs
from .test_ask_similar_memories import RENEWAL_FEES

pytestmark = pytest.mark.real_model


@pytest.fixture
def real_models(monkeypatch: pytest.MonkeyPatch) -> None:
    env = llm_config.ModelEnvironment()
    monkeypatch.setattr(llm_config, "get_environment", lambda: env)
    if (
        llm_config.instance_config("chat") is None
        or llm_config.instance_config("embedding") is None
    ):
        pytest.skip("no model provider key in the environment")
    ask_router.throttle.clear()


@pytest.mark.parametrize(("vendor", "month"), list(RENEWAL_FEES))
async def test_real_model_answers_with_the_matching_renewal_fee(
    real_models: None, db: AsyncSession, world: World, vendor: str, month: str
) -> None:
    notes = {}
    for (v, m), fee in RENEWAL_FEES.items():
        item = await note(
            db,
            world.owner,
            world.general,
            "Vendor renewal meeting",
            f"At the {m} meeting, {v} agreed to a renewal fee of {fee} euros.",
            level_rank=0,
        )
        notes[v, m] = str(item.id)
    await run_jobs()

    turn = await ask(
        world.viewer.client,
        f"What renewal fee did {vendor} agree to in {month}?",
        workspace_id=world.acme,
        mode="answer",
    )

    fee = str(RENEWAL_FEES[vendor, month])
    assert fee in turn["answer"].replace(".", "").replace(",", "")
    assert notes[vendor, month] in {source["item_id"] for source in turn["sources"]}
