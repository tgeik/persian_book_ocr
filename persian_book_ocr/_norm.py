import re

_DIACRITIC_RE = re.compile(r"[\u064b-\u065f\u0670]")
_PUA_BASE = 0xE100


def safe_hazm_normalize(text: str, normalizer) -> str:
    """
    Run `hazm.Normalizer` while preserving all Arabic/Persian diacritics
    (including U+0654 hamza-above) and keeping `[پانویس:]` formatting intact.
    """
    if not text:
        return text

    # Ensure standard two-character Persian هٔ rather than Arabic U+06C0
    text = text.replace("\u06c0", "\u0647\u0654")
    if normalizer is None:
        return text

    # Protect every diacritic codepoint using a reversible PUA sentinel
    protected = _DIACRITIC_RE.sub(
        lambda m: chr(_PUA_BASE + (ord(m.group(0)) - 0x064B)),
        text,
    )
    normalized = normalizer.normalize(protected)
    restored = "".join(
        chr(0x064B + (ord(ch) - _PUA_BASE)) if _PUA_BASE <= ord(ch) <= _PUA_BASE + 0x25 else ch
        for ch in normalized
    )
    # Remove spaces Hazm inserts around [پانویس:]
    restored = re.sub(r"[ \t]*\[پانویس:\][ \t]*", "[پانویس:]", restored)
    return restored
