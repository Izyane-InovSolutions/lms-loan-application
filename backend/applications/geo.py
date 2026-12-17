"""Optional Nominatim address comparison (api/_lib/geo.js)."""
import json
import math
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from core.security._js import js_string, js_trim
from staff.views.users import js_to_number
from .policy import fixed
from .products import obj


def haversine_km(left, right):
    a, b = math.radians(right["latitude"] - left["latitude"]), math.radians(right["longitude"] - left["longitude"])
    h = math.sin(a / 2) ** 2 + math.cos(math.radians(left["latitude"])) * math.cos(math.radians(right["latitude"])) * math.sin(b / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def nominatim(path, params):
    url = (os.environ.get("GEOCODER_URL") or "https://nominatim.openstreetmap.org").rstrip("/") + "/" + path
    request = Request(url + "?" + urlencode({"format": "json", **params}), headers={"User-Agent": "LoanOrigination/1.0 (contact via APP_URL)"})
    try:
        with urlopen(request, timeout=8) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Geocoder answered {error.code}") from error


def short_place(name):
    return ", ".join(list(dict.fromkeys(part for part in (js_trim(part) for part in js_string(name or "").split(",")) if part and not re.search(r"district|province|^zambia$|^[0-9]+$", part, re.I)))[:3]) or None


def address_distance(application, point):
    personal = application.get("loanType") == "personal"
    typed = js_trim(js_string(obj(obj(application.get("data")).get("employmentInfo" if personal else "directorInfo")).get("residentialAddress" if personal else "applicantAddress") or ""))
    address = {"typed": typed or None, "found": None, "label": None}
    def unmeasured(extra, why, fix="", action=None):
        return {"km": None, **extra, "address": extra.get("address") or address, "why": why, "fix": fix, "action": action, "reason": f"{why} {fix}" if fix else why}
    if point is None:
        return unmeasured({"gps": None}, "The applicant’s location wasn’t recorded when they submitted.", "Confirm their home address with them, or log a visit to it (Details tab, Location).", "ask_applicant")
    geocoding = os.environ.get("GEOCODER", "").strip() == "nominatim"
    place = None
    if geocoding:
        try:
            hit = nominatim("reverse", {"lat": js_string(point["latitude"]), "lon": js_string(point["longitude"]), "zoom": "16"})
            place = short_place(hit["display_name"]) if hit.get("display_name") else None
        except Exception:
            pass
    gps = {"latitude": js_to_number(point.get("latitude")), "longitude": js_to_number(point.get("longitude")), "accuracy": point.get("accuracyMeters") if point.get("accuracyMeters") is not None else point.get("accuracy"), "place": place}
    at = f"They submitted from {fixed(gps['latitude'], 5)}, {fixed(gps['longitude'], 5)}" + (f" (near {place})" if place else "")
    if not geocoding:
        return unmeasured({"gps": gps}, f"{at}, but address look-up isn’t set up (GEOCODER), so the home address can’t be placed on the map to compare.", "Compare the two by hand on the location map below. To do it automatically, set GEOCODER=nominatim on the server.")
    if len(typed) < 5:
        return unmeasured({"gps": gps, "address": {**address, "found": False}}, f"{at}, but the home address they typed" + (f", “{typed}”," if typed else "") + " is too short to find on the map.", "Check the address with the applicant.", "ask_applicant")
    try:
        hits = nominatim("search", {"q": typed, "limit": "1", "countrycodes": "zm"})
    except Exception:
        return unmeasured({"gps": gps}, f"{at}, but the map service didn’t answer when looking up their home address.", "Run the rules again to retry.", "rerun")
    if not hits:
        return unmeasured({"gps": gps, "address": {**address, "found": False}}, f"{at}, but the home address they typed, “{typed}”, couldn’t be found on the map to compare.", "Check the address with the applicant.", "ask_applicant")
    hit = hits[0]
    located = {"latitude": js_to_number(hit.get("lat")), "longitude": js_to_number(hit.get("lon")), "label": short_place(hit.get("display_name"))}
    return {"km": float(fixed(haversine_km(located, gps), 1)), "gps": gps, "address": {"typed": typed, "found": True, **located}}
