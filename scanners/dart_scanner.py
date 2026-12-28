"""
dart_scanner.py — Scans a Dart/Flutter project.

What it finds:
  NODES  — one per .dart file (simplified to class name or file stem)
  EDGES  — import relationships + class-level call detection

Edge types:
  import   — file A imports file B
  extends  — class A extends B
  implements — class A implements B
  calls    — class A calls a method on class B (heuristic)
"""

import re
from pathlib import Path
from typing import Any, List, Dict, Optional, Tuple

# folders to skip
SKIP_DIRS = {'.dart_tool','build','.git','.idea','DerivedData','.build','generated'}

# colors per layer (detected from path segments)
LAYER_COLORS = {
    'presentation': ('#111c50', '#4466ff', '🖥'),
    'application':  ('#201508', '#bb7718', '⚙️'),
    'domain':       ('#0a1f0a', '#38a038', '🧠'),
    'data':         ('#180a08', '#7a2a10', '💾'),
    'shared':       ('#0d0d38', '#3344bb', '📦'),
}
DEFAULT_COLOR = ('#141414', '#787878', '📄')

PIPE_COLORS = {
    'import':     '#4466ff',
    'extends':    '#bb7718',
    'implements': '#c04020',
    'calls':      '#38a038',
    'wires':      '#888888',
    'creates':    '#666688',
}

def layer_of(path: Path) -> str:
    parts = {p.lower() for p in path.parts}
    for layer in LAYER_COLORS:
        if layer in parts:
            return layer
    return ''

def phase_of(path: Path, text: str) -> str:
    """
    Classify a file into one of three phases:
      compile     — pure type/vocabulary definitions (no I/O, no wiring)
      composition — wires the app together (main, composition root, DI)
      runtime     — handles live requests (use cases, controllers, presenters)
    """
    stem  = path.stem.lower()
    parts = {p.lower() for p in path.parts}

    # composition root signals
    if stem in ('main', 'composition', 'app', 'di', 'injector', 'bootstrap'):
        return 'composition'
    if 'composition' in parts or 'di' in parts or 'injection' in parts:
        return 'composition'

    # vocabulary / type files  → compile
    layer = layer_of(path)
    if layer == 'domain':
        # domain files that are purely types (decisions, models, entities)
        # heuristic: no async, no repository usage
        if 'async' not in text and 'await' not in text and 'repository' not in text.lower():
            return 'compile'
    if any(k in stem for k in ('decision', 'model', 'entity', 'value_object',
                                'exception', 'error', 'event', 'state', 'enum')):
        return 'compile'

    # data layer → composition (wiring real storage)
    if layer == 'data':
        return 'composition'

    # everything else is runtime
    return 'runtime'

def node_id(path: Path, root: Path) -> str:
    return str(path.relative_to(root)).replace('/', '_').replace('\\','_').replace('.dart','')

def node_label(path: Path) -> str:
    return path.stem.replace('_', ' ').title()

def collect_files(root: Path):
    files = []
    for f in root.rglob('*.dart'):
        if any(part in SKIP_DIRS for part in f.parts):
            continue
        if f.is_file() and not f.is_symlink():
            files.append(f)
    return files

def parse_imports(text: str, this_file: Path, all_files: List[Path], root: Path) -> List[str]:
    """Return node_ids this file imports (project-local only)."""
    targets = []
    for uri in re.findall(r"""^\s*import\s+['"]([^'"]+\.dart)['"]""", text, re.M):
        if uri.startswith('package:'):
            suffix = uri.split('/', 1)[-1]
            matches = [f for f in all_files if f.as_posix().endswith('/' + suffix)]
        else:
            matches = [f for f in all_files if f == (this_file.parent / uri).resolve()]
        if len(matches) == 1:
            targets.append(node_id(matches[0], root))
    return targets

def parse_classes(text: str) -> List[dict]:
    """Extract class declarations with extends/implements."""
    classes = []
    pattern = re.compile(
        r'\b(abstract\s+final\s+class|abstract\s+class|final\s+class|sealed\s+class|class|enum)\s+'
        r'(\w+)'
        r'(?:\s+extends\s+(\w+))?'
        r'(?:\s+implements\s+([\w,\s]+?))?'
        r'(?:\s+with\s+([\w,\s]+?))?'
        r'\s*[{<]'
    )
    for m in pattern.finditer(text):
        classes.append({
            'name':       m.group(2),
            'extends':    m.group(3),
            'implements': [s.strip() for s in m.group(4).split(',')] if m.group(4) else [],
        })
    return classes

def scan(root: Path) -> Dict[str, Any]:
    files = collect_files(root)
    if not files:
        return {'nodes': [], 'edges': [], 'meta': {'language': 'Dart', 'project': str(root)}}

    # build class→file index
    class_to_file: Dict[str, Path] = {}
    file_classes:  dict[str, List[str]] = {}  # node_id → class names

    file_texts: Dict[str, str] = {}
    for f in files:
        try:
            text = f.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            text = ''
        file_texts[str(f)] = text
        nid = node_id(f, root)
        cls_list = [c['name'] for c in parse_classes(text)]
        file_classes[nid] = cls_list
        for c in cls_list:
            class_to_file[c] = f

    # ── NODES ────────────────────────────────────────────────────────────────
    nodes = []
    for f in files:
        nid   = node_id(f, root)
        layer = layer_of(f)
        col, bord, emoji = LAYER_COLORS.get(layer, DEFAULT_COLOR)
        cls_names = file_classes.get(nid, [])
        label = node_label(f)
        info  = f.name + '\n'
        if cls_names:
            info += 'Classes: ' + ', '.join(cls_names)
        if layer:
            info += f'\nLayer: {layer}'
        nodes.append({
            'id':    nid,
            'label': label,
            'sub': f.name, 'path': f.relative_to(root).as_posix(),
            'col':   col,
            'bord':  bord,
            'emoji': emoji,
            'info':  info,
            'phase': phase_of(f, file_texts.get(str(f), '')),
            'x': 0, 'y': 0, 'z': 0,
        })

    # ── EDGES ────────────────────────────────────────────────────────────────
    edges = []
    seen  = set()

    def add_edge(frm, to, etype):
        if frm == to:
            return
        key = (frm, to, etype)
        if key in seen:
            return
        seen.add(key)
        edges.append({
            'from':  frm,
            'to':    to,
            'type':  etype,
            'col':   PIPE_COLORS.get(etype, '#666666'),
            'dash':  etype in ('import', 'implements'),
        })

    for f in files:
        nid  = node_id(f, root)
        text = file_texts[str(f)]
        for target_nid in parse_imports(text, f, files, root):
            add_edge(nid, target_nid, 'import')

        # extends / implements
        for cls in parse_classes(text):
            if cls['extends']:
                target_file = class_to_file.get(cls['extends'])
                if target_file:
                    add_edge(nid, node_id(target_file, root), 'extends')
            for iface in cls['implements']:
                target_file = class_to_file.get(iface)
                if target_file:
                    add_edge(nid, node_id(target_file, root), 'implements')

    from .source_edges import add_source_edges
    from .flutter_actions import find_flutter_actions
    sources = {node_id(f, root): file_texts[str(f)] for f in files}
    add_source_edges(nodes, edges, sources)
    actions = find_flutter_actions(sources, edges, {node_id(f, root): f for f in files})

    return {
        'nodes':  nodes,
        'edges':  edges,
        'actions': actions,
        'meta': {
            'language': 'Dart',
            'project':  str(root),
            'files':    len(files),
        }
    }
