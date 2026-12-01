"""Verify AST ranges and the Graphify-to-canonical handoff."""

import json
from pathlib import Path
from textwrap import dedent

import pytest
from graphify.extract import extract

from migration_assistant.adapters.outbound.declaration_ranges import (
    declaration_end,
    declaration_end_lines,
)
from migration_assistant.adapters.outbound.graphify_relationships import (
    normalize_graphify_facts,
    write_relationship_handoff,
)
from shared_contracts.records import SymbolObservationFact


def test_java_annotations_names_overloads_and_bodyless_declarations() -> None:
    source = dedent("""\
        /** documentation */
        @Deprecated
        abstract class Demo {
            public Demo() {}
            int same() { return 1; } int other() {
                return 2;
            }
            int same(
                @Deprecated int value
            ) {
                return value;
            }
            abstract int bodyless(
                int value
            ) throws Exception;
            record Nested(int value) {}
        }
        """).replace("\n", "\r\n")
    ends = declaration_end_lines("Demo.java", source)

    assert declaration_end(ends, 1, "class", "Demo") is None
    assert declaration_end(ends, 2, "class", "Demo") == 17
    assert declaration_end(ends, 4, "method", ".Demo()") == 4
    assert declaration_end(ends, 5, "method", ".same()") == 5
    assert declaration_end(ends, 5, "method", ".other()") == 7
    assert declaration_end(ends, 8, "method", ".same()") == 12
    assert declaration_end(ends, 9, "method", ".same()") is None
    assert declaration_end(ends, 13, "method", ".bodyless()") == 15
    assert declaration_end(ends, 16, "class", "Nested") == 16
    assert declaration_end(ends, 2, "file", "Demo") is None


def test_ambiguous_or_broken_definition_is_not_extended() -> None:
    source = "class Demo { void f() {} void f(int value) {\n  consume(value);\n}}"
    ends = declaration_end_lines("Demo.java", source)
    assert declaration_end(ends, 1, "method", ".f()") is None

    broken = "class Demo {\n    int f() {\n        return 1;\n"
    ends = declaration_end_lines("Demo.java", broken)
    assert declaration_end(ends, 2, "method", ".f()") is None
    assert declaration_end_lines("Demo.unknown", source) == {}
    assert declaration_end_lines("Demo.java", source.replace("\n", "\r")) == {}


def test_java_anonymous_class_enum_body_and_method_references() -> None:
    source = dedent("""\
        enum Day {
            MONDAY {
                void run() {}
            };
            static Runnable create() {
                return new java.lang.Runnable() {
                    public void run() {}
                };
            }
            Runnable handler = this::run;
            abstract void run();
        }
        """)
    ends = declaration_end_lines("Day.java", source)

    assert declaration_end(ends, 2, "symbol", "MONDAY") == 4
    assert declaration_end(ends, 6, "class", "java.lang.Runnable") == 8
    assert declaration_end(ends, 10, "method", ".run()") is None


def test_typescript_wrappers_and_multiple_declarators() -> None:
    source = dedent("""\
        export const first = () => {
            return 1;
        }
        ;
        const a = () => {
            return 2;
        }, b = () => {
            return 3;
        };
        const handler = memoize(async () => {
            return 4;
        });
        const alias = handler;
        """)
    ends = declaration_end_lines("demo.ts", source)

    assert declaration_end(ends, 1, "function", "first()") == 4
    assert declaration_end(ends, 5, "function", "a()") == 7
    assert declaration_end(ends, 7, "function", "b()") == 9
    assert declaration_end(ends, 10, "function", "handler()") == 12
    assert declaration_end(ends, 13, "function", "alias()") is None


@pytest.mark.parametrize(
    ("path", "source", "label", "kind", "start", "end"),
    [
        ("demo.py", "@decorator\ndef run():\n    return 'ä'\n", "run()", "function", 2, 3),
        ("demo.rs", '#[inline]\nfn run() {\n    println!("x");\n}\n', "run()", "symbol", 2, 4),
        ("demo.cpp", "class Demo {\n}\n;\n", "Demo", "class", 1, 3),
        ("demo.c", "int run(\n    int value\n);\n", "run()", "function", 1, 3),
        ("demo.go", "package demo\nfunc Run() {\n    println(1)\n}\n", "Run()", "function", 2, 4),
        (
            "demo.ex",
            "defmodule Demo do\n  def run() do\n    1\n  end\nend\n",
            "run()",
            "symbol",
            2,
            4,
        ),
        (
            "Demo.vue",
            "<template>{{ x }}</template>\n<script>\nconst helper = () => 1;\n</script>\n"
            '<script setup lang="ts">\nexport function run(): number {\n  return helper();\n}\n'
            "</script>\n",
            "run()",
            "function",
            6,
            8,
        ),
    ],
)
def test_other_grammars_preserve_original_file_lines(
    path: str, source: str, label: str, kind: str, start: int, end: int
) -> None:
    assert declaration_end(declaration_end_lines(path, source), start, kind, label) == end


def test_real_graphify_nodes_are_enriched_in_canonical_handoff(tmp_path: Path) -> None:
    source = (
        "@Deprecated\npublic class Demo {\n"
        '    public void run() {\n        System.out.println("}");\n    }\n}\n\n'
        "// unrelated trailing line\n"
    )
    file = tmp_path / "Demo.java"
    file.write_text(source, encoding="utf-8")
    graph = extract([file], root=tmp_path, cache_root=tmp_path / "cache")
    assert (
        next(node for node in graph["nodes"] if node["label"] == ".run()")["source_location"]
        == "L3"
    )
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps(graph), encoding="utf-8")
    sources = tmp_path / "sources.jsonl"
    sources.write_text(
        json.dumps({"repoId": "repo", "commitSha": "a" * 40, "path": file.name, "content": source})
        + "\n",
        encoding="utf-8",
    )

    output = tmp_path / "handoff"
    handoff = write_relationship_handoff([graph_path], sources, output)
    result = {
        fact.name: (fact.source_span.start_line, fact.source_span.end_line)
        for fact in handoff.all_entities.values()
        if isinstance(fact, SymbolObservationFact)
    }

    assert result == {"Demo.java": (1, 1), "Demo": (1, 6), ".run()": (3, 5)}
    assert "#L3-L5" in (output / "entities.jsonl").read_text(encoding="utf-8")
    assert "declarationRanges" in (output / "snapshot-identity.json").read_text(encoding="utf-8")


def test_normalization_keeps_existing_ranges_and_typed_file_spans() -> None:
    path = "Demo.java"
    source = "class Demo {\n  int run() {\n    return 1;\n  }\n}\n"
    nodes = [
        {"id": "file", "type": "file", "source_file": path, "source_location": "L1"},
        {
            "id": "method",
            "type": "method",
            "label": ".run()",
            "source_file": path,
            "source_location": "L2-L3",
        },
    ]
    facts, _ = normalize_graphify_facts(
        {"nodes": nodes, "links": []},
        snapshot_id="snapshot",
        source_revisions={"repo": "a" * 40},
        source_line_counts={("repo", path): 5},
        declaration_ends={("repo", path): declaration_end_lines(path, source)},
        default_repo_id="repo",
    )
    assert all(isinstance(fact, SymbolObservationFact) for fact in facts)
    ends = {
        fact.kind: fact.source_span.end_line
        for fact in facts
        if isinstance(fact, SymbolObservationFact)
    }
    assert ends == {"file": 5, "method": 3}
