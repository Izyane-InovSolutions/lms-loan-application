"""Turning a record as another system has it into one of ours, by configuration alone.

A mapping names, for each of our fields, where its value is in their record and how it is written there. There are
no expressions: a path that only reads, and transforms chosen from the list below. Anything that doesn't come out as
a valid value of ours makes that one record invalid, with the reason. It is never guessed or defaulted, and only
rounded where the mapping or the transform says so."""
import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .categories import INSTITUTION, Invalid, clean, clean_value, decimal_of, parse_moment, plain

STEP = re.compile(r"([^.\[\]=]{1,80})?((?:\[[^\[\]]{1,120}\])*)")
FILTER = re.compile(r"([^\[\]=]{1,60})=([^\[\]]{1,60})")
PLACES = {"amount": 2, "rate": 8, "integer": 0}
MISSING = object()


def parse_path(path):
    """`pricing.rates[0].value` or `charges[code=FEE].amount` as steps. ValueError when it is anything else."""
    if not isinstance(path, str) or not 0 < len(path) <= 300:
        raise ValueError("A path is text of up to 300 characters.")
    steps = []
    for part in re.split(r"\.(?![^\[]*\])", path):  # not on a dot inside [brackets]
        match = STEP.fullmatch(part)
        if not match or not part:
            raise ValueError(f"“{path[:80]}” isn’t a path. Use names separated by dots, [0] for a position and [code=FEE] to choose from a list.")
        if match[1]:
            steps.append(("name", match[1].strip()))
        for inside in re.findall(r"\[([^\[\]]*)\]", match[2]):
            chosen = FILTER.fullmatch(inside)
            if not chosen and not re.fullmatch(r"[0-9]{1,4}", inside):
                raise ValueError(f"“[{inside[:40]}]” isn’t a position or a name=value choice.")
            steps.append(("where", chosen[1].strip(), chosen[2].strip()) if chosen else ("at", int(inside)))
    return steps


def step_into(value, kind, *rest):
    if kind == "name":
        return value.get(rest[0], MISSING) if isinstance(value, dict) else MISSING
    entries = value if isinstance(value, list) else [value]  # XML has no lists of one: a single entry is that entry
    if kind == "at":
        return entries[rest[0]] if rest[0] < len(entries) else MISSING
    return next((entry for entry in entries if isinstance(entry, dict) and str(entry.get(rest[0])) == rest[1]), MISSING)


def read_path(record, path):
    value = record
    for step in parse_path(path):
        value = step_into(value, *step)
        if value is MISSING:
            return MISSING
    return value


# ---------------------------------------------------------------------------
# Transforms: (words for a person, the function). Each takes their value and gives one of ours.
# ---------------------------------------------------------------------------


def number(value):
    return decimal_of(re.sub(r"(?<=[0-9]),(?=[0-9]{3}(?:[^0-9]|$))", "", value) if isinstance(value, str) else value)


def whole(found, words):
    if found != found.to_integral_value():
        raise Invalid(f"isn’t a whole number of {words}")
    return found


def monthly(found):
    """A twelfth often has no end (10% a year), so this one rounds, to the 8 places a rate has."""
    return found.quantize(Decimal("1e-8"), rounding=ROUND_HALF_UP)


def text(value):
    if isinstance(value, (dict, list)):
        raise Invalid("isn’t one value")
    return plain(value) if isinstance(value, Decimal) else str(value)


def split_list(value):
    return value if isinstance(value, list) else [part.strip() for part in re.split(r"[,;|]", text(value)) if part.strip()]


def flag(value):
    found = value if isinstance(value, bool) else {"true": True, "yes": True, "y": True, "1": True, "false": False, "no": False, "n": False, "0": False}.get(text(value).strip().lower())
    if found is None:
        raise Invalid("isn’t a yes or a no")
    return found


TRANSFORMS = {
    "none": ("As it is", lambda value: value),
    "text": ("As text", text),
    "upper": ("In capitals", lambda value: text(value).upper()),
    "lower": ("In lower case", lambda value: text(value).lower()),
    "yes_no": ("Yes or no, however it is written", flag),
    "number": ("A number that may have thousands separators", number),
    "percent_to_fraction": ("A percentage: 18 becomes 0.18", lambda value: number(value) / 100),
    "basis_points_to_fraction": ("Basis points: 1800 becomes 0.18", lambda value: number(value) / 10000),
    "annual_percent_to_monthly_fraction": ("A yearly percentage as a monthly rate, to 8 places: 24 becomes 0.02", lambda value: monthly(number(value) / 1200)),
    "annual_fraction_to_monthly_fraction": ("A yearly fraction as a monthly rate, to 8 places: 0.24 becomes 0.02", lambda value: monthly(number(value) / 12)),
    "minor_units": ("An amount in ngwee or cents: 500000 becomes 5000", lambda value: whole(number(value), "minor units") / 100),
    "thousands": ("An amount in thousands: 5 becomes 5000", lambda value: number(value) * 1000),
    "years_to_months": ("Years: 2 becomes 24 months", lambda value: whole(number(value) * 12, "months")),
    "days_to_months": ("Days, at 30 to the month: 90 becomes 3 months", lambda value: whole(number(value) / 30, "months of 30 days")),
    "list": ("A list, or text separated by commas", split_list),
}
ROUNDING = ("refuse", "half_up")
DATES = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y%m%d", "%d-%b-%Y", "%Y-%m-%dT%H:%M:%S", "epoch_seconds", "epoch_milliseconds")


