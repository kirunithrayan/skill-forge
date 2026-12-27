import re

_PLAIN_LETTERS = {
    "a": "àáâãäåāăą", "ae": "æ", "c": "çćčĉċ", "d": "ďđð", "e": "èéêëēėęěĕ", "g": "ğĝġģ",
    "h": "ĥħ", "i": "ìíîïīįıĩĭ", "j": "ĵ", "k": "ķ", "l": "łĺļľŀ", "n": "ñńņňŋ",
    "o": "òóôõöøōőŏ", "oe": "œ", "r": "ŕřŗ", "s": "śšşŝ", "ss": "ß", "t": "ťţŧ", "th": "þ",
    "u": "ùúûüūůűųŭũ", "w": "ŵ", "y": "ýÿŷ", "z": "źžż",
}
_ACCENTS = str.maketrans({accented: plain for plain, group in _PLAIN_LETTERS.items() for accented in group})


def slugify_text(text: str) -> str:
    """Turn text into a URL slug: "Café Münster, don't miss!" -> 'cafe-munster-dont-miss'.

    Text without any Latin letters or digits gives an empty slug.
    """
    plain = re.sub(r"['’]", "", text.lower()).translate(_ACCENTS)
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
