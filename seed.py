# Rebuild giftswap.db from schema.sql and fill it with invented test users.
import os
import sqlite3

from werkzeug.security import generate_password_hash

# Paths to the database and the schema, next to this file.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "giftswap.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

# Invented users: (username, password, role, wishlist).
USERS = [
    ("organizer", "Organizer#2026", "organizer", ""),
    ("alan", "Member#2026", "member", "A warm scarf, a puzzle book, dark chocolate."),
    ("sara", "Member#2026", "member", "Watercolour paints, a plant (small!), fuzzy socks."),
    ("dilan", "Member#2026", "member", "A board game, a coffee mug, headphones."),
    ("rebin", "Member#2026", "member", "A football, a novel (mystery or sci-fi), green tea."),
    ("hana", "Member#2026", "member", "A notebook, colourful pens, a cosy blanket."),
]

# Delete the old database file so we start fresh.
if os.path.exists(DB_PATH):
    os.remove(DB_PATH)

# Create the tables from schema.sql.
db = sqlite3.connect(DB_PATH)
with open(SCHEMA_PATH, encoding="utf-8") as schema_file:
    db.executescript(schema_file.read())

# Insert each user with a hashed password (parameterized query).
for username, password, role, wishlist in USERS:
    db.execute(
        "INSERT INTO users (username, password_hash, role, wishlist) VALUES (?, ?, ?, ?)",
        (username, generate_password_hash(password), role, wishlist),
    )
db.commit()
db.close()

# Show the test accounts.
print("Database created: giftswap.db")
print("Test accounts:")
for username, password, role, wishlist in USERS:
    print(f"  {username:<10} {password:<15} ({role})")
