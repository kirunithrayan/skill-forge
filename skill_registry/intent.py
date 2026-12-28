"""Decides whether a saved tool really does what a new request asks for.

Embeddings only tell that two texts are about the same thing: "Celsius to Fahrenheit" and
"Fahrenheit to Celsius" score 0.95, higher than most honest paraphrases. So the memory uses
them to find candidates and then asks `mismatch` about each one. It compares words
(microseconds, no LLM call):

  1. The tool knows every important word of the request.
     A tool for compound interest does not know "simple".
  2. The request mentions the important words of the tool's name.
     "Average of a list" does not ask for a weighted_average.
  3. Both go in the same direction.
     Celsius to Fahrenheit is not Fahrenheit to Celsius.

When in doubt the tool does not fit: building a new one costs some seconds, the wrong
one gives wrong answers.
"""

import os
import re

# Words that mean the same in a request, one group per line.
SYNONYMS = """
integer int whole number
text string sentence phrase message paragraph
convert change turn transform translate parse read format
generate create make produce
validate valid verify check
mean average
maximum max largest biggest highest greatest
minimum min smallest lowest
remove delete strip
reverse backwards flip
duplicate deduplicate
character letter
whitespace space blank
time timestamp
temperature degree
dictionary dict
hexadecimal hex
uppercase upper
lowercase lower
url link
file document
ip ipv
matrix matrices
"""

# Words that say nothing about what a tool does, or that nearly every tool shares.
UNIMPORTANT = set("""
a an the this that these those it its is are be was were do does did has have having
i me my we you your they their and or of on in at by for with to into as from than then
so if whether when where which what how much many often enough can could should would will
please need want help let given each every all any some also just only own but
several between within about back
get gets give gives find finds take takes make makes create creates build builds write writes
work works out compute computes calculate calculates calculation calculator determine determines
tell tells show shows return returns returning output outputs input inputs check checks checker
checking test tests pass passes convert converts converting converter conversion turn turns
transform transforms translate translates use uses using used extract extracts pull pulls
produce produces provide provides perform performs apply applies contain contains containing
include includes including represent represents representation represented based according
via such like following corresponding matching equivalent
tool function program script python code value values number numbers amount result results data
item items element elements form type types kind piece block set list lists array sequence
string strings text texts address addresses rule rules
""".split())

# Unimportant as well, but they can be what goes into a tool or comes out of it.
INPUT_OR_OUTPUT = set("string strings text texts number numbers value values list lists array".split())

# "want to", "equal to", "up to": here "to" does not say what becomes what.
NOT_A_DIRECTION_AFTER = set("""
want need how like have used able going equivalent equal similar according up due close such rounded round
""".split())

ARTICLES = {"a", "an", "the", "each", "every", "any", "given"}


def _stem(word: str) -> str:
    """'encodes', 'encoded' and 'encoding' -> 'encod'."""
    if len(word) > 4:
        word = re.sub(r"ies$", "y", word)
    return re.sub(r"(?<=\w{3})(ation|ate|age|ing|ize|ify|ly|er|ed|e|s)+$", "", word)


_SYNONYM_GROUP = {
    _stem(word): group for group, line in enumerate(SYNONYMS.strip().splitlines()) for word in line.split()
}


def _same(a: str, b: str) -> bool:
    """Is it the same word, another form of it, or a synonym?"""
    if a.isdigit() or b.isdigit():
        return a == b
    if len(os.path.commonprefix([a, b])) >= 7:  # multiply, multiplication
        return True
    a, b = _stem(a), _stem(b)
    return a == b or (a in _SYNONYM_GROUP and _SYNONYM_GROUP[a] == _SYNONYM_GROUP.get(b))


def _is_in(word: str, words: list[str]) -> bool:
    return any(_same(word, other) for other in words)


def _is_known(word: str, words: list[str]) -> bool:
    initials = "".join(other[0] for other in words)  # "greatest common divisor" explains "gcd"
    return _is_in(word, words) or (len(word) >= 3 and word in initials)


def _words(text: str) -> list[str]:
    text = text.lower().replace("'", "").replace("_", " ").replace("->", " to ")
    text = re.sub(r"^.*?\b(tool|function|program|script) (that|which|to|for)\b", "", text)  # "I need a tool that"
    text = re.sub(r"^given (.*?), ", r"\1 to ", text)  # "Given A, calculate B" is A to B
    text = re.sub(r"\b(a|one|two|this) words?\b", r"\1 text", text)  # as an input, a word is a short text
    text = re.sub(r"\b(\d+)(st|nd|rd|th)\b", r"\1", text)
    return re.findall(r"[a-z]+|\d+", text)


