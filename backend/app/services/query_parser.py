"""Turn a natural-language question about footage into a visual search.

CLIP compares images with *descriptions*, not questions. "Did a white car park
here after 2:00?" should search for "a white car park here", only after 120 s, and
answer yes/no. Pure rules, no model: fast and predictable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.search_cluster import infer_class_names

COLOR_WORDS = {
    "red", "orange", "yellow", "green", "blue", "purple", "violet", "pink", "brown",
    "black", "white", "gray", "grey", "silver", "gold", "beige", "maroon", "navy", "dark", "light",
}

# YOLO often confuses neighbouring vehicle classes on CCTV angles.
_CLASS_GROUPS = [
    {"car", "truck", "bus"},
    {"bicycle", "motorcycle"},
    {"handbag", "backpack", "suitcase"},
]
_PERSON_HINTS = re.compile(
    r"\b(someone|somebody|anyone|anybody|guy|guys|lady|kid|kids|child|worker|officer|guard|"
    r"he|she|they|carrying|holding|wearing|walking|running|standing|sitting|jacket|shirt|hat|cap|helmet|hoodie)\b",
    re.I,
)
_GENERIC = re.compile(
    r"(movement|motion|activity|anything|something|anyone|anybody|someone|somebody|"
    r"what happen(?:s|ed)?|what is happening|what's happening|happening|events?)",
    re.I,
)
_VEHICLE_WORDS = re.compile(r"\b(vehicle|vehicles|van|vans|suv|suvs|taxi|cab|jeep|pickup)\b", re.I)

_PLURALS = {
    "people": "person", "persons": "person", "men": "man", "women": "woman", "children": "child",
    "kids": "kid", "cars": "car", "trucks": "truck", "buses": "bus", "bikes": "bike",
    "bicycles": "bicycle", "motorcycles": "motorcycle", "vehicles": "vehicle", "dogs": "dog",
    "cats": "cat", "bags": "bag", "pedestrians": "pedestrian", "vans": "van",
}

_LEADING = re.compile(
    r"^(?:"
    r"(?:can|could|would) you (?:please )?(?:show|find|tell)(?: me)?|please|"
    r"show me|show|find me|find|search for|search|look for|look|locate|"
    r"i (?:want|need|would like) to (?:see|find|know)|give me|list|"
    r"tell me|"
    r"how many(?: times)?|count(?: the)?|number of|"
    r"when (?:did|does|do|was|were|is|are|has|have)|at what time (?:did|does|do|was|were|is|are)|what time (?:did|does|was|is)|when|"
    r"where (?:did|does|is|was|are|were)|where|"
    r"is there|are there|was there|were there|there is|there are|there was|there were|"
    r"has there been|have there been|"
    r"did you see|do you see|can you see|"
    r"did|does|do|is|are|was|were|has|have|any|all|every|"
    r"moments?(?: where| when| with)?|clips?(?: where| when| with| of)?|scenes?(?: where| when| with| of)?|"
    r"footage of|frames?(?: where| with| of)?|times?(?: when| where)?|"
    r"the|of|that|which|who|whether|if"
    r")\b[\s,:]*",
    re.IGNORECASE,
)
_TRAILING = re.compile(
    r"[\s,]*(?:\b(?:in|on|from|throughout) (?:the|this|that) (?:video|footage|clip|recording|camera|cctv|feed|scene)"
    r"|\bon (?:camera|cctv)|\bat any (?:point|time)|\bever|\bplease|\bappear(?:s|ed)?|\bshow(?:s|ed)? up"
    r"|\b(?:visible|seen|present|captured|recorded)|\bthere)\s*$",
    re.IGNORECASE,
)

_UNIT = r"(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])"
_TIME = rf"(\d{{1,2}}:\d{{2}}(?::\d{{2}})?|\d+(?:\.\d+)?\s*{_UNIT}(?:\s*\d+\s*(?:seconds?|secs?|s)(?![a-z]))?)"
_BETWEEN = re.compile(rf"\b(?:between|from)\s+{_TIME}\s+(?:and|to|-|until|till)\s+{_TIME}", re.I)
_AFTER = re.compile(rf"\b(?:after|since|past|from)\s+{_TIME}", re.I)
_BEFORE = re.compile(rf"\b(?:before|until|till|by)\s+{_TIME}", re.I)
_AROUND = re.compile(rf"\b(?:at|around|near|about)\s+{_TIME}", re.I)
_FIRST = re.compile(r"\b(?:in|during|within) the first\s+(\d+(?:\.\d+)?)\s*(minutes?|mins?|m|seconds?|secs?|s|hours?|h)\b", re.I)
_LAST = re.compile(r"\b(?:in|during|within) the last\s+(\d+(?:\.\d+)?)\s*(minutes?|mins?|m|seconds?|secs?|s|hours?|h)\b", re.I)


def _unit_seconds(unit: str) -> float:
    unit = unit.lower()
    if unit.startswith("h"):
        return 3600.0
    if unit.startswith("m"):
        return 60.0
    return 1.0


def parse_time(text: str) -> float | None:
    text = text.strip().lower()
    if ":" in text:
        parts = [float(p) for p in text.split(":")]
        seconds = 0.0
        for part in parts:
            seconds = seconds * 60 + part
        return seconds
    total = 0.0
    found = False
    for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]+)", text):
        total += float(value) * _unit_seconds(unit)
        found = True
    return total if found else None


@dataclass
class ParsedQuery:
    original: str
    visual: str
    intent: str = "find"          # find | count | when | yesno
    start: float | None = None    # seconds; None = open
    end: float | None = None
    last_seconds: float | None = None  # "in the last N minutes" (needs duration)
    class_names: list[str] | None = None
    colors: list[str] = field(default_factory=list)

    def resolve_range(self, duration: float | None) -> tuple[float | None, float | None]:
        start, end = self.start, self.end
        if self.last_seconds is not None and duration:
            start = max(duration - self.last_seconds, 0.0)
        return start, end


def _detect_intent(text: str) -> str:
    lowered = text.strip().lower()
    if re.search(r"\b(how many|count|number of)\b", lowered):
        return "count"
    if re.match(r"^(when|at what time|what time)\b", lowered):
        return "when"
    if re.match(r"^(is|are|was|were|did|does|do|has|have|can you see|could you see|do you see|did you see|any)\b", lowered):
        return "yesno"
    return "find"


def _strip_scaffolding(text: str) -> str:
    previous = None
    while previous != text:
        previous = text
        text = _LEADING.sub("", text).strip()
        text = _TRAILING.sub("", text).strip(" ,.;:!?")
    return text


def parse_query(query: str) -> ParsedQuery:
    original = " ".join(query.strip().split())[:300]
    text = original.rstrip("?!. ")
    parsed = ParsedQuery(original=original, visual="", intent=_detect_intent(text))

    if match := _BETWEEN.search(text):
        parsed.start, parsed.end = parse_time(match.group(1)), parse_time(match.group(2))
        text = text.replace(match.group(0), " ")
    if match := _FIRST.search(text):
        parsed.start, parsed.end = 0.0, float(match.group(1)) * _unit_seconds(match.group(2))
        text = text.replace(match.group(0), " ")
    if match := _LAST.search(text):
        parsed.last_seconds = float(match.group(1)) * _unit_seconds(match.group(2))
        text = text.replace(match.group(0), " ")
    if match := _AFTER.search(text):
        parsed.start = parse_time(match.group(1))
        text = text.replace(match.group(0), " ")
    if match := _BEFORE.search(text):
        parsed.end = parse_time(match.group(1))
        text = text.replace(match.group(0), " ")
    if parsed.start is None and parsed.end is None and (match := _AROUND.search(text)):
        moment = parse_time(match.group(1))
        if moment is not None:
            parsed.start, parsed.end = max(moment - 10, 0.0), moment + 20
        text = text.replace(match.group(0), " ")
    if parsed.start is not None and parsed.end is not None and parsed.end < parsed.start:
        parsed.start, parsed.end = parsed.end, parsed.start

    visual = _strip_scaffolding(" ".join(text.split()))
    if parsed.intent == "count":
        visual = " ".join(_PLURALS.get(word.lower(), word) for word in visual.split())
    visual = visual or "a person"  # "how many?" / "any movement?" still needs something to look for
    generic = bool(_GENERIC.fullmatch(visual))
    if generic:
        visual = "a person"
    parsed.visual = visual

    words = set(re.findall(r"[a-z]+", visual.lower()))
    parsed.colors = sorted(words & COLOR_WORDS)
    classes = set(infer_class_names(visual, None) or [])
    if _PERSON_HINTS.search(visual):
        classes.add("person")
    if _VEHICLE_WORDS.search(visual):
        classes |= {"car", "truck", "bus", "motorcycle"}
    for group in _CLASS_GROUPS:
        if classes & group:
            classes |= group
    if generic:
        classes |= {"person", "car", "truck", "bus", "motorcycle", "bicycle"}
    parsed.class_names = sorted(classes) or None
    return parsed
