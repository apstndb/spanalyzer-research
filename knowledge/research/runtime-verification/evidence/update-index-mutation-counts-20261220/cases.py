"""Generate the Q14 UPDATE fixtures and RPC inputs without a database."""
import json
import random
import sys
from pathlib import Path

# Keys, STORING columns and NULL_FILTERED, in DDL order.
INDEXES = {
    "TBare": {},
    "TRegular": {"IRegularplain": ("K", "", False)},
    "TCovered": {"ICoveredstore": ("K", "V", False)},
    "TFiltered": {"IFilterednf": ("K", "V", True)},
    "TOverlap": {"IOverlapplain": ("K", "", False), "IOverlapnf": ("K", "V", True)},
    "BSingle": {"JSingle": ("K", "V", False)},
    "BDouble": {"JDouble": ("KJ", "VW", False)},
    "BPartial": {"JPartial": ("KJ", "VW", True)},
    "BNoStore": {"JNoStore": ("KJ", "", False)},
}


def schema():
    for table, indexes in INDEXES.items():
        if table.startswith("T"):
            yield (f"CREATE TABLE {table} (Shard INT64 NOT NULL, Id INT64 NOT NULL, "
                   "K STRING(4), V STRING(4) NOT NULL, W STRING(4) NOT NULL) PRIMARY KEY(Shard,Id)")
        else:
            yield (f"CREATE TABLE {table}(P INT64 NOT NULL,Id INT64 NOT NULL,"
                   "K STRING(4),J STRING(4),V STRING(4),W STRING(4),X STRING(4)) PRIMARY KEY(P,Id)")
        for index, (key, stored, filtered) in indexes.items():
            prefix = "NULL_FILTERED " if filtered else ""
            suffix = f" STORING({','.join(stored)})" if stored else ""
            yield f"CREATE {prefix}INDEX {index} ON {table}({','.join(key)}){suffix}"


def early_paths(k):
    for name, value in [("go", "b"), ("same", k), ("null", None)]:
        yield "one_" + name, [{"K": value}]
    for name, path in [
        ("reverse", ["b", k]), ("twice", ["b", "b"]), ("three", ["b", "c", k]),
        ("zigzag", ["b", k, "b", k]), ("null_back", [None, k]),
        ("via_null", ["b", None, "c"]), ("via_start", ["b", k, "c"]),
    ]:
        yield name, [{"K": v} for v in path]
    yield "stored", [{"V": "y"}, {"V": "x"}]
    yield "stored_same", [{"V": "x"}, {"V": "x"}]
    yield "plain", [{"W": "y"}, {"W": "x"}]
    yield "both", [{"K": "b", "V": "y"}, {"K": k, "V": "x"}]
    yield "interleave", [{"K": "b"}, {"V": "y"}, {"K": k}]
    yield "last_write", [{"V": "y"}, {"K": "b"}, {"V": "x"}]
    yield "change_via_null", [{"K": None}, {"V": "y"}, {"K": "c"}]


def additional_paths(k):
    yield "key-same-plus-store", [{"K": k, "V": "y"}]
    yield "key-same-plus-same", [{"K": k, "V": "x"}]
    yield "key-same-plus-other", [{"K": k, "X": "z"}]
    yield "both-store", [{"V": "y", "W": "z"}]
    yield "same-stores", [{"V": "x"}, {"W": "w"}]
    yield "key-then-store", [{"K": k}, {"V": "y"}]
    yield "store-then-key", [{"V": "y"}, {"K": k}]
    yield "reverse-same", [{"K": "b", "V": "y"}, {"K": k, "V": "x"}]
    yield "reverse-changed", [{"K": "b"}, {"V": "y"}, {"K": k}]
    yield "return-separate", [{"K": "b"}, {"V": "y"}, {"K": k}, {"V": "x"}]
    yield "other-key", [{"J": "e"}, {"V": "y"}, {"J": "d"}]
    yield "false-store", [{"K": "b"}, {"W": "z"}, {"K": k}]
    yield "change-both", [{"K": "b", "V": "y"}, {"J": "e", "W": "z"}, {"J": "d", "K": k}]
    yield "swap-tail", [{"V": "y", "W": "z"}, {"J": "d"}, {"W": "w"}]
    yield "through-null", [{"K": None}, {"J": None}, {"K": k}, {"J": "d"}]
    yield "leave-null", [{"K": "b"}, {"J": "d"}, {"K": None, "V": "y"}]
    yield "base-only-last", [{"K": "b", "V": "y"}, {"K": k, "V": "x"}, {"X": "u"}]