def is_empty(value):
    return value is MISSING or value is None or isinstance(value, str) and not value.strip() or isinstance(value, (list, dict)) and not value


def translate(value, values):
    """Their word for something, as ours. Every word that can come has to be listed."""
    if isinstance(value, list):
        return [translate(item, values) for item in value]
    key = str(value).lower() if isinstance(value, bool) else text(value).strip()
    if key not in values:
        raise Invalid(f"has “{key[:40]}”, which the mapping doesn’t list")
    return values[key]


def value_for(line, record, ours):
    """The value one line of a mapping gives for one of our fields, or MISSING."""
    if "constant" in line:
        return line["constant"]
    value = read_path(record, line["source"])
    if is_empty(value):
        return line.get("default", MISSING)
    value = TRANSFORMS[line.get("transform", "none")][1](value)
    if line.get("values"):
        value = translate(value, line["values"])
    if line.get("round") == "half_up" and ours.type in PLACES:
        value = decimal_of(value).quantize(Decimal(1).scaleb(-PLACES[ours.type]), rounding=ROUND_HALF_UP)
    return value


def read_date(value, style):
    if is_empty(value):
        return None
    if not style:
        return parse_moment(value)
    if style.startswith("epoch_"):
        return parse_moment(dt.datetime.fromtimestamp(int(decimal_of(value)) / (1000 if style == "epoch_milliseconds" else 1), dt.timezone.utc))
    try:
        return parse_moment(dt.datetime.strptime(text(value).strip(), style))
    except ValueError:
        raise Invalid("isn’t a date in the form the mapping gives") from None


# ---------------------------------------------------------------------------
# One record
# ---------------------------------------------------------------------------


@dataclass
class Normalised:
    external_id: str | None
    external_code: str | None = None
    label: str | None = None
    source_version: str | None = None
    values: dict = field(default_factory=dict)
    effective_from: dt.datetime | None = None
    effective_to: dt.datetime | None = None
    discontinued: bool = False
    errors: dict = field(default_factory=dict)

    @property
    def checksum(self):
        """What it says, and when it says it applies. Their own version number isn't part: it can move for nothing."""
        return checksum([self.values, *(moment and moment.astimezone(dt.timezone.utc).isoformat() for moment in (self.effective_from, self.effective_to))])


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def short(value, longest=200):
    if is_empty(value) or isinstance(value, (dict, list)):
        return None
    written = text(value).strip()
    return written if 0 < len(written) <= longest else None


def normalise(category, mapping, record):
    """One of their records as ours. It never raises for what the record says: `errors` has that, by field."""
    about, errors, values = mapping["record"], {}, {}
    found = Normalised(external_id=short(read_path(record, about["id"])))
    if not found.external_id:
        errors["id"] = "is missing, or longer than 200 characters"
    for name, key in (("external_code", "code"), ("label", "label"), ("source_version", "version")):
        if about.get(key):
            setattr(found, name, short(read_path(record, about[key])))
    if category.scope != INSTITUTION and not found.external_code:
        found.external_code = found.external_id
    if about.get("status"):
        status = read_path(record, about["status"])
        if is_empty(status) or isinstance(status, (dict, list)):
            errors["status"] = "is missing"
        else:
            found.discontinued = text(status).strip().lower() in [entry.strip().lower() for entry in about["discontinued"]]
    for name, key in (("effective_from", "effectiveFrom"), ("effective_to", "effectiveTo")):
        if about.get(key):
            try:
                setattr(found, name, read_date(read_path(record, about[key]), about.get("dateFormat")))
            except Invalid as error:
                errors[key] = str(error)
            except (ArithmeticError, OSError, ValueError):
                errors[key] = "isn’t a date"
    if found.effective_from and found.effective_to and found.effective_to <= found.effective_from:
        errors["effectiveTo"] = "is before it takes effect"
    for line in mapping["fields"]:
        try:
            value = value_for(line, record, category.by_name[line["target"]])
        except (Invalid, ArithmeticError) as error:
            errors[line["target"]] = str(error) if isinstance(error, Invalid) else "isn’t a number"
            continue
        if value is not MISSING:
            values[line["target"]] = value
    found.values, wrong = clean(category, values)
    found.errors = {**wrong, **errors}
    return found


