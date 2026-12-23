# Tests for Mystery Gift Swap. Each test uses its own temporary database.
import os
import re
import sqlite3
import sys
import tempfile

import pytest
from cryptography.fernet import Fernet
from werkzeug.security import check_password_hash, generate_password_hash

# Test-only secrets. They must be set BEFORE app.py is imported, because it checks them.
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

# Tests write their log lines to a temporary file, never to the real app.log.
os.environ["LOG_FILE"] = os.path.join(tempfile.mkdtemp(), "test.log")

# Start the rate limiter switched on, so the tests can turn it off and on as they need.
os.environ["LIMIT_ON"] = "1"

# Let Python find app.py, which is in the folder above tests/.
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIR)
from app import app, fernet, limiter  # noqa: E402

PASSWORD = "Password123"
MEMBERS = ["alan", "sara", "dilan", "rebin", "hana"]


# A fresh test client and empty database (built from schema.sql) for every test.
@pytest.fixture
def client(tmp_path):
    db_path = str(tmp_path / "test.db")
    db = sqlite3.connect(db_path)
    with open(os.path.join(PROJECT_DIR, "schema.sql"), encoding="utf-8") as schema_file:
        db.executescript(schema_file.read())
    db.close()
    app.config["DATABASE"] = db_path
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False  # CSRF off by default; the CSRF tests turn it on
    limiter.enabled = False  # rate limit off by default; the limit tests turn it on
    limiter.reset()  # forget login attempts counted in earlier tests
    return app.test_client()


# Small helpers so the tests stay short.
def register(client, username, password=PASSWORD):
    return client.post("/register", data={"username": username, "password": password}, follow_redirects=True)


def login(client, username, password=PASSWORD):
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=True)


def query(sql, params=()):
    db = sqlite3.connect(app.config["DATABASE"])
    db.row_factory = sqlite3.Row
    rows = db.execute(sql, params).fetchall()
    db.close()
    return rows


def is_logged_in(client):
    with client.session_transaction() as sess:
        return "user_id" in sess


# The register page cannot make organizers, so we add one straight into the database.
def add_organizer():
    db = sqlite3.connect(app.config["DATABASE"])
    db.execute(
        "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
        ("organizer", generate_password_hash(PASSWORD), "organizer"),
    )
    db.commit()
    db.close()


# A client where an organizer has run the draw for 5 members.
@pytest.fixture
def drawn(client):
    app.config["RBAC_ON"] = True
    add_organizer()
    for name in MEMBERS:
        register(client, name)
    login(client, "organizer")
    response = client.post("/admin/draw", follow_redirects=True)
    assert b"The draw is done" in response.data
    client.post("/logout")
    return client


def test_register_then_login_works(client):
    assert b"Account created" in register(client, "alan").data
    response = login(client, "alan")
    assert b"Welcome, alan!" in response.data
    assert is_logged_in(client)


def test_wrong_password_is_rejected(client):
    register(client, "alan")
    response = login(client, "alan", "WrongPassword1")
    assert b"Invalid username or password." in response.data
    assert not is_logged_in(client)


def test_my_match_redirects_to_login_when_logged_out(client):
    response = client.get("/my-match")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_passwords_are_stored_hashed(client):
    register(client, "alan")
    stored = query("SELECT password_hash FROM users WHERE username = ?", ("alan",))[0]["password_hash"]
    assert stored != PASSWORD
    assert PASSWORD not in stored
    assert check_password_hash(stored, PASSWORD)


def test_sql_injection_in_login_does_not_log_in(client):
    register(client, "alan")
    response = login(client, "' OR '1'='1", "' OR '1'='1")
    assert b"Invalid username or password." in response.data
    assert not is_logged_in(client)


def test_invalid_username_is_rejected(client):
    response = register(client, "bad name!")
    assert b"Username must be 3-20 letters, digits or underscores." in response.data
    assert query("SELECT COUNT(*) AS n FROM users")[0]["n"] == 0


def test_draw_everyone_gets_one_person_and_not_themselves(drawn):
    member_ids = {row["id"] for row in query("SELECT id FROM users WHERE role = ?", ("member",))}
    matches = query("SELECT giver_id, receiver_enc FROM matches")
    givers = [row["giver_id"] for row in matches]
    receivers = [int(fernet.decrypt(row["receiver_enc"].encode())) for row in matches]

    # Every member gives exactly once and receives exactly once.
    assert sorted(givers) == sorted(member_ids)
    assert sorted(receivers) == sorted(member_ids)
    # Nobody gives to themselves.
    for giver, receiver in zip(givers, receivers):
        assert giver != receiver


def test_receiver_is_encrypted_in_database(drawn):
    for row in query("SELECT receiver_enc FROM matches"):
        assert not row["receiver_enc"].isdigit()


def test_member_sees_exactly_one_person(drawn):
    login(drawn, "alan")
    page = drawn.get("/my-match").data.decode()
    shown = re.findall(r'class="receiver-name">([^<]+)<', page)
    assert len(shown) == 1
    assert shown[0] in MEMBERS
    assert shown[0] != "alan"


# ---- One error page for every error ----


def test_wrong_method_shows_our_error_page(client):
    # Opening /logout in the address bar (GET) is not allowed: our own 405 page, not Flask's.
    response = client.get("/logout")
    assert response.status_code == 405
    assert b"That action is not allowed here." in response.data