def cases(table):
    first = table.startswith("T")
    paths = early_paths if first else additional_paths
    i = 0
    for k in ["a", None]:
        initial = dict(K=k, V="x", W="x") if first else dict(K=k, J="d", V="x", W="w", X="o")
        for name, steps in paths(k):
            for cut in range(len(steps) + 1):
                yield dict(label=f"{table[1:]}-{i}", table=table, id=i, name=name,
                           initial=initial, steps=steps, cut=cut)
                i += 1


def seed(table):
    pk = "Shard" if table.startswith("T") else "P"
    rows = list(cases(table))
    return {"insert": {
        "table": table, "columns": [pk, "Id", *rows[0]["initial"]],
        "values": [["1", str(row["id"]), *row["initial"].values()] for row in rows],
    }}


def transaction(c):
    table, i = c["table"], c["id"]
    pk = "Shard" if table.startswith("T") else "P"
    stmt, mutations = [], []
    for pos, patch in enumerate(c["steps"]):
        if pos < c["cut"]:
            assignments = ",".join(f"{k}=" + ("NULL" if v is None else f"'{v}'") for k, v in patch.items())
            stmt.append(f"UPDATE {table} SET {assignments} WHERE {pk}=1 AND Id={i}")
        else:
            mutations.append({"update": {
                "table": table, "columns": [pk, "Id", *patch],
                "values": [["1", str(i), *patch.values()]],
            }})
    return dict(label=c["label"], sql=stmt, mutations=mutations)


def reads(table):
    first = table.startswith("T")
    for index in ["_BASE_TABLE", *INDEXES[table]]:
        where = ""
        cols = "KVW" if first else "KJVWX"
        if index != "_BASE_TABLE":
            key, stored, filtered = INDEXES[table][index]
            if not first:
                cols = key + stored
            if filtered:
                where = " WHERE " + " AND ".join(f"{col} IS NOT NULL" for col in key)
        sql = f"SELECT Id,{','.join(cols)} FROM {table}@{{FORCE_INDEX={index}}}{where} ORDER BY Id"
        yield dict(label=f"read-{table}-{index}", read=sql, profile=not first)


def requests():
    yield dict(label="seed-T", mutations=[seed(t) for t in INDEXES if t.startswith("T")])
    for table in INDEXES:
        if table.startswith("B"):
            yield dict(label="seed-" + table, mutations=[seed(table)])
        cells = list(cases(table))
        random.Random(117).shuffle(cells)
        for cell in cells:
            yield transaction(cell)
        yield from reads(table)


def estimator_inputs():
    # DML sees the previous statement. All buffered facts refer to the image
    # at the end of the DML prefix, before the first buffered mutation.
    for table in INDEXES:
        for c in cases(table):
            job = transaction(c)
            old = c["initial"].copy()
            job["facts"] = []
            for index, patch in enumerate(c["steps"]):
                fact = dict(exists=True, old=old.copy())
                if index < c["cut"]:
                    fact["rows"] = 1
                    old.update(patch)
                job["facts"].append(fact)
            yield job


if __name__ == "__main__":
    out = Path(sys.argv[1])
    with (out / "schema.json").open("x") as f:
        json.dump(list(schema()), f, indent=2)
    with (out / "requests.jsonl").open("x") as f:
        for request in requests():
            print(json.dumps(request, separators=(",", ":")), file=f)
    with (out / "estimates.jsonl").open("x") as f:
        for request in estimator_inputs():
            print(json.dumps(request, separators=(",", ":")), file=f)