# ---------------------------------------------------------------------------
# Checking a mapping when it is saved
# ---------------------------------------------------------------------------

RECORD_PATHS = ("id", "code", "label", "version", "status", "effectiveFrom", "effectiveTo")


def check_record(value):
    if not isinstance(value, dict) or not value.get("id"):
        raise ValueError("Say where the record’s own identifier is (record.id).")
    unknown = sorted(set(value) - {*RECORD_PATHS, "discontinued", "dateFormat"})
    if unknown:
        raise ValueError(f"record.{unknown[0]} isn’t something a mapping has.")
    kept = {key: value[key] for key in RECORD_PATHS if value.get(key)}
    for path in kept.values():
        parse_path(path)
    gone = value.get("discontinued")
    if bool(kept.get("status")) != bool(gone):
        raise ValueError("record.status and record.discontinued go together: where the status is, and which of its values mean the record is no longer offered.")
    if gone:
        if not isinstance(gone, list) or len(gone) > 20 or not all(isinstance(entry, (str, int)) and 0 < len(str(entry).strip()) <= 60 for entry in gone):
            raise ValueError("record.discontinued is a list of up to 20 status values.")
        kept["discontinued"] = [str(entry).strip() for entry in gone]
    style = value.get("dateFormat")
    if style:
        if style not in DATES:
            raise ValueError(f"record.dateFormat is one of: {', '.join(DATES)}. Leave it out for ISO dates.")
        kept["dateFormat"] = style
    return kept


def check_values(target, ours, values):
    if not isinstance(values, dict) or len(values) > 200 or any(not 0 < len(str(key).strip()) <= 60 for key in values):
        raise ValueError(f"{target}: values lists up to 200 of their words, each with ours.")
    if ours.choices and any(value not in ours.choices for value in values.values()):
        raise ValueError(f"{target}: each of the values must become one of: {', '.join(ours.choices)}.")
    if any(isinstance(value, (dict, list)) for value in values.values()):
        raise ValueError(f"{target}: each of the values must become one value.")
    return {str(key).strip(): value for key, value in values.items()}


def check_line(category, line):
    if not isinstance(line, dict) or line.get("target") not in category.by_name:
        raise ValueError(f"Each line maps to one of: {', '.join(category.by_name)}.")
    target = line["target"]
    ours = category.by_name[target]
    unknown = sorted(set(line) - {"target", "source", "constant", "default", "transform", "values", "round"})
    if unknown:
        raise ValueError(f"{target}: “{unknown[0]}” isn’t something a line of a mapping has.")
    if ("source" in line) == ("constant" in line):
        raise ValueError(f"{target}: give either where the value is (source) or one value for every record (constant).")
    kept = {"target": target}
    for key in ("constant", "default"):
        if key in line:
            try:
                kept[key] = clean_value(ours, line[key])
            except Invalid as error:
                raise ValueError(f"{target}: the {key} {error}.") from None
    if "constant" in line:
        if set(line) != {"target", "constant"}:
            raise ValueError(f"{target}: a constant needs nothing else.")
        return kept
    try:
        parse_path(line["source"])
    except ValueError as error:
        raise ValueError(f"{target}: {error}") from None
    kept["source"] = line["source"]
    for key, allowed, usual in (("transform", TRANSFORMS, "none"), ("round", ROUNDING, "refuse")):
        chosen = line.get(key) or usual
        if not isinstance(chosen, str) or chosen not in allowed:
            raise ValueError(f"{target}: {key} is one of: {', '.join(allowed)}.")
        if chosen != usual:
            kept[key] = chosen
    if line.get("values"):
        kept["values"] = check_values(target, ours, line["values"])
    return kept


def check_fields(category, value):
    if not isinstance(value, list) or not 0 < len(value) <= 100:
        raise ValueError("Map at least one field.")
    lines = [check_line(category, line) for line in value]
    targets = [line["target"] for line in lines]
    twice = next((target for target in targets if targets.count(target) > 1), None)
    if twice:
        raise ValueError(f"{twice} is mapped twice.")
    missing = [entry.name for entry in category.fields if entry.required and entry.name not in targets]
    if missing:
        raise ValueError(f"These fields are required and aren’t mapped: {', '.join(missing)}.")
    return lines
