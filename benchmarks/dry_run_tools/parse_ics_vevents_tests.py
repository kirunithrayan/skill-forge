from hypothesis import given, settings, strategies as st

from synthesized_tool import parse_ics_vevents

SAMPLE = """BEGIN:VCALENDAR
BEGIN:VEVENT
SUMMARY:Team sync
DTSTART:20260101T090000Z
DTEND:20260101T093000Z
END:VEVENT
BEGIN:VEVENT
SUMMARY:Launch review
DTSTART;TZID="Europe/Paris":20260102T140000
DTEND;TZID=Europe/Paris:20260102T150000
BEGIN:VALARM
SUMMARY:Reminder
END:VALARM
END:VEVENT
END:VCALENDAR
"""


def test_extracts_all_fields_of_every_event():
    assert parse_ics_vevents(SAMPLE) == [
        {"summary": "Team sync", "start": "20260101T090000Z", "end": "20260101T093000Z"},
        {"summary": "Launch review", "start": "20260102T140000", "end": "20260102T150000"},
    ]


def test_folded_and_escaped_text():
    event = "BEGIN:VEVENT\r\nSUMMARY:Lunch\\, then a lo\r\n ng walk\r\nEND:VEVENT\r\n"
    assert parse_ics_vevents(event)[0]["summary"] == "Lunch, then a long walk"


def test_no_events_returns_empty_list():
    assert parse_ics_vevents("") == []
    assert parse_ics_vevents("BEGIN:VCALENDAR\nEND:VCALENDAR\n") == []


@given(st.lists(st.text(alphabet="abc XYZ:é", min_size=1, max_size=12).map(str.strip), max_size=5))
@settings(max_examples=25, deadline=None)
def test_every_event_is_found_in_order(titles):
    calendar = "".join(f"BEGIN:VEVENT\nSUMMARY:{title}\nEND:VEVENT\n" for title in titles)
    assert [event["summary"] for event in parse_ics_vevents(calendar)] == titles
