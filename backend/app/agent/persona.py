"""The salesperson's persona: gender-matched name, voices and Hindi grammar.

Hindi marks the speaker's gender in first-person verbs ("main bol rahi hoon" for a woman,
"main bol raha hoon" for a man), so a male agent reading female scripted lines would sound wrong.
Scripted lines are written in the feminine form and converted here when the agent is male.
"""

from __future__ import annotations

import re

DEFAULT_NAME = {"female": "Priya", "male": "Arjun"}
# Voices that Sarvam's docs label by gender (bulbul:v3). Override with SARVAM_SPEAKER.
SARVAM_SPEAKER = {"female": "ishita", "male": "shubh"}
# ElevenLabs defaults: native Indian conversational voices from the Voice Library, so Hindi and
# Hinglish sound natural (American stock voices read Hindi with a foreign accent).
# Anjali - Warm, Cheerful and Clear (female); Raju - Warm and Professional (male).
# A library voice is added to the ElevenLabs account automatically on first use (paid plans).
ELEVENLABS_VOICE = {"female": "gHu9GtaHOXcSqFTK06ux", "male": "eyVoIoi3vo6sJoHOKgAc"}

# Feminine -> masculine first-person forms (the agent speaking about itself only).
_TO_MALE = [
    (r"\brahi hoon\b", "raha hoon"),
    (r"\bsakti hoon\b", "sakta hoon"),
    (r"\bkarti hoon\b", "karta hoon"),
    (r"\bkarungi\b", "karunga"),
    (r"\bkar rahi thi\b", "kar raha tha"),
    ("रही हूँ", "रहा हूँ"),
    ("सकती हूँ", "सकता हूँ"),
    ("करती हूँ", "करता हूँ"),
    ("जोड़ती हूँ", "जोड़ता हूँ"),
    ("करूंगी", "करूंगा"),
    ("करूँगी", "करूँगा"),
]


def genderize(text: str, gender: str) -> str:
    if gender != "male" or not text:
        return text
    for pat, rep in _TO_MALE:
        text = re.sub(pat, rep, text, flags=re.IGNORECASE) if pat.startswith(r"\b") else text.replace(pat, rep)
    return text
