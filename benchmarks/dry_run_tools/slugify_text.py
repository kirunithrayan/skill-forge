import re

_PLAIN_LETTERS = {
    "a": "àáâãäåāăąǎạảấầẩẫậắằẳẵặ", "ae": "æ", "c": "çćčĉċ", "d": "ďđð", "e": "èéêëēėęěĕẹẻẽếềểễệ",
    "g": "ğĝġģǧ", "h": "ĥħ", "i": "ìíîïīįıĩĭǐỉị", "j": "ĵ", "k": "ķ", "l": "łĺļľŀ", "n": "ñńņňŋ",
    "o": "òóôõöøōőŏǒơọỏốồổỗộớờởỡợ", "oe": "œ", "r": "ŕřŗ", "s": "śšşŝș", "ss": "ß", "t": "ťţŧț",
    "th": "þ", "u": "ùúûüūůűųŭũǔǖǘǚǜưụủứừửữự", "w": "ŵẁẃẅ", "y": "ýÿŷỳỵỷỹ", "z": "źžż",
}
_ACCENTS = str.maketrans({accented: plain for plain, group in _PLAIN_LETTERS.items() for accented in group})


def slugify_text(text: str) -> str:
    """Turn text into a URL slug: "Café Münster, don't miss!" -> 'cafe-munster-dont-miss'.

    Text without any Latin letters or digits gives an empty slug.
    """
    # Apostrophes, and accents that are characters of their own (U+0300 to U+036F), just disappear.
    plain = re.sub("['’\u0300-\u036f]", "", text.lower()).translate(_ACCENTS)
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
