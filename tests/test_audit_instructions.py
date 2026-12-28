"""Offline regression tests for the instruction auditor."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import audit_instructions as audit


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_instructions.py"
DESCRIPTION = "Use for review. Not for deployment."
INTERFACE = """interface:
  display_name: sample-skill
  short_description: Review files
  default_prompt: "Use $sample-skill for review."
"""
EXAMPLE = "Think step by step. [missing](missing.md)"


def skill(description=DESCRIPTION, body="Review the input."):
    return f"---\nname: sample-skill\ndescription: {description}\n---\n{body}"


class AuditCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        self.package = self.repo / "sample-skill"
        self.package.mkdir(parents=True)
        self.companion = self.package / "agents" / "openai.yaml"
        self.companion.parent.mkdir()
        self.target = self.package / "SKILL.md"
        self.target.write_text(skill(), encoding="utf-8")

    def check(self, text, *expected, kind="agents", path=None):
        if path is None:
            path = self.target if kind == "skill" else self.repo / f"{kind.upper()}.md"
        report = audit.audit_bytes(kind, path, text.encode("utf-8"))
        actual = [(item["severity"], item["code"]) for item in report["findings"]]
        self.assertCountEqual(actual, expected, report["findings"])
        return report["metrics"]

    def check_skill(self, *expected, text=None):
        return self.check(skill() if text is None else text, *expected, kind="skill")

    def cli(self, code, *args, data=b""):
        result = subprocess.run(
            [sys.executable, "-B", SCRIPT, *args],
            cwd=self.repo, input=data, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        if code == 1:
            self.assertIn(b"Error:", result.stderr)
            self.assertEqual(result.stdout, b"")
            return
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout) if "--json" in args else result.stdout


class CommandTests(AuditCase):
    def test_json_pass(self):
        report = self.cli(0, "--type", "skill", "--json", self.target)
        self.assertEqual(set(report), {
            "schema_version", "file", "type", "summary", "findings", "metrics", "delta",
        })
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["file"], str(self.target))
        self.assertEqual(report["type"], "skill")
        self.assertIsNone(report["delta"])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["metrics"]["utf8_bytes"], len(skill().encode()))
        self.assertEqual(report["summary"], {"status": "PASS", "fail_count": 0, "warn_count": 0})

    def test_warning_and_strict_exit(self):
        for options, code in [((), 0), (("--strict",), 2)]:
            report = self.cli(code, "--type", "soul", "--stdin", "--json", *options,
                              "SOUL.md", data=b"TODO: draft")
            self.assertEqual(report["summary"], {"status": "WARN", "fail_count": 0, "warn_count": 1})
            finding, = report["findings"]
            self.assertEqual(set(finding), {"severity", "file", "line", "message", "code"})
            self.assertEqual(finding["code"], "SOUL_DYNAMIC_STATE")
            self.assertEqual(finding["line"], 1)

    def test_empty_input_fails_without_strict(self):
        output = self.cli(2, "--type", "agents", "--stdin", "AGENTS.md")
        self.assertIn(b"[FAIL]", output)
        self.assertIn(b"EMPTY_FILE", output)

    def test_usage_errors(self):
        self.cli(1, "AGENTS.md")
        self.cli(1, "--type", "other", "file.md")
        self.cli(1, "--type", "agents")

    def test_canonical_conflicts(self):
        for name in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", ".claude/rules/style.md", "openai.yaml"):
            with self.subTest(name=name):
                self.cli(1, "--type", "skill", "--stdin", name, data=skill().encode())

    def test_before_type_conflict(self):
        self.cli(1, "--type", "agents", "--stdin", "--before", self.target, "AGENTS.md", data=b"ok")

    def test_missing_target(self):
        self.cli(1, "--type", "agents", "AGENTS.md")

    def test_missing_baseline(self):
        self.cli(1, "--type", "skill", "--before", "old.md", self.target)

    def test_invalid_utf8_target_and_baseline(self):
        (self.repo / "bad.md").write_bytes(b"\xff")
        self.cli(1, "--type", "skill", "bad.md")
        self.cli(1, "--type", "skill", "--before", "bad.md", self.target)

    def test_stdin_signed_delta(self):
        (self.repo / "old.md").write_bytes(b"one\ntwo")
        report = self.cli(0, "--type", "agents", "--json", "--stdin", "--before",
                          "old.md", "AGENTS.md", data="新".encode())
        self.assertEqual(report["delta"], {
            "before_file": "old.md", "non_empty_lines": -1, "body_non_empty_lines": -1,
            "chars": -6, "est_tokens": -2, "body_est_tokens": -2,
            "description_est_tokens": None, "utf8_bytes": -4,
        })
        self.assertFalse((self.repo / "AGENTS.md").exists())

    def test_package_skip_is_scoped(self):
        self.companion.write_bytes(b"other: field")
        self.cli(2, "--type", "skill", self.target)
        self.cli(0, "--type", "skill", "--strict", "--no-package-check", self.target)
        self.cli(2, "--type", "skill", "--stdin", "--no-package-check", self.target, data=b"text")

    def test_real_package_strict(self):
        report = self.cli(0, "--type", "skill", "--strict", "--json", ROOT / "SKILL.md")
        self.assertEqual(report["summary"], {"status": "PASS", "fail_count": 0, "warn_count": 0})


class YamlTests(AuditCase):
    def parse(self, source):
        findings = []
        data, uncertain = audit.parse_yaml_lines(source.splitlines(), 1, "sample.md", findings)
        self.assertEqual(findings, [])
        self.assertFalse(uncertain)
        return data

    def test_single_quote_and_comment(self):
        self.assertEqual(self.parse("key: 'don''t: #1' # note"), {"key": "don't: #1"})

    def test_double_quote_escapes(self):
        self.assertEqual(self.parse(r'key: "a\"b\n\u4e2d\x21"'), {"key": 'a"b\n中!'})

    def test_plain_apostrophe_and_hash(self):
        self.assertEqual(self.parse("key: don't drop#1 # note"), {"key": "don't drop#1"})

    def test_malformed_scalars(self):
        for value in ("'open", '"open', r'"bad\q"', "plain: value"):
            with self.subTest(value=value):
                self.check_skill(("FAIL", "INVALID_FRONTMATTER"), text=skill(value))

    def test_literal_block(self):
        self.assertEqual(self.parse("key: |\n  a: #1\n  b"), {"key": "a: #1\nb"})

    def test_folded_block(self):
        self.assertEqual(self.parse("key: >-\n  use\n  this"), {"key": "use this"})

    def test_flow_sequence(self):
        self.assertEqual(self.parse('paths: ["*.py", "a,b"]'), {"paths": ["*.py", "a,b"]})

    def test_flow_mapping_requires_review(self):
        self.check("---\nmetadata: {version: 1}\n---\nRead", ("WARN", "YAML_UNVERIFIED"))

    def test_unclosed_flow(self):
        self.check("---\npaths: [a, b\n---\nRead", ("FAIL", "INVALID_FRONTMATTER"))

    def test_paths_and_metadata(self):
        data = self.parse('paths:\n  - "**/*.md"\n  - src\nmetadata:\n  version: "1.0"')
        self.assertEqual(data, {"paths": ["**/*.md", "src"], "metadata": {"version": "1.0"}})

    def test_duplicate_keys(self):
        for fields in ("a: x\na: y", "metadata:\n  a: x\n  a: y"):
            self.check(f"---\n{fields}\n---\nRead", ("FAIL", "DUPLICATE_KEY"))

    def test_tab_indent(self):
        self.check("---\npaths:\n\t- a\n---\nRead", ("FAIL", "INVALID_FRONTMATTER"))

    def test_bom_and_crlf(self):
        windows = skill().replace("\n", "\r\n")
        self.check_skill(text=windows)
        metrics = self.check_skill(("WARN", "UTF8_BOM"), text="\ufeff" + windows)
        self.assertEqual(metrics["utf8_bytes"], len(windows.encode()) + 3)


class MarkdownTests(AuditCase):
    def test_fences(self):
        for fence in ("```", "~~~"):
            self.check(f"{fence}text\n{EXAMPLE}\n{fence}\nRead.")

    def test_unclosed_fence(self):
        self.check(f"~~~\n{EXAMPLE}", ("WARN", "MARKDOWN_UNVERIFIED"))

    def test_inline_code(self):
        self.check(f"Ignore ``{EXAMPLE}``.")

    def test_multiline_inline_code(self):
        self.check(f"Ignore `example\n{EXAMPLE}` here.")

    def test_bad_column_only(self):
        table = "| Bad | Good |\n| --- | --- |\n"
        self.check(table + "| Think step by step | Review |")
        self.check(table + "| Review | Think step by step |", ("WARN", "LEGACY_COT_PROMPT"))

    def test_link_destinations(self):
        source = '[a](docs/v(1).md "Title") [b](<two words.md> "Guide")'
        self.assertEqual(audit.extract_markdown_links(source), ["docs/v(1).md", "two words.md"])

    def test_external_and_fragment_links(self):
        self.check("[x](https://example.org) [y](#read) [z](mailto:a@example.org)")

    def test_encoded_local_link(self):
        (self.repo / "two words.md").touch()
        self.check("[a](two%20words.md?view=1#section)")

    def test_broken_reference(self):
        self.check("[ref]: <missing.md>", ("FAIL", "BROKEN_RELATIVE_LINK"))


class BoundaryTests(AuditCase):
    def setUp(self):
        super().setUp()
        self.outside = self.root / "outside.md"
        self.outside.touch()
        self.guide = self.repo / "docs" / "guide.md"
        self.guide.parent.mkdir()
        self.guide.touch()
        self.rule = self.repo / ".claude" / "rules" / "style.md"
        self.rule.parent.mkdir(parents=True)

    def test_skill_stays_inside_package_even_in_git(self):
        (self.repo / ".git").mkdir()
        self.check_skill(("WARN", "LINK_UNVERIFIED"), text=skill(body="[g](../docs/guide.md)"))

    def test_skill_symlink_outside_package(self):
        (self.package / "link").symlink_to(self.guide)
        self.check_skill(("WARN", "LINK_UNVERIFIED"), text=skill(body="[g](link)"))

    def test_skill_broken_link(self):
        self.check_skill(("FAIL", "BROKEN_RELATIVE_LINK"), text=skill(body="[g](missing.md)"))

    def test_skill_dangling_symlink(self):
        (self.package / "link").symlink_to("missing.md")
        self.check_skill(("FAIL", "BROKEN_RELATIVE_LINK"), text=skill(body="[g](link)"))

    def test_rule_can_reach_repo_docs(self):
        self.check("[g](../../docs/guide.md)", path=self.rule)

    def test_rule_cannot_leave_repo(self):
        self.check("[g](../../../outside.md)", ("WARN", "LINK_UNVERIFIED"), path=self.rule)

    def test_rule_symlink_escape(self):
        (self.rule.parent / "link").symlink_to(self.outside)
        self.check("[g](link)", ("WARN", "LINK_UNVERIFIED"), path=self.rule)

    def test_git_root_without_rules(self):
        (self.repo / ".git").mkdir()
        nested = self.repo / "src" / "part" / "AGENTS.md"
        nested.parent.mkdir(parents=True)
        self.check("[g](../../docs/guide.md)", path=nested)
        self.check("[g](../../../outside.md)", ("WARN", "LINK_UNVERIFIED"), path=nested)
        (nested.parent / "link").symlink_to(self.outside)
        self.check("[g](link)", ("WARN", "LINK_UNVERIFIED"), path=nested)


class CompanionTests(AuditCase):
    def companion_check(self, content, *expected):
        self.companion.write_text(content, encoding="utf-8")
        self.check_skill(*expected)

    def test_matching_interface(self):
        self.companion_check(INTERFACE)

    def test_dependencies_and_currency(self):
        tools = """dependencies:
  tools:
    - type: mcp
      value: sample
      description: Review tools
      transport: streamable_http
      url: https://example.org/mcp
