"""Writes after ADD CONSTRAINT and after DROP CONSTRAINT for three layouts of one composite foreign key.

Usage: python3 -B fk.py IMAGE OUT.json
Keep probe.py from the same directory next to this file. It supplies the disposable local server.
"""
from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
import platform
import re
import sys

from probe import CHILD, FK_LAYOUTS, GOOD, INVERSE, SHIFTED, Server, attempt, delete, insert, need, scans

PARENT = ["A", "B", "C", "D", "Id"]
ON = "c.CA = p.B AND c.CB = p.C AND c.CC = p.D AND c.CD = p.A"


class Pair:
    """One fresh parent and child table. Every write is sent once and followed by a base table read."""

    def __init__(self, db, number, layout, held):
        self.db, self.p, self.c = db, f"P{number}", f"C{number}"
        key, reference = FK_LAYOUTS[layout]
        self.layout, self.key = layout, key.split(", ")
        need(db.ddl(
            f"CREATE TABLE {self.p} (A INT64 NOT NULL, B INT64 NOT NULL, C INT64 NOT NULL, D INT64 NOT NULL, "
            "Id INT64 NOT NULL) PRIMARY KEY (A, B, C, D)",
            f"CREATE TABLE {self.c} (CA INT64 NOT NULL, CB INT64 NOT NULL, CC INT64 NOT NULL, CD INT64 NOT NULL, "
            f"Id INT64 NOT NULL) PRIMARY KEY ({key})") is None, "create")
        self.add = f"ALTER TABLE {self.c} ADD CONSTRAINT F{number} FOREIGN KEY " + reference.format(p=self.p)
        self.drop = f"ALTER TABLE {self.c} DROP CONSTRAINT F{number}"
        db.commit(insert(self.p, PARENT, [(1, 2, 3, 4, 100)]))
        if held:
            db.commit(insert(self.c, CHILD, [(*held, 101)]))

    def base(self):
        return {"parent": self.db.rows(f"SELECT A, B, C, D, Id FROM {self.p}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY A, B, C, D"),
                "child": self.db.rows(f"SELECT CA, CB, CC, CD, Id FROM {self.c}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id, CA")}

    def joins(self):
        out = self.base()
        for name, columns in (("count", "COUNT(*)"), ("payload", "c.Id AS ChildId, p.Id AS ParentId")):
            got = self.db.query(f"SELECT {columns} FROM {self.c} c JOIN {self.p} p ON {ON}", "PROFILE", "9")
            out[name] = got.get("rows", [])
            out[name + "_scans"] = [t for t, table in (("parent", self.p), ("child", self.c)) if scans(got, table)]
        return out

    def child_key(self, row):
        return [dict(zip(CHILD, row))[k] for k in self.key]

    def write(self, action, api, value=None, old=None):
        """value is the new child row and old is the child row to remove."""
        p, c = self.p, self.c
        columns = ", ".join(CHILD)
        add_sql = value and f"INSERT INTO {c} ({columns}) VALUES ({', '.join(map(str, value))})"
        gone_sql = old and f"DELETE FROM {c} WHERE " + " AND ".join(
            f"{k} = {v}" for k, v in zip(self.key, self.child_key(old)))
        add_row = value and insert(c, CHILD, [value])
        gone_row = old and delete(c, [self.child_key(old)])
        statements, mutations = {
            "insert_child": ([add_sql], [add_row]),
            "delete_child": ([gone_sql], [gone_row]),
            "replace_child": ([gone_sql, add_sql], [gone_row, add_row]),
            "insert_parent": ([f"INSERT INTO {p} (A, B, C, D, Id) VALUES (1, 2, 3, 4, 100)"],
                              [insert(p, PARENT, [(1, 2, 3, 4, 100)])]),
            "delete_parent": ([f"DELETE FROM {p} WHERE A = 1 AND B = 2 AND C = 3 AND D = 4"],
                              [delete(p, [(1, 2, 3, 4)])]),
            "touch_parent": ([f"UPDATE {p} SET Id = 200 WHERE A = 1 AND B = 2 AND C = 3 AND D = 4"],
                             [insert(p, PARENT, [(1, 2, 3, 4, 100)], "update")]),
        }[action]
        outcome = attempt(self.db, api, statements, mutations)
        return {"action": action, "api": api, "value": value, "old": old, "outcome": outcome,
                "sent": statements if api == "dml" else mutations, **self.base()}


