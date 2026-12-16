"""Check tracked Markdown and OKF references offline and trace a shortest reading path."""
import argparse
from collections import deque
from dataclasses import dataclass
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Link:
    location: str
    url: str
    navigable: bool = True


class HTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if fields.get("id"):
            self.anchors.add(fields["id"])
        if tag == "a" and fields.get("name"):
            self.anchors.add(fields["name"])
        if tag == "a" and "href" in fields:
            self.links.append(Link("html", fields["href"] or ""))
        if tag == "img" and "src" in fields:
            self.links.append(Link("html", fields["src"] or "", False))


def nodes(value):
    if isinstance(value, dict):
        if "t" in value:
            yield value
        value = value.values()
    elif not isinstance(value, list):
        return
    for part in value:
        yield from nodes(part)


def resources(headers):
    # Pandoc treats YAML strings as Markdown inlines. Use the same YAML parser
    # as okf-check and start it once for all the pages, even on a large archive.
    if not headers:
        return {}
    return json.loads(subprocess.check_output(
        ["go", "-C", str(ROOT / "tools"), "run", "-mod=readonly", "./linkresources"],
        input=json.dumps(headers).encode(), env={**os.environ, "GOWORK": "off", "GOPROXY": "off"},
    ))


def parse_markdown(data):
    tree = json.loads(subprocess.check_output(
        ["pandoc", "--sandbox", "-f", "gfm+sourcepos", "-t", "json"], input=data,
    ))
    page = HTML()
    for node in nodes(tree["blocks"]):
        kind, content = node["t"], node.get("c")
        if kind == "Header":
            page.anchors.add(content[1][0])
        elif kind in ("Link", "Image"):
            pos = dict(content[0][2]).get("data-pos", "")
            match = re.search(r"(?:^|@)(\d+):", pos)
            line = match.group(1) if match else "markdown"
            page.links.append(Link(line, content[-1][0], kind == "Link"))
        elif kind in ("RawBlock", "RawInline") and content[0] == "html":
            page.feed(content[1])
    page.close()
    return page, bool(tree["meta"])


def parse_pages(documents):
    pages, headers = {}, {}
    for name, data in documents.items():
        try:
            text = data.decode("utf-8-sig")
            pages[name], has_meta = parse_markdown(data)
        except UnicodeDecodeError as exc:
            raise ValueError(f"{name}: expected UTF-8 Markdown") from exc
        except FileNotFoundError as exc:
            raise ValueError("Pandoc with the gfm+sourcepos reader is required") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"Pandoc failed on {name}") from exc
        # Honor Pandoc's distinction between front matter and thematic breaks.
        if has_meta:
            header = re.match(r"\A---[ \t]*\r?\n(.*?)^(?:---|\.\.\.)[ \t]*\r?$", text, re.M | re.S)
            if not header:
                raise ValueError(f"{name}: cannot locate YAML front matter")
            headers[name] = header[1]
    try:
        targets = resources(headers)
    except FileNotFoundError as exc:
        raise ValueError("Go is required to read YAML resources") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError("linkresources failed, see the Go or YAML diagnostic above") from exc
    for name, urls in targets.items():
        pages[name].links.extend(Link("resource", url, False) for url in urls)
    return pages


def resolve(source, target):
    uri = urlsplit(target)
    if uri.scheme or uri.netloc:
        return None
    path = unquote(uri.path)
    if path.startswith("/"):
        path = path.lstrip("/") or "."
    elif path:
        path = posixpath.join(posixpath.dirname(source), path)
    return posixpath.normpath(path or source), unquote(uri.fragment)


def reading_page(dest, pages):
    # GitHub renders the directory README when a link points at the folder.
    readme = posixpath.normpath(posixpath.join(dest, "README.md"))
    return readme if readme in pages else dest


def check(pages, files):
    # Use exact Git spelling even on a case-insensitive filesystem.
    directories = {str(p) for name in files for p in Path(name).parents}
    graph = {f: {} for f in pages}
    errors, remote = [], set()
    local = 0
    for src, page in pages.items():
        for link in page.links:
            where = f"{src}:{link.location}"
            try:
                target = resolve(src, link.url)
            except ValueError:
                errors.append(f"{where} malformed URL {link.url!r}")
                continue
            if target is None:
                remote.add(link.url)
                continue
            local += 1
            dest, fragment = target
            page_path = reading_page(dest, pages)
            if not link.url.strip():
                errors.append(f"{where} empty or invalid target")
            elif dest not in files and dest not in directories:
                errors.append(f"{where} missing path {link.url}")
            elif fragment and page_path in pages and fragment not in pages[page_path].anchors:
                errors.append(f"{where} missing heading {link.url}")
            elif link.navigable:
                # Files other than Markdown are leaves. Metadata and image embeds
                # are checked above, but neither is a clickable reading path.
                graph[src].setdefault(dest, link.location)
                if page_path != dest:
                    graph[src].setdefault(page_path, link.location)
    return graph, errors, local, remote


def walk(graph, start):
    parent = {start: None}
    todo = deque([start])
    while todo:
        current = todo.popleft()
        for dest, line in graph.get(current, {}).items():
            if dest not in parent:
                parent[dest] = (current, line)
                todo.append(dest)
    return parent


def trace(parent, end):
    lines = [end]
    while parent[end]:
        end, line = parent[end]
        lines.append(f"{end}:{line}")
    return list(reversed(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", default="README.md", help="repository-relative start page")
    parser.add_argument("--to", help="trace the shortest path to a linked file, optionally check a Markdown #heading")
    parser.add_argument("--external", action="store_true", help="list distinct external URLs without fetching")
    args = parser.parse_args()
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    files = {f for f in names if f and (ROOT / f).is_file()}
    documents = {}
    for f in sorted(files):
        if f.lower().endswith(".md"):
            if (ROOT / f).is_symlink():
                parser.error(f"refusing to parse a symlink: {f}")
            documents[f] = (ROOT / f).read_bytes()
    try:
        pages = parse_pages(documents)
    except ValueError as exc:
        parser.error(str(exc))
    args.start = posixpath.normpath(args.start)
    if args.start not in pages:
        parser.error(f"unknown start page {args.start}")
    graph, errors, local, remote = check(pages, files)
    parent = walk(graph, args.start)
    # Keep --external suitable for a line-oriented URL inventory.
    out = sys.stderr if args.external else sys.stdout
    if args.to:
        try:
            # A fragment alone identifies a heading on the selected start page.
            target = resolve(args.start if args.to.startswith("#") else "README.md", args.to)
        except ValueError:
            target = None
        if target is None:
            parser.error("--to requires a local target")
        dest, anchor = target
        if anchor:
            dest = reading_page(dest, pages)
        if dest not in parent:
            errors.append(f"no reading path to {dest} from {args.start}")
        elif anchor and (dest not in pages or anchor not in pages[dest].anchors):
            errors.append(f"missing heading {args.to}")
        else:
            print("\n -> ".join(trace(parent, dest)), file=out)
            if anchor:
                print(f"  heading #{anchor} exists", file=out)
    else:
        errors.extend(f"unreachable from {args.start}: {f}" for f in sorted(pages.keys() - parent.keys()))
    if args.external:
        for url in sorted(remote):
            print(url)
    print(f"{len(pages.keys() & parent.keys())}/{len(pages)} Markdown pages reachable from {args.start}, "
          f"{local} local references, {len(remote)} distinct external URLs (not fetched)", file=out)
    for problem in errors:
        print(problem, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
