-- People who use the app. Passwords are stored only as hashes.
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member' CHECK(role IN ('member', 'organizer')),
    wishlist TEXT DEFAULT ''
);

-- The result of the draw: one row per giver.
-- receiver_enc is the receiver's id, encrypted with Fernet.
CREATE TABLE IF NOT EXISTS matches (
    giver_id INTEGER PRIMARY KEY REFERENCES users(id),
    receiver_enc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    price_limit TEXT NOT NULL
);
