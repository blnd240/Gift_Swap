# Mystery Gift Swap: users write a wishlist, the organizer runs a secret draw,
# and each member sees only the person they buy a gift for.
import logging
import os
import random
import re
from decimal import Decimal
import sqlite3
from datetime import timedelta
from functools import wraps

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from flask_limiter import Limiter, RateLimitExceeded
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

# The folder this file is in, so file paths work wherever we start the app from.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Read the two secrets from the .env file (never written in the code).
load_dotenv(os.path.join(BASE_DIR, ".env"), encoding="utf-8")
SECRET_KEY = os.getenv("SECRET_KEY")
FERNET_KEY = os.getenv("FERNET_KEY")

# Where the server listens, with safe defaults (this computer only, port 5000).
# Set HOST=0.0.0.0 when running in a container so it is reachable from outside.
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "5000"))

# Refuse to start if a secret is missing.
if not SECRET_KEY or not FERNET_KEY:
    raise SystemExit("ERROR: SECRET_KEY and FERNET_KEY must be set in .env (see .env.example).")

# The Fernet object encrypts and decrypts receiver ids. A bad key also stops the app.
try:
    fernet = Fernet(FERNET_KEY)
except ValueError:
    raise SystemExit("ERROR: FERNET_KEY is not a valid Fernet key (see .env.example).")

# Create the Flask app and set up secure session cookies.
app = Flask(__name__)
app.config["SECRET_KEY"] = SECRET_KEY
app.config["DATABASE"] = os.path.join(BASE_DIR, "giftswap.db")
app.config["SESSION_COOKIE_HTTPONLY"] = True  # JavaScript cannot read the cookie
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"  # cookie is not sent by most cross-site requests
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=30)

# RBAC switch for the demo: RBAC_ON=1 in .env turns the organizer check on, 0 turns it off.
app.config["RBAC_ON"] = os.getenv("RBAC_ON", "1") == "1"

# CSRF switch for the demo: CSRF_ON=1 in .env makes every POST form need a secret token.
app.config["WTF_CSRF_ENABLED"] = os.getenv("CSRF_ON", "1") == "1"
csrf = CSRFProtect(app)

# Rate limit switch for the demo: LIMIT_ON=1 in .env turns the login limit on.
# Attempts are counted per IP address and kept in memory (they reset when the app restarts).
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://", enabled=os.getenv("LIMIT_ON", "1") == "1")

# Our own logger that writes security events to app.log (tests set LOG_FILE to a temporary file).
log = logging.getLogger("giftswap")
log.setLevel(logging.INFO)
log_file = logging.FileHandler(os.getenv("LOG_FILE", os.path.join(BASE_DIR, "app.log")), encoding="utf-8")
log_file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(log_file)


# Open one database connection per request and reuse it.
@app.cli.command("upgrade-db")
def upgrade_db():
    """Add missing tables without resetting users or the draw."""
    with app.open_resource("schema.sql", mode="r", encoding="utf-8") as schema:
        get_db().executescript(schema.read())


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row  # lets us write row["username"]
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


# Close the database connection when the request ends.
@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# Allowlist validation: accept only input that matches the expected format.
def valid_username(username):
    return re.fullmatch(r"[A-Za-z0-9_]{3,20}", username) is not None


def valid_password(password):
    return 8 <= len(password) <= 64


def valid_wishlist(text):
    return re.fullmatch(r"[A-Za-z0-9 .,!?'()-]{0,300}", text) is not None


# Encrypt a user id before saving it, and decrypt it when reading it back.
def encrypt_id(user_id):
    return fernet.encrypt(str(user_id).encode()).decode()


def decrypt_id(token):
    return int(fernet.decrypt(token.encode()).decode())


# Decorator: send visitors to the login page if they are not logged in.
def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapper


# Decorator: only organizers may continue (when the RBAC switch is ON), everyone else gets 403.
def organizer_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if app.config["RBAC_ON"] and session.get("role") != "organizer":
            log.warning("blocked admin access by %s from %s", session.get("username"), request.remote_addr)
            abort(403)
        return view(*args, **kwargs)

    return wrapper


# One error page for every error, with a short generic message (no stack traces).
ERROR_MESSAGES = {
    400: "The request could not be understood.",
    403: "You are not allowed to do that.",
    404: "That page does not exist.",
    405: "That action is not allowed here.",
    429: "Too many requests. Please slow down.",
    500: "Something went wrong on our side.",
}


def show_error(error):
    return render_template("error.html", code=error.code, message=ERROR_MESSAGES[error.code]), error.code


for error_code in ERROR_MESSAGES:
    app.register_error_handler(error_code, show_error)


# A POST without the right CSRF token: log it and show our error page with status 400.
@app.errorhandler(CSRFError)
def csrf_blocked(error):
    log.warning("CSRF blocked: %s from %s", request.path, request.remote_addr)
    return render_template("error.html", code=400, message="This form didn't come from our site, so we blocked it."), 400


# Too many login attempts (429): log it and show our error page.
@app.errorhandler(RateLimitExceeded)
def rate_limit_hit(error):
    log.warning("Rate limit hit on %s from %s", request.path, request.remote_addr)
    return render_template("error.html", code=429, message="Too many login attempts. Wait a minute and try again."), 429


# Home page: logged-in users go to their match, everyone else to login.
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("my_match"))
    return redirect(url_for("login"))


# Create a new account. The role is always "member", never taken from the form.
@app.route("/register", methods=["GET", "POST"])
def register():
    # Already logged in? Go straight to my match.
    if "user_id" in session:
        return redirect(url_for("my_match"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        if not valid_username(username):
            flash("Username must be 3-20 letters, digits or underscores.", "error")
        elif not valid_password(password):
            flash("Password must be 8-64 characters long.", "error")
        elif db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone():
            flash("That username is already taken.", "error")
        else:
            db.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), "member"),
            )
            db.commit()
            log.info("register: %s from %s", username, request.remote_addr)
            flash("Account created. Please log in.", "success")
            return redirect(url_for("login"))
    return render_template("register.html")


