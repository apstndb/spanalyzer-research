"""Secondary-key controls for managed Spanner and Omni. No connections."""
import json
import sys

from fixture import ddl, seed, workload, COLUMNS

VARIANTS = ("base", "plain", "time", "expr", "gen", "store", "short", "cover", "flip", "pair", "first")


def definition(dialect, variant):
    pg = dialect == "pg"
    extra = variant in ("pair", "first")
    statements = list(ddl(dialect))
    create = next(s for s in statements if s.startswith("CREATE TABLE peoplegen" if variant == "gen"
                                                         else "CREATE TABLE peoplebase"))
    table = "people" + variant
    create = create.replace("peoplebase", table)
    if extra:
        if pg:
            create = create.replace("id bigint NOT NULL PRIMARY KEY",
                                    "id bigint NOT NULL, bucket bigint NOT NULL").removesuffix(")")
            create += ", PRIMARY KEY(bucket,id))"
        else:
            create = create.replace("(id INT64 NOT NULL,", "(id INT64 NOT NULL, bucket INT64 NOT NULL,")
            create = create.replace("PRIMARY KEY(id)", "PRIMARY KEY(bucket,id)")
    keys = {
        "plain": "email, created_at DESC",
        "time": "created_at DESC, email",
        "expr": "(lower(email)), created_at DESC",
        "gen": "email_lower, created_at DESC",
        "store": "created_at DESC",
        "short": "created_at DESC",
        "cover": "(lower(email)), created_at DESC",
        "flip": "(lower(email)), created_at DESC, id DESC",
        "pair": "(lower(email)), created_at DESC",
        "first": "(lower(email)), created_at DESC, id",
    }
    if variant == "base":
        return [create]
    index = f"CREATE INDEX ix{variant} ON {table} (tenant_id, {keys[variant]})"
    if variant in ("store", "cover"):
        index += " INCLUDE (email)" if pg else " STORING (email)"
    return [create, index]


def inserts(variant):
    if variant in ("pair", "first"):
        return COLUMNS + ["bucket"], [row + [row[0] // 4 % 7] for row in seed()]
    return COLUMNS, list(seed())


def cases(dialect, variant):
    pg = dialect == "pg"
    table = "people" + variant
    template = variant if variant in VARIANTS[:5] else "expr"
    for tag, sql, bind in workload(dialect):
        role, mode, kind = tag.split(".")
        if role != template and (variant != "gen" or role != "rewrite"):
            continue
        label = "rewrite" if role == "rewrite" else variant
        stmt = sql.replace("people" + template, table).replace("ix" + template, "ix" + variant)
        yield f"{label}.{mode}.{kind}", stmt, bind
        if kind != "lookup" or role == "rewrite":
            continue
        yield f"{label}.{mode}.desc", stmt.replace(", id LIMIT", ", id DESC LIMIT"), bind
        # Require email in the output, and use created_at as both a range and an order key.
        p3 = "$3" if pg else "@p3"
        detail = stmt.replace("id, created_at FROM", "id, created_at, email FROM")
        detail = detail.replace(" ORDER BY", f" AND created_at>={p3} ORDER BY")
        yield f"{label}.{mode}.detail", detail, dict(bind, p3=("TIMESTAMP", "2025-01-02T00:00:00Z"))


CATALOG = ("SELECT table_name, index_name, column_name, ordinal_position, column_ordering "
           "FROM information_schema.index_columns WHERE table_name LIKE 'people%' "
           "ORDER BY table_name, index_name, ordinal_position, column_name")


def ties(dialect):
    """The NULL-order controls ran on managed Spanner and Omni r6.1."""
    variants = {"def": ""}
    if dialect == "pg":
        variants.update(front=" ASC NULLS FIRST", back=" ASC NULLS LAST")
    return variants


def tie_ddl(dialect, variant):
    clause = ties(dialect)[variant]
    create, index = (s.replace("peopletime", "people" + variant).replace("ixtime", "ix" + variant)
                     for s in definition(dialect, "time"))
    return [create, index.replace("DESC, email)", "DESC, email" + clause + ")")]


def tie_cases(dialect, variant):
    clause = ties(dialect)[variant]
    pg = dialect == "pg"
    tenant = "$1" if pg else "@p1"
    hint = f" /*@ FORCE_INDEX=ix{variant} */" if pg else f"@{{FORCE_INDEX=ix{variant}}}"
    yield (variant + ".ordered", f"SELECT id, created_at, email FROM people{variant}{hint} "
           f"WHERE tenant_id={tenant} ORDER BY created_at DESC, email{clause}, id", {"p1": 1})
    for tag, sql, params in cases(dialect, "time"):
        if ".forced." in tag:
            yield (variant + "." + tag.split(".")[-1],
                   sql.replace("peopletime", "people" + variant).replace("ixtime", "ix" + variant), params)


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("gsql", "pg") or sys.argv[2] not in ("keys", "nulls"):
        raise SystemExit("Usage: key_controls.py {gsql|pg} {keys|nulls}")
    dialect, stage = sys.argv[1:]
    keys = stage == "keys"
    for variant in (VARIANTS if keys else ties(dialect)):
        columns, values = inserts(variant)
        statements = definition(dialect, variant) if keys else tie_ddl(dialect, variant)
        print(json.dumps({"ddl": statements, "columns": columns, "rows": len(values)}))
        queries = cases(dialect, variant) if keys else tie_cases(dialect, variant)
        for tag, sql, params in queries:
            types = {"p1": "INT64", "p2": "STRING", "p3": "TIMESTAMP"}
            print(json.dumps({"case": tag, "sql": sql,
                              "params": {k: v[1] if k == "p3" else v for k, v in params.items()},
                              "param_types": {k: types[k] for k in params}}))


if __name__ == "__main__":
    main()
