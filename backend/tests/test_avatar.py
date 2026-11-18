"""Profile photos: setting one, what is accepted, who may fetch it, and how it travels."""

import struct
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.avatars import service
from syna.avatars.service import jpeg_size, photo_type
from syna.config import get_settings

from .conftest import Actor, Api, Streams, World
from .messaging import create_channel
from .search_support import run_jobs
from .test_emoji import png
from .test_guests import invite_guest
from .test_messaging_realtime import connect, received
from .test_two_step import enrol


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    blobs = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", blobs)
    return blobs


def stored(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


def jpeg(width: int = 512, height: int = 512) -> bytes:
    """The headers of a JPEG up to its frame, as a camera writes them, and a little data."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    exif = b"\xff\xe1" + struct.pack(">H", 10) + b"Exif\x00\x00\x00\x00"
    frame = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + exif + frame + b"\xff\xda" + b"\x00" * 64 + b"\xff\xd9"


def webp(width: int = 512, height: int = 512) -> bytes:
    size = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    return b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + b"\x00" * 8 + size + b"\x00" * 32


async def upload(actor: Actor, image: bytes, content_type: str = "image/webp"):
    return await actor.client.put(
        "/auth/me/avatar", files={"image": ("photo", image, content_type)}
    )


async def set_photo(actor: Actor, image: bytes | None = None) -> str:
    response = await upload(actor, image if image is not None else webp())
    assert response.status_code == 200, response.text
    return response.json()["avatar_url"].removeprefix("/api/v1")


def test_photos_are_recognized_from_their_header() -> None:
    assert jpeg_size(jpeg(640, 480)) == (640, 480)
    assert photo_type(jpeg(300, 200)) == ("jpeg", 300, 200)
    assert photo_type(png(20, 10)) == ("png", 20, 10)
    assert photo_type(webp(512, 512)) == ("webp", 512, 512)
    gif = b"GIF89a" + struct.pack("<HH", 16, 8) + b"\x00" * 10
    assert photo_type(gif) is None
    assert photo_type(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None
    # A JPEG whose data starts before any frame says how large it is.
    assert jpeg_size(b"\xff\xd8\xff\xda" + b"\x00" * 32) is None
    assert jpeg_size(b"\xff\xd8\xff\xe0\x00\x01") is None


async def test_a_person_sets_a_photo_that_colleagues_see(world: World) -> None:
    url = await set_photo(world.editor)
    assert url.startswith(f"/users/{world.editor.id}/avatar?v=")
    me = (await world.editor.client.get("/auth/me")).json()
    assert me["user"]["avatar_url"] == f"/api/v1{url}"
    members = (await world.viewer.client.get(f"/workspaces/{world.acme}/members")).json()
    shown = {member["user_id"]: member["avatar_url"] for member in members}
    assert shown[str(world.editor.id)] == f"/api/v1{url}"
    assert shown[str(world.viewer.id)] is None

    image = await world.viewer.client.get(url)
    assert image.status_code == 200
    assert image.content == webp()
    assert image.headers["content-type"] == "image/webp"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert image.headers["content-disposition"] == "inline"
    assert image.headers["content-security-policy"].startswith("default-src 'none'")
    # The browser keeps it privately and asks again at every use, so access is checked.
    assert image.headers["cache-control"] == "private, no-cache"
    version = url.rpartition("v=")[2]
    assert image.headers["etag"] == f'"{version}"'
    unversioned = await world.viewer.client.get(f"/users/{world.editor.id}/avatar")
    assert unversioned.headers["cache-control"] == "private, no-cache"
    assert unversioned.headers["etag"] == image.headers["etag"]


async def test_a_kept_photo_is_confirmed_only_to_who_still_sees_the_person(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    url = await set_photo(world.editor)
    etag = (await guest.client.get(url)).headers["etag"]
    kept = await guest.client.get(url, headers={"If-None-Match": etag})
    assert kept.status_code == 304
    assert kept.content == b""
    assert kept.headers["etag"] == etag
    assert kept.headers["cache-control"] == "private, no-cache"
    # Another version is sent in full.
    other = await guest.client.get(url, headers={"If-None-Match": '"0"'})
    assert (other.status_code, other.content) == (200, webp())
    # Out of the channel: the same answer as no photo, never a 304.
    removed = await world.editor.client.delete(f"/conversations/{channel['id']}/members/{guest.id}")
    assert removed.status_code == 204, removed.text
    lost = await guest.client.get(url, headers={"If-None-Match": etag})
    assert (lost.status_code, lost.json()["code"]) == (404, "avatar.not_found")
    # Removed: the same 404 for everyone, whatever the browser kept.
    await world.editor.client.delete("/auth/me/avatar")
    gone = await world.viewer.client.get(url, headers={"If-None-Match": etag})
    assert (gone.status_code, gone.json()["code"]) == (404, "avatar.not_found")


async def test_only_the_people_who_see_the_person_fetch_the_photo(world: World) -> None:
    url = await set_photo(world.viewer)
    # The outsider shares no workspace with the viewer: the same answer as no photo at all.
    hidden = await world.outsider.client.get(url)
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "avatar.not_found"
    none = await world.viewer.client.get(f"/users/{world.admin.id}/avatar")
    assert (none.status_code, none.json()["code"]) == (404, "avatar.not_found")
    # The editor is in both workspaces: seen by the outsider through the other one.
    other = await set_photo(world.editor)
    assert (await world.outsider.client.get(other)).status_code == 200
    # A suspended member is seen by nobody there any more.
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    assert (await world.admin.client.get(url)).status_code == 404
    members = (await world.admin.client.get(f"/workspaces/{world.acme}/members")).json()
    assert next(m for m in members if m["user_id"] == str(world.viewer.id))["avatar_url"] is None


async def test_what_is_not_a_small_photo_is_refused(world: World) -> None:
    svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"
    refused = await upload(world.editor, svg, "image/svg+xml")
    assert (refused.status_code, refused.json()["code"]) == (422, "avatar.invalid_image")
    gif = b"GIF89a" + struct.pack("<HH", 16, 8) + b"\x00" * 10
    assert (await upload(world.editor, gif, "image/gif")).json()["code"] == "avatar.invalid_image"
    huge = await upload(world.editor, jpeg(4000, 3000), "image/jpeg")
    assert (huge.status_code, huge.json()["code"]) == (422, "avatar.too_many_pixels")
    heavy = await upload(world.editor, webp() + b"\x00" * (600 * 1024))
    assert heavy.status_code == 413
    # A type that says image is not believed: the content decides.
    disguised = await upload(world.editor, b"%PDF-1.7 not a photo", "image/png")
    assert disguised.json()["code"] == "avatar.invalid_image"
    await set_photo(world.editor, jpeg())
    me = (await world.editor.client.get("/auth/me")).json()["user"]
    image = await world.editor.client.get(me["avatar_url"].removeprefix("/api/v1"))
    assert image.headers["content-type"] == "image/jpeg"


async def test_replacing_or_removing_deletes_the_old_file(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    first = await set_photo(world.editor)
    second = await set_photo(world.editor, png(64, 64))
    assert first != second
    await run_jobs()
    files = stored(storage_dir)
    assert len(files) == 1
    assert (await world.viewer.client.get(first)).content == png(64, 64)

    removed = await world.editor.client.delete("/auth/me/avatar")
    assert removed.status_code == 200
    assert removed.json() == {"avatar_url": None}
    await run_jobs()
    assert not stored(storage_dir)
    assert (await world.viewer.client.get(second)).status_code == 404
    # Removing again changes nothing.
    assert (await world.editor.client.delete("/auth/me/avatar")).status_code == 200


async def test_a_conditional_request_compares_tags_weakly(world: World) -> None:
    url = await set_photo(world.editor)
    version = url.rpartition("v=")[2]
    for tags in (f'W/"{version}"', "*", f'"0", W/"1", "{version}"', f' "0" ,W/"{version}" '):
        kept = await world.viewer.client.get(url, headers={"If-None-Match": tags})
        assert (kept.status_code, kept.content) == (304, b""), tags
    for tags in ('"0"', f'W/"{version}x"', f"{version}", ""):
        sent = await world.viewer.client.get(url, headers={"If-None-Match": tags})
        assert (sent.status_code, sent.content) == (200, webp()), tags
    # Whoever does not see the person gets the same 404, whatever the tag.
    for tags in ("*", f'W/"{version}"'):
        hidden = await world.outsider.client.get(
            f"/users/{world.viewer.id}/avatar", headers={"If-None-Match": tags}
        )
        assert (hidden.status_code, hidden.json()["code"]) == (404, "avatar.not_found")
    viewer = await set_photo(world.viewer)
    hidden = await world.outsider.client.get(viewer, headers={"If-None-Match": "*"})
    assert (hidden.status_code, hidden.json()["code"]) == (404, "avatar.not_found")


async def test_an_upload_that_fails_leaves_no_file(
    world: World, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(session: AsyncSession, user: User) -> None:
        raise RuntimeError("the change failed after the file was written")

    async def failing_commit(session: AsyncSession, user: User) -> None:
        async def commit() -> None:
            raise RuntimeError("the commit failed")

        monkeypatch.setattr(session, "commit", commit)

    for announce in (failing, failing_commit):
        with monkeypatch.context() as patch:
            patch.setattr(service, "_announce", announce)
            with pytest.raises(RuntimeError):
                await upload(world.editor, webp())
        assert not stored(storage_dir), announce.__name__
    me = (await world.editor.client.get("/auth/me")).json()["user"]
    assert me["avatar_url"] is None


async def test_an_upload_committed_before_its_commit_failed_keeps_its_file(
    world: World, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lost_acknowledgement(session: AsyncSession, user: User) -> None:
        commit = session.commit

        async def committed_then_failing() -> None:
            await commit()
            raise RuntimeError("the connection dropped after the commit")

        monkeypatch.setattr(session, "commit", committed_then_failing)

    with monkeypatch.context() as patch:
        patch.setattr(service, "_announce", lost_acknowledgement)
        with pytest.raises(RuntimeError):
            await upload(world.editor, webp())
    assert len(stored(storage_dir)) == 1
    url = (await world.editor.client.get("/auth/me")).json()["user"]["avatar_url"]
    image = await world.viewer.client.get(url.removeprefix("/api/v1"))
    assert (image.status_code, image.content) == (200, webp())


async def test_a_deactivated_account_leaves_no_photo(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    url = await set_photo(world.viewer)
    response = await world.owner.client.patch(
        f"/instance/users/{world.viewer.id}", json={"is_active": False}
    )
    assert response.status_code == 200, response.text
    await run_jobs()
    assert (await world.editor.client.get(url)).status_code == 404
    assert await db.scalar(select(User.avatar_key).where(User.id == world.viewer.id)) is None
    assert not stored(storage_dir)


async def test_a_photo_is_set_from_a_browser_session_only(api: Api, world: World) -> None:
    token, _ = await api.token(world.editor)
    refused = await token.put("/auth/me/avatar", files={"image": ("p", webp(), "image/webp")})
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")
    assert (await token.delete("/auth/me/avatar")).status_code == 403


async def test_a_guest_sees_only_the_photos_of_the_people_of_their_conversations(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    editor = await set_photo(world.editor)
    viewer = await set_photo(world.viewer)
    assert (await guest.client.get(editor)).status_code == 200
    assert (await guest.client.get(viewer)).status_code == 404
    contacts = (await guest.client.get(f"/workspaces/{world.acme}/contacts")).json()
    assert {c["user_id"]: c["avatar_url"] for c in contacts}[str(world.editor.id)] == (
        f"/api/v1{editor}"
    )
    # The guest sets their own, which the people of the channel see, and nobody else.
    own = await set_photo(guest)
    assert (await world.editor.client.get(own)).status_code == 200
    assert (await world.outsider.client.get(own)).status_code == 404
    # Out of the channel, the guest sees nobody's photo any more.
    removed = await world.editor.client.delete(f"/conversations/{channel['id']}/members/{guest.id}")
    assert removed.status_code == 204, removed.text
    assert (await guest.client.get(editor)).status_code == 404


async def test_a_new_photo_reaches_the_people_who_see_the_person_at_once(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    connected = await connect(streams, world.viewer, world.outsider, world.editor)
    url = await set_photo(world.admin)
    await world.admin.client.delete("/auth/me/avatar")
    frames = await received(db, connected)
    changes = [f["data"] for f in frames["viewer"] if f["type"] == "avatar.changed"]
    assert changes == [
        {"user_id": str(world.admin.id), "avatar_url": f"/api/v1{url}"},
        {"user_id": str(world.admin.id), "avatar_url": None},
    ]
    assert not [f for f in frames["outsider"] if f["type"] == "avatar.changed"]


async def test_photos_travel_in_a_workspace_that_requires_two_step(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    # The owner and the admin share only Acme, which requires two-step verification.
    await enrol(world.owner)
    await enrol(world.admin)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    connected = await connect(streams, world.owner, world.admin, world.viewer)
    admin = await set_photo(world.admin)
    owner = await set_photo(world.owner)
    assert (await world.owner.client.get(admin)).status_code == 200
    assert (await world.admin.client.get(owner)).status_code == 200
    # The viewer has not set it up, so cannot enter Acme: the same answer as no photo.
    held = await world.viewer.client.get(admin)
    assert (held.status_code, held.json()["code"]) == (404, "avatar.not_found")
    frames = await received(db, connected)

    def changed(name: str) -> list[str]:
        return [f["data"]["user_id"] for f in frames[name] if f["type"] == "avatar.changed"]

    assert str(world.admin.id) in changed("owner")
    assert str(world.owner.id) in changed("admin")
    assert changed("viewer") == []
