"""Byte-preserving, offline probes for the pinned execute_query_ext distribution."""

import hashlib
import json
from pathlib import Path
import re
import subprocess

GOOGLESQL = "0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e"
EMULATOR = "660a58a8d0f9f8440386bed475271fce0301d9cf"
RELEASE = "0.20261203.0-rc.2"
VERSION = (
    f"execute_query_ext {RELEASE}\n"
    f"GoogleSQL 2026.12.3 ({GOOGLESQL[:12]})\n"
    f"Spanner Emulator 1.5.63 ({EMULATOR[:12]})"
)
STAGES = ("raw", "tokenizer", "statement", "public", "public_comments")
LEX_STAGES = STAGES + ("attached",)
FEATURES = ("default", "MAXIMUM", "DEV", "NONE", "NONE,+MEASURE_CONTEXT_SHIFT", "NONE,+PIPES")


class ProbeError(Exception):
    """The probe was incomplete. Never include raw diagnostics or SQL here."""


def _tokens(output, source, stages):
    # Preserve already emitted tokens even if a later token fails.
    result = {name: {"tokens": []} for name in stages}
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            raise ProbeError("Malformed lexer JSON") from None
        if not isinstance(row, dict) or row.get("stage") not in stages:
            raise ProbeError("Unknown lexer stage")
        name = row["stage"]
        state = result[name]
        if "ok" in state:
            raise ProbeError(f"Unexpected row after {name} status")
        if "ok" in row:
            if (type(row["ok"]) is not bool or set(row) != {"stage", "ok", "error"}
                    or not isinstance(row["error"], str) or row["ok"] == bool(row["error"])):
                raise ProbeError(f"Invalid {name} status")
            if row["ok"] and name in STAGES:
                end_kind = "END_OF_INPUT" if name.startswith("public") else "EOI"
                if state["tokens"][-1:] != [(len(source), len(source), end_kind)]:
                    raise ProbeError(f"Missing {name} end of input")
            state["ok"] = row["ok"]
            continue
        start, end, kind = row.get("start"), row.get("end"), row.get("kind")
        if (type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(source)
                or not isinstance(kind, str) or not re.fullmatch(r"[A-Z][A-Z_0-9]*", kind)):
            raise ProbeError(f"Invalid {name} token")
        # Lookahead stages can synthesize token text. Only require an
        # exact byte copy for the raw lexer and the public token API.
        if name in ("raw", "public", "public_comments") and row.get("hex") != source[start:end].hex():
            raise ProbeError(f"Inconsistent {name} token bytes")
        state["tokens"].append((start, end, kind))
    if any("ok" not in state for state in result.values()):
        raise ProbeError("Missing lexer status")
    return result


def _features(setting):
    if setting not in FEATURES:
        raise ProbeError("Unknown feature setting")
    return [] if setting == "default" else [f"--enabled_language_features={setting}"]


