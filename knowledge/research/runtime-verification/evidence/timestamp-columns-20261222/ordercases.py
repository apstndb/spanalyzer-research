"""Extra order, parameter and optimizer controls on the post-compaction fixture."""

from itertools import permutations


def contrasts():
    for perm in permutations("CUD"):
        names = {"C": "CreatedAt > @c", "U": "UpdatedAt > @u", "D": "DeletedAt > @p"}
        yield "".join(perm), " AND ".join(names[c] for c in perm), {}
    for label, expr in (
        ("commuted", "@p < DeletedAt AND @c < UpdatedAt"),
        ("nested", "DeletedAt IS NOT NULL AND (UpdatedAt > @c AND DeletedAt > @p)"),
        ("nested_reversed", "DeletedAt IS NOT NULL AND (DeletedAt > @p AND UpdatedAt > @c)"),
        ("same_column", "UpdatedAt > @c AND UpdatedAt > @p"),
        ("same_reversed", "UpdatedAt > @p AND UpdatedAt > @c"),
        ("ineligible", "PlainAt > @u AND CreatedAt > @p"),
        ("upper_first", "UpdatedAt <= @u AND CreatedAt > @p"),
        ("upper_last", "CreatedAt > @p AND UpdatedAt <= @u"),
        ("or", "CreatedAt > @p OR DeletedAt > @p"),
    ):
        yield label, expr, {}
    for first, second in (("c", "p"), ("p", "c")):
        yield "bind_" + first + second, "UpdatedAt > @x AND DeletedAt > @y", {"x": first, "y": second}
