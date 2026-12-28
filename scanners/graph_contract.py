"""Shared graph boundary used by every language scanner and the visualizer."""

from typing import Any
from pathlib import Path
import re

SCHEMA_VERSION = 1

ROLE_RULES = [
    ('network', '🌐', 'Network/API call', re.compile(
        r'\b(?:fetch\s*\(|axios\.|http(?:s)?\.(?:get|post|put|delete|patch)\s*\(|URLSession\b|HttpClient\b|requests\.(?:get|post|put|delete)\s*\()', re.I)),
    ('database', '🗄️', 'Database access', re.compile(
        r'\b(?:DbContext\b|SaveChanges\s*\(|sqlite3?\b|SELECT\s+.+\s+FROM\b|\.query\s*\(|\.execute\s*\(|PrismaClient\b|drizzle\s*\()', re.I)),
    ('storage', '💾', 'File or local storage', re.compile(
        r'\b(?:File\.(?:read|write)|readFile\s*\(|writeFile\s*\(|SharedPreferences\b|UserDefaults\b|localStorage\b)', re.I)),
    ('message', '📨', 'Message or event bus', re.compile(
        r'\b(?:publish\s*\(|subscribe\s*\(|sendMessage\s*\(|KafkaProducer\b|ServiceBus\b|EventBus\b)', re.I)),
    ('ui', '🖥️', 'User interface', re.compile(
        r'\b(?:StatelessWidget\b|StatefulWidget\b|useState\s*\(|ReactDOM\b|createRoot\s*\(|@Composable\b|UIViewController\b|extends\s+Window\b)|from\s+[\'"]react[\'"]', re.I)),
]


def normalize_graph(graph: dict[str, Any], language: str, project: str) -> dict[str, Any]:
    """Fill shared metadata and reject malformed scanner output early."""
    if not isinstance(graph, dict):
        raise ValueError(f'{language} scanner returned a non-object graph')
    nodes = graph.get('nodes')
    edges = graph.get('edges')
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError(f'{language} scanner graph must contain node and edge lists')
    ids = set()
    for index, node in enumerate(nodes):
        if not isinstance(node, dict) or not isinstance(node.get('id'), str):
            raise ValueError(f'{language} scanner node {index} has no string id')
        if node['id'] in ids:
            raise ValueError(f'{language} scanner returned duplicate node id {node["id"]!r}')
        ids.add(node['id'])
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict) or edge.get('from') not in ids or edge.get('to') not in ids:
            raise ValueError(f'{language} scanner edge {index} refers to a missing node')
    meta = graph.get('meta')
    if not isinstance(meta, dict):
        meta = {}
    meta.update({'schemaVersion': SCHEMA_VERSION, 'language': language, 'project': project,
                 'files': len(nodes)})
    graph['meta'] = meta
    return graph


def annotate_roles(graph: dict[str, Any], project: str) -> dict[str, Any]:
    """Attach conservative role hints with source evidence to graph nodes."""
    root = Path(project).resolve()
    for node in graph['nodes']:
        rel = node.get('path') or node.get('sub')
        if not rel:
            continue
        parts = {part.lower() for part in Path(rel).parts}
        stem = Path(rel).stem.lower()
        if 'test' in parts or 'tests' in parts or stem.startswith('test_') or stem.endswith('_test'):
            continue
        source_path = (root / rel).resolve()
        if not source_path.is_relative_to(root) or not source_path.is_file():
            continue
        source = source_path.read_text(errors='replace')
        roles = []
        if node.get('entry') or re.search(r'\b(?:void|int|Future\s*<[^>]+>)?\s*main\s*\(', source):
            roles.append({'type': 'start', 'icon': '▶️', 'label': 'Likely start',
                          'confidence': 'high', 'evidence': 'Main entry point'})
        elif source_path.suffix == '.kt' and 'ComponentActivity' in source and re.search(r'\boverride\s+fun\s+onCreate\s*\(', source):
            roles.append({'type': 'start', 'icon': '▶️', 'label': 'Android activity entry',
                          'confidence': 'likely', 'evidence': 'ComponentActivity.onCreate'})
        for kind, icon, label, pattern in ROLE_RULES:
            # The rule definitions themselves contain every example token.
            if rel.replace('\\', '/').endswith('scanners/graph_contract.py'):
                continue
            match = pattern.search(source)
            if match:
                snippet = ' '.join(match.group(0).split())[:80]
                roles.append({'type': kind, 'icon': icon, 'label': label,
                              'confidence': 'likely', 'evidence': snippet})
        if roles:
            node['roles'] = roles
    return graph
