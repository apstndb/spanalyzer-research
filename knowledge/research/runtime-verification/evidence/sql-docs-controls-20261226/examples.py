"""Run every GoogleSQL example of the reference on a disposable Spanner Omni server and compare the printed results.

Usage: python3 -B examples.py IMAGE DOCS_DIR OUT.json [FIXTURES.json]
DOCS_DIR is the reference/standard-sql folder of the documentation snapshot. fixtures.py writes FIXTURES.json.
Copy this file two levels below the repository root before running it.
"""
import base64
import datetime as dt
import hashlib
import json
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
EVIDENCE = Path(__file__).resolve().parents[2] / (
    "knowledge/research/runtime-verification/evidence/omni-boundary-controls-20261225")
assert hashlib.sha256((EVIDENCE / "probe.py").read_bytes()).hexdigest() == (
    "2881885a40dbff9987c48190b5fc8ccab0dc9b5793a390aa3ea275a410ceab19")
sys.path.insert(0, str(EVIDENCE))
import probe  # noqa: E402


def pieces(block):
    """Split a block into statements and comments, honouring quotes. Return (statement, comments after it)."""
    out, i, start = [], 0, 0
    tokens = re.compile(r"/\*.*?(?:\*/|\Z)|--[^\n]*|#[^\n]*|[rRbB]{0,2}(?:'''.*?'''|\"\"\".*?\"\"\"|'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`[^`]*`)|;|[^'\"`;/#\-rRbB]+|.", re.S)
    text, after = "", []
    def flush():
        nonlocal text, after
        if text.strip():
            out.append([text.strip(), after])
        elif after and out:
            out[-1][1].extend(after)
        elif after:
            out.append(["", after])
        text, after = "", []
    for m in tokens.finditer(block):
        t = m[0]
        if t == ";":
            flush()
        elif t.startswith(("/*", "--", "#")):
            if not text.strip():
                (out[-1][1] if out else after).append(t)
            else:
                after.append(t)
                if t.startswith("/*") and re.match(r"/\*\s*[-+=]", t):
                    flush()
        else:
            text += t
    flush()
    return [p for p in out if p[0]]


def table(comment):
    """Parse a printed result. Return (header, rows) or None."""
    if not re.match(r"/\*\s*[-+=]", comment):
        return None
    lines = [l.strip() for l in comment.strip("/*").splitlines()]
    groups, current = [], []
    for l in lines:
        if l.startswith("|"):
            current.append([c.strip() for c in l.strip().strip("|").split("|")] if "||" not in l else [c.strip() for c in l[1:-1].split("|")])
        elif re.match(r"^[-+=*]", l) or not l:
            if current:
                groups.append(current)
                current = []
    if current:
        groups.append(current)
    if not groups:
        return None
    if len(groups) == 1 and re.fullmatch(r"-+", groups[0][1][0] if len(groups[0]) > 1 else ""):
        groups = [groups[0][:1], groups[0][2:]]
    return groups[0][0], [r for g in groups[1:] for r in g] + groups[0][1:]


def blocks(path):
    heading, inside, buf, start = "", None, [], 0
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if inside is None and re.match(r"^#+ ", line):
            heading = line.strip("# ").strip("`")
        m = re.match(r"^\s*```(\w*)", line)
        if m and inside is None:
            inside, buf, start = m[1], [], n
        elif m:
            yield heading, start, inside, "\n".join(buf)
            inside = None
        elif inside is not None:
            buf.append(line)


def show(v, t):
    """Format a returned value the way the reference prints it."""
    code = t["code"]
    if v is None:
        return "NULL"
    if code == "ARRAY":
        return "[" + ", ".join(show(x, t["arrayElementType"]) for x in v) + "]"
    if code == "STRUCT":
        return "{" + ", ".join(show(x, f["type"]) for x, f in zip(v, t["structType"].get("fields", []))) + "}"
    if code == "BOOL":
        return str(v).lower()
    if code == "BYTES":
        return "b64:" + v
    return str(v)


def plain(s):
    return re.sub(r"[\s\"'`]", "", s).lower().strip()


