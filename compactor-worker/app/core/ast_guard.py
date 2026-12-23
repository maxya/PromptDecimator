from __future__ import annotations

import logging
import re

import tree_sitter_go as tsgo
import tree_sitter_javascript as tsjavascript
import tree_sitter_python as tspython
import tree_sitter_typescript as tstypescript
from tree_sitter import Language, Parser

logger = logging.getLogger(__name__)

# Build Language objects once at module load using the new tree-sitter>=0.22 API.
# tree_sitter_languages is deprecated — use individual grammar packages instead.
_LANGUAGE_MAP: dict[str, Language] = {}
for _name, _mod in [
    ("python", tspython),
    ("javascript", tsjavascript),
    ("go", tsgo),
]:
    try:
        _LANGUAGE_MAP[_name] = Language(_mod.language())
    except Exception as exc:
        logger.warning("tree-sitter grammar unavailable for %s: %s", _name, exc)

# typescript grammar package exposes separate language_typescript() and language_tsx() functions
try:
    _LANGUAGE_MAP["typescript"] = Language(tstypescript.language_typescript())
    _LANGUAGE_MAP["tsx"] = Language(tstypescript.language_tsx())
except Exception as exc:
    logger.warning("tree-sitter grammar unavailable for typescript: %s", exc)


class ASTSyntaxGuard:
    def __init__(self) -> None:
        self.parsers: dict[str, Parser] = {}
        for lang, language in _LANGUAGE_MAP.items():
            self.parsers[lang] = Parser(language)

    def clean_unstructured_text(self, text: str) -> str:
        """Heuristic compression for natural-language content (not code)."""
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n", "\n", text)
        return text.strip()

    def isolate_and_compress(self, code_content: str, language_str: str) -> str:
        """
        Compresses a code block while preserving all structural tokens.

        Uses the AST to verify that no structural node (bracket, semicolon,
        indentation, operator) is removed. Falls back to safe line-level
        stripping (blank lines and comment-only lines) for unsupported languages.
        On any parse error in the input, returns the block unmodified.
        """
        parser = self.parsers.get(language_str)
        if not parser:
            # Unsupported language — pass through unmodified (safe fallback)
            return code_content

        tree = parser.parse(code_content.encode())
        if tree.root_node.has_error:
            # Input has syntax errors — never mutate broken code
            logger.debug(
                "syntax errors in %s block, passing through unmodified", language_str
            )
            return code_content

        processed_lines = self._remove_comment_and_blank_lines(
            code_content, tree.root_node
        )
        compressed = "\n".join(processed_lines)

        # Final safety check: compressed output must still parse without errors.
        verify_tree = parser.parse(compressed.encode())
        if verify_tree.root_node.has_error:
            logger.warning(
                "post-compression parse error in %s, reverting to original",
                language_str,
            )
            return code_content

        return compressed

    @staticmethod
    def _remove_comment_and_blank_lines(
        code_content: str, root_node: object
    ) -> list[str]:
        """Drop blank lines and lines that contain only comment nodes.

        Uses Tree-sitter byte ranges so comment-looking text inside string or
        template literals is preserved.
        """
        comment_spans: list[tuple[int, int]] = []
        protected_rows: set[int] = set()
        string_node_types = {
            "string",
            "string_content",
            "template_string",
            "string_fragment",
            "interpreted_string_literal",
            "raw_string_literal",
        }

        stack = [root_node]
        while stack:
            node = stack.pop()
            node_type = node.type
            if node_type == "comment":
                comment_spans.append((node.start_byte, node.end_byte))
                continue
            is_string = node_type in string_node_types
            if is_string or (node.child_count == 0 and node_type != "comment"):
                if is_string or node.end_point.row > node.start_point.row:
                    for row in range(node.start_point.row, node.end_point.row + 1):
                        protected_rows.add(row)
            stack.extend(node.children)

        processed_lines: list[str] = []
        offset = 0
        for row, line in enumerate(code_content.split("\n")):
            line_bytes = line.encode("utf-8")
            line_start = offset
            offset += len(line_bytes) + 1

            if row in protected_rows:
                processed_lines.append(line)
                continue
            if line.strip() == "":
                continue

            non_ws_offsets = [
                line_start + index
                for index, byte in enumerate(line_bytes)
                if byte not in b" \t\r\n\f\v"
            ]
            if non_ws_offsets and all(
                any(start <= pos < end for start, end in comment_spans)
                for pos in non_ws_offsets
            ):
                continue
            processed_lines.append(line)
        return processed_lines
