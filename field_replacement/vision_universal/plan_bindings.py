"""Audited links from WJ plan models and part numbers to sealed recipe versions."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS vision_plan_binding (
    wj_model_key TEXT NOT NULL, number_key TEXT NOT NULL,
    model TEXT NOT NULL, part TEXT NOT NULL, version INTEGER NOT NULL,
    wj_model TEXT NOT NULL, number TEXT NOT NULL, side TEXT NOT NULL,
    actor TEXT NOT NULL, confirmed_name TEXT NOT NULL, confirmed_at TEXT NOT NULL,
    PRIMARY KEY (wj_model_key, number_key, version)
);
"""


def part_sides(recipe, number):
    return {row["side"] for row in recipe["parts"] if row["number"].casefold() == number.casefold()}


def lookup(db, wj_model, number, version):
    return db.execute("""SELECT model,part,version,number,side,wj_model,confirmed_name,confirmed_at
                         FROM vision_plan_binding WHERE wj_model_key=? AND number_key=? AND version=?""",
                      (wj_model.casefold(), number.casefold(), version)).fetchone()


def plan_bindings(db, names):
    out = []
    for name in names:
        rows = db.execute("""SELECT model,part,version,number,side,wj_model,confirmed_name,confirmed_at
                             FROM vision_plan_binding WHERE wj_model_key=? ORDER BY version DESC""", (name,))
        out.extend(dict(zip(("model_id", "part_id", "version", "part_no", "side", "wj_model_name",
                             "confirmed_name", "confirmed_at"), row)) for row in rows)
    return out


def describe(authoritative, recipes, links):
    """Resolve exact part evidence first, then suggest only an unambiguous component."""
    keys_by_pair = {key[:2]: key for key in recipes}
    enrolled = {}
    remembered_parts = {}
    confirmed = {}
    for link in links:
        name, number = link["wj_model_name"].casefold(), link["part_no"].casefold()
        key = keys_by_pair.get((link["model_id"], link["part_id"]))
        if key:
            enrolled.setdefault(name, set()).add(key)
            remembered_parts.setdefault((name, number), set()).add(key)
            if key[2] == link["version"]:
                confirmed[name, number, key] = link

    exact = {}
    groups = {}
    for row in authoritative:
        if not row["model_name"]:
            continue
        name, number = row["model_name"].casefold(), row["part_no"].casefold()
        matches = {key for key, recipe in recipes.items() if part_sides(recipe, number)}
        matches.update(remembered_parts.get((name, number), ()))
        exact[name, number] = matches
        groups.setdefault(name, set()).update(matches)

    descriptions = []
    for row in authoritative:
        name = row["model_name"].casefold() if row["model_name"] else ""
        number = row["part_no"].casefold()
        candidates = exact.get((name, number)) or groups.get(name) or enrolled.get(name, ())
        entry = dict(row, status="ambiguous" if len(candidates) > 1 else "unregistered")
        if len(candidates) == 1:
            key = next(iter(candidates))
            recipe = recipes[key]
            sealed_sides = part_sides(recipe, number)
            stored = confirmed.get((name, number, key))
            valid_sides = sealed_sides or ({stored["side"]} if stored else set())
            registered = key in enrolled.get(name, ()) or name == key[0].casefold()
            if registered or sealed_sides:
                options = [{"slot": slot, "side": config["side"]} for slot, config in recipe.get("slots", {}).items()
                           if not valid_sides or config["side"] in valid_sides]
                # An official model name outside the recipe first needs named confirmation of its sealed anchor.
                entry.update(model_id=key[0], part_id=key[1], version=key[2], side_options=options,
                             anchor=bool(sealed_sides), confirmed=stored,
                             side=next(iter(valid_sides)) if len(valid_sides) == 1 else None,
                             status="ready" if registered and len(valid_sides) == 1 else "pending")
        descriptions.append(entry)
    return descriptions
