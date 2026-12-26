"""Evaluate the special-value tables of the mathematical functions and the return-type tables, as literals and as parameters."""
import json, math, re, sys
from pathlib import Path
sys.dont_write_bytecode = True
from examples import probe
IMAGE, REF, OUT = sys.argv[1:]
def typed(params):  # the frozen helper sends every value as a string, which FLOAT64 rejects
    return {"params": {k: v if isinstance(v, float) else str(v) for k, (_, v) in params.items()}, "param_types": {k: {"code": t} for k, (t, _) in params.items()}}
probe.typed = typed
big = "1.7976931348623157e308"
SAMPLES = {"any value including nan": ["2.5", "nan", "inf"], "any value": ["2.5", "0.5"], "finite value": ["2.5", "-2.5", "0.0"], "positive finite value": ["2.5"],
           "negative finite value": ["-2.5"], "finite value < 0": ["-2.5"], "non-integer": ["0.5", "1.5"], "x < -1": ["-1.5"], "x > 1": ["1.5"], "x < 1": ["0.5", "-3.0"],
           "x <= 0": ["0.0", "-1.0"], "y <= 0": ["0.0", "-1.0"], "0.0 < y < 1.0": ["0.5"], "y > 1.0": ["2.0"], "abs(x) < 1": ["0.5", "-0.5"], "abs(x) > 1": ["2.0", "-2.0"],
           "y < 0": ["-2.0", "-3.0"], "y > 0": ["2.0", "3.0", "2.5"], "non- null value": ["1.0"]}
VALUES = {"π": math.pi, "-π": -math.pi, "π/2": math.pi/2, "-π/2": -math.pi/2, "¾π": .75*math.pi, "-¾π": -.75*math.pi, "π/4": math.pi/4, "-π/4": -math.pi/4}
clean = lambda s: re.sub(r"\s+", " ", s.replace("`", "").replace("\\", "")).strip()
def number(s):
    s = clean(s).lower().replace("+inf", "inf")
    try: float(s); return [s]
    except ValueError: return SAMPLES.get(s)
def lit(s): return f"CAST('{s}' AS FLOAT64)" if s in ("inf", "-inf", "nan") else s if "." in s or "e" in s else s
def close(a, b): return math.isnan(a) and math.isnan(b) or a == b or math.isclose(a, b, rel_tol=1e-9)
def main():
    text = Path(REF, "mathematical_functions.md").read_text(); out, skipped = [], []
    with probe.Server(IMAGE) as server:
        db = server.database("tablesdb", ["CREATE TABLE T (Id INT64) PRIMARY KEY (Id)"])
        def ask(sql, **p):
            try:
                g = db.query(sql, **p); v = g["rows"][0][0]; return v, g["metadata"]["rowType"]["fields"][0]["type"]["code"]
            except probe.grpc.RpcError as e: return "ERROR " + e.code().name + " " + (e.details() or "").split("\n")[0][:110], None
        for block in re.findall(r"(?:^\|.*\n)+", text, re.M):
            rows = [[clean(c) for c in l.strip()[1:-1].split("|")] for l in block.splitlines()]
            head = rows[0]; m = re.fullmatch(r"(\w+)\((X(?:, Y)?)\)", head[-1])
            if not m: continue
            for r in rows[2:]:
                args = [number(c) for c in r[:-1]]
                if None in args: skipped.append((head[-1], r)); continue
                want = r[-1]
                for x in args[0]:
                    for y in (args[1] if len(args) > 1 else [None]):
                        vals = [v for v in (x, y) if v is not None]
                        typed = [("INT64" if re.fullmatch(r"[+-]?\d+", v) else "FLOAT64", {"inf": "Infinity", "-inf": "-Infinity", "nan": "NaN"}.get(v, v if re.fullmatch(r"[+-]?\d+", v) else float(v))) for v in vals]
                        got = {"literal": ask(f"SELECT {m[1]}({', '.join(map(lit, vals))})")[0],
                               "param": ask(f"SELECT {m[1]}({', '.join('@p%d' % i for i in range(len(vals)))})", **{f"p{i}": t for i, t in enumerate(typed)})[0]}
                        def ok(v):
                            v = str(v)
                            if want == "Error" or v.startswith("ERROR"): return want == "Error" and v.startswith("ERROR")
                            w = want
                            if "odd integer" in w: w = "-inf" if y == "3.0" else "inf"
                            if w in ("TRUE", "FALSE"): return v == w.capitalize()
                            if w == "NULL": return v == "None"
                            try: return close(VALUES.get(w, None) if w in VALUES else float(w), float(v))
                            except (ValueError, TypeError): return None
                        out.append({"f": m[1], "args": vals, "doc": want, "line": r, **got, "ok": [ok(got["literal"]), ok(got["param"])]})
        # Return types. The heading before each INPUT table names the function.
        types, one = [], {"INT64": "CAST(1 AS INT64)", "NUMERIC": "CAST(1 AS NUMERIC)", "FLOAT32": "CAST(1 AS FLOAT32)", "FLOAT64": "CAST(1 AS FLOAT64)"}
        for part in re.split(r"(?m)^## ", text)[1:]:
            fn = part.split("\n")[0].strip("` ")
            for block in re.findall(r"(?:^\| INPUT.*\n)(?:^\|.*\n)+", part, re.M):
                rows = [[clean(c) for c in l.strip()[1:-1].split("|")] for l in block.splitlines()]
                for r in rows[2:]:
                    for col, want in zip(rows[0][1:], r[1:]):
                        a = [one[col]] if r[0] == "OUTPUT" else [one.get(r[0], "?"), one[col]]
                        if fn == "LOG": a = [x.replace("(1", "(2") for x in a]
                        value, t = ask(f"SELECT {fn}({', '.join(a)})"); types.append({"f": fn, "in": [r[0], col], "doc": want, "got": t or value, "ok": t == want or (want in ("ERROR", "Error") and t is None)})
    Path(OUT).write_text(json.dumps({"values": out, "types": types, "skipped": skipped}, ensure_ascii=False))
    print("values", len(out), "types", len(types), "skipped", skipped)
    for x in out:
        if x["ok"] != [True, True]: print("VALUE", x["f"], x["args"], "doc", x["doc"], "| literal", x["literal"], "| param", x["param"], x["ok"])
    for x in types:
        if not x["ok"]: print("TYPE", x)
main()
