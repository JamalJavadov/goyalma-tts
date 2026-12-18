"""Text preparation for GöyAlma TTS: normalisation, number expansion and chunk planning.

Stdlib only.

normalize()  makes written text speakable: abbreviations ("və s.", "məs."), units after numbers,
             currency and symbols, quotes, brackets, list/markdown markers, repeated punctuation.
plan()       splits paragraphs into sentence chunks. Each chunk is one sentence, so every sentence
             gets its own natural ending (falling for ".", rising for "?") and the pause after it is
             exact. Very short sentences join a neighbour; a sentence longer than MAX_CHARS is split at
             the strongest break nearest its middle (";" ":" dash, then comma, then conjunction).
             Every chunk carries the punctuation it ends with, which sets the pause after it.
"""
import re
import unicodedata

MAX_CHARS = 300
MIN_CHARS = 18            # a shorter sentence joins its neighbour (very short utterances sound unnatural alone)
MIN_SPLIT = 45            # never cut a long sentence into a piece shorter than this
# Pause after a chunk, relative to the sentence pause setting, by the punctuation it ends with.
END_PAUSE = {".": 1.0, "!": 1.15, "?": 1.15, "…": 1.45, ":": 0.85, ";": 0.75, ",": 0.5}
MIN_COMMA_PAUSE = 0.16
# Extra speaking time (seconds at speed 1.0) the model gets for each pause INSIDE a chunk. Without it the
# model fits the words into a duration estimated from letters alone and runs over commas and full stops.
INNER_PAUSE = {",": 0.2, "—": 0.2, ":": 0.22, ";": 0.24, ".": 0.34, "!": 0.36, "?": 0.36, "…": 0.45}
ABBREVIATIONS = {"s", "məs", "b", "dr", "prof", "st", "səh", "nöm", "nömr", "min", "mln", "mlrd",
                 "km", "sm", "kq", "q", "t", "c", "il", "ay", "e", "etc", "vs", "mr", "mrs", "inc",
                 "akad", "dos", "müəl", "red", "küç", "pr", "ş", "r", "ə"}
SOFT_BREAKS = [re.compile(r"(?<=[;:])\s+|\s+(?=[—–]\s)"),
               re.compile(r"(?<=,)\s+"),
               re.compile(r"\s+(?=(?:və|amma|lakin|ancaq|çünki|yəni|həm|yoxsa|ya da|əgər|sonra|halbuki|"
                          r"bununla belə|ki)\s)", re.IGNORECASE)]

# ---------------------------------------------------------------- normalisation
L = "a-zA-ZəƏıİöÖüÜçÇşŞğĞ"
# (pattern, spoken form). A trailing "." that also ends the sentence is restored by _abbrev().
ABBREV_RULES = [
    (r"\bvə s\.", "və sairə"), (r"\bvə b\.", "və başqaları"), (r"\bvə s\.a\.", "və sairə"),
    (r"\bməs\.", "məsələn"), (r"\bb\.e\.ə\.", "bizim eradan əvvəl"), (r"\be\.ə\.", "eradan əvvəl"),
    (r"\bb\.e\.", "bizim era"), (r"\bprof\.", "professor"), (r"\bdos\.", "dosent"),
    (r"\bakad\.", "akademik"), (r"\bsəh\.", "səhifə"), (r"\bküç\.", "küçəsi"), (r"\bpr\.", "prospekti"),
    (r"\bdr\.", "doktor"), (r"\bmln\.?(?=\s|$|[,;:!?])", "milyon"), (r"\bmlrd\.?(?=\s|$|[,;:!?])", "milyard"),
    (r"\bt\.e\.", "texniki elmlər"), (r"\bs\.\s?(?=\d)", "səhifə "), (r"№\s?", "nömrə "),
]
CAN_END = {"və sairə", "və başqaları", "bizim eradan əvvəl", "eradan əvvəl", "bizim era", "küçəsi", "prospekti",
           "milyon", "milyard"}
