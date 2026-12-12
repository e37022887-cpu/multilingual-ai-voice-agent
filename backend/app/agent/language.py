"""Text-based language detection for English / Hindi / Hinglish.

STT (Deepgram multi) gives per-word language tags in Step 3; this module is the fallback and
the tie-breaker, and it is what text-mode calls use.
"""

from __future__ import annotations

import re

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
WORD = re.compile(r"[A-Za-zऀ-ॿ']+")

# Common romanized Hindi words seen in Hinglish speech. Kept short and unambiguous: words that
# are also common English words ("to", "me", "is") are left out.
ROMAN_HINDI = {
    "hai", "hain", "haan", "han", "nahi", "nahin", "nhi", "kya", "kyun", "kyon", "kaise", "kaisa",
    "mera", "meri", "mere", "mujhe", "hum", "humko", "aap", "aapka", "aapko", "tum", "main",
    "chahiye", "chahte", "chahta", "chahti", "karod", "karoda", "rupaye",
    "kal", "parso", "aaj", "shaam", "subah", "dopahar", "raat", "baje", "baja", "abhi", "thoda",
    "bahut", "accha", "acha", "achha", "theek", "thik", "ji", "bhai", "matlab", "lekin", "aur",
    "par", "ghar", "makaan", "naam", "wala", "wali", "wale", "kitna", "kitne",
    "kab", "kahan", "yahan", "wahan", "kuch", "sab", "bas", "sirf", "bhi", "nahi", "mein", "ka",
    "ki", "ke", "ko", "se", "pe", "tak", "liye", "kar", "karo", "karna", "karenge", "dijiye",
    "boliye", "batao", "bataiye", "sochna", "sochenge", "mahine", "mahina", "saal", "hafte",
    "ek", "do", "teen", "char", "chaar", "paanch", "panch", "das", "bees", "pachaas", "pachas",
    "raha", "rahi", "rahe", "hoon", "hun", "hu", "tha", "thi", "the", "dhoond", "dhundh", "dekh",
    "dekhna", "sakta", "sakti", "sakte", "yeh", "ye", "woh", "wo", "kaun", "kaunsa", "kitni",
    "chahta", "lena", "dena", "bolo", "bol", "haanji", "acchha", "zaroor", "pakka", "jaldi",
}
# Tokens that are Hindi only in context; they count as Hindi only next to another Hindi signal.
# "lakh", "crore", "ji" etc. are normal in Indian English, so they are not Hindi signals at all.
WEAK_ROMAN_HINDI = {"ka", "ki", "ke", "ko", "se", "pe", "do", "par", "main", "aur", "the", "ye", "wo", "hu", "bol"}


def detect_language(text: str) -> str:
    """Return 'hi', 'en' or 'hinglish'."""
    words = WORD.findall(text or "")
    if not words:
        return "en"
    deva = sum(1 for w in words if DEVANAGARI.search(w))
    roman = [w.lower() for w in words if not DEVANAGARI.search(w)]
    strong = sum(1 for w in roman if w in ROMAN_HINDI and w not in WEAK_ROMAN_HINDI)
    weak = sum(1 for w in roman if w in WEAK_ROMAN_HINDI)
    roman_hindi = strong + (weak if strong else 0)

    total = len(words)
    hindi_share = (deva + roman_hindi) / total
    if deva and deva / total > 0.7:
        return "hi"
    if hindi_share > 0.7 and deva:
        return "hi"
    if hindi_share >= 0.3 or (deva and roman):
        # Mostly-romanized Hindi is how Hinglish speakers type and how STT often returns it.
        return "hinglish"
    if strong >= 1 and total <= 4:
        return "hinglish"
    return "en"


class LanguageTracker:
    """Sticky reply language: switch only after one clear utterance in the new language,
    so a single borrowed word ("okay", "budget") doesn't flip the agent's voice."""

    def __init__(self, initial: str = "en") -> None:
        self.current = initial
        self.switches = 0
        self.used: list[str] = [initial]

    def observe(self, detected: str, text: str) -> bool:
        """Feed the caller's detected language. Returns True when the reply language changed."""
        if detected == self.current:
            return False
        n_words = len(WORD.findall(text))
        if detected == "en":
            # Short answers ("budget 60 lakh", "yes, 2BHK") are language-neutral; only a real
            # English sentence switches a Hindi/Hinglish call back to English.
            clear = n_words >= 4
        else:
            clear = n_words >= 2 or detected == "hi"
        if not clear:
            return False
        self.current = detected
        self.switches += 1
        if detected not in self.used:
            self.used.append(detected)
        return True
