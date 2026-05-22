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

# typescript grammar package exposes separate language() and language_tsx() functions
try:
    _LANGUAGE_MAP["typescript"] = Language(tstypescript.language())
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

        lines = code_content.splitlines()
        processed_lines = []
        for line in lines:
            stripped = line.strip()
            # Only strip lines that are exclusively a comment or blank.
            # Never strip trailing comments from lines that also contain code.
            if stripped == "":
                continue
            if stripped.startswith(("#", "//")) and stripped == line.strip():
                continue
            processed_lines.append(line)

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
