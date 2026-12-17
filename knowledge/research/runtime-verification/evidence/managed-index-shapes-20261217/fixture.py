"""Print the exact SQL, typed bindings and deterministic input rows without connecting to Spanner."""
import argparse
import json

LAYOUTS = ("base", "plain", "time", "expr", "gen")
COLUMNS = ["id", "tenant_id", "email", "created_at"]


def seed():
    for i in range(1000):
        j = i // 4
        if j % 25 == 0:
            email = "Alice@EXAMPLE.test" if j % 2 else "alice@example.test"
        elif j % 19 == 0:
            email = None
        else:
            email = f"p{j % 37:02d}@example.test"
        yield [i, i % 4, email, f"2025-01-{1 + j % 10:02d}T00:00:00Z"]


def ddl(dialect):
    pg = dialect == "pg"
    columns = (
        "id bigint NOT NULL PRIMARY KEY, tenant_id bigint NOT NULL, email varchar(120), created_at timestamptz NOT NULL"
        if pg else "id INT64 NOT NULL, tenant_id INT64 NOT NULL, email STRING(120), created_at TIMESTAMP NOT NULL"
    )
    extra = (", email_lower varchar GENERATED ALWAYS AS (lower(email)) STORED" if pg
             else ", email_lower STRING(MAX) AS (LOWER(email)) STORED")
    keys = {
        "plain": "email, created_at DESC, id",
        "time": "created_at DESC, id, email",
        "expr": "(lower(email)), created_at DESC, id",
        "gen": "email_lower, created_at DESC, id",
    }
    for layout in LAYOUTS:
        table = "people" + layout
        cols = columns + (extra if layout == "gen" else "")
        yield f"CREATE TABLE {table} ({cols})" + ("" if pg else " PRIMARY KEY(id)")
        if layout in keys:
            yield f"CREATE INDEX ix{layout} ON {table} (tenant_id, {keys[layout]})"


def workload(dialect):
    pg = dialect == "pg"
    tenant, address = ("$1", "$2") if pg else ("@p1", "@p2")
    both, one = {"p1": 1, "p2": "alice@example.test"}, {"p1": 1}
    order = " ORDER BY created_at DESC, id LIMIT 5"
    for label in LAYOUTS + ("rewrite",):
        layout = "gen" if label == "rewrite" else label
        expr = "email_lower" if label == "rewrite" else "lower(email)"
        hints = {"auto": ""}
        if layout != "base":
            hints["forced"] = f" /*@ FORCE_INDEX=ix{layout} */" if pg else f"@{{FORCE_INDEX=ix{layout}}}"
        for mode, hint in hints.items():
            prefix = f"{label}.{mode}."
            src = f" FROM people{layout}{hint} WHERE tenant_id={tenant}"
            select = "SELECT id, created_at" + src
            yield prefix + "lookup", select + f" AND {expr}={address}" + order, both
            yield prefix + "raw", select + f" AND email={address}" + order, both
            yield prefix + "group", (f"SELECT {expr} AS folded, COUNT(*) AS n" + src
                                     + f" GROUP BY {expr} ORDER BY n DESC, folded"), one
            yield prefix + "null", select + f" AND {expr} IS NULL" + order, one

    start = f"SELECT id, created_at FROM peoplegen WHERE tenant_id={tenant} AND "
    controls = {
        "case": "CASE WHEN email IS NULL THEN NULL ELSE LOWER(email) END",
        "function": "LOWER(email)",
        "generated": "email_lower",
        "defaulted": "COALESCE(LOWER(email), 'alice@example.test')",
    }
    for kind, suffix in (("lookup", "=" + address), ("null", " IS NULL"), ("all", "")):
        for label, expr in controls.items():
            if kind == "all":
                sql = f"SELECT id, {expr} AS folded FROM peoplegen ORDER BY id"
                params = None
            else:
                sql = start + "(" + expr + ")" + suffix + order
                params = both if kind == "lookup" else one
            yield f"check.{label}.{kind}", sql, params


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("selection", choices=["gsql", "pg", "seed"])
    choice = parser.parse_args().selection
    if choice == "seed":
        print(json.dumps({"columns": COLUMNS, "rows": list(seed())}))
        return
    for statement in ddl(choice):
        print(json.dumps({"ddl": statement}))
    for tag, sql, params in workload(choice):
        types = {name: ("INT64" if name == "p1" else "STRING") for name in params or {}}
        print(json.dumps({"case": tag, "sql": sql, "params": params, "param_types": types}))


if __name__ == "__main__":
    main()
