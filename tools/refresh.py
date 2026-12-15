"""Regenerate the two reviewable inventories from files listed in Git's index."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = Path("knowledge/research/runtime-verification/evidence")
MANIFEST = DIRECTORY / "artifact-sha256.json"
INVENTORY = Path("tools/okf-check/publication-inventory.json")
OWNER = "https://github.com/apstndb/spanalyzer-research"


def identity(path):
    relative = path.relative_to("knowledge").with_suffix("")
    item = {"entry_id": str(relative), "path": str(path)}
    if str(relative) != "index":
        parent = relative.parent.parent if relative.name == "index" else relative.parent
        item["parent_entry_id"] = str(parent / "index")
    item["document_kind"] = "navigation" if path.name in ("index.md", "log.md") else "concept"
    return item


def save(path, contents):
    path = ROOT / path
    if path.is_symlink():
        raise SystemExit(f"Unexpected link: {path}")
    path.write_text(json.dumps(contents, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    names = subprocess.check_output(["git", "ls-files", "-z", "--", "knowledge/"], cwd=ROOT)
    entries, hashes = [], {}
    for name in sorted(n for n in names.decode().split("\0") if n):
        path = Path(name)
        file = ROOT / path
        if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(ROOT):
            raise SystemExit(f"Expected an in-tree regular file: {name}")
        if path.suffix == ".md":
            entries.append(identity(path))
        if path.is_relative_to(DIRECTORY) and path != MANIFEST:
            hashes[str(path.relative_to(DIRECTORY))] = hashlib.sha256(file.read_bytes()).hexdigest()
    if not entries or not hashes:
        raise SystemExit("Stage the research and evidence files first.")
    inventory = json.loads((ROOT / INVENTORY).read_bytes())
    if inventory["repository"] != OWNER:
        raise SystemExit("Wrong publication owner")
    # Preserve retirement records. A deleted entry still needs an explicit disposition.
    retired = {item["entry_id"] for item in inventory["retired_entries"]}
    removed = {item["entry_id"] for item in inventory["entries"]} - {
        item["entry_id"] for item in entries
    } - retired
    if removed:
        raise SystemExit(f"Missing retirement records: {sorted(removed)}")
    inventory["entries"] = entries
    save(INVENTORY, inventory)
    manifest = json.loads((ROOT / MANIFEST).read_bytes())
    if manifest["files"] != hashes:
        manifest.update(recorded_on=args.date.isoformat(), files=hashes)
        save(MANIFEST, manifest)
    print(f"{len(entries)} publication entries, {len(hashes)} evidence files")


if __name__ == "__main__":
    main()
