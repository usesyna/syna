from datetime import UTC, datetime

from syna_connector_transcripts.meeting import (
    ActionItem,
    Meeting,
    Segment,
    format_clock,
    meeting_item,
    parse_moment,
)


def meeting(**fields) -> Meeting:
    base = {
        "external_id": "m1",
        "provider": "generic",
        "title": "Budget review",
        "started_at": datetime(2026, 3, 5, 16, 0, tzinfo=UTC),
        "duration_seconds": 2700,
        "participants": ("Alice", "Bob"),
        "url": "https://rec.example/m1",
        "summary": "We agreed on Q1.",
        "action_items": (ActionItem("Send it", "Alice"), ActionItem("Book room", None, True)),
        "segments": (
            Segment("Alice", 5, "Hello."),
            Segment("Alice", 9, "Let's start."),
            Segment("Bob", 3725, "Ready."),
            Segment("Alice", None, "Back to me."),
        ),
    }
    return Meeting(**{**base, **fields})


def test_a_meeting_becomes_one_readable_item():
    item = meeting_item(meeting())
    assert item.type == "transcript"
    assert item.external_id == "m1"
    assert item.title == "Budget review"
    assert item.url == "https://rec.example/m1"
    assert item.created_at.isoformat() == "2026-03-05T16:00:00+00:00"
    assert item.body == (
        "Meeting on 2026-03-05 at 16:00 UTC, 45 minutes.\n\n"
        "Participants: Alice, Bob.\n\n"
        "Recording: https://rec.example/m1\n\n"
        "## Summary\n\nWe agreed on Q1.\n\n"
        "## Action items\n\n- [ ] Send it (Alice)\n- [x] Book room\n\n"
        "## Transcript\n\n"
        "**Alice** · 00:05\nHello. Let's start.\n\n"
        "**Bob** · 1:02:05\nReady.\n\n"
        "**Alice**\nBack to me."
    )
    assert item.metadata == {
        "provider": "generic",
        "participants": ["Alice", "Bob"],
        "action_items": 2,
        "action_owners": [{"text": "Send it", "assignee": "Alice"}],
        "started_at": "2026-03-05T16:00:00+00:00",
        "duration_seconds": 2700,
    }


def test_optional_parts_are_left_out():
    item = meeting_item(
        Meeting(
            external_id="m2",
            provider="generic",
            title="",
            started_at=datetime(2026, 3, 5, 9, 30, tzinfo=UTC),
            transcript_text="Line one\nLine two",
        )
    )
    assert item.title == "Meeting on 2026-03-05"
    assert item.body == "Meeting on 2026-03-05 at 09:30 UTC.\n\n## Transcript\n\nLine one\nLine two"
    assert item.author is None


def test_a_meeting_without_date_or_title():
    item = meeting_item(Meeting(external_id="m3", provider="generic", title="  "))
    assert item.title == "Untitled meeting"
    assert item.body == ""
    assert item.created_at is None


def test_speakers_without_labels_read_as_paragraphs():
    item = meeting_item(
        meeting(segments=(Segment(None, None, "One."), Segment(None, None, "Two.")), summary="")
    )
    assert item.body.endswith("## Transcript\n\nOne. Two.")


def test_headings_of_a_provider_summary_move_below_the_section_heading():
    item = meeting_item(meeting(summary="## Summary\nText\n### Decisions\n- one\n#hashtag"))
    assert "## Summary\n\n#### Summary\nText\n##### Decisions\n- one\n#hashtag" in item.body


def test_durations_are_written_for_people():
    for seconds, text in (
        (20, "1 minute"),
        (3600, "1 hour"),
        (5400, "1 hour 30 minutes"),
        (7260, "2 hours 1 minutes"),
    ):
        assert text in meeting_item(meeting(duration_seconds=seconds)).body


def test_organizer_is_the_author_and_dates_are_utc():
    from datetime import timedelta, timezone

    local = datetime(2026, 3, 5, 18, 0, tzinfo=timezone(timedelta(hours=2)))
    item = meeting_item(meeting(organizer="Alice", started_at=local))
    assert item.author.name == "Alice"
    assert "at 16:00 UTC" in item.body


def test_clock_and_moments():
    assert format_clock(65.9) == "01:05"
    assert format_clock(3600) == "1:00:00"
    assert parse_moment("2026-03-05T16:00:00") == datetime(2026, 3, 5, 16, 0, tzinfo=UTC)
    assert parse_moment(None) is None
    assert parse_moment("") is None
