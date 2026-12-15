"""Print one insert batch per table, in original commit order."""

import json


def batches():
    yield "GroupsT", ["Id", "Active", "Name"], [[i, i % 2, f"n{i}"] for i in range(20)]
    yield "Entries", ["G", "K", "N", "V"], [
        [i, k, n, i] for i in range(20) for k in range(10) for n in range(2)
    ]
    yield "RangesT", ["Id", "Lo", "Hi"], [[i, i, i + 5] for i in range(100)]
    yield "Labels", ["K", "TextVal"], [[i, None if i < 2 else f"s{i}"] for i in range(20)]
    yield "Routes", ["Code", "V"], [[f"{i:04d}", i] for i in range(50)]
    yield "Jobs", ["Bucket", "N", "Code", "RankVal"], [
        [b, i, f"{i % 50:04d}", i] for b in range(3) for i in range(100)
    ]


if __name__ == "__main__":
    for name, columns, rows in batches():
        print(json.dumps(dict(table=name, columns=columns, rows=rows)))

