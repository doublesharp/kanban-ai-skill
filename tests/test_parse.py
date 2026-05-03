"""Tests for kanban_ai.parse — the strict YAML frontmatter parser & emitter."""
import unittest

from kanban_ai import parse


class ParseFrontmatterTests(unittest.TestCase):
    def test_simple_kv(self):
        text = "---\nid: 1\nstatus: todo\n---\n\n# Title\nbody"
        fm, body = parse.split_frontmatter(text)
        self.assertEqual(fm, {"id": "1", "status": "todo"})
        self.assertEqual(body, "# Title\nbody")

    def test_no_frontmatter_returns_empty_dict(self):
        text = "# Just a heading\nbody"
        fm, body = parse.split_frontmatter(text)
        self.assertEqual(fm, {})
        self.assertEqual(body, text)

    def test_quoted_string_strips_quotes(self):
        text = '---\nassignee: "@claude"\n---\n'
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["assignee"], "@claude")

    def test_inline_list_returns_python_list(self):
        text = "---\ntags: [auth, backend]\n---\n"
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["tags"], ["auth", "backend"])

    def test_empty_inline_list(self):
        text = "---\nblocked_by: []\n---\n"
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["blocked_by"], [])

    def test_quoted_list_items_get_unwrapped(self):
        text = '---\ntags: ["auth", "back-end"]\n---\n'
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["tags"], ["auth", "back-end"])

    def test_unquoted_value_with_spaces(self):
        text = "---\nassignee: alice with spaces\n---\n"
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["assignee"], "alice with spaces")

    def test_strips_bom(self):
        text = "﻿---\nid: 1\n---\n"
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["id"], "1")

    def test_handles_crlf(self):
        text = "---\r\nid: 1\r\nstatus: todo\r\n---\r\n# T"
        fm, body = parse.split_frontmatter(text)
        self.assertEqual(fm["id"], "1")
        self.assertEqual(fm["status"], "todo")

    def test_only_first_block_is_frontmatter(self):
        # A `---` later in the body is NOT another frontmatter section.
        text = "---\nid: 1\n---\n\nbody\n---\nstill body"
        fm, body = parse.split_frontmatter(text)
        self.assertEqual(fm, {"id": "1"})
        self.assertIn("still body", body)

    def test_field_with_colon_in_value(self):
        text = '---\ngoal: "ship: the thing"\n---\n'
        fm, _ = parse.split_frontmatter(text)
        self.assertEqual(fm["goal"], "ship: the thing")


class GetTitleTests(unittest.TestCase):
    def test_first_h1_in_body(self):
        body = "# My Title\nrest"
        self.assertEqual(parse.get_title(body, "fallback"), "My Title")

    def test_falls_back_when_no_h1(self):
        body = "no heading here"
        self.assertEqual(parse.get_title(body, "fallback-name"), "fallback-name")

    def test_skips_empty_lines_and_returns_first(self):
        body = "\n\n# First\n# Second"
        self.assertEqual(parse.get_title(body, ""), "First")

    def test_strips_trailing_whitespace(self):
        body = "# Trim Me   \n"
        self.assertEqual(parse.get_title(body, ""), "Trim Me")


class DumpFrontmatterTests(unittest.TestCase):
    def test_round_trip_simple(self):
        fm = {"id": 1, "status": "todo", "priority": "Normal"}
        out = parse.dump_frontmatter(fm)
        self.assertTrue(out.startswith("---\n"))
        self.assertTrue(out.endswith("---\n"))
        parsed, _ = parse.split_frontmatter(out)
        self.assertEqual(parsed["id"], "1")
        self.assertEqual(parsed["status"], "todo")
        self.assertEqual(parsed["priority"], "Normal")

    def test_quotes_value_with_at_sign(self):
        # Strings starting with @ etc must be quoted to round-trip cleanly.
        fm = {"assignee": "@claude"}
        out = parse.dump_frontmatter(fm)
        self.assertIn('assignee: "@claude"', out)

    def test_quotes_value_with_colon(self):
        fm = {"goal": "ship: the thing"}
        out = parse.dump_frontmatter(fm)
        parsed, _ = parse.split_frontmatter(out)
        self.assertEqual(parsed["goal"], "ship: the thing")

    def test_emits_inline_list(self):
        fm = {"tags": ["auth", "back-end"]}
        out = parse.dump_frontmatter(fm)
        self.assertIn("tags: [auth, back-end]", out)

    def test_emits_empty_list_brackets(self):
        fm = {"blocked_by": []}
        out = parse.dump_frontmatter(fm)
        self.assertIn("blocked_by: []", out)

    def test_quotes_list_item_with_space(self):
        fm = {"tags": ["needs human"]}
        out = parse.dump_frontmatter(fm)
        parsed, _ = parse.split_frontmatter(out)
        self.assertEqual(parsed["tags"], ["needs human"])

    def test_rejects_value_with_newline(self):
        # Injection prevention: a newline in a value would inject new fields.
        with self.assertRaises(parse.UnsafeValueError):
            parse.dump_frontmatter({"assignee": "@bob\nstatus: doing"})

    def test_rejects_value_with_carriage_return(self):
        with self.assertRaises(parse.UnsafeValueError):
            parse.dump_frontmatter({"title": "ok\rextra"})

    def test_rejects_list_item_with_newline(self):
        with self.assertRaises(parse.UnsafeValueError):
            parse.dump_frontmatter({"tags": ["a", "b\nc"]})

    def test_field_order_is_preserved(self):
        fm = {"id": 1, "status": "todo", "tags": ["a"]}
        out = parse.dump_frontmatter(fm)
        i_id = out.index("id:")
        i_status = out.index("status:")
        i_tags = out.index("tags:")
        self.assertLess(i_id, i_status)
        self.assertLess(i_status, i_tags)


class ValueSafetyTests(unittest.TestCase):
    def test_safe_string_passes(self):
        parse.ensure_safe_string("hello world")
        parse.ensure_safe_string("tag-name")
        parse.ensure_safe_string("@claude")

    def test_unsafe_newline_raises(self):
        with self.assertRaises(parse.UnsafeValueError):
            parse.ensure_safe_string("hello\nworld")

    def test_unsafe_cr_raises(self):
        with self.assertRaises(parse.UnsafeValueError):
            parse.ensure_safe_string("hello\rworld")

    def test_empty_string_allowed(self):
        parse.ensure_safe_string("")


if __name__ == "__main__":
    unittest.main()
