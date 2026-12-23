from __future__ import annotations

from app.core.ast_guard import ASTSyntaxGuard


def test_python_code_compression_still_parses():
    guard = ASTSyntaxGuard()
    code = """
# This is a comment
def hello():
    # Another comment
    print("hello")
    return True
"""
    result = guard.isolate_and_compress(code, "python")
    # Result should be shorter (comments removed) and still parse
    tree = guard.parsers["python"].parse(result.encode())
    assert not tree.root_node.has_error


def test_go_code_compression_still_parses():
    guard = ASTSyntaxGuard()
    code = """
package main

// This is a comment
func main() {
    // Another comment
    println("hello")
}
"""
    result = guard.isolate_and_compress(code, "go")
    tree = guard.parsers["go"].parse(result.encode())
    assert not tree.root_node.has_error


def test_javascript_code_compression_still_parses():
    guard = ASTSyntaxGuard()
    code = """
// comment
function hello() {
    // another comment
    return true;
}
"""
    result = guard.isolate_and_compress(code, "javascript")
    tree = guard.parsers["javascript"].parse(result.encode())
    assert not tree.root_node.has_error


def test_unsupported_language_passes_through():
    guard = ASTSyntaxGuard()
    code = "some rust code fn main() {}"
    result = guard.isolate_and_compress(code, "rust")
    assert result == code


def test_syntax_error_passes_through():
    guard = ASTSyntaxGuard()
    code = "def broken("
    result = guard.isolate_and_compress(code, "python")
    assert result == code


def test_clean_unstructured_text():
    guard = ASTSyntaxGuard()
    text = "hello    world\n\n\nfoo   bar"
    result = guard.clean_unstructured_text(text)
    assert result == "hello world\nfoo bar"


def test_string_literal_contents_are_preserved():
    guard = ASTSyntaxGuard()
    code = 's = """\n# heading\n\nbody\n"""\nprint(s)'
    result = guard.isolate_and_compress(code, "python")
    assert "# heading" in result
    assert "# heading\n\nbody" in result
    tree = guard.parsers["python"].parse(result.encode())
    assert not tree.root_node.has_error


def test_typescript_and_tsx_parsers_registered():
    guard = ASTSyntaxGuard()
    assert "typescript" in guard.parsers
    assert "tsx" in guard.parsers


def test_typescript_comment_lines_removed_and_output_parses():
    guard = ASTSyntaxGuard()
    code = "\n// comment\nexport const x: number = 1\n"
    result = guard.isolate_and_compress(code, "typescript")
    assert "// comment" not in result
    assert "export const x" in result
    tree = guard.parsers["typescript"].parse(result.encode())
    assert not tree.root_node.has_error
