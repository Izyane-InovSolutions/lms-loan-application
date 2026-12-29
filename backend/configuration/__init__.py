"""Settings → Branding, the public customer options, and the terms and privacy notice.

Ports `api/_handlers/branding.js` and the legal endpoints of `api/_handlers/settings.js`, and
owns the default rows Node creates lazily on first read (keep-or-fix #3: created once by the
data migration `0001_default_rows` here, so no GET ever writes).
"""
