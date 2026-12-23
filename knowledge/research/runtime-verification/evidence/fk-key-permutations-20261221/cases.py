"""Generate the three 72-child schemas and their single-row DML in run order."""
import itertools
import json

KEY = "ABCD"
COLUMNS = ["C" + c for c in KEY]
SEED = "INSERT INTO P (A, B, C, D) VALUES (1, 2, 3, 4)"


def cases():
    for parent in ("ABC", "ABCD", "DABC"):
        ddl = ("CREATE TABLE P (A INT64 NOT NULL, B INT64 NOT NULL, "
               "C INT64 NOT NULL, D INT64 NOT NULL) PRIMARY KEY ("
               + ", ".join(parent) + ")")
        order = "DABC" if parent == "DABC" else KEY
        children = []
        for chars in itertools.permutations(KEY):
            ref = "".join(chars)
            forward = "".join(KEY[order.index(k)] for k in ref)
            inverse = "".join(KEY[ref.index(k)] for k in order)
            values = [KEY.index(k) + 1 for k in ref] + [100]
            for kind, sequence in (("forward", forward), ("inverse", inverse),
                                   ("surrogate", "")):
                table = kind[0].upper() + (sequence if sequence and parent == "DABC" else ref)
                pk = ["C" + c for c in sequence] or ["Id"]
                gap = " " if parent == "DABC" else ""
                sql = (f"CREATE TABLE {table} (CA INT64 NOT NULL, CB INT64 NOT NULL, "
                       "CC INT64 NOT NULL, CD INT64 NOT NULL, Id INT64 NOT NULL, "
                       f"FOREIGN KEY (CA, CB, CC, CD) REFERENCES P{gap}({', '.join(ref)})) "
                       f"PRIMARY KEY ({', '.join(pk)})")
                dml = (f"INSERT INTO {table} (CA, CB, CC, CD, Id) "
                       f"VALUES ({', '.join(map(str, values))})")
                children.append(dict(case=ref + "-" + kind, table=table, sql=sql, dml=dml))
        assert len(children) == len({x["table"] for x in children}) == 72
        yield dict(parent=parent, ddl=ddl, seed=SEED, children=children)


if __name__ == "__main__":
    print(json.dumps(list(cases()), separators=(",", ":")))
