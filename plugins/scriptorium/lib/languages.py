"""Which language a text is written in, by its stopwords."""

import re
from collections import Counter

# Common function words per tesseract language; a word two languages share
# ("de", "la") is dropped below, so a hit names one language.
_STOPWORDS = {
    "deu": "und der die das nicht mit für auf ist wird sie den von zu ein eine dem des bei oder auch zur zum einer eines im sind werden durch über nach sich",
    "eng": "the and of to is for with that this are on be from by it as an or not which were has have including",
    "fra": "le les et des est pour dans une que sur avec pas du au ce qui sont",
    "spa": "el los las y que en para con una por es del se al lo como",
    "ita": "il che di e per con una non sono della gli nel alla dei",
    "nld": "het een en van is dat met voor niet op zijn ook aan bij of",
}
_counts = Counter(w for words in _STOPWORDS.values() for w in words.split())
STOPWORDS = {
    lang: {w for w in words.split() if _counts[w] == 1}
    for lang, words in _STOPWORDS.items()
}
WORD_RE = re.compile(r"[^\W\d_]+")


def stopword_hits(text: str) -> Counter:
    """Stopword hits per language in `text`."""
    hits = Counter()
    for word in WORD_RE.findall(text.lower()):
        for lang, words in STOPWORDS.items():
            if word in words:
                hits[lang] += 1
    return hits


def main_language(text: str) -> str | None:
    """The language with the most stopword hits in `text`, or None without
    a clear lead (no hits, or a tie)."""
    top = stopword_hits(text).most_common(2)
    if not top or (len(top) == 2 and top[0][1] == top[1][1]):
        return None
    return top[0][0]