# ---- Step 3: role-based access control (RBAC) ----


def test_rbac_off_member_can_open_admin(client):
    # With the defence OFF, a normal member gets into the admin page (the attack works).
    app.config["RBAC_ON"] = False
    register(client, "alan")
    login(client, "alan")
    assert client.get("/admin").status_code == 200


def test_member_gets_403_on_admin(client):
    app.config["RBAC_ON"] = True
    register(client, "alan")
    login(client, "alan")
    assert client.get("/admin").status_code == 403


def test_member_cannot_run_draw(drawn):
    app.config["RBAC_ON"] = True
    before = [tuple(row) for row in query("SELECT giver_id, receiver_enc FROM matches")]
    login(drawn, "alan")
    assert drawn.post("/admin/draw").status_code == 403
    after = [tuple(row) for row in query("SELECT giver_id, receiver_enc FROM matches")]
    assert after == before


def test_organizer_can_open_admin(client):
    app.config["RBAC_ON"] = True
    add_organizer()
    login(client, "organizer")
    assert client.get("/admin").status_code == 200


# ---- Step 4: CSRF protection ----

FORGED = {"wishlist": "Socks. Only socks."}  # what the fake attacker page sends (no token)


def wishlist_of(username):
    return query("SELECT wishlist FROM users WHERE username = ?", (username,))[0]["wishlist"]


def test_csrf_off_forged_post_changes_wishlist(client):
    # With the defence OFF, a POST without any token changes the wishlist (the attack works).
    register(client, "alan")
    login(client, "alan")
    app.config["WTF_CSRF_ENABLED"] = False
    client.post("/wishlist", data=FORGED)
    assert wishlist_of("alan") == "Socks. Only socks."


def test_csrf_on_forged_post_is_blocked(client):
    # Log in first (CSRF still off), then turn the defence on.
    register(client, "alan")
    login(client, "alan")
    app.config["WTF_CSRF_ENABLED"] = True
    response = client.post("/wishlist", data=FORGED)
    assert response.status_code == 400
    assert wishlist_of("alan") == ""


def test_csrf_on_real_form_works(client):
    register(client, "alan")
    login(client, "alan")
    app.config["WTF_CSRF_ENABLED"] = True
    # Read the secret token from the real form, then send it back with the POST.
    page = client.get("/wishlist").data.decode()
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    response = client.post("/wishlist", data={"wishlist": "Books, tea", "csrf_token": token}, follow_redirects=True)
    assert b"Wishlist saved." in response.data
    assert wishlist_of("alan") == "Books, tea"


# ---- Step 5: rate limiting on login ----


def try_login(client, password="WrongPassword1"):
    return client.post("/login", data={"username": "alan", "password": password})


def test_limit_off_allows_many_attempts(client):
    # With the defence OFF, someone can keep guessing passwords (the attack works).
    limiter.enabled = False
    for attempt in range(6):
        response = try_login(client)
        assert response.status_code == 200
        assert b"Invalid username or password." in response.data


def test_limit_on_blocks_sixth_attempt(client):
    limiter.enabled = True
    for attempt in range(5):
        assert try_login(client).status_code == 200
    assert try_login(client).status_code == 429


def test_upgrade_preserves_users_and_settings(client):
    add_organizer()
    with sqlite3.connect(app.config["DATABASE"]) as db:
        db.execute("DROP TABLE settings")
    runner = app.test_cli_runner()
    assert runner.invoke(args=["upgrade-db"]).exit_code == 0
    assert query("SELECT username FROM users")[0]["username"] == "organizer"
    with sqlite3.connect(app.config["DATABASE"]) as db:
        db.execute("INSERT INTO settings VALUES (1, '25.50')")
    assert runner.invoke(args=["upgrade-db"]).exit_code == 0
    assert query("SELECT price_limit FROM settings")[0]["price_limit"] == "25.50"


def test_price_limit_rejects_missing_csrf_token(client, monkeypatch):
    add_organizer()
    login(client, "organizer")
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", True)

    response = client.post("/admin/price-limit", data={"price_limit": "50"})
    assert response.status_code == 400
    assert query("SELECT price_limit FROM settings WHERE id = 1") == []


def test_price_limit(client):
    app.config["RBAC_ON"] = True
    add_organizer()
    login(client, "organizer")
    path = "/admin/price-limit"
    response = client.post(path, data={"price_limit": "25.5"}, follow_redirects=True)
    assert b"Gift price limit saved." in response.data
    for price in ("0", "-1", "1.234", "10000000", "NaN", ""):
        response = client.post(path, data={"price_limit": price}, follow_redirects=True)
        assert b"Enter a positive price" in response.data
    client.post("/logout")
    assert b"$25.50" not in client.get("/login").data
    register(client, "alan")
    assert b"$25.50" in login(client, "alan").data
    assert client.post(path, data={"price_limit": "99"}).status_code == 403
    assert query("SELECT price_limit FROM settings")[0]["price_limit"] == "25.50"


def test_limit_on_blocks_even_correct_password(client):
    register(client, "alan")
    limiter.enabled = True
    for attempt in range(5):
        try_login(client)
    response = try_login(client, PASSWORD)
    assert response.status_code == 429
    assert not is_logged_in(client)


def test_broken_on_purpose():
    assert 1 == 2
