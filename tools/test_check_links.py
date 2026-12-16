"""Offline regression cases for the optional link walk."""
import unittest

from check_links import check, parse_pages, reading_page, resolve, trace, walk


def parse(data):
    return parse_pages({"README.md": data})["README.md"]


class LinksTest(unittest.TestCase):
    def setUp(self):
        self.pages = {
            "README.md": parse(b"""---
sources:
  - resource: papers/a%20b.md#repeat-1
  - resource: data.csv
---
[paper][ref] and [remote](https://example.org/path#hash)

[ref]: papers/a%20b.md?plain=1#rowdatablock-and-a

`[fake](not-here.md)`

```md
[example](not-here.md)
```
"""),
            "papers/a b.md": parse(b"""## Row/DataBlock and `A`

## Repeat

## Repeat

[back](../README.md) [local](#repeat) ![plot](../asset.png)
<a id="custom"></a><a href="#custom">label</a>
"""),
        }
        self.files = set(self.pages) | {"data.csv", "asset.png"}

    def test_reference_links_cycles_and_duplicate_headings(self):
        graph, errors, count, remote = check(self.pages, self.files)
        self.assertEqual(errors, [])
        self.assertEqual(count, 7)
        self.assertEqual(remote, {"https://example.org/path#hash"})
        self.assertEqual(trace(walk(graph, "README.md"), "papers/a b.md"),
                         ["README.md:6", "papers/a b.md"])

    def test_missing_paths_anchors_and_resources(self):
        self.pages["README.md"] = parse(b"""---
sources:
  - resource: papers/a%20b.md#gone
  - resource: absent.csv
---
[case](papers/A%20b.md) [escape](../README.md) [old](papers/a%20b.md#stale)
""")
        _, errors, _, _ = check(self.pages, self.files)
        self.assertEqual(len(errors), 5)
        self.assertIn("README.md:6 missing heading papers/a%20b.md#stale", errors)
        self.assertIn("README.md:resource missing path absent.csv", errors)

    def test_invalid_resources_do_not_hide_other_broken_links(self):
        self.pages["README.md"] = parse(b"""---
sources:
  - resource: true
  - resource: [data.csv]
  - resource: {url: data.csv}
---
[other](gone.md)
""")
        _, errors, _, _ = check(self.pages, self.files)
        self.assertEqual(errors.count("README.md:resource empty or invalid target"), 3)
        self.assertIn("README.md:7 missing path gone.md", errors)

    def test_paired_thematic_breaks_are_not_yaml(self):
        page = parse(b"---\nA paragraph about a resource.\n\n[link](data.csv)\n\n---\n")
        self.assertEqual([link.url for link in page.links], ["data.csv"])

    def test_invalid_encoding_names_the_page(self):
        with self.assertRaisesRegex(ValueError, "bad.md: expected UTF-8"):
            parse_pages({"bad.md": b"---\nresource: \xff\n---\n"})

    def test_yaml_paths_keep_markdown_characters(self):
        self.pages["README.md"] = parse(b"""---
sources:
  - resource: _x_/a_b.csv
  - resource: 'dir/*bold*.csv'
  - resource: 'docs/[section](old).md'
  - resource: 'https://example.org/_x_/a_b.csv'
---
# Read
""")
        self.files.update({"_x_/a_b.csv", "dir/*bold*.csv", "docs/[section](old).md"})
        _, errors, local, remote = check({"README.md": self.pages["README.md"]}, self.files)
        self.assertEqual(errors, [])
        self.assertEqual(local, 3)
        self.assertEqual(remote, {"https://example.org/_x_/a_b.csv"})

    def test_directory_readme_and_normalized_target(self):
        self.pages["README.md"] = parse(b"[open](./papers/#intro)")
        self.pages["papers/README.md"] = parse(b"## Intro")
        self.files.add("papers/README.md")
        graph, errors, _, _ = check(self.pages, self.files)
        self.assertEqual(errors, [])
        self.assertIn("papers/README.md", walk(graph, "README.md"))
        self.assertEqual(reading_page("papers", self.pages), "papers/README.md")
        self.assertEqual(reading_page(".", self.pages), "README.md")
        self.assertEqual(reading_page("data.csv", self.pages), "data.csv")
        self.assertEqual(resolve("README.md", "./papers/a%20b.md#r%65peat"), ("papers/a b.md", "repeat"))
        self.pages["README.md"] = parse(b"[missing](papers/#gone)")
        self.assertEqual(check(self.pages, self.files)[1], ["README.md:1 missing heading papers/#gone"])

    def test_html_and_invalid_url(self):
        self.pages["README.md"] = parse(b"""<a href="papers/a%20b.md#custom">Go</a>
<img src="gone.svg">
<a href="https://[bad">Bad</a>
""")
        graph, errors, _, _ = check(self.pages, self.files)
        self.assertIn("papers/a b.md", walk(graph, "README.md"))
        self.assertIn("README.md:html missing path gone.svg", errors)
        self.assertIn("README.md:html malformed URL 'https://[bad'", errors)
        self.assertEqual(len(errors), 2)

    def test_relative_asset_and_encoded_anchor(self):
        self.pages["papers/a b.md"] = parse(b"[data](../data.csv) [self](#r%65peat-1)\n\n## Row/DataBlock and A\n## Repeat\n## Repeat\n")
        graph, errors, _, _ = check(self.pages, self.files)
        self.assertEqual(errors, [])
        self.assertEqual(trace(walk(graph, "README.md"), "data.csv"),
                         ["README.md:6", "papers/a b.md:1", "data.csv"])

    def test_metadata_alone_cannot_make_a_page_readable(self):
        self.pages["README.md"] = parse(b"---\nresource: papers/a%20b.md\n---\n# Start\n")
        graph, errors, local, _ = check(self.pages, self.files)
        self.assertEqual(errors, [])
        self.assertEqual(local, 5)
        self.assertEqual(set(walk(graph, "README.md")), {"README.md"})


if __name__ == "__main__":
    unittest.main()