"""
        self.companion_check(INTERFACE.replace("$sample-skill", "$100") + tools)

    def test_missing_interface(self):
        self.companion_check("other: value", ("FAIL", "INVALID_OPENAI_YAML"))

    def test_interface_must_be_mapping(self):
        self.companion_check("interface: text", ("FAIL", "INVALID_OPENAI_YAML"))

    def test_partial_interface_current_behavior(self):
        # The auditor checks a mapping and name hints, not field completeness.
        for key in ("display_name", "short_description", "default_prompt"):
            with self.subTest(missing=key):
                lines = [line for line in INTERFACE.splitlines() if not line.strip().startswith(key + ":")]
                self.companion_check("\n".join(lines))

    def test_prompt_drift(self):
        self.companion_check(INTERFACE.replace("$sample-skill", "$other"), ("WARN", "OPENAI_YAML_NAME_DRIFT"))

    def test_display_name_drift(self):
        self.companion_check(INTERFACE.replace("sample-skill", "other", 1), ("WARN", "OPENAI_YAML_NAME_DRIFT"))

    def test_escaped_companion(self):
        external = self.repo / "external.yaml"
        external.write_bytes(b"\xff")
        self.companion.symlink_to(external)
        self.check_skill(("WARN", "LINK_UNVERIFIED"))

    def test_dangling_companion(self):
        self.companion.symlink_to("missing.yaml")
        self.check_skill(("FAIL", "INVALID_OPENAI_YAML"))


class HeuristicTests(AuditCase):
    def test_pressure_threshold(self):
        self.check("MUST NEVER ALWAYS")
        self.check("MUST NEVER ALWAYS REQUIRED", ("WARN", "ALL_CAPS_PRESSURE"))

    def test_technical_constants_and_quoted_advice(self):
        self.check('> [!IMPORTANT]\nHTTP 403 FORBIDDEN\nseverity: CRITICAL\nAvoid "MUST"')

    def test_reasoning_prompt(self):
        self.check("请先输出思考过程", ("WARN", "LEGACY_COT_PROMPT"))

    def test_sentence_boundary(self):
        self.check("文" * 260)
        metrics = self.check("文" * 261, ("WARN", "OVERLONG_SENTENCE"))
        self.assertEqual(metrics["max_sentence_est_tokens"], 261)

    def test_dynamic_state(self):
        self.check("当前进度", ("WARN", "SOUL_DYNAMIC_STATE"), kind="soul")

    def test_volume_limits(self):
        self.check("Read\n" * 121, ("WARN", "SOUL_VOLUME"), kind="soul")
        self.check("Read\n" * 151, ("WARN", "AGENTS_VOLUME"))
        self.check_skill(("WARN", "SKILL_BODY_VOLUME"), text=skill(body="Read\n" * 251))

    def test_directory_tree(self):
        self.check("├── src\n" * 6, ("WARN", "AGENTS_REPO_TREE_BLOAT"))

    def test_missing_skill_fields(self):
        for fields, code in [("name: sample-skill", "MISSING_SKILL_DESCRIPTION"),
                             ("description: " + DESCRIPTION, "MISSING_SKILL_NAME")]:
            self.check_skill(("FAIL", code), text=f"---\n{fields}\n---\nRead")

    def test_exclusions_do_not_supply_positive_trigger(self):
        for description in ("Not for review.", "不用于审查。"):
            self.check_skill(("WARN", "MISSING_POSITIVE_TRIGGER"), text=skill(description))

    def test_positive_and_negative_routes(self):
        for positive, negative in [("Use for review.", " Not for edits."), ("用于审查。", "不用于修改。")]:
            self.check_skill(("WARN", "MISSING_NEGATIVE_TRIGGER"), text=skill(positive))
            self.check_skill(text=skill(positive + negative))

    def test_description_token_limit(self):
        description = "用于检查。不用于修改。"
        exact = description.ljust(160, "文")
        self.assertEqual(self.check_skill(text=skill(exact))["description_est_tokens"], 160)
        self.check_skill(("WARN", "DESCRIPTION_TOO_LONG"), text=skill(exact + "文"))


class ReferenceHygieneTests(unittest.TestCase):
    REFERENCES = (
        ROOT / "references" / "skill-md.md",
        ROOT / "references" / "soul-md.md",
        ROOT / "references" / "agents-md.md",
    )

    def _audit_reference_bytes(self, ref_path: Path, raw_bytes: bytes):
        text = raw_bytes.decode("utf-8")
        self.assertFalse(text.startswith("\ufeff"), f"UTF-8 BOM in {ref_path}")
        findings = []
        label = str(ref_path)
        prose, _ = audit.split_markdown_body(text.splitlines(), 0, label, findings)
        masked = audit.mask_inline_code_paragraphs(prose)
        heuristic = audit.mask_bad_table_cells(masked)
        with mock.patch.object(audit, "find_allowed_link_root", return_value=ROOT.resolve()):
            audit.check_links("skill", ref_path, masked, label, findings)
        max_sent = audit.check_overlong_sentences(masked, label, findings)
        audit.check_common_heuristics(heuristic, label, findings)
        return findings, max_sent

    def test_real_references_hygiene(self):
        for ref_path in self.REFERENCES:
            with self.subTest(ref=ref_path.name):
                findings, max_sent = self._audit_reference_bytes(ref_path, ref_path.read_bytes())
                self.assertEqual(findings, [])
                self.assertLessEqual(max_sent, 260)

        sample_ref = self.REFERENCES[0]
        findings, _ = self._audit_reference_bytes(sample_ref, b"[main](../SKILL.md)\n")
        self.assertEqual(findings, [])

        findings, _ = self._audit_reference_bytes(sample_ref, b"[escape](../../outside.md)\n")
        self.assertEqual([(f.severity, f.code) for f in findings], [("WARN", "LINK_UNVERIFIED")])

        bad_table = b"| Bad | Good |\n| --- | --- |\n| Think step by step [broken](missing.md) | OK |\n"
        findings, _ = self._audit_reference_bytes(sample_ref, bad_table)
        self.assertEqual([(f.severity, f.code) for f in findings], [("FAIL", "BROKEN_RELATIVE_LINK")])


if __name__ == "__main__":
    unittest.main()
