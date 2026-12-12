"""Text preparation for GöyAlma TTS: number expansion and chunk planning.

Stdlib only. The chunk planner is the same one GöyAlmaStudio used (v2 soft breaks):
paragraphs (blank lines) -> lines -> sentences, packed into chunks of about TARGET_CHARS;
a sentence longer than MAX_CHARS is split at a comma or conjunction near its middle and
very short pieces join a neighbour.
"""
import re

TARGET_CHARS = 170
MAX_CHARS = 230
MIN_CHARS = 40
COMMA_PAUSE = 0.16
ABBREVIATIONS = {"s", "məs", "b", "dr", "prof", "st", "səh", "nöm", "nömr", "min", "mln", "mlrd",
                 "km", "sm", "kq", "q", "t", "c", "il", "ay", "e", "etc", "vs", "mr", "mrs", "inc"}
SOFT_BREAKS = re.compile(r"(?<=[,;:])\s+|\s+(?=[—–-]\s)|\s+(?=(?:və|amma|lakin|ancaq|çünki|yəni|həm|"
                         r"yoxsa|ya da|əgər|sonra|halbuki|bununla belə)\s)", re.IGNORECASE)

# ---------------------------------------------------------------- numbers -> words
ONES = ["", "bir", "iki", "üç", "dörd", "beş", "altı", "yeddi", "səkkiz", "doqquz"]
TENS = ["", "on", "iyirmi", "otuz", "qırx", "əlli", "altmış", "yetmiş", "səksən", "doxsan"]
SCALES = [(10 ** 12, "trilyon"), (10 ** 9, "milyard"), (10 ** 6, "milyon"), (1000, "min")]
HARMONY = {"a": "ı", "ı": "ı", "o": "u", "u": "u", "e": "i", "ə": "i", "i": "i", "ö": "ü", "ü": "ü"}
VOWELS = set("aıoueəiöü")


def _below_thousand(n: int) -> list:
    words = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        if hundreds > 1:
            words.append(ONES[hundreds])
        words.append("yüz")
    tens, ones = divmod(rest, 10)
    if tens:
        words.append(TENS[tens])
    if ones:
        words.append(ONES[ones])
    return words


def number_words(n: int) -> str:
    """Cardinal number in Azerbaijani: 2026 -> 'iki min iyirmi altı'."""
    if n == 0:
        return "sıfır"
    if n < 0:
        return "mənfi " + number_words(-n)
    words = []
    for value, name in SCALES:
        count, n = divmod(n, value)
        if count:
            if not (value == 1000 and count == 1):  # "min", not "bir min"
                words += _below_thousand(count) if count < 1000 else [number_words(count)]
            words.append(name)
    words += _below_thousand(n)
    return " ".join(words)


def ordinal(words: str) -> str:
    """'iki' -> 'ikinci', 'üç' -> 'üçüncü', 'altı' -> 'altıncı' (vowel harmony)."""
    last_vowel = next((c for c in reversed(words) if c in VOWELS), "i")
    v = HARMONY[last_vowel]
    return words + ("nc" + v if words[-1] in VOWELS else v + "nc" + v)


ORDINAL_SUFFIX = re.compile(r"^-?(?:ci|cı|cu|cü|nci|ncı|ncu|ncü|inci|ıncı|uncu|üncü)$", re.IGNORECASE)
NUMBER = re.compile(r"(?<![\w.,])(\d{1,3}(?:[ .]\d{3})+|\d+)(?:([.,])(\d+))?(\s?%)?(-?[a-zA-ZəƏıİöÖüÜçÇşŞğĞ]+)?")


def _decimal(int_part: int, frac: str) -> str:
    frac = frac[:3]
    denominator = {1: "onda", 2: "yüzdə", 3: "mində"}[len(frac)]
    return f"{number_words(int_part)} tam {denominator} {number_words(int(frac))}"


