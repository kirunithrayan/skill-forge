import uuid

from skill_registry.memory import SkillRecord, SkillRegistry

ICS_TOOL_CODE = """
def parse_ics_events(path: str) -> list[dict]:
    return []
"""

NEAR_DUP_TOOL_CODE = """
def extract_ics_events(path: str) -> list[dict]:
    return []
"""

UNRELATED_TOOL_CODE = """
def resize_image(path: str, width: int, height: int) -> str:
    return path
"""


def _make_record(tool_name: str, description: str, source_code: str, **overrides) -> SkillRecord:
    defaults = dict(
        skill_id=str(uuid.uuid4()),
        tool_name=tool_name,
        description=description,
        source_code=source_code,
        file_path=f"synthesized_tools/{tool_name}.py",
        capability_lease="pure_compute",
    )
    defaults.update(overrides)
    return SkillRecord(**defaults)


def test_register_and_lookup_via_paraphrased_query():
    registry = SkillRegistry(storage_path=":memory:")
    record = _make_record(
        "parse_ics_events",
        "Parses an .ics calendar file and extracts a list of events with "
        "start time, end time, and title",
        ICS_TOOL_CODE,
    )
    registry.register_skill(record)

    match = registry.lookup_skill(
        "read an ics file and pull out the calendar events with their times"
    )

    assert match is not None
    assert match.skill.tool_name == "parse_ics_events"
    assert match.score >= 0.85
    assert match.skill.usage_count == 1


def test_unrelated_query_returns_none_and_triggers_cold_start():
    registry = SkillRegistry(storage_path=":memory:")
    record = _make_record(
        "parse_ics_events",
        "Parses an .ics calendar file and extracts a list of events with "
        "start time, end time, and title",
        ICS_TOOL_CODE,
    )
    registry.register_skill(record)

    match = registry.lookup_skill(
        "convert a csv file of stock prices into a bar chart image"
    )

    assert match is None


def test_require_approved_filters_until_approved():
    registry = SkillRegistry(storage_path=":memory:")
    record = _make_record(
        "parse_ics_events",
        "Parses an .ics calendar file and extracts a list of events with "
        "start time, end time, and title",
        ICS_TOOL_CODE,
    )
    registry.register_skill(record)
    query = "read an ics file and pull out the calendar events with their times"

    assert registry.lookup_skill(query, require_approved=True) is None

    approved = registry.approve_skill("parse_ics_events")
    assert approved is True

    match = registry.lookup_skill(query, require_approved=True)
    assert match is not None
    assert match.skill.tool_name == "parse_ics_events"


def test_approve_skill_returns_false_for_unknown_tool():
    registry = SkillRegistry(storage_path=":memory:")
    assert registry.approve_skill("does_not_exist") is False


def test_consolidate_bloat_removes_near_duplicate_lower_usage_tool():
    registry = SkillRegistry(storage_path=":memory:")

    original = _make_record(
        "parse_ics_events",
        "Parses an .ics calendar file and extracts a list of events with "
        "start time, end time, and title",
        ICS_TOOL_CODE,
        usage_count=5,
    )
    near_duplicate = _make_record(
        "extract_ics_events",
        "Reads an ICS calendar document and returns the events it contains "
        "including start/end timestamps and event title",
        NEAR_DUP_TOOL_CODE,
        usage_count=1,
    )
    unrelated = _make_record(
        "resize_image",
        "Resizes a JPEG or PNG image to the given width and height in pixels",
        UNRELATED_TOOL_CODE,
    )

    registry.register_skill(original)
    registry.register_skill(near_duplicate)
    registry.register_skill(unrelated)

    duplicates = registry.find_duplicates(similarity_threshold=0.90)
    duplicate_names = {name for pair in duplicates for name in pair[:2]}
    assert "parse_ics_events" in duplicate_names
    assert "extract_ics_events" in duplicate_names

    removed = registry.consolidate_bloat(similarity_threshold=0.90)
    assert removed == ["extract_ics_events"]

    remaining_names = {s.tool_name for s in registry.list_skills()}
    assert remaining_names == {"parse_ics_events", "resize_image"}


def test_list_skills_returns_all_registered_tools():
    registry = SkillRegistry(storage_path=":memory:")
    registry.register_skill(
        _make_record("parse_ics_events", "Parses ics files", ICS_TOOL_CODE)
    )
    registry.register_skill(
        _make_record("resize_image", "Resizes an image", UNRELATED_TOOL_CODE)
    )

    names = {s.tool_name for s in registry.list_skills()}
    assert names == {"parse_ics_events", "resize_image"}
