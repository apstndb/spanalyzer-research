"""Offline protocol tests. Routine CI never needs the packaged executable."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import execute_query_ext as ext
import reference_replay as replay


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.binary = Path(tmp.name) / "execute_query_ext"
        for name, data in (("execute_query_ext", "cli"), ("spanner_ddl_inspector", "helper"),
                           ("GOOGLESQL_COMMIT", ext.GOOGLESQL), ("EMULATOR_COMMIT", ext.EMULATOR)):
            self.binary.with_name(name).write_text(data)
        proc = patch("execute_query_ext.subprocess.run")
        self.addCleanup(proc.stop)
        self.run_tool = proc.start()
        self.response(ext.VERSION.encode())
        self.ref = ext.Reference(self.binary)

    def response(self, output, code=0, stderr=b""):
        self.run_tool.return_value = subprocess.CompletedProcess([], code, output, stderr)

    def test_distribution(self):
        data = b"0" * (1024 * 1024) + b"1"
        self.binary.write_bytes(data)
        self.assertEqual(ext.Reference(self.binary).identity["execute_query_ext_sha256"],
                         hashlib.sha256(data).hexdigest())
        self.assertNotEqual(self.ref.identity["execute_query_ext_sha256"],
                            self.ref.identity["spanner_ddl_inspector_sha256"])
        self.binary.with_name("EMULATOR_COMMIT").write_text(ext.EMULATOR[:12] + "0" * 28)
        with self.assertRaisesRegex(ext.ProbeError, "EMULATOR_COMMIT"):
            ext.Reference(self.binary)
        self.response(b"other release")
        with self.assertRaisesRegex(ext.ProbeError, "version"):
            ext.Reference(self.binary)

    def test_missing_package_file(self):
        for name in ("GOOGLESQL_COMMIT", "EMULATOR_COMMIT", "spanner_ddl_inspector", "execute_query_ext"):
            with self.subTest(name=name):
                path = self.binary.with_name(name)
                content = path.read_bytes()
                path.unlink()
                try:
                    with self.assertRaises(ext.ProbeError):
                        ext.Reference(self.binary)
                finally:
                    path.write_bytes(content)

    def test_partial_tokens_and_byte_input(self):
        secret = b"'private'"
        source = secret + b"\0\xe5"
        token = {"stage": "public", "kind": "VALUE", "start": 0, "end": len(secret),
                 "image": "private", "hex": secret.hex()}
        status = {"stage": "public", "ok": False, "error": "private"}
        self.response((json.dumps(token) + "\n" + json.dumps(status)).encode())
        result = self.ref.lex(source, stages=("public",))
        self.assertEqual(result, {"public": {"tokens": [(0, 9, "VALUE")], "ok": False}})
        command = self.run_tool.call_args.args[0]
        self.assertEqual(command[-1], "-")
        self.assertIn("--enabled_language_features=NONE", command)
        self.assertEqual(self.run_tool.call_args.kwargs["input"], source)
        self.assertNotIn("private", str(command[1:]) + json.dumps(result))
        self.assertNotIn(secret.hex(), json.dumps(result))

    def test_lexer_requires_each_terminal_status(self):
        token = {"stage": "raw", "kind": "EOI", "start": 0, "end": 0, "hex": ""}
        done = {"stage": "raw", "ok": True, "error": ""}
        for rows in ([], [token], [done], [token, done, token], [token, done, done],
                     [token, dict(done, ok=1)], [token, dict(done, stage="other")],
                     [dict(token, start=-1), done], [dict(token, end=1), done],
                     [dict(token, hex="ff"), done], [dict(token, start=True), done]):
            self.response(b"\n".join(json.dumps(row).encode() for row in rows))
            with self.assertRaises(ext.ProbeError):
                self.ref.lex(b"", stages=("raw",))
        self.response((json.dumps(token) + "\n" + json.dumps(done)).encode())
        self.assertTrue(self.ref.lex(b"", stages=("raw",))["raw"]["ok"])
        with self.assertRaises(ext.ProbeError):
            self.ref.lex(b"", stages=("raw", "public"))

    def test_failure_is_not_rejection(self):
        for code, stderr in [(0, b""), (0, b"private"), (1, b"private")]:
            self.response(b"private", code, stderr)
            with self.assertRaises(ext.ProbeError) as error:
                self.ref.lex(b"private")
            self.assertNotIn("private", str(error.exception))
        self.run_tool.side_effect = subprocess.TimeoutExpired("ignored", 45)
        with self.assertRaises(ext.ProbeError):
            self.ref.parse(b"private")

    def test_parse_failure_can_follow_complete_roots(self):
        tree = b"QueryStatement [0-18]\n  StringLiteralComponent('ERROR: secret') [7-18]\n"
        self.response(tree + tree)
        self.assertEqual(self.ref.parse(b"sql")["roots"], ["QueryStatement"] * 2)
        self.response(tree + b'ERROR: INVALID_ARGUMENT: Syntax error\nQueryStatement [8-9]\n')
        result = self.ref.parse(b"sql", "NONE,+PIPES")
        self.assertFalse(result["ok"])
        self.assertEqual(result["roots"], ["QueryStatement"])
        self.assertIn("--enabled_language_features=NONE,+PIPES", self.run_tool.call_args.args[0])
        self.response(b"DefineMacroStatement [0-17]\n\nMacro registered: x\n")
        self.assertTrue(self.ref.parse(b"sql")["ok"])
        for text in (b"", b"ERROR: INTERNAL: failed", tree + b"unexpected"):
            self.response(text)
            with self.assertRaises(ext.ProbeError):
                self.ref.parse(b"sql")

    def test_drop_object_kind_in_root_header(self):
        tree = b"QueryStatement [0-8]\n  Query [0-8]\n"
        for kind in (b"TABLE", b"SEQUENCE", b"MODEL", b"PROPERTY GRAPH",
                     b"VIEW(is_if_exists)", b"SCHEMA(drop_mode=CASCADE)"):
            with self.subTest(kind=kind):
                self.response(tree + b"DropStatement " + kind + b" [10-40]\n")
                result = self.ref.parse(b"sql")
                self.assertTrue(result["ok"])
                self.assertEqual(result["roots"], ["QueryStatement", "DropStatement"])
        for invalid in (b"QueryStatement TABLE [0-8]", b"DropStatement secret [0-9]",
                        b"DropStatement TABLE [0-9] unexpected"):
            self.response(invalid)
            with self.assertRaises(ext.ProbeError):
                self.ref.parse(b"sql")

    def test_multiline_images_are_inconclusive(self):
        quote = b"'" * 3
        for embedded in (b"Confidential [6-9]", b"ERROR: INVALID_ARGUMENT: private",
                         b"  HintEntry [0-1]\n  PipeWhere [2-3]", b"  ContextShiftClause [3-4]"):
            with self.subTest(embedded=embedded):
                literal = quote + b"a\n" + embedded + quote
                sql = b"SELECT " + literal
                tree = b"QueryStatement [0-40]\n  StringLiteralComponent(" + literal + b") [7-40]\n"
                self.response(tree)
                tokens = [(0, 6, "KW_SELECT"), (7, len(sql), "STRING_LITERAL"), (len(sql), len(sql), "EOI")]
                with patch.object(self.ref, "lex", return_value={"raw": {"ok": True, "tokens": tokens}}):
                    with self.assertRaises(ext.ProbeError) as probe:
                        self.ref.parse(sql)
                    self.assertNotIn(embedded.decode(), str(probe.exception))
        self.response(b"DefineMacroStatement [0-36]\n  MacroBody(abc\n  HintEntry [3-6]) [15-36]\n")
        with patch.object(self.ref, "lex", return_value={"raw": {"ok": True, "tokens": [(0, 6, "KW_DEFINE")]}}):
            with self.assertRaises(ext.ProbeError):
                self.ref.parse(b"DEFINE MACRO m abc\n  HintEntry [3-6];")

    def test_multiline_sql_and_comments(self):
        sql = b"SELECT /* foo\nbar */\n1"
        self.response(b"QueryStatement [0-22]\n  Query [0-22]\n")
        tokens = [(0, 6, "KW_SELECT"), (7, 20, "COMMENT"), (21, 22, "DECIMAL_INTEGER_LITERAL"), (22, 22, "EOI")]
        with patch.object(self.ref, "lex", return_value={"raw": {"ok": True, "tokens": tokens}}):
            self.assertTrue(self.ref.parse(sql)["ok"])
        with patch.object(self.ref, "lex", return_value={"raw": {"ok": False, "tokens": tokens[:1]}}):
            with self.assertRaises(ext.ProbeError):
                self.ref.parse(sql)

    def test_independent_ddl_stages(self):
        ddl = (b"[spanner_ddl_lex]\ntokens\nOK\n[spanner_ddl_parse]\ntree\nOK\n"
               b"[spanner_ddl_proto]\nERROR: private\n")
        self.response(ddl)
        self.assertEqual(self.ref.ddl(b"ddl"), {"lex": True, "parse": True, "proto": False})
        for response in (ddl + b"OK\n", ddl + ddl, ddl.split(b"[spanner_ddl_proto]")[0]):
            self.response(response)
            with self.assertRaises(ext.ProbeError):
                self.ref.ddl(b"ddl")

    def test_hint_rejection_and_missing_syntax_tree_nodes(self):
        with patch.object(self.ref, "parse", return_value={"ok": False}):
            with self.assertRaisesRegex(ext.ProbeError, "Hint result changed"):
                replay.hints(self.ref)
        rows = [{"context": "p10-context", "token": "@{test=1}", "unknown": "@{u=1}",
                 "template": "SELECT COUNT(*){{H}} AT (TRUE) FROM T", "parse_bare": "ok"}]
        with patch.object(replay, "_rows", side_effect=[[], rows]), patch.object(
                self.ref, "parse", return_value={"ok": True, "context_shift": False, "hint": False}):
            with self.assertRaisesRegex(ext.ProbeError, "Context shift changed"):
                replay.hints(self.ref)

    def test_saved_nan_controls(self):
        def rows(source, bind):
            self.assertEqual(bind, b"@n" in source)
            if b"WHERE NOT" in source:
                return [["Id"], ["2"], ["3"]]
            return [["Id", "b"], ["1", "NULL"], ["2", "false"], ["3", "false"]]

        with patch.object(self.ref, "nan_rows", side_effect=rows) as run:
            report = replay.q22(self.ref)
            self.assertEqual(run.call_count, 24)
            differences = report["differences_from_saved_profile"]
            self.assertEqual(differences["managed"], [])
            self.assertCountEqual(differences["omni"], [
                [f"default-{bound}-lit-between", mode]
                for bound in ("upper", "lower") for mode in ("project", "not")
            ])
        self.response("Table created\n┌─┐\n│ Id │\n├─┤\n│ 1 │\n└─┘\n".encode())
        with self.assertRaisesRegex(ext.ProbeError, "Q22 reference changed"):
            replay.q22(self.ref)


if __name__ == "__main__":
    unittest.main()
