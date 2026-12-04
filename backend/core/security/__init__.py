"""Security primitives shared byte for byte with the Node backend (backend/docs/coverage/platform.md §2).

Both backends use one Postgres and one Redis during the cut-over, so every format here (password
hashes, session tokens and cookies, encrypted secrets, signature seals, TOTP, one-time codes,
rate-limit keys) is a port of the matching module in ``api/_lib`` and is checked against
values produced by Node itself (``backend/tests/vectors``, ``backend/tests/test_security_compat.py``).

Modules:
    passwords   api/_lib/auth/password.js
    tokens      api/_lib/auth/tokens.js and api/_lib/token.js
    secrets     api/_lib/secrets.js
    seal        the seal in api/_lib/signing.js (and the data-request subject hash)
    totp        api/_lib/auth/totp.js (+ the replay guard of api/_handlers/auth.js)
    sessions    api/_lib/auth/sessions.js (token side) and parseCookies from api/_lib/http.js
    otp         api/_lib/otp.js
    ratelimit   api/_lib/rateLimit.js
    client_ip   clientIp from api/_lib/http.js
"""
