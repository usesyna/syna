"""Cards of links in pages, and videos and audio served in parts."""

import base64
import io

import httpx
import pytest
from PIL import Image

from syna.messaging import previews
from syna.storage.download import byte_range

from .conftest import World
from .test_messaging_previews import Site
from .test_page_memory import create as create_page


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    fake = Site()
    monkeypatch.setattr(previews, "client", fake.client)
    return fake


async def test_an_editor_gets_the_title_of_a_link(world: World, site: Site) -> None:
    page = await create_page(world.editor, world.general)
    url = f"/pages/{page['id']}/link-preview"
    found = await world.editor.client.post(url, json={"url": "https://example.org/plan"})
    assert found.is_success, found.text
    assert found.json()["title"] == "Quarterly & plan"
    assert found.json()["site_name"] == "Example"
    # Only pages of the web over https are read.
    for address in ("http://example.org/plan", "file:///etc/passwd", "nothing"):
        empty = await world.editor.client.post(url, json={"url": address})
        assert set(empty.json().values()) == {None}
    # The page, then the picture it names, which is not one here.
    assert site.requests == ["https://example.org/plan", "https://example.com/tracker.png"]
    assert found.json()["image"] is None
    refused = await world.viewer.client.post(url, json={"url": "https://example.org/plan"})
    assert refused.status_code == 404


async def test_a_card_holds_a_small_picture_of_the_page(world: World, site: Site) -> None:
    page = await create_page(world.editor, world.general)
    url = f"/pages/{page['id']}/link-preview"
    picture = io.BytesIO()
    Image.new("RGB", (1200, 630), "navy").save(picture, "PNG")
    html = '<title>Shop</title><meta property="og:image" content="/cover.png">'
    site.pages["https://shop.example/"] = httpx.Response(
        200, text=html, headers={"Content-Type": "text/html"}
    )
    site.pages["https://shop.example/cover.png"] = httpx.Response(
        200, content=picture.getvalue(), headers={"Content-Type": "image/png"}
    )
    card = (await world.editor.client.post(url, json={"url": "https://shop.example/"})).json()
    assert card["title"] == "Shop"
    kind, data = card["image"].split(",")
    assert kind == "data:image/webp;base64"
    with Image.open(io.BytesIO(base64.b64decode(data))) as small:
        assert small.size == (480, 252)
    # What is not a picture leaves the card without one.
    site.pages["https://shop.example/cover.png"] = httpx.Response(
        200, content=b"<svg onload=alert(1)>", headers={"Content-Type": "image/png"}
    )
    card = (await world.editor.client.post(url, json={"url": "https://shop.example/"})).json()
    assert (card["title"], card["image"]) == ("Shop", None)


async def test_a_video_is_served_in_parts(world: World) -> None:
    made = await world.editor.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": ("clip.mp4", b"0123456789", "video/mp4")},
        data={"level_rank": "0"},
    )
    assert made.is_success, made.text
    url = f"/attachments/{made.json()['id']}/content"
    whole = await world.editor.client.get(url)
    assert whole.status_code == 200
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["content-disposition"].startswith("attachment")
    part = await world.editor.client.get(url, headers={"Range": "bytes=2-4"})
    assert (part.status_code, part.content) == (206, b"234")
    assert part.headers["content-range"] == "bytes 2-4/10"
    past = await world.editor.client.get(url, headers={"Range": "bytes=20-"})
    assert past.status_code == 416


def test_ranges() -> None:
    assert byte_range("bytes=0-", 10) == (0, 9)
    assert byte_range("bytes=-3", 10) == (7, 9)
    assert byte_range("bytes=4-99", 10) == (4, 9)
    for ignored in (None, "", "bytes=-", "bytes=0-1,3-4", "items=0-1", "bytes=5-2"):
        assert byte_range(ignored, 10) is None