UNITS = {"km": "kilometr", "m": "metr", "sm": "santimetr", "mm": "millimetr", "kq": "kiloqram", "kg": "kiloqram",
         "q": "qram", "qr": "qram", "t": "ton", "l": "litr", "ml": "millilitr", "ha": "hektar", "kv": "kvadrat",
         "GB": "giqabayt", "MB": "meqabayt", "TB": "terabayt", "KB": "kilobayt", "GHz": "giqahers", "MHz": "meqahers",
         "Hz": "hers", "W": "vatt", "kW": "kilovatt", "V": "volt", "mAh": "milliamper saat", "sm³": "kub santimetr",
         "m²": "kvadrat metr", "km²": "kvadrat kilometr", "m³": "kub metr", "°C": "dərəcə", "°": "dərəcə",
         "saat": "saat", "dəq": "dəqiqə", "san": "saniyə", "fps": "kadr saniyədə"}
CURRENCY_BEFORE = {"$": "dollar", "€": "avro", "£": "funt", "₼": "manat", "₽": "rubl", "₺": "lirə"}
CURRENCY_AFTER = {"AZN": "manat", "USD": "dollar", "EUR": "avro", "manat": "manat", "₼": "manat", "$": "dollar",
                  "€": "avro"}


def _abbrev(text):
    for pat, spoken in ABBREV_RULES:
        def repl(m, spoken=spoken):
            rest = text_ref[m.end():m.end() + 3]
            # the abbreviation's dot also closed the sentence: keep a full stop
            ends = spoken in CAN_END and m.group(0).endswith(".") and re.match(r"\s+[A-ZƏİÖÜÇŞĞ\"“«]", rest or "")
            return spoken + ("." if ends else "")
        text_ref = text
        text = re.sub(pat, repl, text)
    return text


