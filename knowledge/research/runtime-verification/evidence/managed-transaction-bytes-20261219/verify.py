"""Reconcile the retained counters and packed payloads without contacting Spanner."""

import argparse
from base64 import b64encode, b64decode
from datetime import datetime
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

if not __debug__:
    raise SystemExit("Run without -O to enable all evidence checks.")

HERE = Path(__file__).resolve().parent
DATA = json.loads(gzip.decompress((HERE / "observations.json.gz").read_bytes()))
PRIOR = json.loads((HERE.parent / "query-advice-20261214/index-replacement.json").read_bytes())
ENGINES = ("managed", "r6", "lts")
PINS = {
    "lts": "e1ee15b1b1f9e2f32ce9b9935998ce96f584ef60d3abe550d67dbc2a5eca521b",
    "r6": "74127626211574f815c09b5cda709ad20edbf9806925ece768e3b7148e821f2c",
    "amd64": "d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab",
}


def only(seq):
    item, = seq
    return item


def keyed(seq, key):
    out = {}
    for item in seq:
        assert item[key] not in out, item[key]
        out[item[key]] = item
    return out


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return sha(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def transaction(row):
    """Keep the insert/update totals separate from the unexplained remainder."""
    n = int(row["COMMIT_ATTEMPT_COUNT"])
    assert n > 0
    for field in ("COMMIT_ABORT_COUNT", "COMMIT_RETRY_COUNT", "COMMIT_FAILED_PRECONDITION_COUNT"):
        assert int(row[field]) == 0, (field, row)
    parts = {}
    for item in json.loads(row["OPERATIONS_BY_TABLE_JSON_STRING"]):
        name = item["TABLE_NAME"]
        assert name not in parts
        parts[name] = int(item["INSERT_OR_UPDATE_COUNT"]), int(item["INSERT_OR_UPDATE_BYTES"])
    if "OPERATIONS_BY_TABLE" in row:
        raw = row["OPERATIONS_BY_TABLE"]
        assert len(raw) == len(parts)
        assert {k: (int(c), int(b)) for k, c, b in raw} == parts
    return n, row["AVG_BYTES"], parts


def write_fields(counters):
    n, avg, parts = counters
    assert all(b % n == 0 for _, b in parts.values())
    per = {k: b // n for k, (_, b) in sorted(parts.items())}
    return avg, ",".join(f"{k}={v}" for k, v in per.items()), avg - sum(per.values())


def read(row, n=1, size=1):
    assert int(row["EXECUTION_COUNT"]) == n and row["AVG_ROWS"] == size
    return row["AVG_BYTES"], row["READ_TYPE"], sorted(row["READ_COLUMNS"])


def runtime(row, engine):
    assert row["platform"] == "linux/arm64"
    assert row["image"].endswith("@sha256:" + PINS[engine]) and row["id"] == "sha256:" + PINS[engine]


def compare_fixture(engine):
    raw = DATA["fixture"]
    if engine == "managed":
        m = raw[engine]
        events = m["basic"] + m["types"] + m["basic-repeat-c"]
        stats = [m["observed"]]
        replay = {v["write"] for v in m["basic-repeat-c"] if "write" in v}
        assert replay == {"szwBare2key"} | {f"szwBare{i}del" for i in range(5)}
    else:
        # The second r6.1 types pass fills only the missing transaction tags.
        src = raw["omni"]
        groups = [src[k] for k in ("46" if engine == "r6" else "35")]
        if engine == "r6":
            groups.append(src["7"])
        for run in groups:
            runtime(run[0], engine)
            assert run[-1]["closed"]
        events = groups[0] + groups[1]
        stats = [only(v for v in run if "txnStatsRows" in v) for run in groups]
        if engine == "r6":
            assert len(stats[1]["txnStatsRows"]) == 70 and len(stats[2]["txnStatsRows"]) == 5
            assert [v for v in groups[1] if "read" in v] == [v for v in groups[2] if "read" in v]
            counts = {v["write"]: v["mutations"] for v in groups[1] if "write" in v}
            assert all(v["mutations"] == counts[v["write"]] for v in groups[2] if "write" in v)

    fk = only(v["INDEX_NAME"] for e in events for v in e.get("childIndexes", [])
              if v["SPANNER_IS_MANAGED"] and v["IS_NULL_FILTERED"])
    assert any(v["INDEX_NAME"] == fk and v["COLUMN_NAME"] == "ParentId" and int(v["ORDINAL_POSITION"]) == 1
               for e in events for v in e.get("schema", []))
    commits = defaultdict(list)
    results = {}
    for item in events:
        if "write" in item:
            assert item.get("attempts", 1) == 1
            commits[item.get("tag", item["write"])].append(item)
        if "read" in item:
            results[item.get("tag", item["read"])] = item
    writes, reads = {}, {}
    for stat in stats:
        for row in stat["txnStatsRows"]:
            log = commits[row["TRANSACTION_TAG"]]
            key = only({v["write"] for v in log})
            assert key not in writes
            counters = transaction(row)
            assert counters[0] == len(log)
            writes[key] = only({v["mutations"] for v in log}), counters
    for stat in stats[:2]:
        for row in stat["readStatsRows"]:
            item = results[row["REQUEST_TAG"]]
            key = item["read"]
            n = 1 if key == "szrchfk" else 3
            assert item.get("repetitions", n) == n and key not in reads
            reads[key] = read(row, n, len(item["rows"])), [item[k] for k in ("table", "index", "cols", "rows")]
    assert set(writes) == {x[0]["write"] for x in commits.values()}
    assert set(reads) == {v["read"] for v in results.values()}
    assert reads["szrchfk"][1][1] == fk
    assert any(fk in col and col.endswith("._exists") for col in reads["szrchfk"][0][2])
    assert any(c["TABLE_NAME"] == fk and c["COLUMN_NAME"] == "_exists"
               and int(c["READ_COUNT"]) == 1 and int(c["WRITE_COUNT"]) == 3
               for stat in stats[:2] for c in stat["columnStatsRows"])
    return writes, reads, fk


def fixture(rows):
    (mw, mr, fk), (rw, rr, rk), (lw, lr, lk) = map(compare_fixture, ENGINES)
    assert fk == rk == lk
    assert len(lw) == 90 and len(lr) == 77
    assert len(mw) == 146 and mw == rw and all(mw[k] == v for k, v in lw.items())
    assert len(mr) == 155 and mr.keys() == rr.keys()
    assert len([1 for k in mr if mr[k][0][0] < rr[k][0][0]]) == 153
    for k, (count, ctr) in sorted(mw.items()):
        rows.append(["write", k, count, *write_fields(ctr), rw[k][1][1], lw[k][1][1] if k in lw else ""])
    for k, (m, projection) in sorted(mr.items()):
        o, projection2 = rr[k]
        assert (m[0], o[0]) == fixture_read_bytes(projection), k
        assert m[1:] == o[1:] and projection == projection2 and m[0] != o[0], k
        if k in lr:
            assert lr[k] == rr[k]
        rows.append(["read", k, "", "", "", "", "", "", m[0], o[0], lr[k][0][0] if k in lr else ""])
    for tag, (expected, base, idx, gap) in {
        "p1": (80, 32, 48, 0), "p2": (112, 64, 48, 0), "p3": (616, 568, 48, 0),
        "p4": (144, 64, 48, 32), "p5": (64, 64, 0, 0), "p6": (32, 32, 0, 0), "p7": (144, 64, 48, 32),
    }.items():
        _, value, parts = mw["szw" + tag][1]
        assert (value, parts["Probe"][1], parts.get("ProbeByK", (0, 0))[1], value-base-idx) == (expected, base, idx, gap)
    for k, expected in {
        "chInsert": (128, 48, 48, 32), "chShift": (176, 32, 48, 32),
        "chOut": (88, 24, 0, 0), "chDel": (80, 0, 0, 0),
    }.items():
        _, avg, ops = mw["szw" + k][1]
        assert (avg, *(ops.get(name, (0, 0))[1] for name in ("Child", "ChildByParent", fk))) == expected
    for k in ("szrchbase", "szrchuser", "szrchfk"):
        assert (mr[k][0][0], rr[k][0][0]) == (16, 23)
    assert (mr["szrarr13"][0][0], rr["szrarr13"][0][0]) == (114, 521)


def inc(x):
    if x is None or 0 <= x < 247:
        return 1
    return 5 if 247 <= x < 2**32 else 9


def edge_size(item):
    """Fit to the tested inputs only. Input IDs are defined in matrix() in probe.go.txt."""
    k = item["id"]
    if k in ("Nnil", "Snil", "Bnil", "Nempty", "Sempty", "Bempty"):
        return 0
    if k in ("Nnull", "Snull", "Bnull"):
        return 1
    if k in ("Nmixed", "Ntriple"):
        return sum(inc(int(x)) for x in item["value"])
    if k.startswith("shape"):
        return dict(F=9, G=5, T=11, I=1, U=1)[k[5]] * int(k[6:])
    if k.startswith(("nulls", "zeros")):
        return int(k[5:])
    if k.startswith("nine"):
        return 9 * inc(int(k[4:]))
    if k.startswith("i"):
        return inc(int(k[1:]))
    if k.startswith("x"):
        return 8
    widths = {"Sutf": [6], "Snul": [2], "Bbinary": [2], "Ssplit": [1, 2], "Sboth": [128, 512]}
    assert k.startswith(("S", "B")), k
    return sum(x + inc(x) for x in (widths[k] if k in widths else [int(k[1:])]))


def varint(x):
    assert 0 <= x < 2**64
    buf = bytearray()
    while x >= 128:
        buf.append((x & 127) | 128)
        x >>= 7
    buf.append(x)
    return bytes(buf)


def packed(values, zigzag):
    if not values:
        return b""
    body = b"".join(varint(((x << 1) ^ (x >> 63)) if zigzag else x % (1 << 64)) for x in values)
    return b"\x0a" + varint(len(body)) + body


def packet_inputs():
    yield []
    for x in (-1, 0, 1, 63, 64, 127, 128, 246, 247, 16384, 2**32-1, 2**32, -2**63, 2**63-1):
        yield [x]
    yield [-65, -64, -1, 0, 1, 63, 64, 127, 128, 246, 247, 255, 256, 2**31, 2**32-1, 2**32, -2**63, 2**63-1]
    for seq in (range(247), range(246, -1, -1), range(247, 513), range(-1, -257, -1), range(513)):
        yield list(seq)


def predictions():
    # Rebuild the separately saved predictions, including exact packed wire bytes.
    p = {}
    for j, values in enumerate(packet_inputs()):
        n = sum(map(inc, values))
        for col in "ZIW":
            wire = packed(values, col != "I")
            p[f"{col}{j:02d}"] = (24 + len(wire), sha(wire))
        p[f"N{j:02d}"] = (24 + n, None)
        p[f"C{j:02d}"] = (64 + 2*n, None)
    mixed = [None, 0, 246, 247, None, 2**32, -1]
    p.update(Cnil=(64, None), Cmix=(64 + 2*sum(map(inc, mixed)), None),
             Cdouble=(39 + 25 + 41, None), Cswap=(25 + 39 + 55, None), Csame=(39 + 55, None))
    for col, samples in [
        ("UTF", [[246], [247], [123, 124], [246, 247, 0, 6], [128, 128]]),
        ("BIN", [[246], [247], [246, None, 0, 248]]),
    ]:
        for j, vals in enumerate(samples):
            p[f"{col}{j}"] = (24 + sum((v or 0) + inc(v) for v in vals), None)
    frozen = json.dumps(p, sort_keys=True, indent=2).encode() + b"\n"
    assert sha(frozen) == "afd37f876e62b58e09c916fa2676c6827baf86807d80e48cc77e2eabd76a698c"
    return p


def check_packets(packets, omni):
    pred = predictions()
    assert packets.keys() == pred.keys() and len(pred) == 118
    for k, (item, txn, _) in packets.items():
        assert (txn[1], item.get("wire_sha256")) == pred[k], k
    for j, values in enumerate(packet_inputs()):
        estimate = estimate_array(json.dumps(values))
        assert estimate["estimated_managed_read_N"] == packets[f"N{j:02d}"][2][0][0]
        assert estimate["estimated_omni_read_N"] == omni[f"N{j:02d}"][2][0][0]
        for col, key in [("N", "Packet_N"), ("C", "Copies_N_including_index"),
                         ("I", "Packet_I"), ("Z", "Packet_Z")]:
            assert packets[f"{col}{j:02d}"][1][1] == estimate["estimated_" + key]
        for col in ("N", "C"):
            assert packets[f"{col}{j:02d}"][0]["value_sha256"] == fingerprint(list(map(str, values)))
        for col in ("Z", "I", "W"):
            item = packets[f"{col}{j:02d}"][0]
            wire = packed(values, col != "I")
            assert len(wire) == item["wire_bytes"]
            assert fingerprint(b64encode(wire).decode()) == item["value_sha256"]
    assert packets["Cdouble"][1][2] == {"Copies": (2, 64), "CopiesK": (1, 41)}
    assert packets["Cswap"][1][2] == {"Copies": (2, 64), "CopiesK": (1, 55)}


def collect(engine, arm):
    src = DATA[engine][arm]
    if engine != "managed":
        runtime(src[0], engine)
        assert src[-1]["closed"]
    stats = only(r for r in src if "tx" in r)
    tx, rd = keyed(stats["tx"], "TRANSACTION_TAG"), keyed(stats["rd"], "REQUEST_TAG")
    by_id = {}
    for v in src:
        if "tag" not in v:
            continue
        assert v["attempts"] == 1
        ctr = transaction(tx.pop(v["tag"]))
        assert ctr[0] == 1 and write_fields(ctr)[-1] == 0
        if arm == "key":
            assert v["index_read"] == "OK"
            suffix = v["tag"][2:]
            a, b = (read(rd.pop("kr" + path + suffix)) for path in ("b", "i"))
            assert a[0] == b[0]
            key, readings = v["tag"], [a, b]
        else:
            key, readings = v["id"], [read(rd.pop(v["read"]))]
            assert v["tag"][2:] == v["read"][2:]
        assert key not in by_id
        by_id[key] = v, ctr, readings
    assert not tx and not rd
    return by_id


def check_excluded_rounds(managed):
    """Pair each aborted edge run with its clean replacement by logical case."""
    omitted = keyed(DATA["omit_rounds"], "TRANSACTION_TAG")
    expected = {"ewdi300": ("i300", "ewei300", 2, 1),
                "ewfi10001": ("i10001", "ewgi10001", 1, 0)}
    assert omitted.keys() == expected.keys()
    accepted = {item["tag"] for item, _, _ in managed.values()}
    assert accepted.isdisjoint(omitted)
    for tag, (key, replacement, aborts, retries) in expected.items():
        row = omitted[tag]
        assert int(row["COMMIT_ABORT_COUNT"]) == aborts
        assert int(row["COMMIT_RETRY_COUNT"]) == retries
        assert managed[key][0]["tag"] == replacement


def extra(rows):
    for arm, expected in [("edge", 395), ("packet", 118), ("key", 12)]:
        m, o, lts = [collect(engine, arm) for engine in ENGINES]
        assert m.keys() == o.keys() == lts.keys() and len(m) == expected
        check_extra_reads(arm, m, o)
        matches = []
        for k, (item, value, reads) in sorted(m.items()):
            assert value == o[k][1] == lts[k][1]
            for f in ("col", "table", "index", "mutations", "value_sha256", "logical", "stored", "wire_sha256"):
                assert item.get(f) == o[k][0].get(f) == lts[k][0].get(f), (k, f)
            assert o[k][2] == lts[k][2]
            assert [v[1:] for v in reads] == [v[1:] for v in o[k][2]]
            if reads[0][0] == o[k][2][0][0]:
                matches.append(k)
            if arm == "edge":
                assert item["mutations"] == 2 and value[1] == 24 + edge_size(item), k
            rows.append([arm, k, item["mutations"], *write_fields(value), o[k][1][1], lts[k][1][1],
                         reads[0][0], o[k][2][0][0], lts[k][2][0][0]])
        if arm == "packet":
            check_packets(m, o)
        if arm == "edge":
            check_excluded_rounds(m)
            assert sum(k.startswith("i") for k in m) == 173 and sorted(matches) == ["i-64", "i-65"]
            rep = DATA["replication"]
            assert rep["platform"] == "linux/amd64" and rep["image"].endswith(PINS["amd64"])
            assert len({v[0] for v in rep["rows"]}) == len(rep["rows"]) == 100
            for key, col, digest, tag, avg, count, attempts, aborts, writes in rep["rows"]:
                item, value, _ = m[key]
                assert (col, digest) == (item["col"], item["value_sha256"])
                assert (avg, count, attempts, aborts, writes) == (value[1], 2, 1, 0, value[1])
            assert all(v["tag"][2] not in ("d", "f") for v, _, _ in m.values())
        if arm == "key":
            assert all(group["kw01"][0]["extra_pk_part"] == "FailedPrecondition" for group in (m, o, lts))
            assert [v[1][1] for _, v in sorted(m.items())] == [
                50, 50, 16416, 16416, 60, 70, 70, 16420, 16430, 16430, 16444, 49212]


def check_limits():
    def checks(engine):
        return [e["keyCheck"] for e in DATA[engine]["edge"] if "keyCheck" in e]
    actual = checks("managed")
    assert checks("r6") == checks("lts") == actual and len(actual) == 30
    assert Counter(r["code"] for r in actual) == {"OK": 17, "InvalidArgument": 12, "FailedPrecondition": 1}
    for v in actual:
        n = v["logical"]
        if v["event"] == "backfill":
            assert v["index_rows"] == int(n == 8192)
            if n == 8192:
                assert v["state"] == "READ_WRITE" and v["code"] == "OK"
            else:
                assert n == 8193 and v["code"] == "FailedPrecondition"
        elif n <= 8192 or v["table"] == "BackfillKey":
            assert v["code"] == "OK" and int(v["row_bytes"]) == n
            assert int(v["payload_bytes"]) == v["stored"]
        else:
            assert v["code"] == "InvalidArgument"
            if v["event"] == "update":
                assert int(v["row_bytes"]) == 8192 and int(v["payload_bytes"]) == 0
            else:
                assert "row_bytes" not in v
        if v["code"] != "OK":
            assert int(v["reported"]) == n and int(v["maximum"]) == 8192


def frame(n):
    """A one-byte tag and a length prefix. This is a size model only."""
    return 1 + len(varint(n)) + n


def envelope(n):
    return frame(6 + frame(frame(n)))


def omni_field(value):
    # ListValue.values is a sequence of length-delimited Value messages.
    if value is None or type(value) is bool:
        size = 2
    elif type(value) in (float, int):
        size = 9
    elif type(value) is list:
        size = frame(sum(map(omni_field, value)))
    else:
        size = frame(len(value.encode()))
    return frame(size)


def managed_field(table, key, value):
    if value is None:
        return 0
    if key == "Nums":
        return frame(sum(inc(None if x is None else int(x)) for x in value))
    if key == "Txt":
        return frame(sum(1 if x is None else len(x.encode()) + inc(len(x.encode())) for x in value))
    if key in ("Id", "ParentId", "K", "N", "X") and table != "VarKeys":
        return 1 + len(varint(int(value) % (1 << 64)))
    if key == "Flag":
        return 2
    if key == "Ts":
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        nanos = 1 + len(varint(dt.microsecond * 1000)) if dt.microsecond else 0
        return frame(1 + len(varint(int(dt.timestamp()))) + nanos)
    if key == "F":
        return 9
    if key == "B":
        return frame(len(b64decode(value)))
    return frame(len(value.encode()))


def fixture_read_bytes(projection):
    table, _, cols, rows = projection
    m = sum(frame(sum(managed_field(table, c, row[c]) for c in cols)) for row in rows)
    o = sum(sum(omni_field(row[c]) for c in cols) for row in rows)
    return frame(6 + frame(m)), envelope(o)


def edge_read_value(k, item):
    # The probe keeps only the digest when the JSON return value exceeds 89 bytes.
    if "value" in item:
        return item["value"]
    if k.startswith("zeros"):
        return ["0"] * int(k[5:])
    if k.startswith("nulls"):
        return [None] * int(k[5:])
    if k.startswith("nine"):
        return [k[4:]] * 9
    if k.startswith("shape"):
        count = int(k[6:])
        if k[5] == "U":
            return [i % 2 == 0 for i in range(count)]
        return [{"F": 1.5, "G": 1.5, "I": "0", "T": "2023-11-14T22:13:20.000123Z"}[k[5]]] * count
    if k == "Sboth":
        return ["x"*128, "x"*512]
    if k.startswith("S"):
        return ["x"*int(k[1:])]
    if k.startswith("B"):
        return [b64encode(b"x"*int(k[1:])).decode()]
    raise AssertionError(k)


def packet_values():
    for j, values in enumerate(packet_inputs()):
        for col in "CN":
            yield f"{col}{j:02d}", list(map(str, values)), sum(map(inc, values))
        for col in "ZIW":
            wire = packed(values, col != "I")
            yield f"{col}{j:02d}", b64encode(wire).decode(), len(wire)
    yield "Cnil", None, 0
    for k, a in [("Cmix", [None, 0, 246, 247, None, 2**32, -1]), ("Cdouble", [1]),
                 ("Cswap", [-1, 247, 0]), ("Csame", [-1, 247, 0])]:
        yield k, [str(x) if x is not None else None for x in a], sum(map(inc, a))
    for j, values in enumerate([["猫"*82], ["猫"*82 + "x"], ["a"*123, "b"*124],
                                ["x"*246, "y"*247, "", "猫猫"], ["a"*128, "b"*128]]):
        yield f"UTF{j}", values, sum(len(x.encode()) + inc(len(x.encode())) for x in values)
    for j, values in enumerate([[bytes(246)], [bytes(247)], [bytes([255, 0])*123, None, b"", bytes([0, 255])*124]]):
        out = [b64encode(x).decode() if x is not None else None for x in values]
        yield f"BIN{j}", out, sum(1 if x is None else len(x) + inc(len(x)) for x in values)


def key_projection(i):
    def b(n):
        return b64encode(b"b"*n).decode()

    row = {"Id": str(i+100)}
    if i <= 4:
        r = 1 if i <= 2 else 8184
        managed = frame(r)
        row["K"] = b(r)
    elif i <= 10:
        spare = 4 if i <= 7 else 8184
        n = (i-5) % 3 - 1
        size = spare - (2 if n < 0 else 1+n)
        row.update(K=None if n < 0 else b(n), L=b(size))
        managed = (0 if n < 0 else frame(n)) + frame(size)
    else:
        n = 0 if i == 11 else 16384
        row.update(A=chr(65537+i-11)*1024, B=chr(65537)*1021+"xy", Payload=b(n))
        managed = frame(4096) + frame(4086) + frame(n)
    return fingerprint(dict(sorted(row.items()))), envelope(managed+2), envelope(sum(map(omni_field, row.values())))


def check_extra_reads(arm, m, o):
    # Compare against the actual selected values, including the final value of two updates.
    if arm == "packet":
        inputs = list(packet_values())
    elif arm == "edge":
        inputs = [(k, edge_read_value(k, item), edge_size(item)) for k, (item, _, _) in m.items()]
    else:
        assert arm == "key"
        for i in range(1, 13):
            k = f"kw{i:02d}"
            digest, a, b = key_projection(i)
            assert m[k][0]["value_sha256"] == digest
            for path in (0, 1):
                assert (m[k][2][path][0], o[k][2][path][0]) == (a, b)
        return
    assert len(inputs) == len(m) == len({k for k, _, _ in inputs})
    for k, value, n in inputs:
        item = m[k][0]
        assert fingerprint(value) == item["value_sha256"], k
        size = 0 if value is None else frame(n)
        if item["col"] == "X":
            size = managed_field("Edge", "X", value)
        assert m[k][2][0][0] == envelope(size), k
        assert o[k][2][0][0] == envelope(omni_field(value)), k


def boundary_inputs():
    for start in (101, 16355):
        for n in range(start, start+32):
            yield f"brs{n}", [{"S": ["x"*n]}]
    for start in (17, 3268):
        for n in range(start, start+12):
            yield f"brn{n}", [{"N": ["0"]*n}]
    yield "brmixed", [{"N": [str(v) for v in [-1, 1, 63, 64, 127, 128, 246, 247, 2**32]]}]
    yield "brnull", [{"N": [None]}]
    for n in (1, 2, 3, 5, 12, 24):
        yield f"brm{n}", [{"Id": str(i), "S": ["x"*(i+100)]} for i in range(1, n+1)]


def check_framing():
    predicted = {}
    for tag, rows in boundary_inputs():
        sizes = [sum(map(omni_field, row.values())) for row in rows]
        n = sum(sizes)
        predicted[tag] = sizes, envelope(n), 6 + frame(frame(frame(n))), fingerprint(rows)
    frozen = json.dumps(predicted, sort_keys=True, indent=2).encode() + b"\n"
    assert sha(frozen) == "46242d5b848051956171b1ed1a0c81c242a7a7191d644714bed14025fc16ec7d"
    assert len(predicted) == 96
    for engine in ("r6", "lts"):
        src = DATA[engine]["framing"]
        runtime(src[0], engine)
        assert src[-1]["closed"]
        outcomes = keyed([r for r in src if "tag" in r], "tag")
        stats = keyed(only(r["rd"] for r in src if "rd" in r), "REQUEST_TAG")
        assert outcomes.keys() == stats.keys() == predicted.keys()
        wrong = 0
        for tag, (sizes, expected, alternative, digest) in predicted.items():
            assert outcomes[tag]["list_bytes"] == sizes and outcomes[tag]["values_sha256"] == digest
            actual, kind, _ = read(stats[tag], size=len(sizes))
            assert kind == "READ" and actual == expected
            if actual != alternative:
                assert actual == alternative+1
                wrong += 1
        assert wrong == 14


def three_commits(intervals):
    """Collapse minute boundaries only when all three clean attempts are present."""
    assert sum(n for n, _, _ in intervals) == 3
    numerator = sum(n * avg for n, avg, _ in intervals)
    totals = defaultdict(int)
    counts = defaultdict(int)
    for _, _, by_table in intervals:
        for table, (count, size) in by_table.items():
            counts[table] += count
            totals[table] += size
    assert numerator % 3 == 0 and all(v % 3 == 0 for v in totals.values())
    return numerator // 3, dict(counts), dict(totals)


def replacement(rows):
    stages = ["old", "overlap", "replacement", "order-both", "order-only"]
    order = ["v", "k", "kv", "same", "ins", "del"]
    assert [s.lower() for s in PRIOR["operation_order"]] == ["v", "k", "kv", "samev", "insert", "delete"]
    assert PRIOR["image_id"] == "sha256:" + PINS["r6"]
    observed = DATA["index"]
    repeat = observed["r6"]
    runtime(repeat[0], "r6")
    assert repeat[-1]["closed"] and len(observed["steps"]) == 5
    intervals = defaultdict(list)
    replay = defaultdict(list)
    for s in observed["stats"]:
        intervals[s["TRANSACTION_TAG"]].append(transaction(s))
    events_r6 = []
    for e in repeat:
        if "TRANSACTION_TAG" in e:
            replay[e["TRANSACTION_TAG"]].append(transaction(e))
        elif "indexes" in e:
            assert e["stage"] == len(events_r6)
            events_r6.append([e])
        elif "tag" in e or "restored" in e:
            events_r6[-1].append(e)
    assert len(events_r6) == 5
    old = PRIOR["tagged_mutations"]["observations"]
    coverage = Counter()
    for i, stage in enumerate(stages):
        keys = [["Old"], ["Asc", "Old"], ["Asc"], ["Asc", "Desc"], ["Desc"]][i]
        logs = []
        for events in (observed["steps"][i], events_r6[i]):
            assert events[0]["indexes"] == [t + k for t in ("CostI", "CostS") for k in keys]
            assert sum(e.get("restored", False) for e in events) == 6
            log = defaultdict(list)
            for e in events:
                if "tag" in e:
                    log[e["tag"]].append(e["count"])
            logs.append(log)
        for prefix, ref in [("qadv14s", "single_use"), ("qread14s", "with_point_read")]:
            for j, width in enumerate((0, 8, 512)):
                for z, op in enumerate(order):
                    tag = f"{prefix}{i}w{width}x{op}"
                    count = PRIOR["by_stage"][stage]["mutation_api"][z]
                    assert all(log.pop(tag) == [count] * 3 for log in logs)
                    result = three_commits(intervals.pop(tag))
                    measured, _, totals = result
                    previous = old[ref]["avg_bytes"][stage][j][z]
                    missing = ref == "single_use" and (op == "ins" or (i == 0 and op in ("v", "same")))
                    assert (previous is None) == missing and (tag not in replay) == missing
                    fresh = ""
                    if not missing:
                        other = three_commits(replay.pop(tag))
                        assert other == result and previous == measured
                        fresh = other[0]
                        coverage[ref] += 1
                    assert measured == old["with_point_read"]["avg_bytes"][stage][j][z]
                    parts = ",".join(f"{t}={v//3}" for t, v in sorted(totals.items()))
                    rows.append(["index", tag, count, measured, parts, measured - sum(totals.values())//3,
                                 fresh, "", "", "", "", "" if previous is None else previous])
        assert not any(logs)
    assert not intervals and not replay and coverage == {"single_use": 69, "with_point_read": 90}


def estimate_array(text):
    """Apply only the one-column INT64-PK fixture model, without a live connection."""
    try:
        items = json.loads(text)
    except json.JSONDecodeError as e:
        raise SystemExit(f"Invalid JSON: {e}") from e
    if not isinstance(items, list) or any(
        x is not None and (type(x) is not int or not -(2**63) <= x < 2**63)
        for x in items
    ):
        raise SystemExit("Supply an array of signed 64-bit integers or null elements.")
    delta = sum(map(inc, items))
    result = {
        "elements": len(items),
        "element_bytes": delta,
        "estimated_managed_read_N": envelope(frame(delta)),
        "estimated_omni_read_N": envelope(omni_field([str(x) if x is not None else None for x in items])),
        "estimated_Packet_N": 24 + delta,
        "estimated_Copies_N_including_index": 64 + 2*delta,
    }
    if None not in items:
        result["estimated_Packet_Z"] = 24 + len(packed(items, True))
        result["estimated_Packet_I"] = 24 + len(packed(items, False))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--array", help="Estimate this JSON integer array in the Packet and Copies fixtures.")
    mode.add_argument("--tsv", action="store_true", help="Emit the regenerated comparison to stdout.")
    args = parser.parse_args()
    if args.array is not None:
        print(json.dumps(estimate_array(args.array), indent=2))
        return
    state = DATA["managed_lifecycle"]
    assert state["created"] < state["removed"] and state["post_drop"] == "NOT_FOUND"
    assert state["original_inventory_restored"]
    rows = []
    fixture(rows)
    extra(rows)
    check_limits()
    check_framing()
    replacement(rows)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    fields = "group case mutations managed_write insert_update_per_commit remainder r6_write lts_write managed_read r6_read lts_read r6_20261214_write".split()
    writer.writerow(fields)
    for row in rows:
        assert len(row) <= len(fields)
        cells = row + [""] * (len(fields) - len(row))
        writer.writerow(["-" if value == "" else value for value in cells])
    if args.tsv:
        sys.stdout.write(buf.getvalue())
        return
    assert buf.getvalue().encode() == (HERE / "comparisons.tsv").read_bytes()
    print(f"{len(rows)} comparisons, 30 key checks and 100 independent LTS replays verified.")
    print("Read models matched 692 paired tags plus 96 further checks per Omni build.")


if __name__ == "__main__":
    main()

