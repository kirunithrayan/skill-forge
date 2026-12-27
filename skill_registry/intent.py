"""Spots requests that are the opposite of a saved tool.

Sentence embeddings measure what a text is about, not which way round it goes:
"Celsius to Fahrenheit" and "Fahrenheit to Celsius" score 0.95, higher than most
honest paraphrases. No similarity threshold can separate the two, so the registry
asks `is_opposite` before it reuses (or merges) a tool that looks similar.

Three checks, all plain word matching (microseconds, no LLM call):
  - the action is reversed    ("encode" / "decode")
  - a key property differs    ("largest" / "smallest", "simple" / "compound")
  - the conversion is reversed ("A to B" / "B to A")
"""

import re

# The first action a text mentions is what it does: "decode percent-encoded text" decodes.
ACTIONS = [
    ("encode", "decode"), ("encrypt", "decrypt"), ("compress", "decompress"),
    ("serialize", "deserialize"), ("escape", "unescape"), ("pack", "unpack"),
    ("zip", "unzip"), ("quote", "unquote"), ("add", "subtract"), ("multiply", "divide"),
    ("increase", "decrease"), ("increment", "decrement"), ("push", "pop"),
]

# Only a contradiction if each text mentions one side: a tool that sorts
# "ascending or descending" can serve a request for either.
PROPERTIES = [
    ("ascending", "descending"), ("uppercase upper", "lowercase lower"),
    ("maximum max largest biggest highest greatest", "minimum min smallest lowest least"),
    ("longest", "shortest"), ("first", "last"), ("prefix", "suffix"), ("even", "odd"),
    ("vowel", "consonant"), ("word", "character letter"), ("simple", "compound"),
    ("union", "intersection"), ("row", "column"), ("key", "value"), ("mean average", "median", "mode"),
    ("until before", "since after"),
    ("area", "perimeter circumference", "volume"),
]

DIRECTION_WORDS = {"to", "into", "as"}
# "want to", "how to", "equivalent to": this "to" does not say what becomes what.
NOT_A_DIRECTION_AFTER = set("want need how like have used able going equivalent equal similar according up".split())

# Too common to say what is being converted into what.
FILLER = set("""
    a an the of in on for with and or its it is are be by at that this i me my given each every all any using
    string text value number amount list format form equivalent representation return back
    convert converts change changes turn turns transform transforms translate translates parse parses
""".split())


def _stem(word: str) -> str:
    """'encodes', 'encoded' and 'encoding' -> 'encod'; 'numerals' -> 'numer'."""
    if len(word) > 3 and word.endswith("s"):
        word = word[:-1]
    return word[:5]


def _side_by_stem(group: tuple[str, ...]) -> dict[str, int]:
    return {_stem(word): side for side, words in enumerate(group) for word in words.split()}


_ACTIONS = [_side_by_stem(group) for group in ACTIONS]
_PROPERTIES = [_side_by_stem(group) for group in PROPERTIES]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _conversions(words: list[str]) -> list[tuple[set[str], set[str]]]:
    """Every way to read the text as "source -> target", e.g. ({'celsi'}, {'fahre'})."""
    def read(source: list[str], target: list[str]) -> tuple[set[str], set[str]]:
        a, b = ({_stem(w) for w in part if w not in FILLER | DIRECTION_WORDS} for part in (source, target))
        return a - b, b - a  # a word on both sides ("degrees") says nothing about direction

    origin = words.index("from") if "from" in words else None
    readings = []
    for at, word in enumerate(words):
        if at == 0 or word not in DIRECTION_WORDS or words[at - 1] in NOT_A_DIRECTION_AFTER:
            continue
        if origin is None:                                  # A to B
            source, target = words[:at], words[at + 1:]
        elif origin < at:                                   # from A to B
            source, target = words[origin + 1:at], words[at + 1:]
        else:                                               # to B from A
            source, target = words[origin + 1:], words[at + 1:origin]
        readings.append(read(source, target))
    if not readings and origin:                             # B from A
        readings.append(read(words[origin + 1:], words[:origin]))
    return readings


def _is_reversed(asked: list[str], described: list[str]) -> bool:
    """Do the two texts name the same two things, but the other way round?"""
    best_evidence, reversed_order = 0, False
    for source, target in _conversions(asked):
        for tool_source, tool_target in _conversions(described):
            same = len(source & tool_source) + len(target & tool_target)
            left, right = len(source & tool_target), len(target & tool_source)
            # ">=": if two readings fit equally well, the last direction word is the real one.
            if same + left + right >= max(best_evidence, 1):
                best_evidence = same + left + right
                reversed_order = bool(left and right) or left + right > same
    return reversed_order


def is_opposite(request: str, tool_name: str, description: str) -> bool:
    """True if the request asks for the reverse of what the saved tool does."""
    asked = _words(request)
    name, described = _words(tool_name.replace("_", " ")), _words(description)
    asked_stems = [_stem(w) for w in asked]
    tool_stems = [_stem(w) for w in name + described]

    for side_of in _ACTIONS:
        want = next((side_of[s] for s in asked_stems if s in side_of), None)
        have = next((side_of[s] for s in tool_stems if s in side_of), None)
        if want is not None and have is not None and want != have:
            return True

    for side_of in _PROPERTIES:
        want = {side_of[s] for s in asked_stems if s in side_of}
        have = {side_of[s] for s in tool_stems if s in side_of}
        if want and have and not want & have:
            return True

    # Generated descriptions often read "Parses A and returns B" instead of "A to B".
    if not _conversions(described):
        described = ["to" if w == "returns" else w for w in described]
    return _is_reversed(asked, described if _conversions(described) else name)