class Reference:
    """Run each input in a fresh process. Load version metadata once per replay."""

    def __init__(self, binary):
        try:
            self.binary = Path(binary).resolve(strict=True)
            self._load_identity()
        except OSError:
            raise ProbeError("Incomplete or unreadable execute_query_ext package") from None

    def _load_identity(self):
        if self._run(["--version"]) != VERSION.encode():
            raise ProbeError("Unexpected execute_query_ext version")
        for filename, expected in (("GOOGLESQL_COMMIT", GOOGLESQL), ("EMULATOR_COMMIT", EMULATOR)):
            if self.binary.with_name(filename).read_bytes().strip() != expected.encode():
                raise ProbeError(f"Unexpected {filename}")
        self.identity = {"version": RELEASE, "googlesql": GOOGLESQL, "emulator": EMULATOR}
        for name, path in (("execute_query_ext", self.binary),
                           ("spanner_ddl_inspector", self.binary.with_name("spanner_ddl_inspector"))):
            # Stream both executables on Python 3.10, before hashlib.file_digest.
            digest = hashlib.sha256()
            with path.open("rb") as file:
                while chunk := file.read(1024 * 1024):
                    digest.update(chunk)
            self.identity[name + "_sha256"] = digest.hexdigest()

    def _run(self, args, source=None):
        try:
            run = subprocess.run(
                [self.binary, *args, *([] if source is None else ["-"])],
                input=source, capture_output=True, timeout=45,
                env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"},
            )
        except subprocess.TimeoutExpired:
            raise ProbeError("Reference timed out") from None
        except OSError:
            raise ProbeError("Reference process unavailable") from None
        if run.returncode or run.stderr:
            raise ProbeError(f"Reference failed or wrote diagnostics (exit {run.returncode})")
        return run.stdout

    def lex(self, source, features="NONE", stages=STAGES, *, script=False):
        if not stages or len(set(stages)) != len(stages) or not set(stages) <= set(LEX_STAGES):
            raise ProbeError("Invalid lexer stage selection")
        flags = ["--mode=lex", "--lexer_jsonl", "--lexer_stage=" + ",".join(stages)]
        if script:
            flags.append("--sql_mode=script")
        return _tokens(self._run(flags + _features(features), source), source, stages)

    def parse(self, source, features="default"):
        flags = ["--mode=parse", "--catalog=none", "--product_mode=external"]
        output = self._run(flags + _features(features), source)
        # The text tree embeds token images and macro bodies verbatim.
        # A continuation line could impersonate a root, hint or diagnostic.
        # Keep ordinary multiline queries and comments usable. Never interpret
        # ambiguous text as a parse result or copy it into the root names.
        if re.search(rb"[\r\n]", source.strip()):
            raw = self.lex(source, features, ("raw",))["raw"]
            if not raw["ok"] or re.search(rb"^ +MacroBody\(", output, re.M):
                raise ProbeError("Cannot verify multiline parser output")
            for start, end, kind in raw["tokens"]:
                if kind != "COMMENT" and re.search(rb"[\r\n]", source[start:end]):
                    raise ProbeError("Cannot verify a multiline token in the text tree")
        # A syntax error can appear on stdout with exit 0. Ignore the echoed
        # SQL below it, which could itself look like a root or a hint.
        error = re.search(rb"^ERROR: ", output, re.M)
        if error and not output.startswith(b"ERROR: INVALID_ARGUMENT:", error.start()):
            raise ProbeError("Unexpected parser diagnostic")
        body = output[:error.start()] if error else output
        # The generic DROP node also prints its object kind (e.g. TABLE
        # or PROPERTY GRAPH) before any modifiers. Keep only the node name.
        headers = re.finditer(
            rb"^(?:(DropStatement)(?: [A-Z][A-Z0-9_]*)+|([A-Z][A-Za-z]+))"
            rb"(?:\([^\n]*\))? \[\d+-\d+\]$", body, re.M,
        )
        roots = [match[1] or match[2] for match in headers]
        if not roots and not error:
            raise ProbeError("Missing parser result")
        # DEFINE MACRO prints a registration message after its tree.
        extra = sum(line.startswith(b"Macro registered: ") for line in body.splitlines())
        header_count = sum(bool(line) and not line.startswith(b" ") for line in body.splitlines())
        if extra > roots.count(b"DefineMacroStatement") or len(roots) + extra != header_count:
            raise ProbeError("Unrecognized parser output")
        return {
            "ok": not error,
            "roots": [name.decode("ascii") for name in roots],
            "context_shift": bool(re.search(rb"^ +ContextShiftClause\b", body, re.M)),
            "hint": bool(re.search(rb"^ +HintEntry\b", body, re.M)),
            "pipe": bool(re.search(rb"^ +Pipe[A-Za-z]+\b", body, re.M)),
        }

    def ddl(self, source):
        stages = ("lex", "parse", "proto")
        flags = ["--mode=" + ",".join("spanner_ddl_" + stage for stage in stages)]
        blocks = re.split(rb"^\[spanner_ddl_([a-z]+)\]\n", self._run(flags, source), flags=re.M)
        if blocks[0] or blocks[1::2] != [s.encode() for s in stages]:
            raise ProbeError("Missing or unexpected DDL stage")
        result = {}
        for stage, body in zip(stages, blocks[2::2], strict=True):
            lines = body.rstrip().splitlines()
            statuses = [line for line in lines if line == b"OK" or line.startswith(b"ERROR: ")]
            if len(statuses) != 1 or statuses != lines[-1:]:
                raise ProbeError(f"Incomplete DDL {stage} result")
            result[stage] = lines[-1] == b"OK"
        return result

    def nan_rows(self, source, bind):
        flags = ["--product_mode=external", "--mode=execute", "--output_mode=box", "--sql_mode=query"]
        if bind:
            flags.append("--parameters=n=CAST('nan' AS FLOAT64)")
        lines = self._run(flags, source).decode("utf-8").strip().splitlines()
        if (len(lines) < 5 or lines[0] != "Table created" or not lines[1].startswith("┌")
                or not lines[3].startswith("├") or not lines[-1].startswith("└")):
            raise ProbeError("Unexpected Q22 response")
        rows = []
        for line in [lines[2], *lines[4:-1]]:
            if not line.startswith("│") or not line.endswith("│"):
                raise ProbeError("Malformed Q22 table")
            rows.append([item.strip() for item in line[1:-1].split("│")])
        return rows
