"""Find inclusive declaration ends in the same pinned source file as a graph node."""

import re
from collections.abc import Iterator
from functools import cache
from importlib import import_module
from pathlib import PurePosixPath
from typing import cast

from tree_sitter import Language, Node, Parser

type DeclarationEnds = dict[tuple[int, str, str], int | None]

RANGE_EXTRACTOR_VERSION = "tree-sitter-v1"

# Only grammars already available to the backend are used. A missing grammar
# leaves the Graphify location usable.
_SUFFIXES_BY_GRAMMAR = {
    "bash": ".sh .bash",
    "c": ".c .h",
    "c_sharp": ".cs",
    "cpp": ".cpp .cc .cxx .hpp .hh .hxx .c++ .h++",
    "elixir": ".ex .exs",
    "fortran": ".f .f90 .f95 .f03 .f08 .for .f77",
    "go": ".go",
    "groovy": ".groovy .gvy",
    "java": ".java",
    "javascript": ".js .jsx .cjs .mjs",
    "julia": ".jl",
    "kotlin": ".kt .kts",
    "lua": ".lua",
    "objc": ".m .mm",
    "php": ".php .phtml",
    "powershell": ".ps1 .psm1 .psd1",
    "python": ".py .pyi .pyw",
    "ruby": ".rb .rake",
    "rust": ".rs",
    "scala": ".scala .sc",
    "swift": ".swift",
    "tsx": ".tsx",
    "typescript": ".ts .cts .mts",
    "verilog": ".v .sv .svh .vh",
    "zig": ".zig",
}
_GRAMMARS = {
    suffix: grammar
    for grammar, suffixes in _SUFFIXES_BY_GRAMMAR.items()
    for suffix in suffixes.split()
}
_TYPE_NODES = frozenset(
    [
        "abstract_class_declaration",
        "annotation_type_declaration",
        "class",
        "class_declaration",
        "class_definition",
        "class_implementation",
        "class_interface",
        "class_specifier",
        "derived_type_definition",
        "enum_declaration",
        "enum_definition",
        "enum_item",
        "enum_specifier",
        "given_definition",
        "interface_declaration",
        "module",
        "module_declaration",
        "object_declaration",
        "object_definition",
        "protocol_declaration",
        "record_declaration",
        "struct_declaration",
        "struct_definition",
        "struct_item",
        "struct_specifier",
        "trait_declaration",
        "trait_definition",
        "trait_item",
        "type_alias",
        "type_alias_declaration",
        "type_spec",
        "union_item",
        "union_specifier",
    ]
)
_CALLABLE_NODES = frozenset(
    [
        "abstract_method_signature",
        "annotation_type_element_declaration",
        "compact_constructor_declaration",
        "constructor_declaration",
        "function",
        "function_declaration",
        "function_definition",
        "function_item",
        "function_signature_item",
        "function_statement",
        "generator_function_declaration",
        "local_function_statement",
        "method",
        "method_declaration",
        "method_definition",
        "method_signature",
        "singleton_method",
        "subroutine",
    ]
)
_NAME_NODES = frozenset(
    [
        "alias",
        "constant",
        "field_identifier",
        "function_name",
        "identifier",
        "name",
        "operator_name",
        "property_identifier",
        "simple_identifier",
        "type_identifier",
        "type_name",
        "word",
    ]
)
_NAME_CONTAINERS = frozenset(
    [
        "call_expression",
        "declarator",
        "field_expression",
        "function_body_declaration",
        "function_declarator",
        "function_identifier",
        "function_statement",
        "module_header",
        "parenthesized_declarator",
        "pointer_declarator",
        "qualified_identifier",
        "reference_declarator",
        "signature",
        "subroutine_statement",
    ]
)
_FUNCTION_VALUES = {"arrow_function", "function_expression", "generator_function"}
_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
_SCRIPT_LANG = re.compile(r"\blang\s*=\s*['\"]?(tsx?|jsx?|typescript|javascript)\b", re.I)
_ELIXIR_DEFS = {b"def", b"defp", b"defmacro", b"defmacrop", b"defguard", b"defguardp"}


@cache
def _language(grammar: str) -> Language | None:
    module, factory = {
        "php": ("php", "language_php"),
        "tsx": ("typescript", "language_tsx"),
        "typescript": ("typescript", "language_typescript"),
    }.get(grammar, (grammar, "language"))
    try:
        pointer = cast(object, getattr(import_module(f"tree_sitter_{module}"), factory)())
        return Language(pointer)
    except (ImportError, AttributeError, ValueError):
        return None


def _sources(path: str, content: str) -> Iterator[tuple[str, bytes]]:
    suffix = PurePosixPath(path).suffix.lower()
    if grammar := _GRAMMARS.get(suffix):
        yield grammar, content.encode()
    elif suffix in {".vue", ".svelte", ".html", ".jsp"}:
        for script in _SCRIPT.finditer(content):
            lang = _SCRIPT_LANG.search(script[1])
            grammar = {"ts": "typescript", "typescript": "typescript", "tsx": "tsx"}.get(
                lang[1].lower() if lang else "", "javascript"
            )
            # Only the rows are used for matching, so blank the preceding
            # markup by retaining its newlines and parse each block separately.
            yield grammar, ("\n" * content.count("\n", 0, script.start(2)) + script[2]).encode()


def _nodes(root: Node) -> Iterator[Node]:
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def _name_node(node: Node) -> Node | None:
    current: Node | None = node
    while current is not None:
        if current.type in _NAME_NODES:
            return current
        name = current.child_by_field_name("name")
        if name is not None:
            current = name
        elif declarator := current.child_by_field_name("declarator"):
            current = declarator
        else:
            current = next(
                (
                    child
                    for child in current.named_children
                    if child.type in _NAME_NODES or child.type in _NAME_CONTAINERS
                ),
                None,
            )
    return None


