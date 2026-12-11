"""T6: names for places, in a band's own style (for minds without a model; planners write their own).

Each band has its own sound: a few favourite syllables drawn from the band number, so the same lake gets a
different name in each band ("Lake Kaduri" in one, "Velon Water" in another). Deterministic: the band and the
landmark decide the name, nothing else.
"""
from __future__ import annotations

import zlib

SYLLABLES = ["ka", "du", "ri", "ve", "lon", "ma", "sel", "to", "bra", "en", "is", "go", "ul", "fen", "ar", "mi",
             "tha", "ro", "nai", "wes", "ko", "li", "dra", "on"]
# kind -> ways a band might put it, by band style
FORMS = {
    "peak": ["{} Peak", "Mount {}", "{}'s Horn", "the {} Height"],
    "lake": ["Lake {}", "{} Water", "the {} Mere", "{}'s Eye"],
    "waterfall": ["{} Falls", "the {} Fall", "{}'s Roar", "White {}"],
    "river mouth": ["{} Mouth", "the {} Reach", "{} Water's End", "{} Delta"],
    "great forest": ["{} Wood", "the {} Deep", "{}wald", "the Old {}"],
    "glacier": ["the {} Ice", "{} Glacier", "{}'s Cold", "White {}"],
    "hot springs": ["{} Springs", "the {} Pools", "{}'s Warmth", "Steam {}"],
    "standing stones": ["the {} Stones", "{} Ring", "{}'s Circle", "Old {}"],
    "settlement": ["{}", "{}stead", "{} Hold", "{}'s Hearth"],
    "ruins": ["the Old {}", "{} Ruin", "the Fallen {}", "{}'s Barrow"],
    "statue": ["the {} Figure", "{}'s Stone", "Old {}", "the Watcher {}"],
    "stone circle": ["the {} Ring", "{} Stones", "the Circle of {}", "{}'s Dance"],
    "tower": ["{} Tower", "the {} Spire", "{}'s Lookout", "High {}"],
    "great hall": ["{} Hall", "the {} House", "{}'s Hearthhall", "the Long {}"],
    "town wall": ["the {} Wall", "{} Rampart", "{}'s Ward", "the Long Stones of {}"],
    "castle": ["Castle {}", "{} Keep", "the {} Hold", "{}'s Seat"],
    "cave mouth": ["{} Cave", "the {} Hole", "{}'s Door", "the Dark of {}"],
    "crystal cavern": ["the {} Glitter", "{} Cavern", "{}'s Teeth", "the Shining {}"],
    "glowworm grotto": ["the {} Stars", "{} Grotto", "{}'s Lamps", "the Glow of {}"],
    "great chamber": ["the {} Hall", "{} Deep", "{}'s Hollow", "the Great {}"],
}


def _h(*parts) -> int:
    return zlib.crc32("|".join(str(p) for p in parts).encode())


def style(band: int) -> list[str]:
    """A band's favourite syllables."""
    h = _h("band", band)
    return [SYLLABLES[(h >> (5 * k)) % len(SYLLABLES)] for k in range(5)]


THING_WORDS = {"cuts": "edge", "digs": "pick", "catches": "net", "hunts": "spear", "carries": "pack", "floats": "float",
               "warms": "wrap", "lights": "lamp", "protects": "shield", "rolls": "wheel", "holds_water": "jar",
               "makes_music": "song", "decorates": "charm"}


def thing_name(band: int, want: str, form: str, salt: int = 0) -> str:
    """A name for something made, in the band's sound: "Kaduri edge", "Velon jar"."""
    sy = style(band)
    h = _h(band, want, form, salt)
    word = (sy[h % len(sy)] + sy[(h >> 4) % len(sy)]).capitalize()
    return f"{word} {THING_WORDS.get(want, form)}"


def place_name(band: int, landmark: str, kind: str) -> str:
    sy = style(band)
    h = _h(band, landmark)
    picks = []
    for k in range(2 + h % 2):                        # no syllable twice in a row
        i = (h >> (3 * k)) % len(sy)
        while picks and sy[i] == picks[-1]:
            i = (i + 1) % len(sy)
        picks.append(sy[i])
    word = "".join(picks).capitalize()
    forms = FORMS.get(kind, ["{}"])
    return forms[(_h("form", band) + h % 2) % len(forms)].format(word)
