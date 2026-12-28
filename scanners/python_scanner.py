"""
python_scanner.py — Scans a Python project.

Finds:
  NODES  — one per .py file
  EDGES  — import / from-import relationships, class inheritance
"""

import re
from pathlib import Path
from typing import Any, List, Dict, Optional, Tuple

SKIP_DIRS = {'__pycache__', '.git', 'venv', '.venv', 'env', 'dist',
             'build', 'node_modules', '.tox', '.mypy_cache', 'site-packages'}

LAYER_COLORS = {
    'models':     ('#0a1f0a', '#38a038', '🗃'),
    'views':      ('#111c50', '#4466ff', '🖥'),
    'controllers':('#201508', '#bb7718', '⚙️'),
    'services':   ('#0d0d38', '#3344bb', '🔧'),
    'utils':      ('#141414', '#787878', '🛠'),
    'tests':      ('#1a0a00', '#884422', '🧪'),
}
DEFAULT_COLOR = ('#141414', '#787878', '📄')

PIPE_COLORS = {
    'import':   '#4466ff',
    'from':     '#5577cc',
    'inherits': '#bb7718',
}

def node_id(path: Path, root: Path) -> str:
    return str(path.relative_to(root)).replace('/', '_').replace('\\', '_').replace('.py', '')

def node_label(path: Path) -> str:
    return path.stem.replace('_', ' ').title()

def layer_of(path: Path) -> str:
    parts = {p.lower() for p in path.parts}
    for layer in LAYER_COLORS:
        if layer in parts:
            return layer
    return ''

def phase_of(path: Path, text: str) -> str:
    stem  = path.stem.lower()
    parts = {p.lower() for p in path.parts}
    if stem in ('main', 'app', 'wsgi', 'asgi', 'settings', 'config',
                'bootstrap', 'factory', 'container', 'di'):
        return 'composition'
    if any(p in parts for p in ('migrations', 'config', 'settings')):
        return 'composition'
    if any(k in stem for k in ('model', 'schema', 'entity', 'enum',
                                'exception', 'error', 'type', 'constant')):
        return 'compile'
    if 'test' in parts or stem.startswith('test_') or stem.endswith('_test'):
        return 'runtime'
    return 'runtime'

def collect_files(root: Path) -> List[Path]:
    files = []
    for f in root.rglob('*.py'):
        if any(part in SKIP_DIRS for part in f.parts):
            continue
        if f.is_file() and not f.is_symlink():
            files.append(f)
    return files

def build_module_index(files: List[Path], root: Path) -> Dict[str, str]:
    """Map module dotted-name → node_id."""
    idx = {}
    for f in files:
        rel  = f.relative_to(root)
        mods = list(rel.with_suffix('').parts)
        dotted = '.'.join(mods)
        idx[dotted] = node_id(f, root)
        # also map just the stem for short imports
        idx[mods[-1]] = node_id(f, root)
    return idx

def parse_imports(text: str, mod_idx: Dict[str, str]) -> list[tuple[str,str]]:
    """Return [(target_node_id, edge_type)] from import statements."""
    results = []
    # import foo.bar
    for m in re.finditer(r'^import\s+([\w.]+)', text, re.MULTILINE):
        mod = m.group(1)
        nid = mod_idx.get(mod) or mod_idx.get(mod.split('.')[-1])
        if nid:
            results.append((nid, 'import'))
    # from foo.bar import baz
    for m in re.finditer(r'^from\s+([\w.]+)\s+import', text, re.MULTILINE):
        mod = m.group(1).lstrip('.')
        nid = mod_idx.get(mod) or mod_idx.get(mod.split('.')[-1])
        if nid:
            results.append((nid, 'from'))
    return results

def parse_classes(text: str) -> List[dict]:
    classes = []
    for m in re.finditer(r'^class\s+(\w+)\s*(?:\(([^)]*)\))?', text, re.MULTILINE):
        bases = [b.strip() for b in m.group(2).split(',')] if m.group(2) else []
        classes.append({'name': m.group(1), 'bases': bases})
    return classes

def scan(root: Path) -> Dict[str, Any]:
    files = collect_files(root)
    if not files:
        return {'nodes': [], 'edges': [], 'meta': {'language': 'Python', 'project': str(root)}}

    mod_idx = build_module_index(files, root)

    # class → file index
    class_to_file: Dict[str, Path] = {}
    file_texts:    Dict[str, str]  = {}
    for f in files:
        try:
            text = f.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            text = ''
        file_texts[str(f)] = text
        for cls in parse_classes(text):
            class_to_file[cls['name']] = f

    # ── NODES ────────────────────────────────────────────────────────────────
    nodes = []
    for f in files:
        nid   = node_id(f, root)
        layer = layer_of(f)
        col, bord, emoji = LAYER_COLORS.get(layer, DEFAULT_COLOR)
        text  = file_texts[str(f)]
        cls_names = [c['name'] for c in parse_classes(text)]
        info  = f.name
        if cls_names:
            info += '\nClasses: ' + ', '.join(cls_names[:5])
        if layer:
            info += f'\nLayer: {layer}'
        nodes.append({
            'id': nid, 'label': node_label(f), 'sub': f.name, 'path': f.relative_to(root).as_posix(),
            'col': col, 'bord': bord, 'emoji': emoji, 'info': info,
            'phase': phase_of(f, file_texts.get(str(f), '')),
            'x': 0, 'y': 0, 'z': 0,
        })

    # ── EDGES ────────────────────────────────────────────────────────────────
    edges = []
    seen  = set()

    def add_edge(frm, to, etype):
        if frm == to: return
        key = (frm, to, etype)
        if key in seen: return
        seen.add(key)
        edges.append({'from': frm, 'to': to, 'type': etype,
                      'col': PIPE_COLORS.get(etype, '#666'), 'dash': etype != 'inherits'})

    for f in files:
        nid  = node_id(f, root)
        text = file_texts[str(f)]
        for target, etype in parse_imports(text, mod_idx):
            add_edge(nid, target, etype)
        for cls in parse_classes(text):
            for base in cls['bases']:
                tf = class_to_file.get(base)
                if tf:
                    add_edge(nid, node_id(tf, root), 'inherits')

    from .source_edges import add_source_edges
    add_source_edges(nodes, edges, {node_id(f, root): file_texts[str(f)] for f in files})

    return {
        'nodes': nodes, 'edges': edges,
        'meta': {'language': 'Python', 'project': str(root), 'files': len(files)}
    }
