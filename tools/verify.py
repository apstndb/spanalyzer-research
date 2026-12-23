"""Check the research register and optionally verify or restore the source tree."""
import argparse
import csv
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "1fa18f6a0215037e0ddf290f91a8abcf079382a2"
IMPORT = ROOT / "provenance/import.tsv"
LINKS = ROOT / "provenance/program-links.tsv"
REGISTER = ROOT / "knowledge/references/verification-register.md"
EVIDENCE = "knowledge/research/runtime-verification/evidence/"
# The import inventory describes one closed snapshot, even as the notes evolve.
IMPORT_SHA256 = "6cff09803240caee0df1eb18b10dfd292d25829cbeb9863bfdc975995a413b35"


def require(ok, detail):
    if not ok:
        raise SystemExit(str(detail))


def digest(b):
    return hashlib.sha256(b).hexdigest()


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def git(directory, *args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=directory)


def check_question_statuses(text):
    """Each question has one status, independent of its position or topic."""
    ids = re.findall(r"^### (Q[0-9]+)\s*$", text, re.MULTILINE)
    require(ids and len(ids) == len(set(ids)), "Expected unique question headings")
    overview = text.partition("\n## Current status\n")[2].partition("\n## ")[0]
    assigned = set()
    # Links in the prose below the status table can repeat its priorities.
    for row in overview.splitlines():
        if not row.startswith("|") or not row.split("|", 2)[1].strip():
            continue
        for label, target in re.findall(r"\[(Q[0-9]+)\b[^\]]*\]\(#([^)]+)\)", row):
            require(label in ids and label.lower() == target, f"Unexpected status link: {label} → #{target}")
            require(label not in assigned, f"Duplicate status for {label}")
            assigned.add(label)
    missing = set(ids) - assigned
    require(not missing, f"Missing question status: {sorted(missing)}")


def check_register():
    tracked = set(git(ROOT, "ls-files", "-z").decode().split("\0"))
    reports = {p for p in tracked if p.endswith(".md") and (
        p.startswith(("research/", "survey/docs/")) or
        (p.startswith("knowledge/research/") and not p.endswith("/index.md")))}
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", REGISTER.read_text(encoding="utf-8"))
    indexed = {posixpath.normpath("knowledge/references/" + unquote(p)) for p in links}
    require(not reports - indexed, f"Missing register links: {sorted(reports - indexed)}")
    require(digest(IMPORT.read_bytes()) == IMPORT_SHA256, "Original import ledger changed")
    for item in rows(IMPORT):
        if item["disposition"] != "imported":
            require(item["path"] not in tracked, f"Source-only path reintroduced: {item['path']}")
    print(f"Register covers all {len(reports)} current reports. Import ledger matches.")


def source_files(source):
    # Read the committed blobs directly. Local edits, ignored files, checkout
    # filters and archive attributes must not affect verification or recovery.
    listing = git(source, "ls-tree", "--full-tree", "-r", "-t", "-z", SOURCE).split(b"\0")
    trees = {".": git(source, "rev-parse", SOURCE + "^{tree}").decode().strip()}
    files = {}
    for entry in listing:
        if not entry:
            continue
        metadata, name = entry.decode().split("\t", 1)
        mode, kind, oid = metadata.split()
        if kind == "tree":
            trees[name] = oid
            continue
        path = PurePosixPath(name)
        require(kind == "blob" and mode in ("100644", "100755"), name)
        require(not path.is_absolute() and ".." not in path.parts and
                ".git" not in path.parts and "\\" not in name, name)
        files[name] = (mode, oid)
    # Use only object IDs reported by the fixed Git tree, never ledger-supplied paths.
    request = "".join(oid + "\n" for _, oid in files.values()).encode("ascii")
    reply = subprocess.check_output(["git", "--no-replace-objects", "cat-file", "--batch"],
                                    cwd=source, input=request)
    contents = {}
    offset = 0
    for name, (_, expected) in files.items():
        end = reply.index(b"\n", offset)
        oid, kind, length = reply[offset:end].decode().split()
        require((oid, kind) == (expected, "blob"), name)
        offset = end + 1
        contents[name] = reply[offset:offset + int(length)]
        offset += int(length)
        require(reply[offset:offset + 1] == b"\n", name)
        offset += 1
    require(offset == len(reply), "Unexpected Git batch data")
    return files, contents, trees


