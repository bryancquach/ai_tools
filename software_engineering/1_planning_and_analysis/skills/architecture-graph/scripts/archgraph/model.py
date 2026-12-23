"""Data model for graph.json (schema 1).

Nodes are files (repo-relative path ids). Edges are typed: import | symbol | inherit | crosslang.
"""
import json
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional

SCHEMA = 1
TOOL_VERSION = "0.1.0"
ROLES = ("prod", "test", "generated", "vendored")
EDGE_TYPES = ("import", "symbol", "inherit", "crosslang")


@dataclass
class Node:
    id: str
    label: str
    lang: str
    kind: str
    role: str = "prod"
    component: str = ""
    loc: int = 0
    defs: List[dict] = field(default_factory=list)
    external: Dict[str, int] = field(default_factory=dict)
    flags: Dict[str, object] = field(default_factory=dict)  # language-specific: entry, abstract, ...


@dataclass
class Edge:
    src: str
    dst: str
    type: str
    weight: int = 1
    evidence: List[dict] = field(default_factory=list)
    via: Optional[str] = None
    names: List[str] = field(default_factory=list)  # symbol edges: most-used names
    attrs: Dict[str, object] = field(default_factory=dict)  # type_only, lazy, ...


@dataclass
class Graph:
    meta: dict = field(default_factory=dict)
    nodes: List[Node] = field(default_factory=list)
    edges: List[Edge] = field(default_factory=list)
    history: Optional[dict] = None
    errors: List[dict] = field(default_factory=list)

    def node_map(self):
        return {n.id: n for n in self.nodes}

    def edges_of(self, *types):
        return [e for e in self.edges if e.type in types]

    def to_json(self):
        return {
            "schema": SCHEMA,
            "meta": self.meta,
            "nodes": [_compact(asdict(n)) for n in self.nodes],
            "edges": [_compact(asdict(e)) for e in self.edges],
            "history": self.history,
            "errors": self.errors,
        }

    def dump(self, path):
        with open(path, "w") as fh:
            json.dump(self.to_json(), fh, indent=1, sort_keys=False)
            fh.write("\n")

    @classmethod
    def load(cls, path):
        with open(path) as fh:
            d = json.load(fh)
        if d.get("schema") != SCHEMA:
            raise ValueError("unsupported graph.json schema %r" % d.get("schema"))
        g = cls(meta=d.get("meta", {}), history=d.get("history"), errors=d.get("errors", []))
        g.nodes = [Node(**n) for n in d["nodes"]]
        g.edges = [Edge(**e) for e in d["edges"]]
        return g


def _compact(d):
    """Drop empty optional fields so graph.json stays readable."""
    return {k: v for k, v in d.items() if not (v in (None, [], {}) and k in ("via", "names", "attrs", "flags", "evidence"))}
