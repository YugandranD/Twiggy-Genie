"""Small, transactional SQLite and PostgreSQL store. Never store raw session tokens."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from psycopg.errors import UniqueViolation
from . import postgres
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
DIET = Literal["veg", "nonveg", "jain", "eggetarian"]
ALLERGY = Literal["peanut", "tree_nut", "egg", "dairy", "soy", "gluten", "shellfish"]
uid = ContextVar("user")


class Profile(BaseModel):
    city: str = "Chennai"
    diet: DIET = "veg"
    allergens: list[ALLERGY] = Field(default_factory=list, max_length=7)
    budget: int = Field(default=500, ge=1, le=100000)
    address: str = Field(default="City centre", min_length=1, max_length=180)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def city_check(cls, v):
        v = v.strip().title()
        if v not in CENTRES:
            raise ValueError("Unsupported city")
        return v

    @field_validator("allergens", mode="before")
    @classmethod
    def normalize(cls, v):
        if not isinstance(v, list):
            raise ValueError("Use an array")
        aliases = {
            "milk": "dairy",
            "groundnut": "peanut",
            "moongfali": "peanut",
            "kadalai": "peanut",
            "soya": "soy",
            "prawn": "shellfish",
            "shrimp": "shellfish",
        }
        values = []
        for x in v:
            a = (
                str(x)
                .strip()
                .lower()
                .replace(" ", "_")
                .replace("-", "_")
                .removesuffix("s")
            )
            values.extend(["tree_nut", "peanut"] if a == "nut" else [aliases.get(a, a)])
        return list(dict.fromkeys(values))


class Login(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=160)
    password: str = Field(min_length=8, max_length=128)


class Signup(Login):
    profile: Profile = Field(default_factory=Profile)


@contextmanager
def db(group=None):
    if os.getenv("DATABASE_URL"):
        with postgres.transaction(uid.get(None), group) as conn:
            yield conn
        return
    if os.getenv("VERCEL"):
        raise RuntimeError("DATABASE_URL required on Vercel")

    db_path = os.getenv("TWIGGY_DB", "twiggy.db")
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    c = sqlite3.connect(db_path, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=10000")
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init():
    if os.getenv("DATABASE_URL"):
        with db() as c:
            c.execute("SELECT 1 FROM users LIMIT 0")
        return
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY,
            email TEXT UNIQUE,
            pw TEXT,
            profile TEXT NOT NULL,
            created REAL DEFAULT (unixepoch())
        );
        CREATE TABLE IF NOT EXISTS sessions(
            hash TEXT PRIMARY KEY,
            user INTEGER REFERENCES users ON DELETE CASCADE,
            expires REAL
        );
        CREATE TABLE IF NOT EXISTS cart(
            user INTEGER REFERENCES users ON DELETE CASCADE,
            dish TEXT,
            qty INTEGER CHECK(qty BETWEEN 1 AND 100),
            PRIMARY KEY(user,dish)
        );
        CREATE TABLE IF NOT EXISTS previews(
            user INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE,
            code TEXT UNIQUE,
            expires REAL,
            snapshot TEXT,
            asked INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS orders(
            id TEXT PRIMARY KEY,
            user INTEGER REFERENCES users ON DELETE CASCADE,
            created REAL,
            snapshot TEXT,
            cancelled INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS history ON orders(user,created);
        CREATE TABLE IF NOT EXISTS chat(
            user INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE,
            state TEXT
        );
        CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user INTEGER REFERENCES users ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS msg_user ON messages(user, id);
        CREATE TABLE IF NOT EXISTS groups(
            code TEXT PRIMARY KEY,
            owner INTEGER REFERENCES users ON DELETE CASCADE,
            city TEXT NOT NULL,
            restaurant_id TEXT,
            title TEXT NOT NULL,
            created REAL NOT NULL,
            expires REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS group_items(
            code TEXT REFERENCES groups ON DELETE CASCADE,
            member TEXT NOT NULL,
            dish TEXT NOT NULL,
            qty INTEGER CHECK(qty BETWEEN 1 AND 50),
            PRIMARY KEY(code, member, dish)
        );
        """)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def identify(token):
    with db() as c:
        if isinstance(c, postgres.Statements):
            c.execute("SELECT set_config('twiggy.token',?,true)", (digest(token),))
        row = c.execute(
            "SELECT user FROM sessions WHERE hash=? AND expires>?",
            (digest(token), time.time()),
        ).fetchone()
        return row["user"] if row else None