def expand_numbers(text: str) -> str:
    """Write digits as words so the model pronounces them naturally.

    Handles thousands separators (1 000 000, 1.000.000), decimals (3,5 / 3.5), percentages
    (50% -> 'əlli faiz'), ordinals (2-ci -> 'ikinci') and case suffixes (5-də -> 'beşdə').
    Times (14:30) become 'on dörd otuz'.
    """
    def clock(m):
        minutes = int(m.group(2))
        spoken = f"{number_words(int(m.group(1)))} {number_words(minutes) if minutes else 'sıfır sıfır'}"
        return spoken + (m.group(3) or "").lstrip("-")
    text = re.sub(r"\b(\d{1,2}):(\d{2})\b(-[a-zA-ZəƏıİöÖüÜçÇşŞğĞ]+)?", clock, text)

    def repl(m):
        whole, sep, frac, percent, suffix = m.groups()
        digits = re.sub(r"[ .]", "", whole)
        if len(digits) > 15:
            return m.group(0)
        value = int(digits)
        spoken = _decimal(value, frac) if (sep and frac) else number_words(value)
        out = f"{spoken} faiz" if percent else spoken
        if suffix:
            bare = suffix.lstrip("-")
            if ORDINAL_SUFFIX.match(suffix) and not percent and not frac:
                out = ordinal(spoken)
            else:
                out = out + bare if suffix.startswith("-") else out + " " + bare
        return out

    return NUMBER.sub(repl, text)


# ---------------------------------------------------------------- chunk planning
def sentences(line: str):
    """Sentence split that keeps abbreviations ("və s.", "məs.") and initials attached."""
    parts = re.split(r"(?<=[.!?…])\s+", line)
    out = []
    for part in filter(None, parts):
        if out:
            prev = out[-1].rstrip()
            word = re.findall(r"(\w+)\.$", prev)
            if word and (word[0].lower() in ABBREVIATIONS or len(word[0]) == 1):
                out[-1] = f"{prev} {part}"
                continue
        out.append(part)
    return out


def split_long(sentence: str):
    """Split an over-long sentence at the soft break nearest its middle, recursively."""
    if len(sentence) <= MAX_CHARS:
        return [sentence]
    mid = len(sentence) / 2
    points = [m.start() for m in SOFT_BREAKS.finditer(sentence)
              if MIN_CHARS <= m.start() <= len(sentence) - MIN_CHARS]
    if not points:
        points = [m.start() for m in re.finditer(r"\s+", sentence)
                  if MIN_CHARS <= m.start() <= len(sentence) - MIN_CHARS] or [int(mid)]
    cut = min(points, key=lambda i: abs(i - mid))
    return split_long(sentence[:cut].strip()) + split_long(sentence[cut:].strip())


def chunks(paragraph: str):
    """Yield (text, joint) where joint says what precedes the NEXT chunk: 'sentence' or 'comma'."""
    units = []
    for line in paragraph.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if not re.search(r"[.!?…:;,]$", line):  # a heading or list line still ends its thought
            line += "."
        for sent in sentences(line):
            pieces = split_long(sent)
            units += [(p, i == len(pieces) - 1) for i, p in enumerate(pieces)]
    groups = []
    for text, ends in units:
        if groups:
            last = groups[-1]
            fits = len(last[0]) + 1 + len(text) <= TARGET_CHARS
            tiny = (len(text) < MIN_CHARS or len(last[0]) < MIN_CHARS) and len(last[0]) + 1 + len(text) <= MAX_CHARS
            if fits or tiny:
                last[0] = f"{last[0]} {text}"
                last[1] = ends
                continue
        groups.append([text, ends])
    for text, ends in groups:
        yield text, "sentence" if ends else "comma"


def plan(text: str, pause: float, para_pause: float, numbers: bool = True):
    """List of (paragraph index, chunk text, pause before this chunk in seconds)."""
    if numbers:
        text = expand_numbers(text)
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    out = []
    for pi, p in enumerate(paragraphs):
        joint = None
        for ci, (chunk, ends) in enumerate(chunks(p)):
            before = 0.0 if not out else para_pause if ci == 0 else (pause if joint == "sentence" else COMMA_PAUSE)
            out.append((pi, chunk, before))
            joint = ends
    return out
