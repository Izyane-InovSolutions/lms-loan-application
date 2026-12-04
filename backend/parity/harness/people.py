"""The people seeded into the baseline: one staff member per built-in role, and a customer."""

STAFF = {
    "admin": ("admin@parity.test", "Ada Admin"),
    "sales_manager": ("manager@parity.test", "Mapalo Manager"),
    "loan_officer": ("officer@parity.test", "Oscar Officer"),
    "rm": ("rm@parity.test", "Ruth Relationship"),
    "legal_officer": ("legal@parity.test", "Lungu Legal"),
    "dsa": ("dsa@parity.test", "Daniel Agent"),
}

CUSTOMER = ("customer@parity.test", "Chipo Customer")


def email(role: str) -> str:
    return CUSTOMER[0] if role == "customer" else STAFF[role][0]