def checkouts(repo):
    # A linked worktree and the original checkout have different top levels.
    entries = git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0")
    for field in entries:
        if field.startswith(b"worktree "):
            path = Path(field[len(b"worktree "):].decode())
            if path.is_dir():
                yield path


def recovery_directory(target, *checkouts):
    # Resolve the parent before creating anything. A symlink into another
    # checkout must not turn historical source-only material into local changes.
    target = target.absolute()
    require(not target.is_symlink() and not target.exists(), "Choose a new directory")
    parent = target.parent.resolve(strict=True)
    require(parent == target.parent, "Use a canonical destination without linked parents")
    for checkout in checkouts:
        # Compare identities too. Two spellings can name one directory on macOS.
        inside = any(p.samefile(checkout) for p in target.parents)
        require(not inside, f"Choose a directory outside {checkout}")
    return target


def verify_source(source, restore):
    if restore is not None:
        restore = recovery_directory(restore, *checkouts(source), *checkouts(ROOT))
    files, data, trees = source_files(source)
    imported = rows(IMPORT)
    scope = sorted(p for p in data if p.startswith((
        "knowledge/research/", "research/", "survey/docs/", "tools/okf-check/legacy-research-"
    )) or p == "knowledge/references/legacy-research-migrations.md")
    require([row["path"] for row in imported] == scope, "Import path coverage changed")
    for item in imported:
        path = item["path"]
        require(digest(data[path]) == item["source_sha256"], path)
    for link in rows(LINKS):
        path = link["path"]
        actual = trees[path] if link["kind"] == "tree" else digest(data[path])
        require(actual == link["source_digest"], path)

    # The local replay checks the reduced receipts. Independently reconstruct
    # these two projections from their full pre-split inputs as well.
    queue = ROOT / EVIDENCE / "queues-20260918/baseline-columns.json"
    columns = json.loads(queue.read_bytes())
    require(len(columns) == 2, queue)
    for path, expected in columns.items():
        projection = json.dumps(json.loads(data[path])["columns"],
                                sort_keys=True, separators=(",", ":")).encode()
        require(digest(projection) == expected, path)
    base = EVIDENCE + "managed-recheck-20261011/"
    docs = json.loads((ROOT / base / "documentation.json").read_bytes())["documents"]
    for tag, dialect in (("google", "standard-sql"), ("pg", "postgresql")):
        name = base + tag + "-operators.md.txt"
        doc, = (x for x in docs if x["uri"].endswith("/" + dialect + "/operators"))
        require(digest(data[name]) == doc["body_sha256"], name)
        require(data[name].decode().lower().count("is distinct from") ==
                doc["distinctness_mentions"], name)
    print(f"Verified all {len(imported)} source files at {SOURCE}.")
    if restore is not None:
        # Never merge original files into a checkout or follow an existing destination.
        restore.mkdir(mode=0o700, exist_ok=False)
        for name, (mode, _) in files.items():
            out = restore / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as stream:
                stream.write(data[name])
            out.chmod(int(mode, 8) & 0o777)
            require(out.read_bytes() == data[name], out)
            require(out.stat().st_mode & 0o777 == int(mode, 8) & 0o777, out)
        print(f"Recovered {len(files)} original files in {restore}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="local spanalyzer Git clone with history")
    parser.add_argument("--restore", type=Path, help="new directory for the original layout")
    args = parser.parse_args()
    if args.restore is not None and args.source is None:
        parser.error("--restore requires --source")
    check_register()
    questions = ROOT / "knowledge/research/runtime-verification/optimizer-open-questions.md"
    check_question_statuses(questions.read_text(encoding="utf-8"))
    if args.source is not None:
        verify_source(args.source, args.restore)


if __name__ == "__main__":
    main()