def same(want, got, t):
    a, b = plain(want), plain(got)
    if a == b:
        return True
    code = t["code"]
    if code == "BYTES" and got.startswith("b64:"):
        raw = base64.b64decode(got[4:])
        forms = {plain("".join(chr(c) if 32 <= c < 127 else f"\\x{c:02x}" for c in raw)), plain(raw.hex()), plain(got[4:]),
                 plain(raw.decode("utf8", "replace"))}
        return a in forms or a.removeprefix("b") in forms
    if code == "TIMESTAMP":
        try:
            w = re.sub(r"([+-]\d\d)$", r"\1:00", want.strip().replace(" America/Los_Angeles", "").replace("Z", "+00:00").replace("UTC", "+00:00").replace(" +", "+"))
            return dt.datetime.fromisoformat(w[:26] if "." not in w else w).astimezone(dt.UTC) == dt.datetime.fromisoformat(got.replace("Z", "+00:00"))
        except ValueError:
            return False
    try:
        x, y = float(a.replace("+inf", "inf")), float(b.replace("infinity", "inf"))
        return x == y or math.isnan(x) and math.isnan(y) or math.isclose(x, y, rel_tol=1e-6)
    except ValueError:
        return False


def judge(expected, got):
    header, rows = expected
    fields = got["metadata"]["rowType"].get("fields", [])
    actual = [[show(v, f["type"]) for v, f in zip(r, fields)] for r in got.get("rows", [])]
    names = [f.get("name", "") for f in fields]
    if len(header) != len(fields):
        return "columns", names, actual
    left, ordered = list(range(len(actual))), len(rows) == len(actual)
    for i, r in enumerate(rows):
        hit = next((k for k in left if len(r) == len(actual[k]) and all(same(w, g, f["type"]) for w, g, f in zip(r, actual[k], fields))), None)
        if hit is None:
            return "values", names, actual
        ordered &= hit == i
        left.remove(hit)
    if left:
        return "extra rows", names, actual
    if [plain(h) for h in header] != [plain(n) for n in names]:
        return "names", names, actual
    return "match" if ordered else "match, other order", names, actual


def collect(docs):
    items = []
    for path in sorted(docs.glob("*.md")):
        for heading, line, lang, block in blocks(path):
            if lang not in ("googlesql", "sql"):
                continue
            for k, (sql, comments) in enumerate(pieces(block)):
                if not re.match(r"(?is)\s*(@\{[^}]*\}\s*)?(SELECT|WITH|FROM|GRAPH|\()", sql):
                    kind = "ddl/dml" if re.match(r"(?i)(CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|GRANT|REVOKE)\b", sql) else "syntax"
                    items.append({"file": path.stem, "line": line, "heading": heading, "k": k, "kind": kind, "sql": sql})
                    continue
                printed = [t for t in map(table, comments) if t]
                note = " ".join(c for c in comments if not table(c))
                items.append({"file": path.stem, "line": line, "heading": heading, "k": k, "kind": "query", "sql": sql,
                              "table": printed[0] if printed else None, "note": note[:300]})
    return items


def main():
    image, docs, target, *extra = sys.argv[1:]
    items = collect(Path(docs))
    fixtures = json.loads(Path(extra[0]).read_text()) if extra else {"ddl": [], "dml": []}
    with probe.Server(image) as server:
        db = server.database("docsdb", fixtures["ddl"])
        for sql in fixtures["dml"]:
            db.dml(sql)

        def run(item):
            if item["kind"] != "query":
                return item
            try:
                got = db.query(item["sql"])
            except probe.grpc.RpcError as err:
                return {**item, "result": "error", "error": err.code().name + ": " + (err.details() or "")[:400]}
            if item["table"] is None:
                f = got["metadata"]["rowType"].get("fields", [])
                return {**item, "result": "ran", "actual": [[show(v, x["type"]) for v, x in zip(r, f)] for r in got.get("rows", [])][:8]}
            verdict, names, actual = judge(item["table"], got)
            return {**item, "result": verdict, "names": names, "actual": actual[:20]}
        with ThreadPoolExecutor(4) as pool:
            done = list(pool.map(run, items))
    Path(target).write_text(json.dumps({"image": image, "runtime": server.runtime, "items": done}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()
