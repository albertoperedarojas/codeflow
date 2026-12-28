"""
typescript_scanner.py — Scans a TypeScript / JavaScript project.

Finds:
  NODES  — one per .ts / .tsx file
  EDGES  — import relationships, class extends/implements
"""

import re
from pathlib import Path
from typing import Any, List, Dict, Optional

SKIP_DIRS = {'.git', 'node_modules', 'dist', '.next', 'build', '__tests__',
             '.turbo', 'coverage', '.cache', 'out'}

LAYER_COLORS = {
    'components': ('#111c50', '#4466ff', '🧩'),
    'pages':      ('#111c50', '#5577ff', '🖥'),
    'hooks':      ('#0d0d38', '#3344bb', '🪝'),
    'services':   ('#0a1f0a', '#38a038', '⚙️'),
    'utils':      ('#141414', '#787878', '🛠'),
    'store':      ('#201508', '#bb7718', '📦'),
    'types':      ('#081808', '#28782a', '📖'),
    'api':        ('#200808', '#bb3818', '🔌'),
}
DEFAULT_COLOR = ('#141414', '#787878', '📄')

PIPE_COLORS = {
    'import':     '#4466ff',
    'extends':    '#bb7718',
    'implements': '#c04020',
}

def node_id(path: Path, root: Path) -> str:
    s = str(path.relative_to(root)).replace('/', '_').replace('\\','_')
    for ext in ('.tsx','.ts','.jsx','.js'):
        s = s.replace(ext, '')
    return s

def node_label(path: Path) -> str:
    stem = path.stem
    if stem == 'index':
        return path.parent.name.replace('_',' ').title()
    return stem.replace('_',' ').replace('-',' ').title()

def layer_of(path: Path) -> str:
    parts = {p.lower() for p in path.parts}
    for layer in LAYER_COLORS:
        if layer in parts:
            return layer
    return ''

def phase_of(path: Path, text: str) -> str:
    stem  = path.stem.lower()
    parts = {p.lower() for p in path.parts}
    if stem in ('main', 'app', 'index', 'bootstrap', 'server',
                'config', 'di', 'container', 'provider', 'module'):
        return 'composition'
    if any(p in parts for p in ('config', 'di', 'providers', 'modules')):
        return 'composition'
    if any(k in stem for k in ('type', 'types', 'interface', 'enum',
                                'constant', 'error', 'exception', 'model')):
        return 'compile'
    if 'types' in parts or 'interfaces' in parts:
        return 'compile'
    return 'runtime'

def collect_files(root: Path) -> List[Path]:
    exts = {'.ts','.tsx'}
    files = []
    for f in root.rglob('*'):
        if f.suffix not in exts: continue
        if f.stem.endswith('.d'): continue          # skip .d.ts
        if any(part in SKIP_DIRS for part in f.parts): continue
        if f.is_file() and not f.is_symlink():
            files.append(f)
    return files

def resolve_import(raw: str, this_file: Path, files: List[Path], root: Path) -> str:
    """Try to resolve a relative or alias import to a node_id."""
    if not raw.startswith('.'):
        return None   # external package — skip
    base = (this_file.parent / raw).resolve()
    # try with extensions
    for ext in ('', '.ts', '.tsx', '/index.ts', '/index.tsx'):
        candidate = Path(str(base) + ext)
        if candidate in files:
            return node_id(candidate, root)
    return None

def parse_imports(text: str, this_file: Path, files: List[Path], root: Path) -> List[str]:
    results = []
    file_set = set(files)
    # import ... from '...'  /  export ... from '...'  /  import('...')
    for m in re.finditer(r"""(?:import|export)\s+.*?from\s+['"]([^'"]+)['"]""", text, re.DOTALL):
        nid = resolve_import(m.group(1), this_file, file_set, root)
        if nid:
            results.append(nid)
    return results

def parse_classes(text: str) -> List[dict]:
    classes = []
    for m in re.finditer(
        r'\bclass\s+(\w+)'
        r'(?:\s+extends\s+(\w+))?'
        r'(?:\s+implements\s+([\w,\s]+?))?'
        r'\s*[{<]', text
    ):
        classes.append({
            'name':       m.group(1),
            'extends':    m.group(2),
            'implements': [s.strip() for s in m.group(3).split(',')] if m.group(3) else [],
        })
    return classes

def scan(root: Path) -> Dict[str, Any]:
    files = collect_files(root)
    if not files:
        return {'nodes': [], 'edges': [], 'meta': {'language': 'TypeScript', 'project': str(root)}}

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

    edges = []
    seen  = set()
    file_set = set(files)

    def add_edge(frm, to, etype):
        if frm == to: return
        key = (frm, to, etype)
        if key in seen: return
        seen.add(key)
        edges.append({'from': frm, 'to': to, 'type': etype,
                      'col': PIPE_COLORS.get(etype, '#666'), 'dash': etype != 'extends'})

    for f in files:
        nid  = node_id(f, root)
        text = file_texts[str(f)]
        for target in parse_imports(text, f, file_set, root):
            add_edge(nid, target, 'import')
        for cls in parse_classes(text):
            if cls['extends']:
                tf = class_to_file.get(cls['extends'])
                if tf: add_edge(nid, node_id(tf, root), 'extends')
            for iface in cls['implements']:
                tf = class_to_file.get(iface)
                if tf: add_edge(nid, node_id(tf, root), 'implements')

    from .source_edges import add_source_edges
    add_source_edges(nodes, edges, {node_id(f, root): file_texts[str(f)] for f in files})

    return {
        'nodes': nodes, 'edges': edges,
        'meta': {'language': 'TypeScript', 'project': str(root), 'files': len(files)}
    }
