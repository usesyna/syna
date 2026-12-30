import time

import pytest
from syna_connector_transcripts.subtitles import parse_subtitles

#: Long enough that a pattern reading its text more than once takes minutes.
N = 200_000


def lines(segments):
    return [(s.speaker, s.start, s.text) for s in segments]


def test_webvtt_with_voice_tags():
    text = """WEBVTT

NOTE this is a comment
spanning two lines

1
00:00:01.000 --> 00:00:04.500
<v Alice Johnson>Welcome everyone.</v>

2
00:00:05.000 --> 00:00:07.000 align:start position:0%
<v.loud Bob>Thanks, glad to be here.
Let's start.</v>
"""
    assert lines(parse_subtitles(text)) == [
        ("Alice Johnson", 1.0, "Welcome everyone."),
        ("Bob", 5.0, "Thanks, glad to be here. Let's start."),
    ]


def test_several_voices_in_one_cue_and_text_before_the_first_voice():
    text = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n"
        "Intro line <v Alice>Hi</v> <v Bob>Hello &amp; welcome</v>\n"
    )
    assert lines(parse_subtitles(text)) == [
        (None, 1.0, "Intro line"),
        ("Alice", 1.0, "Hi"),
        ("Bob", 1.0, "Hello & welcome"),
    ]


def test_webvtt_without_hours_styling_tags_and_entities():
    text = (
        "WEBVTT\n\n"
        "01:05.250 --> 01:08.000\n"
        "<c.yellow><i>Hello</i></c> <00:01:06.000><b>there</b>&nbsp;&lt;3\n"
    )
    assert lines(parse_subtitles(text)) == [(None, 65.25, "Hello there <3")]


def test_webvtt_headers_styles_regions_and_empty_cues_are_ignored():
    text = """﻿WEBVTT - Weekly sync
Kind: captions
Language: en

STYLE
::cue { color: red }

REGION
id:fred

00:00:01.000 --> 00:00:02.000
<v Alice></v>

00:00:03.000 --> 00:00:04.000
<v Alice>Only this.</v>
"""
    assert lines(parse_subtitles(text)) == [("Alice", 3.0, "Only this.")]


def test_voice_name_with_special_characters():
    text = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Dr. O'Brien-Smith (host)>Good morning.</v>\n"
    )
    assert lines(parse_subtitles(text)) == [("Dr. O'Brien-Smith (host)", 1.0, "Good morning.")]


def test_a_voice_tag_carries_its_styles_before_the_name():
    text = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n"
        "<v.loud.slow Ada Byron>Hello.</v> <v>Who?</v> <video>And <b>you</b>"
    )
    assert lines(parse_subtitles(text)) == [
        ("Ada Byron", 1.0, "Hello."),
        (None, 1.0, "Who? And you"),
    ]


@pytest.mark.parametrize(
    "hostile",
    [
        "<v" + "." * N,
        "<v" + ".a" * N,
        "<v " + "a " * N,
        "<v." * N,
        "<" * N,
        "{\\" * N,
        "<v" + " " * N,
    ],
    ids=["dots", "styles", "words", "tags", "brackets", "braces", "spaces"],
)
def test_a_tag_left_open_in_a_long_text_is_read_at_once(hostile):
    text = f"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Ada>Hello.</v>\n{hostile}\n"
    started = time.perf_counter()
    assert lines(parse_subtitles(text))[0][:2] == ("Ada", 1.0)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "hostile",
    ["1" * N, "1" + " " * N, "1\n" + " " * N, "0:00:00.0" + " " * N],
    ids=["digits", "spaces", "index", "timing"],
)
def test_a_long_text_that_is_not_subtitles_is_refused_at_once(hostile):
    started = time.perf_counter()
    assert parse_subtitles(hostile + "x") is None
    assert parse_subtitles(f"WEBVTT\n\n{hostile}x-->") == []
    assert time.perf_counter() - started < 2


def test_srt_with_crlf_commas_and_formatting():
    text = (
        "﻿1\r\n00:00:01,000 --> 00:00:04,000\r\n<i>Hello</i> {\\an8}there\r\n\r\n"
        "2\r\n00:01:00,500 --> 00:01:02,000\r\nSecond\r\ncue\r\n\r\n"
    )
    assert lines(parse_subtitles(text)) == [(None, 1.0, "Hello there"), (None, 60.5, "Second cue")]


def test_srt_without_indexes_and_with_extra_blank_lines():
    text = "00:00:01,000 --> 00:00:02,000\nOne\n\n\n\n00:00:03,000 --> 00:00:04,000\nTwo\n"
    assert lines(parse_subtitles(text)) == [(None, 1.0, "One"), (None, 3.0, "Two")]


def test_srt_hours_and_short_milliseconds():
    text = "1\n01:02:03,5 --> 01:02:04,000\nLate\n"
    assert lines(parse_subtitles(text)) == [(None, 3723.5, "Late")]


def test_speakers_written_as_name_colon_text_are_recognised():
    text = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:02.000\nAlice Johnson: Hello team.\n\n"
        "00:00:03.000 --> 00:00:04.000\nBob: Hi, it's 10:30 now.\n\n"
        "00:00:05.000 --> 00:00:06.000\nand a continuation without a name\n"
    )
    assert lines(parse_subtitles(text)) == [
        ("Alice Johnson", 1.0, "Hello team."),
        ("Bob", 3.0, "Hi, it's 10:30 now."),
        (None, 5.0, "and a continuation without a name"),
    ]


def test_a_stray_colon_does_not_invent_speakers():
    text = (
        "1\n00:00:01,000 --> 00:00:02,000\nNote: the budget is final.\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nWe agree.\n\n"
        "3\n00:00:05,000 --> 00:00:06,000\nNext topic.\n"
    )
    assert [s.speaker for s in parse_subtitles(text)] == [None, None, None]


def test_labels_do_not_override_voice_tags():
    text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Alice>Re: the plan</v>\n"
    assert lines(parse_subtitles(text)) == [("Alice", 1.0, "Re: the plan")]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Alice: just a plain transcript",
        "Hello\n\nWorld",
        "12\n\nnot a cue",
        '{"segments": []}',
    ],
)
def test_text_that_is_not_subtitles_is_left_alone(text):
    assert parse_subtitles(text) is None


def test_a_document_with_no_cues_gives_no_segments():
    assert parse_subtitles("WEBVTT\n\nNOTE nothing here\n") == []