def derive(password, salt):
    return hashlib.scrypt(
        password.encode(), salt=salt.encode(), n=2**15, r=8, p=1, maxmem=67108864
    ).hex()


def issue(profile=None, login=None):
    email = login.email.lower() if login else None
    if profile is not None:
        salt = secrets.token_hex(16)
        pw = salt + derive(login.password, salt) if login else None
        with db() as c:
            try:
                if isinstance(c, postgres.Statements):
                    user = c.execute(
                        "SELECT nextval('twiggy.users_id_seq') AS id"
                    ).fetchone()["id"]
                    c.execute("SELECT set_config('twiggy.uid',?,true)", (str(user),))
                    c.execute(
                        "INSERT INTO users(id,email,pw,profile) VALUES(?,?,?,?)",
                        (user, email, pw, profile.model_dump_json()),
                    )
                else:
                    user = c.execute(
                        "INSERT INTO users(email,pw,profile) VALUES(?,?,?) RETURNING id",
                        (email, pw, profile.model_dump_json()),
                    ).fetchone()["id"]
            except (sqlite3.IntegrityError, UniqueViolation):
                raise HTTPException(409, "Account already exists")
    else:
        with db() as c:
            if isinstance(c, postgres.Statements):
                c.execute("SELECT set_config('twiggy.lookup',?,true)", (email,))
            r = c.execute("SELECT id,pw FROM users WHERE email=?", (email,)).fetchone()
        if not r or not hmac.compare_digest(
            r["pw"][32:], derive(login.password, r["pw"][:32])
        ):
            raise HTTPException(401, "Invalid credentials")
        user = r["id"]
    token = secrets.token_urlsafe(32)
    with db() as c:
        if isinstance(c, postgres.Statements):
            c.execute("SELECT set_config('twiggy.uid',?,true)", (str(user),))
        c.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (digest(token), user, time.time() + 86400),
        )
    return {"token": token}


def profile(c):
    return Profile.model_validate_json(
        c.execute("SELECT profile FROM users WHERE id=?", (uid.get(),)).fetchone()[
            "profile"
        ]
    )


def invalidate(c):
    c.execute("DELETE FROM previews WHERE user=?", (uid.get(),))


def state(value=None):
    with db() as c:
        if value is not None:
            c.execute(
                "INSERT INTO chat VALUES(?,?) ON CONFLICT(user) DO UPDATE SET state=excluded.state",
                (uid.get(), json.dumps(value)),
            )
        row = c.execute("SELECT state FROM chat WHERE user=?", (uid.get(),)).fetchone()
        return json.loads(row["state"]) if row else {}


def append_message(role: str, content: str, keep: int = 20):
    """Persist user/assistant text turns for multi-turn LLM context."""
    with db() as c:
        c.execute(
            "INSERT INTO messages(user, role, content, created) VALUES(?,?,?,?)",
            (uid.get(), role, content[:4000], time.time()),
        )
        c.execute(
            """
            DELETE FROM messages WHERE user=? AND id NOT IN (
                SELECT id FROM messages WHERE user=? ORDER BY id DESC LIMIT ?
            )
            """,
            (uid.get(), uid.get(), keep),
        )


def get_messages(limit: int = 12) -> list[dict]:
    with db() as c:
        rows = c.execute(
            "SELECT role, content FROM messages WHERE user=? ORDER BY id DESC LIMIT ?",
            (uid.get(), limit),
        ).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def clear_messages():
    with db() as c:
        c.execute("DELETE FROM messages WHERE user=?", (uid.get(),))


@contextmanager
def turn_lease():
    """Cross-instance guard without holding a connection during model calls."""
    if not os.getenv("DATABASE_URL"):
        yield True
        return
    key = secrets.token_hex(16)
    with db() as c:
        acquired = c.execute(
            """INSERT INTO turn_leases VALUES(?,?,?)
          ON CONFLICT(principal) DO UPDATE SET nonce=excluded.nonce,expires=excluded.expires
          WHERE turn_leases.expires < ?""",
            (uid.get(), key, time.time() + 180, time.time()),
        ).rowcount
    try:
        yield bool(acquired)
    finally:
        if acquired:
            with db() as c:
                c.execute(
                    "DELETE FROM turn_leases WHERE principal=? AND nonce=?",
                    (uid.get(), key),
                )
