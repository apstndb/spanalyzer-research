"""Additional controls for the wide limit and unordered grouped input."""
from cases import cases


def extra():
    for load in ("wide", "base"):
        for name, sql, args in cases(load):
            if name == "both-auto-auto-cut" and load == "wide":
                for size in (50, 250, 400, 2000):
                    for mode in ("default", "true", "false"):
                        opt = "" if mode == "default" else ", BATCH_MODE=" + mode.upper()
                        query = sql.replace("APPLY_JOIN}", "APPLY_JOIN" + opt + "}")
                        for run in range(1, 4):
                            yield load, f"limit-{size}-{mode}-{run}", query, dict(args, lim=size)
            if name.startswith("group-") and "-plain-" in name:
                query = sql.replace("APPLY_JOIN}", "APPLY_JOIN, BATCH_MODE=FALSE}")
                yield load, name.replace("plain", "unbatched"), query, args


def ordered():
    for load, k, sql, args in extra():
        if k.startswith("limit-") and k.endswith("-1"):
            body, limit = sql.rsplit(" LIMIT ", 1)
            yield load, k.replace("limit-", "sorted-")[:-2], (
                body + " ORDER BY o.OrderId, d.ItemCode, d.Scheme LIMIT " + limit), args
