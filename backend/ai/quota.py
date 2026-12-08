"""Shared daily billing caps (api/_lib/aiQuota.js)."""
import os

from core.security._js import js_truthy
from core.security.ratelimit import count_attempt, ip_of, rate_key
from staff.views.users import js_to_number


def consume_quota(email, request):
    counters = [count_attempt(key, 86400) for key in (f"aiQuota:{email}", rate_key("ai-ip", ip_of(request)), "aiQuota:global")]
    def limit(name, fallback):
        value = js_to_number(os.environ.get(name, ""))
        return value if js_truthy(value) else fallback
    limits = [limit("AI_DAILY_LIMIT_PER_APPLICANT", 60), limit("AI_DAILY_LIMIT_PER_IP", 300), limit("AI_DAILY_LIMIT_GLOBAL", 5000)]
    return all(count <= maximum for count, maximum in zip(counters, limits))
