"""Local WJ model aliases used only as registration suggestions."""

from unicodedata import normalize

from .recipe import RecipeError, identifier


DEFAULT_ALIASES = (("55G7", "G7C7"), ("55C7", "G7C7"))


def model_key(name):
    return normalize("NFKC", name).strip().casefold()


def initialize(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='interview_model_alias'").fetchone():
        return
    db.execute("""CREATE TABLE interview_model_alias (
        model_key TEXT PRIMARY KEY, wj_model TEXT NOT NULL, model_code TEXT NOT NULL
    )""")
    db.executemany("INSERT INTO interview_model_alias VALUES (?,?,?)",
                   [(model_key(name), name, code) for name, code in DEFAULT_ALIASES])


def aliases(db):
    return [{"wj_model": name, "model_code": code} for name, code in db.execute(
        "SELECT wj_model,model_code FROM interview_model_alias ORDER BY model_key")]


def save_alias(db, name, code, previous):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150 or not name.strip().isprintable():
        raise RecipeError("Enter a WJ model name of 1–150 characters")
    name = name.strip()
    key = model_key(name)
    if not key or not key.isprintable():
        raise RecipeError("Enter a WJ model name of 1–150 characters")
    prior = db.execute("SELECT model_code FROM interview_model_alias WHERE model_key=?", (key,)).fetchone()
    if (prior[0] if prior else None) != previous:
        raise RecipeError("The alias changed. Reopen the alias table")
    if code is None and prior:
        db.execute("DELETE FROM interview_model_alias WHERE model_key=?", (key,))
        return
    code = identifier(code, "model code")
    db.execute("""INSERT INTO interview_model_alias VALUES (?,?,?)
                ON CONFLICT(model_key) DO UPDATE SET model_code=excluded.model_code""", (key, name, code))
