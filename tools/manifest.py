"""Build a local OKF publication manifest and check the repository boundary."""
import json
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
OWNER = "https://github.com/apstndb/spanalyzer-research"


def main():
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp).absolute() / "publication.json"
        subprocess.run(["go", "-C", "tools", "tool", "okf-check", "--repo-root", "..",
                        "--repository", "spanalyzer-research", "--gate", "publication",
                        "--publication-require-clean", "--publication-manifest", str(output)],
                       cwd=ROOT, check=True)
        manifest = json.loads(output.read_bytes())
    if (manifest["repository"], manifest["source_commit"], manifest["source_state"]) != (
            OWNER, head, "committed-tree"):
        raise SystemExit("Wrong source identity")
    prefixes = tuple(f"{OWNER}/{kind}/{head}/" for kind in ("blob", "tree"))
    pinned = 0
    for document in manifest["documents"]:
        if document["source_url"] != prefixes[0] + document["path"]:
            raise SystemExit(f"Wrong publication path for {document['path']}")
        for reference in document.get("links", []) + document.get("resources", []):
            original = reference["original"]
            published = reference["published"]
            uri = urlsplit(original.strip("<> "))
            if uri.scheme or uri.netloc:
                if published != original:
                    raise SystemExit(f"External source changed: {original}")
            elif not published.startswith(prefixes):
                raise SystemExit(f"Unpinned reference in {document['path']}: {original}")
            else:
                pinned += 1
    print(f"Verified {manifest['document_count']} documents and {pinned} local references at {head}.")


if __name__ == "__main__":
    main()
