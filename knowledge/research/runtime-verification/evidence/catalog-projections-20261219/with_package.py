"""Materialize the two measured Go programs with a required statistics package."""
import argparse
from pathlib import Path


def pinned(src):
    # Keep the captured first-pass programs byte-for-byte reproducible.
    assert src.count("spanner.QueryOptions{Mode: &m}") in (1, 2)
    assert src.count("opts.Options = &pb.ExecuteSqlRequest_QueryOptions{OptimizerVersion: version}") == 1
    assert src.count('emit(record{"start":') + src.count('emit(record{"engine":') == 1
    src = src.replace("func main() {", '''var stats = os.Getenv("CATALOG_STATS_PACKAGE")

func main() {
	if stats == "" {
		panic("set CATALOG_STATS_PACKAGE to a package on the test database")
	}''')
    src = src.replace("spanner.QueryOptions{Mode: &m}",
                      "spanner.QueryOptions{Mode: &m, Options: &pb.ExecuteSqlRequest_QueryOptions{OptimizerStatisticsPackage: stats}}")
    src = src.replace("opts.Options = &pb.ExecuteSqlRequest_QueryOptions{OptimizerVersion: version}",
                      "opts.Options.OptimizerVersion = version")
    return src.replace('"engine": "managed",', '"engine": "managed", "requestedPackage": stats,')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="a new directory for the pinned run")
    out = parser.parse_args().out
    out.mkdir()
    for name in ("managed.go", "cross.go"):
        source = Path(__file__).with_name(name + ".txt").read_text()
        (out / name).write_text(pinned(source))
