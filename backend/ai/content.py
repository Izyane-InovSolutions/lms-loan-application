"""Immutable, source-checked prompts and schemas plus JS-compatible text helpers."""
import functools
import json
import re
from pathlib import Path

from core.security._js import js_string, json_stringify


@functools.lru_cache(maxsize=1)
def vocabulary():
    return json.loads(Path(__file__).with_name("content.json").read_text(encoding="utf-8"))


def clip(value, limit=300):
    return js_string("" if value is None else value).encode("utf-16-le", errors="surrogatepass")[:limit * 2].decode("utf-16-le", errors="surrogatepass")


def pretty_json(value):
    """JSON.stringify(value, null, 2), preserving its exact number/string spellings."""
    def ordered(entry):
        if isinstance(entry, list):
            return [ordered(item) for item in entry]
        if isinstance(entry, dict):
            indices = sorted((key for key in entry if isinstance(key, str) and re.fullmatch(r"0|[1-9][0-9]*", key) and int(key) < 4294967295), key=int)
            keys = indices + [key for key in entry if key not in indices]
            return {key: ordered(entry[key]) for key in keys}
        return entry
    source = json_stringify(ordered(value))
    out, depth, quoted, escaped = [], 0, False, False
    for index, char in enumerate(source):
        if quoted:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            out.append(char)
        elif char in "[{":
            out.append(char)
            depth += 1
            if source[index + 1] not in "]}":
                out.append("\n" + "  " * depth)
        elif char in "]}":
            depth -= 1
            if source[index - 1] not in "[{":
                out.append("\n" + "  " * depth)
            out.append(char)
        elif char == ",":
            out.append(",\n" + "  " * depth)
        elif char == ":":
            out.append(": ")
        else:
            out.append(char)
    return "".join(out)