def run(server):
    db = server.database("fkwrites", ["CREATE TABLE Unused (Id INT64 NOT NULL) PRIMARY KEY (Id)"])
    number = 0
    for repeat in (1, 2):
        for layout in FK_LAYOUTS:
            for held_name, held in (("none", None), ("good", GOOD), ("shifted", SHIFTED)):
                pair = Pair(db, number, layout, held)
                row = {"case": f"{layout}-{held_name}-{repeat}", "status": "ok", "layout": layout, "held": held_name,
                       "repeat": repeat, "add_ddl": pair.add, "before": pair.joins()}
                number += 1
                server.observations.append(row)
                row["add"] = db.ddl(pair.add)
                row["added"] = pair.joins()
                now = held or GOOD
                other = GOOD if held == SHIFTED else SHIFTED
                steps = row["steps"] = []
                if row["add"] is None:
                    for api in ("dml", "mutation"):
                        steps.append(pair.write("insert_child", api, (*INVERSE, 102)))
                        if held is None:
                            steps.append(pair.write("insert_child", api, (*SHIFTED, 102)))
                    if held is None:
                        steps += [pair.write("insert_child", "dml", (*GOOD, 101)),
                                  pair.write("delete_child", "mutation", old=(*GOOD, 101)),
                                  pair.write("insert_child", "mutation", (*GOOD, 101))]
                    steps += [pair.write("touch_parent", api) for api in ("dml", "mutation")]
                    steps += [pair.write("delete_parent", api) for api in ("dml", "mutation")]
                    steps += [pair.write("replace_child", api, (*other, 101), (*now, 101)) for api in ("dml", "mutation")]
                    steps += [pair.write("delete_child", "dml", old=(*now, 101)), pair.write("delete_parent", "mutation"),
                              pair.write("insert_parent", "dml"), pair.write("delete_parent", "dml"),
                              pair.write("insert_parent", "mutation")]
                    row["drop"] = db.ddl(pair.drop)
                row["dropped"] = pair.joins()
                row["after"] = [pair.write("insert_child", "dml", (*INVERSE, 102)),
                                pair.write("delete_child", "mutation", old=(*INVERSE, 102)),
                                pair.write("touch_parent", "dml"), pair.write("delete_parent", "mutation")]


def compact(observations):
    """One line per phase or write, led by the number of table pairs that gave exactly that line.

    Stored rows are written as key columns, a colon and the ID, with parents before the semicolon.
    """
    def stored(row):
        return "+".join(",".join(r[:-1]) + ":" + r[-1] for r in row["parent"]) + ";" + "+".join(
            ",".join(r[:-1]) + ":" + r[-1] for r in row["child"])

    def status(value):
        return "OK" if value is None or "committed" in value else value["code"]

    lines = []
    for o in observations:
        case = f"{o['layout']}-{o['held']}"
        for phase in ("before", "added", "dropped"):
            j = o[phase]
            change = {"before": "-", "added": status(o["add"]), "dropped": status(o["drop"]) if "drop" in o else "-"}[phase]
            lines.append(" ".join(("join", case, phase, "ddl=" + change, "rows=" + stored(j), "count=" + j["count"][0][0],
                                   "payload=" + "+".join(":".join(r) for r in j["payload"]),
                                   "count_scans=" + ",".join(j["count_scans"]),
                                   "payload_scans=" + ",".join(j["payload_scans"]))))
        for phase in ("steps", "after"):
            for i, s in enumerate(o[phase], 1):
                lines.append(" ".join((phase, case, str(i), s["action"], s["api"],
                                       "new=" + ",".join(map(str, s["value"] or ())), "old=" + ",".join(map(str, s["old"] or ())),
                                       status(s["outcome"]), "rows=" + stored(s))))
    return "\n".join(lines) + "\n"


def main():
    image, target = sys.argv[1:]
    need(re.fullmatch(r"us-docker\.pkg\.dev/spanner-omni/images/spanner-omni:[a-z0-9.-]+", image), "unexpected image")
    here = Path(__file__).parent
    record = {"source_sha256": {n: hashlib.sha256((here / n).read_bytes()).hexdigest() for n in ("fk.py", "probe.py")},
              "started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "host": platform.machine(),
              "cleanup": {"removed": False}}
    server = Server(image)
    record["observations"] = server.observations
    try:
        with server:
            record.update(runtime=server.runtime, binding_check=server.binding)
            run(server)
        record["cleanup"]["removed"] = True
    except Exception as exc:
        record["failure"] = f"{type(exc).__name__}: {exc}"[:2000]
        raise
    finally:
        record["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        Path(target).write_text(json.dumps(record, separators=(",", ":")) + "\n")
    text = compact(record["observations"])
    print(text, end="")
    print("COMPACT_SHA256", hashlib.sha256(text.encode()).hexdigest())
    print("RAW_SHA256", hashlib.sha256(Path(target).read_bytes()).hexdigest())
    print("COUNT", len(record["observations"]), "REMOVED", record["cleanup"]["removed"], json.dumps(record["runtime"]))


if __name__ == "__main__":
    main()
