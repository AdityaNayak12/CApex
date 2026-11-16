"""Acceptance tests for the P1 spec item H8: login failures counted per (client IP, email), an email-only backstop,
and /auth/register unchanged.

Written from the acceptance criteria. Each client address is a separate TestClient so the IP really differs.
"""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth import rate_limit
from app.auth.security import hash_password
from app.db.models import User
from app.main import app
from app.routers import auth as auth_router
from conftest import TestingSessionLocal

PASSWORD = "Password123!"
WRONG = "Wrong-password-123"
OWNER_IP = "198.51.100.10"
ATTACKER_IP = "203.0.113.66"
INVALID = "Invalid credentials. If you signed up with Google, use Continue with Google."
LOCKED = "Too many failed sign-in attempts. Please try again later."
REGISTER_LIMIT = "Too many requests. Please try again later."

admin_client = TestClient(app)


def _register(email: str | None = None) -> tuple[str, int]:
    email = email or f"{uuid.uuid4().hex}@example.com"
    response = admin_client.post("/auth/register", json={
        "organization_name": f"H8 Firm {uuid.uuid4().hex}",
        "email": email,
        "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == email.lower()))
    return email, org_id


def _login(ip: str, email: str, password: str, headers: dict | None = None):
    return TestClient(app, client=(ip, 40000)).post("/auth/login", json={"email": email, "password": password}, headers=headers or {})


def _fail(ip: str, email: str, times: int, headers: dict | None = None) -> None:
    for _ in range(times):
        response = _login(ip, email, WRONG, headers)
        assert response.status_code == 401, response.text


# --- per (IP, email) lockout ---


def test_five_failures_lock_that_ip_and_email_even_for_the_right_password():
    email, _ = _register()
    _fail(ATTACKER_IP, email, 5)
    locked = _login(ATTACKER_IP, email, PASSWORD)
    assert locked.status_code == 429, locked.text
    assert locked.json()["detail"] == LOCKED
    assert int(locked.headers["Retry-After"]) >= 1
    assert _login(ATTACKER_IP, email, WRONG).status_code == 429


def test_a_different_ip_is_not_locked_by_an_attackers_failures():
    email, _ = _register()
    _fail(ATTACKER_IP, email, 5)
    assert _login(ATTACKER_IP, email, PASSWORD).status_code == 429
    owner = _login(OWNER_IP, email, PASSWORD)
    assert owner.status_code == 200, owner.text
    assert owner.json()["role"] == "admin"


def test_the_same_ip_is_not_locked_for_a_different_email():
    first, _ = _register()
    second, _ = _register()
    _fail(ATTACKER_IP, first, 5)
    assert _login(ATTACKER_IP, first, PASSWORD).status_code == 429
    other = _login(ATTACKER_IP, second, PASSWORD)
    assert other.status_code == 200, other.text


def test_the_fifth_failure_is_still_a_401_and_only_the_next_attempt_is_refused():
    email, _ = _register()
    _fail(ATTACKER_IP, email, 4)
    fifth = _login(ATTACKER_IP, email, WRONG)
    assert fifth.status_code == 401, fifth.text
    assert _login(ATTACKER_IP, email, WRONG).status_code == 429


def test_success_clears_the_counter_for_that_pair():
    email, _ = _register()
    _fail(ATTACKER_IP, email, 4)
    assert _login(ATTACKER_IP, email, PASSWORD).status_code == 200
    # Five fresh failures are allowed again; only the sixth is refused.
    _fail(ATTACKER_IP, email, 5)
    assert _login(ATTACKER_IP, email, WRONG).status_code == 429


def test_unknown_email_is_counted_and_locked_the_same_way():
    _register()
    ghost = f"ghost-{uuid.uuid4().hex}@example.com"
    _fail(ATTACKER_IP, ghost, 5)
    locked = _login(ATTACKER_IP, ghost, WRONG)
    assert locked.status_code == 429, locked.text
    assert locked.json()["detail"] == LOCKED


def test_unknown_and_wrong_password_look_identical_to_the_caller():
    email, _ = _register()
    ghost = f"ghost-{uuid.uuid4().hex}@example.com"
    unknown = _login(ATTACKER_IP, ghost, WRONG)
    wrong = _login(OWNER_IP, email, WRONG)
    assert (unknown.status_code, unknown.json()) == (wrong.status_code, wrong.json()) == (401, {"detail": INVALID})


def test_email_case_is_not_a_way_to_get_more_attempts():
    email, _ = _register()
    upper = email.upper()
    mixed_local, domain = email.split("@")
    variants = [email, upper, mixed_local.upper() + "@" + domain]
    for index in range(5):
        response = _login(ATTACKER_IP, variants[index % len(variants)], WRONG)
        assert response.status_code == 401, response.text
    locked = _login(ATTACKER_IP, email, PASSWORD)
    assert locked.status_code == 429, locked.text
    assert _login(ATTACKER_IP, upper, PASSWORD).status_code == 429


def test_x_forwarded_for_does_not_move_the_counter_to_another_key():
    email, _ = _register()
    for index in range(5):
        _fail(ATTACKER_IP, email, 1, headers={"X-Forwarded-For": f"192.0.2.{index + 1}"})
    # A new forwarded address does not get a fresh counter: the key is the socket address.
    locked = _login(ATTACKER_IP, email, PASSWORD, headers={"X-Forwarded-For": "192.0.2.200"})
    assert locked.status_code == 429, locked.text


def test_a_spoofed_forwarded_address_cannot_lock_the_owner_out():
    email, _ = _register()
    # The attacker claims the owner's address in X-Forwarded-For; the counter is keyed on the real socket address.
    _fail(ATTACKER_IP, email, 5, headers={"X-Forwarded-For": OWNER_IP})
    owner = _login(OWNER_IP, email, PASSWORD)
    assert owner.status_code == 200, owner.text


# --- email-only backstop across IPs ---


def test_backstop_locks_the_email_after_fifty_failures_from_many_addresses():
    email, _ = _register()
    for index in range(50):
        response = _login(f"192.0.2.{index + 1}", email, WRONG)
        assert response.status_code == 401, (index, response.text)
    blocked = _login("198.51.100.200", email, PASSWORD)
    assert blocked.status_code == 429, blocked.text
    assert blocked.json()["detail"] == LOCKED


def test_forty_nine_failures_from_many_addresses_do_not_trip_the_backstop():
    email, _ = _register()
    for index in range(49):
        assert _login(f"192.0.2.{index + 1}", email, WRONG).status_code == 401
    ok = _login("198.51.100.200", email, PASSWORD)
    assert ok.status_code == 200, ok.text


# --- the window ---


def test_the_lock_lasts_fifteen_minutes_then_expires(monkeypatch):
    clock = {"now": 1000.0}

    class FakeTime:
        @staticmethod
        def monotonic() -> float:
            return clock["now"]

    monkeypatch.setattr(rate_limit, "time", FakeTime)
    email, _ = _register()
    _fail(ATTACKER_IP, email, 5)
    locked = _login(ATTACKER_IP, email, PASSWORD)
    assert locked.status_code == 429
    assert locked.headers["Retry-After"] == "900"

    clock["now"] = 1000.0 + 899
    assert _login(ATTACKER_IP, email, PASSWORD).status_code == 429

    clock["now"] = 1000.0 + 901
    assert _login(ATTACKER_IP, email, PASSWORD).status_code == 200


# --- same password work for every failure ---


def test_every_failure_costs_one_password_check_including_unknown_and_google_only_and_deactivated(monkeypatch):
    email, org_id = _register()
    google_only = f"google-{uuid.uuid4().hex}@example.com"
    deactivated = f"off-{uuid.uuid4().hex}@example.com"
    with TestingSessionLocal() as db:
        db.add(User(organization_id=org_id, email=google_only, hashed_password=None, google_sub="google-sub-1", email_verified=True, role="preparer"))
        db.add(User(organization_id=org_id, email=deactivated, hashed_password=hash_password(PASSWORD), role="preparer", is_active=False))
        db.commit()

    checked_hashes: list[str] = []
    real_verify = auth_router.verify_password

    def counting_verify(plain, hashed):
        checked_hashes.append(hashed)
        return real_verify(plain, hashed)

    monkeypatch.setattr(auth_router, "verify_password", counting_verify)
    cases = {
        "unknown": (f"ghost-{uuid.uuid4().hex}@example.com", WRONG),
        "wrong password": (email, WRONG),
        "google only": (google_only, WRONG),
        "deactivated, right password": (deactivated, PASSWORD),
    }
    bodies = {}
    for index, (label, (who, password)) in enumerate(cases.items()):
        before = len(checked_hashes)
        response = _login(f"192.0.2.{100 + index}", who, password)
        assert response.status_code == 401, (label, response.text)
        assert len(checked_hashes) - before == 1, label
        assert checked_hashes[-1] and checked_hashes[-1].startswith("$2"), label
        bodies[label] = response.json()
    assert len({str(body) for body in bodies.values()}) == 1


# --- /auth/register is unchanged ---


def test_register_allows_five_per_address_per_hour_then_429():
    register_ip = TestClient(app, client=("192.0.2.250", 40000))
    for _ in range(5):
        response = register_ip.post("/auth/register", json={
            "organization_name": "Reg Firm", "email": f"{uuid.uuid4().hex}@example.com", "password": PASSWORD,
        })
        assert response.status_code == 201, response.text
    limited = register_ip.post("/auth/register", json={
        "organization_name": "Reg Firm", "email": f"{uuid.uuid4().hex}@example.com", "password": PASSWORD,
    })
    assert limited.status_code == 429, limited.text
    assert limited.json()["detail"] == REGISTER_LIMIT
    assert int(limited.headers["Retry-After"]) >= 1


def test_failed_logins_do_not_use_up_the_register_allowance():
    email, _ = _register()
    register_ip = "192.0.2.251"
    _fail(register_ip, email, 5)
    response = TestClient(app, client=(register_ip, 40000)).post("/auth/register", json={
        "organization_name": "Still Open", "email": f"{uuid.uuid4().hex}@example.com", "password": PASSWORD,
    })
    assert response.status_code == 201, response.text


def test_register_duplicate_email_is_still_400_with_the_same_message():
    email, _ = _register()
    response = admin_client.post("/auth/register", json={"organization_name": "Dup", "email": email, "password": PASSWORD})
    assert response.status_code == 400, response.text
    assert response.json() == {"detail": "User with this email already exists"}


def test_register_password_policy_is_unchanged():
    response = TestClient(app, client=("192.0.2.252", 40000)).post("/auth/register", json={
        "organization_name": "Short", "email": f"{uuid.uuid4().hex}@example.com", "password": "short1",
    })
    assert response.status_code == 422, response.text