def _important(words: list[str]) -> list[str]:
    return [w for w in words if w not in UNIMPORTANT and (len(w) > 1 or w.isdigit())]


def _is_example_value(number: str, request: str, tool: list[str]) -> bool:
    """The 30 of "convert 30 degrees" is an input. The 4 of "IPv4" or "ISBN-13" is part of a name."""
    return not any(w.isdigit() for w in tool) and not re.search(
        rf"[a-z]-?{number}|{number}-?(?!st\b|nd\b|rd\b|th\b)[a-z]", request.lower()
    )


def _conversion(words: list[str]) -> tuple[list[str], list[str], str] | None:
    """What goes in, what comes out, and how clearly the text says so. None if it doesn't."""
    if words[1:2] and words[1] in ARTICLES:  # "Encode a text ...": the verb is not what goes in
        words = words[1:]

    def first(is_separator) -> int | None:
        middle = range(1, len(words) - 1)
        return next((i for i in middle if is_separator(words[i - 1], words[i], words[i + 1])), None)

    clarity = "explicit"  # A to B
    at = first(lambda before, w, after: w in ("to", "into", "as") and before not in NOT_A_DIRECTION_AFTER)
    if at is not None:
        source, target = words[:at], words[at + 1:]
        if "from" in source:  # from A to B
            source = source[source.index("from") + 1:]
        elif "from" in target:  # to B from A
            start = target.index("from")
            source, target = target[start + 1:], target[:start]
    else:
        clarity = "clear"  # A, returns B; or: B from A
        at = first(lambda before, w, after:
                   w in ("return", "returns", "returning", "gives", "giving", "get", "from")
                   or w == "given" and before not in ARTICLES)
        if at is None:
            clarity = "vague"  # B of an A
            at = first(lambda before, w, after: w in ("of", "for", "in") and after in ARTICLES)
        if at is None:
            return None
        source, target = words[:at], words[at + 1:]
        if words[at] in ("from", "given", "of", "for", "in"):
            source, target = target, source

    source, target = (
        [w for w in part if len(w) > 1 and (w not in UNIMPORTANT or w in INPUT_OR_OUTPUT)] for part in (source, target)
    )
    in_both = {_stem(w) for w in source} & {_stem(w) for w in target}  # says nothing about the direction
    return [w for w in source if _stem(w) not in in_both], [w for w in target if _stem(w) not in in_both], clarity


def _other_direction(request: list[str], tool_text: list[str]) -> bool:
    """Does the tool turn B into A when the request wants A turned into B, or is that unclear?"""
    asked, tool = _conversion(request), _conversion(tool_text)
    if tool is None:
        return False
    goes_in, comes_out, clarity = tool
    if asked is not None:
        turned_out = [w for w in asked[0] if _is_in(w, comes_out)]
        turned_in = [w for w in asked[1] if _is_in(w, goes_in)]
        if turned_out and turned_in:
            return True
        if "vague" not in (clarity, asked[2]) and any(w not in UNIMPORTANT for w in turned_out + turned_in):
            return True
        if asked[2] == "explicit":
            return False
        if any(_is_in(w, goes_in) for w in asked[0]) and any(_is_in(w, comes_out) for w in asked[1]):
            return False
    # "Celsius Fahrenheit converter" names both sides, but not which way round.
    return clarity == "explicit" and all(
        any(w not in UNIMPORTANT and _is_in(w, request) for w in side) for side in (goes_in, comes_out)
    )


def mismatch(request: str, tool_name: str, description: str, built_for: str = "") -> str | None:
    """Why the tool does not fit the request, or None if it does. `built_for`: the request it was built for."""
    asked, described = _words(request), _words(description)
    name = _words(tool_name)
    tool = name + described + _words(built_for)
    for word in _important(asked):
        if not _is_known(word, tool) and not (word.isdigit() and _is_example_value(word, request, tool)):
            return f"the tool does not know '{word}'"

    counts = re.search(r"\bhow (many|often)\b|\bnumber of\b", request.lower())
    for word in _important(name):
        if _is_known(word, described) and not _is_known(word, asked + ["count"] * bool(counts)):
            return f"the request does not mention '{word}'"

    if _other_direction(asked, described) or _other_direction(asked, name):
        return "it works in the other direction"
    return None