def normalize(text: str) -> str:
    """Written text -> text the model reads correctly. Keeps sentence and clause punctuation."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\u00a0\u2007\u202f\u2009\t]", " ", text)
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    # emoji and pictographs are not read aloud
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("So", "Cs", "Co") or ch in "°№")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)                       # markdown headings
        line = re.sub(r"^\s*(?:[-*•·▪►–—]|\d{1,2}[.)])\s+", lambda m: "" if not re.search(r"\d", m.group(0))
                      else m.group(0).strip().rstrip(".)") + ". ", line)       # list markers; "1)" -> "1."
        line = re.sub(r"(\*\*|__|\*|`)", "", line)                           # bold / italic / code marks
        line = re.sub(r"\[([^\]]+)\]\((?:https?://)?[^)]+\)", r"\1", line)   # markdown links: keep the text
        lines.append(line)
    text = "\n".join(lines)
    text = _abbrev(text)
    # currency: "$20" / "20 $" / "20 AZN"
    text = re.sub(r"([$€£₼₽₺])\s?(\d[\d .,]*\d|\d)", lambda m: f"{m.group(2)} {CURRENCY_BEFORE[m.group(1)]}", text)
    text = re.sub(r"(\d)\s?(AZN|USD|EUR|₼|\$|€)(?![" + L + "])", lambda m: f"{m.group(1)} {CURRENCY_AFTER[m.group(2)]}", text)
    text = re.sub(r"(\d)\s?(?:km/saat|km/s|km/h)(?![" + L + "])", r"\1 kilometr saatda", text)
    # units right after a number: "5 km" -> "5 kilometr", "30°C" -> "30 dərəcə"
    units = "|".join(sorted((re.escape(u) for u in UNITS), key=len, reverse=True))
    text = re.sub(r"(\d)\s?(" + units + r")(?![" + L + r"\d])", lambda m: f"{m.group(1)} {UNITS[m.group(2)]}", text)
    text = re.sub(r"(\d)\s?-\s?(\d)", r"\1-\2", text)
    # symbols
    text = re.sub(r"\s&\s", " və ", text)
    text = re.sub(r"(?<=\s)\+(?=\s)", " plyus ", text)
    text = re.sub(r"(?<=\s)=(?=\s)", " bərabərdir ", text)
    text = re.sub(r"(?<=[" + L + r"])/(?=[" + L + r"])", " ", text)       # "km/saat", "və/və ya"
    # quotes are not read; brackets become a spoken aside with short pauses
    text = re.sub(r"[\"“”„«»‹›]|(?<![" + L + r"])['‘’]|['‘’](?![" + L + r"])", "", text)
    text = re.sub(r"\s*[(\[]\s*", ", ", text)
    text = re.sub(r"\s*[)\]]\s*(?=[.,!?…:;])", "", text)
    text = re.sub(r"\s*[)\]]\s*", ", ", text)
    # dashes between words are a short pause; hyphens inside words stay
    # (the model reads a dash straight through, a comma gets a real pause)
    text = re.sub(r"\s+[—–-]{1,2}\s+", ", ", text)
    # repeated / mixed punctuation
    text = re.sub(r"\.{3,}|…+", "…", text)
    text = re.sub(r"([?!])[?!.]+", r"\1", text)
    text = re.sub(r"…\.", "…", text)
    text = re.sub(r"\.{2}(?!\.)", ".", text)
    text = re.sub(r",\s*,+", ",", text)
    text = re.sub(r"\s+([,.!?…:;])", r"\1", text)
    text = re.sub(r"([,;:])(?=[" + L + r"])", r"\1 ", text)
    text = re.sub(r"(^|[\n.!?…:;])\s*,\s*", r"\1 ", text)           # a bracket that opened a sentence
    text = re.sub(r",\s*([.!?…:;])", r"\1", text)
    text = re.sub(r"[ ]{2,}", " ", text)
    return "\n".join(line.strip() for line in text.split("\n"))


# ---------------------------------------------------------------- numbers -> words
ONES = ["", "bir", "iki", "üç", "dörd", "beş", "altı", "yeddi", "səkkiz", "doqquz"]
TENS = ["", "on", "iyirmi", "otuz", "qırx", "əlli", "altmış", "yetmiş", "səksən", "doxsan"]
SCALES = [(10 ** 12, "trilyon"), (10 ** 9, "milyard"), (10 ** 6, "milyon"), (1000, "min")]
HARMONY = {"a": "ı", "ı": "ı", "o": "u", "u": "u", "e": "i", "ə": "i", "i": "i", "ö": "ü", "ü": "ü"}
VOWELS = set("aıoueəiöü")
MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avqust", "sentyabr", "oktyabr", "noyabr", "dekabr"]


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
    def date(m):
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return m.group(0)
        return f"{day} {MONTHS[month - 1]} {year}"
    text = re.sub(r"(?<![\d.])(\d{1,2})[./](\d{1,2})[./](\d{4})(?![\d.])", date, text)
    # versions and other dotted codes: "1.2.0" -> "bir nöqtə iki nöqtə sıfır"
    text = re.sub(r"(?<![\d.])\d+(?:\.\d+){2,}(?![\d.])",
                  lambda m: m.group(0) if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", m.group(0))  # 1.000.000
                  else " nöqtə ".join(number_words(int(x)) for x in m.group(0).split(".")), text)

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
            if word and (word[0].lower() in ABBREVIATIONS or len(word[0]) == 1) and not part[:1].isupper():
                out[-1] = f"{prev} {part}"
                continue
        out.append(part)
    return out


def split_long(sentence: str):
    """Split an over-long sentence at the strongest break nearest its middle, recursively."""
    if len(sentence) <= MAX_CHARS:
        return [sentence]
    mid = len(sentence) / 2
    points = []
    for pattern in SOFT_BREAKS:   # strongest kind first; a weaker kind only if no strong break is usable
        points = [m.start() for m in pattern.finditer(sentence)
                  if MIN_SPLIT <= m.start() <= len(sentence) - MIN_SPLIT and abs(m.start() - mid) < len(sentence) * 0.35]
        if points:
            break
    if not points:
        points = [m.start() for m in re.finditer(r"\s+", sentence)
                  if MIN_SPLIT <= m.start() <= len(sentence) - MIN_SPLIT] or [int(mid)]
    cut = min(points, key=lambda i: abs(i - mid))
    left, right = sentence[:cut].strip(), sentence[cut:].strip()
    if not re.search(r"[,;:—]$", left):
        left += ","              # a cut without punctuation still gets a short, non-final pause
    return split_long(left) + split_long(right)


def ending(text: str) -> str:
    m = re.search(r"([.!?…:;,—])[\s\"“”«»)]*$", text)
    return m.group(1) if m else "."


# Question words of Azerbaijani "special" (wh-) questions, with their common case forms. A question with one of
# them falls at its end; a yes/no question (usually with -mı/-mi/-mu/-mü) rises, so they get different samples.
WH_WORDS = {
    "nə", "nəyi", "nəyə", "nədə", "nədən", "nəyin", "nələr", "nələri", "niyə", "nəçün", "nədir",
    "necə", "neçə", "neçənci", "neçəyə", "hansı", "hansını", "hansına", "hansında", "hansından", "hansının",
    "kim", "kimi", "kimə", "kimdə", "kimdən", "kimin", "kimlər", "hara", "harada", "haradan", "haraya", "haranı",
    "haranın", "haçan", "hanı", "nəyimiz",
}
WH_ROOTS = ("kim", "hara", "hansı", "neçə", "necə", "niyə", "nədir", "nədən")   # kimsən, haralısan, neçədir…


def sentence_style(chunk: str) -> str:
    """Intonation type of a chunk, judged by its last sentence: "yn" yes/no question, "wh" question with a
    question word, "ex" exclamation, "" plain statement (and anything else)."""
    text = chunk.strip().rstrip("\"“”«»)' ")
    if not text:
        return ""
    end = text[-1]
    if end not in "?!":
        return ""
    last = re.split(r"(?<=[.!?…])\s+", text)[-1]
    if end == "!":
        return "ex"
    words = re.findall(r"[^\W\d_]+", last.lower().replace("i̇", "i"))
    return "wh" if any(w in WH_WORDS or (w.startswith(WH_ROOTS) and not w.startswith("kimya")) for w in words) else "yn"


def chunks(paragraph: str):
    """Yield chunk texts of one paragraph: one sentence each, tiny sentences joined to a neighbour."""
    units = []
    for line in paragraph.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if not re.search(r"[.!?…:;,]$", line):  # a heading or list line still ends its thought
            line += "."
        for sent in sentences(line):
            units += [u for u in split_long(sent) if re.search(r"\w", u)]   # punctuation alone is not spoken
    groups = []
    for text in units:
        if groups:
            last = groups[-1]
            joined = len(last) + 1 + len(text)
            if (len(text) < MIN_CHARS or len(last) < MIN_CHARS) and joined <= MAX_CHARS:
                groups[-1] = f"{last} {text}"
                continue
        groups.append(text)
    yield from groups


def inner_pause_seconds(chunk: str) -> float:
    """Speaking time to add for the pauses inside a chunk (its final punctuation is excluded)."""
    body = re.sub(r"[.!?…:;,—]+[\s\"“”«»)]*$", "", chunk)
    total = 0.0
    for m in re.finditer(r"[.!?…:;,—]", body):
        prev = body[max(0, m.start() - 6):m.start()]
        if m.group(0) == "." and re.search(r"\d$", prev):
            continue                       # "1.5" is a number, not a pause
        total += INNER_PAUSE.get(m.group(0), 0.0)
    return total


def plan(text: str, pause: float, para_pause: float, numbers: bool = True):
    """List of (paragraph index, chunk text, pause before this chunk in seconds)."""
    text = normalize(text)
    if numbers:
        text = expand_numbers(text)
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    out = []
    for pi, p in enumerate(paragraphs):
        for ci, chunk in enumerate(chunks(p)):
            if not out:
                before = 0.0
            elif ci == 0:
                before = para_pause
            else:
                end = ending(out[-1][1])
                before = pause * END_PAUSE.get(end, 1.0)
                if end in ",—":
                    before = max(MIN_COMMA_PAUSE, before)
            out.append((pi, chunk, round(before, 3)))
    return out
