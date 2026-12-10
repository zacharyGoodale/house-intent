import re

import pytest

from house_intent.replies import NoData, render_weather
from house_intent.speech_text import SpeechTextCleaner, clean_for_speech

COFFEE = ("Variety Coffee Roasters at 142 Driggs Avenue in Greenpoint is listed as closing at 9 p.m. "
          "([varietycoffeeroasters.com](https://varietycoffeeroasters.com/pages/locations?utm_source=openai))")
COFFEE_SPOKEN = "Variety Coffee Roasters at 142 Driggs Avenue in Greenpoint is listed as closing at 9 p.m."


@pytest.mark.parametrize("raw,spoken", [
    (COFFEE, COFFEE_SPOKEN),
    ("It's open late. ([corner.inc](https://www.corner.inc/place/x?utm_source=openai))", "It's open late."),
    ("See [the menu](https://x.com/menu) for more.", "See the menu for more."),
    ("Details at https://example.com/a?b=c today.", "Details at today."),
    ("Hours vary (https://example.com).", "Hours vary."),
    ("It is **very** good and `fast`.", "It is very good and fast."),
    ("# Hours\n- Monday 9\n- Tuesday 10", "Hours\nMonday 9\nTuesday 10"),
    ("It costs 2. Then 3 more.", "It costs 2. Then 3 more."),
    ("A bracket [aside] stays.", "A bracket [aside] stays."),
])
def test_clean_for_speech(raw, spoken):
    assert clean_for_speech(raw).strip() == spoken


def _stream(text, size):
    cleaner, out = SpeechTextCleaner(), []
    for i in range(0, len(text), size):
        out.append(cleaner.feed(text[i:i + size]))
    out.append(cleaner.feed("", final=True))
    return out


@pytest.mark.parametrize("size", [1, 2, 3, 7, 16, 1000])
@pytest.mark.parametrize("raw,spoken", [
    (COFFEE, COFFEE_SPOKEN),
    ("\n\nSee [the menu](https://x.com/menu) for more. It costs 2. Then 3.", "See the menu for more. It costs 2. Then 3."),
    ("Open til 9 (https://example.com). Enjoy!", "Open til 9. Enjoy!"),
])
def test_streamed_matches_whole(raw, spoken, size):
    # Whitespace is never delayed (streaming contract), so a space released before a URL can remain.
    assert re.sub(r" +([.!?])", r"\1", "".join(_stream(raw, size)).strip()) == spoken


def test_stream_releases_text_before_the_end():
    pieces = _stream("Variety Coffee closes at nine tonight. " * 3, 4)
    assert "".join(pieces[:-1]).startswith("Variety Coffee closes at nine")


def test_plain_text_passes_through_unchanged():
    text = "\n\nFirst. Second, third? Done!\n"
    assert _stream(text, 1)[:-1] == list(text)


def test_unclosed_link_is_released_at_final():
    assert "".join(_stream("Odd [label never closes", 3)) == "Odd [label never closes"


def test_weather_now_unavailable_is_no_data():
    with pytest.raises(NoData):
        render_weather("W_NOW", {}, {}, "unavailable", None, None)


def test_weather_now_missing_temperature_is_no_data():
    with pytest.raises(NoData):
        render_weather("W_NOW", {}, {"temperature_unit": "°F", "humidity": 50}, "sunny", None, None)


def test_weather_now_without_humidity_omits_it():
    text = render_weather("W_NOW", {}, {"temperature": 37, "temperature_unit": "°F"}, "sunny", None, None)
    assert "?" not in text and "humidity" not in text
