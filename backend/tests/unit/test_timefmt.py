from datetime import datetime
from zoneinfo import ZoneInfo

from app.agent.timefmt import callback_problem, spoken_when, written_when

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 13, 10, 0, tzinfo=IST)  # Sunday


def test_spoken_when_sounds_like_a_person():
    tomorrow_5pm = datetime(2026, 12, 14, 17, 0, tzinfo=IST)
    assert spoken_when(tomorrow_5pm, NOW, "en") == "tomorrow, Monday the 14th, at 5 PM"
    assert spoken_when(tomorrow_5pm, NOW, "hinglish") == "kal, Monday 14 December ko, shaam 5 baje"
    assert spoken_when(tomorrow_5pm, NOW, "hi") == "कल, सोमवार 14 दिसंबर को, शाम 5 बजे"
    assert spoken_when(datetime(2026, 12, 13, 18, 30, tzinfo=IST), NOW, "en") == "today at 6:30 PM"
    assert spoken_when(datetime(2026, 12, 13, 18, 30, tzinfo=IST), NOW, "hinglish") == "aaj shaam saadhe 6 baje"
    assert spoken_when(datetime(2026, 12, 18, 11, 0, tzinfo=IST), NOW, "en") == "this Friday, the 18th, at 11 AM"
    assert spoken_when(datetime(2026, 12, 25, 12, 0, tzinfo=IST), NOW, "en") == "on Friday, 25 December, at 12 noon"
    assert written_when(tomorrow_5pm) == "Mon 14 Dec 2026, 5 PM"


def test_callback_must_be_future_and_in_calling_hours():
    assert callback_problem(datetime(2026, 12, 13, 9, 0, tzinfo=IST), NOW, 9, 20) == "past"
    assert callback_problem(datetime(2026, 12, 14, 23, 0, tzinfo=IST), NOW, 9, 20) == "hours"
    assert callback_problem(datetime(2026, 12, 14, 20, 0, tzinfo=IST), NOW, 9, 20) is None
    assert callback_problem(datetime(2026, 12, 14, 17, 0, tzinfo=IST), NOW, 9, 20) is None
