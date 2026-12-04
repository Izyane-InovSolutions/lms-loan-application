"""The staff bell (notifications) and the person's notification preferences."""

import pytest

from harness import db, people
from _auth_helpers import user_id

MISSING = "00000000-0000-4000-8000-000000000000"


def add_notifications(email: str, count: int) -> list:
    """Bell entries for `email`, oldest first, a minute apart (setup the API can't do directly)."""
    conn = db.connect()
    try:
        owner = user_id(email)
        ids = []
        for n in range(count):
            row = conn.execute(
                "INSERT INTO notifications (user_id, type, title, body, created_at) "
                "VALUES (%s, 'assigned', %s, %s, now() - make_interval(mins => %s)) RETURNING id",
                (owner, f"Notification {n + 1}", f"Body {n + 1}" if n % 2 else None, count - n),
            ).fetchone()
            ids.append(str(row[0]))
        return ids
    finally:
        conn.close()


def test_notifications_need_a_staff_sign_in(anon, signed_in):
    assert anon.get("/api/v1/notifications", expect=401).json()["code"] == "unauthenticated"
    assert anon.post("/api/v1/notifications/read", json={"all": True}, expect=401).json()["code"] == "unauthenticated"
    assert anon.put("/api/v1/me/preferences", json={"email": False}, expect=401).json()["code"] == "unauthenticated"
    customer = signed_in("customer")
    assert customer.get("/api/v1/notifications", expect=403).json()["code"] == "forbidden"
    assert customer.post("/api/v1/notifications/read", json={"all": True}, expect=403).json()["code"] == "forbidden"
    assert customer.put("/api/v1/me/preferences", json={"email": False}, expect=403).json()["code"] == "forbidden"


def test_empty_bell(signed_in):
    signed_in("dsa").get("/api/v1/notifications", expect=200)


def test_read_some_then_all(signed_in):
    ids = add_notifications(people.email("loan_officer"), 3)
    add_notifications(people.email("rm"), 2)
    officer = signed_in("loan_officer")
    listed = officer.get("/api/v1/notifications", expect=200).json()
    assert listed["unread"] == 3 and [n["title"] for n in listed["notifications"]] == ["Notification 3", "Notification 2", "Notification 1"]
    assert officer.post("/api/v1/notifications/read", json={"ids": [ids[0], "not-an-id", MISSING]}, expect=200).json() == {"unread": 2}
    # Someone else's notifications are not touched, nor are ones already read.
    rm_ids = [n["id"] for n in signed_in("rm").get("/api/v1/notifications", record=False).json()["notifications"]]
    assert officer.post("/api/v1/notifications/read", json={"ids": rm_ids + [ids[0]]}, expect=200).json() == {"unread": 2}
    officer.get("/api/v1/notifications", expect=200)
    # `all` wins over ids.
    assert officer.post("/api/v1/notifications/read", json={"all": True, "ids": [ids[1]]}, expect=200).json() == {"unread": 0}
    officer.get("/api/v1/notifications", expect=200)
    signed_in("rm").get("/api/v1/notifications", expect=200)


@pytest.mark.parametrize("body", [{}, {"ids": "nope"}, {"ids": []}, {"all": False}])
def test_read_with_nothing_to_mark(signed_in, body):
    add_notifications(people.email("loan_officer"), 1)
    assert signed_in("loan_officer").post("/api/v1/notifications/read", json=body, expect=200).json() == {"unread": 1}


def test_only_the_latest_thirty_are_listed(signed_in):
    add_notifications(people.email("loan_officer"), 32)
    listed = signed_in("loan_officer").get("/api/v1/notifications", expect=200).json()
    assert len(listed["notifications"]) == 30 and listed["unread"] == 32


@pytest.mark.parametrize("value", [False, True, "false", 0, None], ids=["literal-false", "true", "string-false", "zero", "null"])
def test_email_preference(signed_in, value):
    officer = signed_in("loan_officer")
    r = officer.put("/api/v1/me/preferences", json={"email": value}, expect=200)
    # Only a literal false switches emails off.
    assert r.json() == {"notificationPrefs": {"email": value is not False}}
    assert officer.get("/api/v1/auth/me", expect=200).json()["user"]["notificationPrefs"] == {"email": value is not False}


def test_email_preference_without_a_body(signed_in):
    assert signed_in("rm").put("/api/v1/me/preferences", expect=200).json() == {"notificationPrefs": {"email": True}}
