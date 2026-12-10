"""Visitor accounts: signing in, profiles, wishlists and places visited.

Accounts live in athar.db (SQLite). Passwords are stored only as salted hashes,
and sign-in tokens only as fingerprints, so neither can be read from the file.
Visitors who come in through Google have no password here at all.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import date
from pathlib import Path

DB_FILE = Path(__file__).parent / "athar.db"
STAY_SIGNED_IN_DAYS = 30
MIN_PASSWORD = 8


def _db() -> sqlite3.Connection:
    db = sqlite3.connect(DB_FILE)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY, salt BLOB NOT NULL, password_hash BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sign_ins (
            token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, expires REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS profiles (
            username TEXT PRIMARY KEY, name TEXT NOT NULL, joined TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS places (
            username TEXT NOT NULL, site_id TEXT NOT NULL,
            wished INTEGER NOT NULL DEFAULT 0, visited TEXT, note TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (username, site_id)
        );
        CREATE TABLE IF NOT EXISTS finds (
            -- "walk" holds a drive's id: drives used to be walks
            username TEXT NOT NULL, walk TEXT NOT NULL, stop INTEGER NOT NULL,
            PRIMARY KEY (username, walk, stop)
        );
        """
    )
    return db


def _hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_account(username: str, password: str) -> str | None:
    """Create an account. Returns what to fix, or None if it worked."""
    # The username also names the folder that holds the visitor's chats, so it is
    # limited to characters that are safe there.
    if not re.fullmatch(r"[a-z0-9_]{3,30}", username):
        return "Use 3 to 30 letters, numbers or underscores for the username."
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters for the password."
    salt = secrets.token_bytes(16)
    with closing(_db()) as db, db:
        try:
            db.execute(
                "INSERT INTO users VALUES (?, ?, ?)",
                (username, salt, _hash_password(password, salt)),
            )
        except sqlite3.IntegrityError:
            return "That username is taken. Try another."
    return None


def external_id(issuer: str, subject: str) -> str:
    """The account id for someone signing in through Google.

    The hyphen can't appear in a chosen username, so the two never clash.
    """
    return "ext-" + hashlib.sha256(f"{issuer}|{subject}".encode()).hexdigest()[:24]


def check_password(username: str, password: str) -> bool:
    with closing(_db()) as db:
        row = db.execute(
            "SELECT salt, password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
    # Hash something even for unknown names, so timing doesn't reveal who exists.
    salt, stored = row or (b"unknown", b"")
    return hmac.compare_digest(_hash_password(password, salt), stored)


def start_sign_in(username: str) -> str:
    """Return a new token that keeps this visitor signed in."""
    token = secrets.token_urlsafe(32)
    with closing(_db()) as db, db:
        db.execute("DELETE FROM sign_ins WHERE expires < ?", (time.time(),))
        db.execute(
            "INSERT INTO sign_ins VALUES (?, ?, ?)",
            (_fingerprint(token), username, time.time() + STAY_SIGNED_IN_DAYS * 86400),
        )
    return token


def signed_in_user(token: str | None) -> str | None:
    """Return who a token belongs to, or None if it is unknown or expired."""
    if not token:
        return None
    with closing(_db()) as db:
        row = db.execute(
            "SELECT username FROM sign_ins WHERE token_hash = ? AND expires > ?",
            (_fingerprint(token), time.time()),
        ).fetchone()
    return row[0] if row else None


def end_sign_in(token: str | None) -> None:
    if token:
        with closing(_db()) as db, db:
            db.execute("DELETE FROM sign_ins WHERE token_hash = ?", (_fingerprint(token),))


# --- Profiles -------------------------------------------------------------

def open_profile(username: str, name: str = "") -> dict:
    """Return this visitor's profile, creating it on their first visit."""
    with closing(_db()) as db, db:
        db.execute(
            "INSERT OR IGNORE INTO profiles VALUES (?, ?, ?)",
            (username, name or username, date.today().isoformat()),
        )
        name, joined = db.execute(
            "SELECT name, joined FROM profiles WHERE username = ?", (username,)
        ).fetchone()
        has_password = db.execute(
            "SELECT 1 FROM users WHERE username = ?", (username,)
        ).fetchone()
    return {
        "name": name,
        "joined": date.fromisoformat(joined),
        "has_password": has_password is not None,
    }


def rename(username: str, name: str) -> None:
    with closing(_db()) as db, db:
        db.execute("UPDATE profiles SET name = ? WHERE username = ?", (name, username))


def change_password(username: str, current: str, new: str) -> str | None:
    """Change a password. Returns what to fix, or None if it worked."""
    if not check_password(username, current):
        return "That isn't your current password."
    if len(new) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters for the new password."
    salt = secrets.token_bytes(16)
    with closing(_db()) as db, db:
        db.execute(
            "UPDATE users SET salt = ?, password_hash = ? WHERE username = ?",
            (salt, _hash_password(new, salt), username),
        )
    return None


def delete_account(username: str) -> None:
    with closing(_db()) as db, db:
        for table in ("users", "sign_ins", "profiles", "places", "finds"):
            db.execute(f"DELETE FROM {table} WHERE username = ?", (username,))


# --- Wishlist and places visited ------------------------------------------

def get_places(username: str) -> dict[str, dict]:
    """Return {site_id: {"wished": bool, "visited": date or None, "note": str}}."""
    with closing(_db()) as db:
        rows = db.execute(
            "SELECT site_id, wished, visited, note FROM places WHERE username = ?", (username,)
        ).fetchall()
    return {
        site_id: {
            "wished": bool(wished),
            "visited": date.fromisoformat(visited) if visited else None,
            "note": note,
        }
        for site_id, wished, visited, note in rows
    }


def save_place(username: str, site_id: str, wished: bool, visited: date | None, note: str) -> None:
    with closing(_db()) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO places VALUES (?, ?, ?, ?, ?)",
            (username, site_id, int(wished), visited.isoformat() if visited else None, note),
        )


# --- Drives ---------------------------------------------------------------

def get_finds(username: str) -> set[tuple[str, int]]:
    """Return the (drive id, stop number) pairs this visitor has ticked off."""
    with closing(_db()) as db:
        return set(db.execute("SELECT walk, stop FROM finds WHERE username = ?", (username,)))


def save_find(username: str, drive: str, stop: int, found: bool) -> None:
    with closing(_db()) as db, db:
        if found:
            db.execute("INSERT OR IGNORE INTO finds VALUES (?, ?, ?)", (username, drive, stop))
        else:
            db.execute(
                "DELETE FROM finds WHERE username = ? AND walk = ? AND stop = ?",
                (username, drive, stop),
            )
