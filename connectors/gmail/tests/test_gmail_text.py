"""Turning email bodies into readable text."""

from gmail_fakes import b64, message, part, thread
from syna_connector_gmail.mapping import parse_message, thread_item
from syna_connector_gmail.text import html_to_text, trim_reply


def test_html_keeps_paragraphs_lists_and_entities():
    html = (
        "<html><head><style>p{color:red}</style><title>x</title></head><body>"
        "<p>Hi&nbsp;team,</p><p>Agenda:</p><ul><li>Budget</li><li>Hiring &amp; onboarding</li>"
        "</ul><div>Thanks<br>Ada</div><script>alert(1)</script></body></html>"
    )
    assert (
        html_to_text(html)
        == "Hi team,\n\nAgenda:\n\n- Budget\n- Hiring & onboarding\n\nThanks\nAda"
    )


def test_html_drops_the_quoted_history_and_signature_of_gmail():
    html = (
        '<div dir="ltr">Sounds good.<div><br></div>'
        '<div class="gmail_signature">Ada | CTO<img src="x"></div></div><br>'
        '<div class="gmail_quote"><div class="gmail_attr">On Mon, Grace wrote:</div>'
        "<blockquote><div>Old <b>text</b></div></blockquote></div>"
    )
    assert html_to_text(html) == "Sounds good."


def test_html_made_only_of_a_quote_is_kept():
    html = '<div class="gmail_quote">Forwarded content</div>'
    assert html_to_text(html) == "Forwarded content"


def test_tables_stay_readable():
    html = "<table><tr><td>Item</td><td>Cost</td></tr><tr><td>Laptop</td><td>1200</td></tr></table>"
    assert html_to_text(html) == "Item Cost\nLaptop 1200"


def test_quoted_reply_below_an_attribution_is_removed():
    text = (
        "Sounds good.\n\nOn Mon, 2 Mar 2026 at 10:00, Grace <g@acme.example> wrote:\n> Hi\n> there"
    )
    assert trim_reply(text) == "Sounds good."


def test_an_attribution_wrapped_on_two_lines():
    text = "Yes.\n\nOn Mon, 2 Mar 2026 at 10:00, Grace Hopper <\ngrace@acme.example> wrote:\n\n> Hi"
    assert trim_reply(text) == "Yes."


def test_italian_attribution():
    text = "Va bene.\n\nIl giorno lun 2 mar 2026 alle 10:00 Grace ha scritto:\n> Ciao"
    assert trim_reply(text) == "Va bene."


def test_signature_after_the_standard_delimiter():
    assert trim_reply("See you.\n-- \nAda Lovelace\nCTO") == "See you."
    # Two dashes without the space are content, not a delimiter.
    assert trim_reply("Score\n--\n3-1") == "Score\n--\n3-1"


def test_outlook_history_is_removed():
    outlook = "Fine by me.\n\nFrom: Grace Hopper\nSent: Monday, March 2, 2026\nTo: Ada\n\nOld"
    assert trim_reply(outlook) == "Fine by me."
    legacy = "Ok.\n-----Original Message-----\nFrom: Grace"
    assert trim_reply(legacy) == "Ok."


def test_inline_answers_are_kept():
    text = "> Can you join?\nYes.\n> At 10?\nBetter at 11."
    assert trim_reply(text) == text


def test_a_trailing_quote_without_attribution_is_removed():
    assert trim_reply("Agreed.\n\n> earlier\n> message\n") == "Agreed."


def test_a_message_that_is_only_a_quote_is_kept():
    assert trim_reply("> only quoted") == "> only quoted"


def test_plain_text_is_preferred_to_html():
    parsed = parse_message(message("m1", text="Plain body", html="<p>HTML body</p>"))
    assert parsed.text == "Plain body"


def test_html_only_messages_are_converted():
    parsed = parse_message(message("m1", text=None, html="<p>Only <b>HTML</b></p>"))
    assert parsed.text == "Only HTML"


def test_the_charset_of_a_part_is_honoured():
    latin = message("m1", text=None)
    latin["payload"]["parts"] = [
        {
            **part("text/plain", "", charset="ISO-8859-1"),
            "body": {"data": b64("caf\xe9".encode("latin-1"))},
        }
    ]
    assert parse_message(latin).text == "café"
    unknown = message("m1", text=None)
    unknown["payload"]["parts"] = [part("text/plain", "ok", charset="x-unknown")]
    assert parse_message(unknown).text == "ok"


def test_attachments_are_listed_by_name_only():
    parsed = parse_message(message("m1", attachments=("a.pdf", "b.png")))
    assert parsed.attachments == ["a.pdf", "b.png"]
    assert "a.pdf" not in parsed.text


def test_a_conversation_without_subject_or_text():
    item = thread_item(thread("t1", message("m1", subject="", text="")), "ada@acme.example", {})
    assert item.title == "(no subject)"
    assert item.body.endswith("(no text)")