def _named_declaration(node: Node, grammar: str) -> tuple[str, Node] | None:
    group = None
    name = None
    if node.type in {"object_creation_expression", "enum_constant"} and grammar == "java":
        if any(child.type == "class_body" for child in node.named_children):
            name = node.child_by_field_name(
                "type" if node.type == "object_creation_expression" else "name"
            )
            return ("type", name) if name is not None else None
    elif node.type == "call" and grammar == "elixir":
        target = node.child_by_field_name("target")
        args = next((child for child in node.named_children if child.type == "arguments"), None)
        first = args.named_child(0) if args is not None and args.named_child_count else None
        if target is not None and first is not None:
            if target.text in _ELIXIR_DEFS:
                group = "callable"
                name = first.child_by_field_name("target") if first.type == "call" else first
            elif target.text == b"defmodule" and first.type == "alias":
                group, name = "type", first
    elif node.type == "variable_declarator" and grammar in {"javascript", "typescript", "tsx"}:
        value = node.child_by_field_name("value")
        if value is not None:
            if value.type in _FUNCTION_VALUES:
                group = "callable"
            elif value.type == "call_expression":
                args = value.child_by_field_name("arguments")
                if args is not None and any(
                    child.type in _FUNCTION_VALUES for child in args.named_children
                ):
                    group = "callable"
            elif value.type == "class":
                group = "type"
    elif node.type in {"declaration", "field_declaration"} and grammar in {"c", "cpp"}:
        declarators = node.children_by_field_name("declarator")
        if len(declarators) == 1 and declarators[0].type == "function_declarator":
            inner = declarators[0].child_by_field_name("declarator")
            if inner is not None and inner.type in _NAME_NODES | {"qualified_identifier"}:
                group = "callable"
    elif node.type in _TYPE_NODES:
        group = "type"
    elif node.type in _CALLABLE_NODES and not (
        grammar == "fortran" and node.type == "function_statement"
    ):
        group = "callable"
    if group is None:
        return None
    name = name if name is not None else _name_node(node)
    if name is None:
        return None
    return group, name


def _extent(node: Node) -> Node:
    """Include single-declaration wrappers, keeping siblings outside the range."""
    parent = node.parent
    if parent is not None and not parent.has_error:
        siblings = [child for child in parent.named_children if child.type != "comment"]
        if parent.type in {"decorated_definition", "template_declaration"}:
            return parent
        if parent.type in {
            "export_statement",
            "declaration",
            "lexical_declaration",
            "variable_declaration",
        } and siblings == [node]:
            return _extent(parent)
    return node


def _inclusive_end(node: Node) -> int:
    end = node.end_point
    return max(node.start_point.row + 1, end.row + int(end.column > 0))


def _declaration_name(node: Node, name: Node, grammar: str) -> str:
    if grammar == "objc" and node.type in {"method_definition", "method_declaration"}:
        parts = [
            child.text.decode()
            for child in node.named_children
            if child.type == "identifier" and child.text is not None
        ]
        if any(child.type == "method_parameter" for child in node.named_children):
            return ":".join(parts) + ":"
    raw = name.text or b""
    return raw.decode().lower() if grammar == "fortran" else raw.decode()


def declaration_end_lines(path: str, content: str) -> DeclarationEnds:
    """Index unambiguous declarations by Graphify's line, kind and label."""
    content = content.replace("\r\n", "\n")
    if "\r" in content:
        # The source fragment contract counts LF and CRLF, while a reader may
        # treat a lone CR as another line ending. Keep the existing location.
        return {}
    ends: DeclarationEnds = {}
    for grammar, source in _sources(path, content):
        language = _language(grammar)
        if language is None:
            continue
        for node in _nodes(Parser(language).parse(source).root_node):
            declaration = _named_declaration(node, grammar)
            if declaration is None or node.has_error:
                continue
            group, name_node = declaration
            name = _declaration_name(node, name_node, grammar)
            extent = _extent(node)
            start = node.start_point.row + 1
            end = _inclusive_end(extent)
            if (
                node.type
                in {
                    "class_specifier",
                    "struct_specifier",
                    "union_specifier",
                    "enum_specifier",
                    "method_signature",
                    "abstract_method_signature",
                }
                and extent.next_sibling is not None
                and extent.next_sibling.type == ";"
            ):
                end = _inclusive_end(extent.next_sibling)
            anchors = {start, name_node.start_point.row + 1, extent.start_point.row + 1}
            sibling = node.prev_named_sibling
            while sibling is not None and sibling.type in {"attribute_item", "decorator"}:
                anchors.add(sibling.start_point.row + 1)
                sibling = sibling.prev_named_sibling
            for line in anchors:
                key = (line, group, name)
                ends[key] = None if key in ends else end
    return ends


def declaration_end(ends: DeclarationEnds, line: int, kind: str, label: str) -> int | None:
    name = label.removesuffix("()").lstrip(".")
    if kind in {"class", "interface", "enum", "struct", "record"}:
        group = "type"
    elif kind in {"function", "method"} or (kind == "symbol" and label.endswith("()")):
        group = "callable"
        # Objective-C labels carry a + or - to distinguish class and instance selectors.
        if label.startswith(("+", "-")) and not label.endswith("()"):
            name = name[1:]
    elif kind == "symbol":
        group = "type"
    else:
        return None
    return ends.get((line, group, name))
