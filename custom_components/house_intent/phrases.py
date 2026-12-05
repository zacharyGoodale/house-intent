"""Bounded phrase buffering for final-answer text, with an independent flush timer."""
import asyncio
import re


MAX_PHRASE = 240
MAX_TEXT = 4000
ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e"}


def boundary(text, final=False):
    """Return a safe prefix length; avoid decimals and common abbreviations."""
    for match in re.finditer(r'[.!?;](?:["\u201d\u2019\')\]]*)(?=\s|$)', text):
        end = match.end()
        if text[match.start()] == ".":
            word = text[:match.start()].rsplit(None, 1)[-1].lower().strip('"(')
            if word in ABBREVIATIONS or (len(word) == 1 and word.isalpha()):
                continue
        # A punctuation mark at the current end may still become a decimal/abbreviation.
        if end == len(text) and not final:
            continue
        if end <= MAX_PHRASE:
            return end
    if len(text) > MAX_PHRASE:
        cut = text.rfind(" ", 0, MAX_PHRASE + 1)
        return cut if cut > 0 else MAX_PHRASE
    return len(text) if final else 0


async def phrases(source, *, flush_after=0.55):
    """Consume at most one pending source item and emit phrases up to 240 chars.

    The source read stays alive across timer expirations: wait_for/anext would
    cancel the input generator and lose later deltas. Cancellation drops the tail.
    """
    iterator = source.__aiter__()
    pending = None
    buffer = ""
    total = 0
    began = None
    loop = asyncio.get_running_loop()
    try:
        while True:
            if pending is None:
                pending = asyncio.create_task(anext(iterator))
            timeout = None if began is None else max(0, began + flush_after - loop.time())
            ready, _ = await asyncio.wait({pending}, timeout=timeout)
            if ready:
                task, pending = pending, None
                try:
                    delta = task.result()
                except StopAsyncIteration:
                    while buffer.strip():
                        cut = boundary(buffer, final=True)
                        part, buffer = buffer[:cut].strip(), buffer[cut:].lstrip()
                        if part:
                            yield part
                    return
                if not isinstance(delta, str):
                    raise ValueError("Invalid speech text")
                total += len(delta)
                if total > MAX_TEXT:
                    raise ValueError("Speech text exceeds 4000 characters")
                buffer += delta
                if buffer.strip() and began is None:
                    began = loop.time()
                while (cut := boundary(buffer)):
                    part, buffer = buffer[:cut].strip(), buffer[cut:].lstrip()
                    if part:
                        yield part
                    began = loop.time() if buffer.strip() else None
            else:
                # Flush only a multiword prefix; never synthesize an individual token.
                cut = boundary(buffer, final=True) if re.search(r'[.!?;]["\u201d\u2019\')\]]*$', buffer) else buffer.rfind(" ", 0, MAX_PHRASE + 1)
                if cut > 0 and len(buffer[:cut].split()) >= 2:
                    part, buffer = buffer[:cut].strip(), buffer[cut:].lstrip()
                    yield part
                began = loop.time() if buffer.strip() else None
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        close = getattr(iterator, "aclose", None)
        if close is not None:
            await close()


def spoken_text(text):
    """Expand unambiguous display notation at the speech boundary."""
    small = ("", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")

    def clock(match):
        hour, minute, second, period = match.groups()
        minute = int(minute)
        result = str(int(hour))
        if minute:
            result += " oh " + small[minute] if minute < 10 else " " + str(minute)
        if second and int(second):
            result += f" and {int(second)} seconds"
        return result + " " + period.upper().replace(".", "").replace(" ", "")

    text = re.sub(r"\b(0?[1-9]|1[0-2]):([0-5]\d)(?::([0-5]\d))?\s*([AP]\.?\s*M\.?)\b", clock, text, flags=re.I)
    text = re.sub(r"(?<=\d)[–−](?=-?\d)", " to ", text)
    text = re.sub(r"(?<=\d)\s*°?([FC])\b", lambda m: " degrees " + ("Fahrenheit" if m[1] == "F" else "Celsius"), text)
    return re.sub(r"(?<=\d)\s*%", " percent", text)


async def spoken_phrases(source):
    # Normalize complete phrases, then enforce the limit after expansion.
    buffered = phrases(source)
    try:
        async for phrase in buffered:
            text = spoken_text(phrase)
            while text:
                cut = boundary(text, final=True)
                yield text[:cut].strip()
                text = text[cut:].lstrip()
    finally:
        await buffered.aclose()