# Log in. Wrong username and wrong password give the same message.
@app.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])  # only login attempts count, opening the page never does
def login():
    # Already logged in? Go straight to my match.
    if "user_id" in session:
        return redirect(url_for("my_match"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT id, username, password_hash, role FROM users WHERE username = ?", (username,)
        ).fetchone()

        # Failed login: log it (only valid-looking usernames, to keep the log clean).
        if user is None or not check_password_hash(user["password_hash"], password):
            name_for_log = username if valid_username(username) else "<invalid>"
            log.warning("login failed: %s from %s", name_for_log, request.remote_addr)
            flash("Invalid username or password.", "error")
            return render_template("login.html")

        # Success: clear any old session first (stops session fixation), then log in.
        session.clear()
        session.permanent = True  # expires after 30 minutes
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["role"] = user["role"]
        log.info("login success: %s from %s", user["username"], request.remote_addr)
        flash("Welcome, " + user["username"] + "!", "success")
        return redirect(url_for("my_match"))
    return render_template("login.html")


# Log out (POST only, from the navbar button) and wipe the session.
@app.route("/logout", methods=["POST"])
@login_required
def logout():
    log.info("logout: %s from %s", session["username"], request.remote_addr)
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# View and edit MY wishlist. The user id always comes from the session.
@app.route("/wishlist", methods=["GET", "POST"])
@login_required
def wishlist():
    db = get_db()
    if request.method == "POST":
        text = request.form.get("wishlist", "").strip()
        if not valid_wishlist(text):
            flash("Wishlist: up to 300 characters; only letters, digits, spaces and . , ! ? ' - ( )", "error")
        else:
            db.execute("UPDATE users SET wishlist = ? WHERE id = ?", (text, session["user_id"]))
            db.commit()
            log.info("wishlist updated: %s", session["username"])
            flash("Wishlist saved.", "success")
            return redirect(url_for("wishlist"))
    user = db.execute("SELECT wishlist FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    return render_template("wishlist.html", wishlist=user["wishlist"])


# Show the ONE person I buy a gift for (found with my session id only).
@app.route("/my-match")
@login_required
def my_match():
    db = get_db()
    match = db.execute("SELECT receiver_enc FROM matches WHERE giver_id = ?", (session["user_id"],)).fetchone()
    if match is None:
        return render_template("my_match.html", receiver=None)
    receiver_id = decrypt_id(match["receiver_enc"])
    receiver = db.execute("SELECT username, wishlist FROM users WHERE id = ?", (receiver_id,)).fetchone()
    return render_template("my_match.html", receiver=receiver)


# Organizer page: number of members and whether the draw is done (never the pairs).
@app.route("/admin")
@login_required
@organizer_required
def admin():
    db = get_db()
    members = db.execute("SELECT COUNT(*) FROM users WHERE role = ?", ("member",)).fetchone()[0]
    matches = db.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    return render_template("admin.html", members=members, draw_done=matches > 0)


# Run the secret draw: shuffle the members and give each one to the next in the circle.
@app.context_processor
def show_price_limit():
    if "user_id" not in session:
        return {}
    row = get_db().execute("SELECT price_limit FROM settings WHERE id = 1").fetchone()
    return {"price_limit": row["price_limit"] if row else ""}


@app.route("/admin/price-limit", methods=["POST"])
@login_required
@organizer_required
def set_price_limit():
    price = request.form.get("price_limit", "").strip()
    if not re.fullmatch(r"[0-9]{1,7}(\.[0-9]{1,2})?", price) or Decimal(price) <= 0:
        flash("Enter a positive price with up to two decimal places.", "error")
        return redirect(url_for("admin"))
    db = get_db()
    db.execute("INSERT OR REPLACE INTO settings (id, price_limit) VALUES (1, ?)",
               (format(Decimal(price), ".2f"),))
    db.commit()
    log.info("price limit set by %s", session["username"])
    flash("Gift price limit saved.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/draw", methods=["POST"])
@login_required
@organizer_required
def draw():
    db = get_db()
    rows = db.execute("SELECT id FROM users WHERE role = ?", ("member",)).fetchall()
    ids = [row["id"] for row in rows]
    if len(ids) < 3:
        flash("You need at least 3 members to run the draw.", "error")
        return redirect(url_for("admin"))

    # Shuffle, then person i gives to person i+1 (the last one gives to the first).
    random.shuffle(ids)
    db.execute("DELETE FROM matches")
    for i in range(len(ids)):
        giver = ids[i]
        receiver = ids[(i + 1) % len(ids)]
        db.execute("INSERT INTO matches (giver_id, receiver_enc) VALUES (?, ?)", (giver, encrypt_id(receiver)))
    db.commit()

    log.info("draw run by %s", session["username"])
    flash("The draw is done! Each member can now see their match.", "success")
    return redirect(url_for("admin"))


# Start the app with debug mode OFF and show the address to open.
if __name__ == "__main__":
    print("RBAC is ON" if app.config["RBAC_ON"] else "RBAC is OFF (demo mode)")
    print("CSRF is ON" if app.config["WTF_CSRF_ENABLED"] else "CSRF is OFF (demo mode)")
    print("Rate limit is ON" if limiter.enabled else "Rate limit is OFF (demo mode)")
    print(f"Open http://127.0.0.1:{PORT} in your browser")
    app.run(host=HOST, port=PORT, debug=False)
