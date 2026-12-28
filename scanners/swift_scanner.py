"""
swift_scanner.py — Scans a Swift / SwiftUI project.

Finds:
  NODES  — one per .swift file
  EDGES  — class/struct/protocol inheritance and conformances
           (Swift has no file-level imports for internal modules,
            so edges come from type relationships)
"""

import re
from pathlib import Path
from typing import Any, List, Dict, Optional, Tuple

SKIP_DIRS = {'.git', 'DerivedData', '.build', 'Pods', 'Carthage',
             'xcuserdata', '.swiftpm', 'build'}

LAYER_COLORS = {
    'view':       ('#111c50', '#4466ff', '🖥'),
    'views':      ('#111c50', '#4466ff', '🖥'),
    'viewmodel':  ('#0d0d38', '#3344bb', '📦'),
    'viewmodels': ('#0d0d38', '#3344bb', '📦'),
    'model':      ('#0a1f0a', '#38a038', '🗃'),
    'models':     ('#0a1f0a', '#38a038', '🗃'),
    'service':    ('#201508', '#bb7718', '⚙️'),
    'services':   ('#201508', '#bb7718', '⚙️'),
    'repository': ('#200808', '#bb3818', '🔌'),
    'network':    ('#200808', '#cc4020', '🌐'),
    'extensions': ('#141414', '#787878', '🧩'),
}
DEFAULT_COLOR = ('#141414', '#787878', '📄')

PIPE_COLORS = {
    'inherits':   '#bb7718',
    'conforms':   '#4466ff',
    'uses':       '#38a038',
}

def node_id(path: Path, root: Path) -> str:
    return str(path.relative_to(root)).replace('/','_').replace('\\','_').replace('.swift','')

def node_label(path: Path) -> str:
    return path.stem.replace('_',' ')

def layer_of(path: Path) -> str:
    parts = {p.lower() for p in path.parts}
    for layer in LAYER_COLORS:
        if layer in parts:
            return layer
    stem = path.stem.lower()
    if 'view' in stem:    return 'view'
    if 'viewmodel' in stem: return 'viewmodel'
    if 'model' in stem:   return 'model'
    if 'service' in stem: return 'service'
    if 'repo' in stem:    return 'repository'
    return ''

def phase_of(path: Path, text: str) -> str:
    stem  = path.stem.lower()
    parts = {p.lower() for p in path.parts}
    if stem in ('appdelegate', 'scenedelegate', 'app', 'main',
                'dicontainer', 'coordinator', 'appcoordinator'):
        return 'composition'
    if any(p in parts for p in ('di', 'coordinators', 'config')):
        return 'composition'
    if any(k in stem for k in ('model', 'entity', 'enum', 'error',
                                'constant', 'type', 'protocol')):
        return 'compile'
    if 'protocol' in text[:500]:
        return 'compile'
    return 'runtime'

def collect_files(root: Path) -> List[Path]:
    files = []
    for f in root.rglob('*.swift'):
        if any(part in SKIP_DIRS for part in f.parts): continue
        if f.is_file() and not f.is_symlink():
            files.append(f)
    return files

def parse_types(text: str) -> List[dict]:
    """Extract struct/class/enum/protocol declarations."""
    types = []
    pattern = re.compile(
        r'\b(struct|class|enum|protocol|actor)\s+(\w+)'
        r'(?:\s*:\s*([\w,\s&]+?))?'
        r'\s*[{<]'
    )
    for m in pattern.finditer(text):
        conformances = []
        if m.group(3):
            conformances = [s.strip() for s in re.split(r'[,&]', m.group(3))]
        types.append({
            'kind': m.group(1),
            'name': m.group(2),
            'conformances': conformances,
        })
    return types

def scan(root: Path) -> Dict[str, Any]:
    files = collect_files(root)
    if not files:
        return {'nodes': [], 'edges': [], 'meta': {'language': 'Swift', 'project': str(root)}}

    type_to_file: Dict[str, Path] = {}
    file_texts:   Dict[str, str]  = {}
    for f in files:
        try:
            text = f.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            text = ''
        file_texts[str(f)] = text
        for t in parse_types(text):
            type_to_file[t['name']] = f

    nodes = []
    for f in files:
        nid   = node_id(f, root)
        layer = layer_of(f)
        col, bord, emoji = LAYER_COLORS.get(layer, DEFAULT_COLOR)
        text  = file_texts[str(f)]
        type_names = [t['name'] for t in parse_types(text)]
        info  = f.name
        if type_names:
            info += '\nTypes: ' + ', '.join(type_names[:5])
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

    def add_edge(frm, to, etype):
        if frm == to: return
        key = (frm, to, etype)
        if key in seen: return
        seen.add(key)
        edges.append({'from': frm, 'to': to, 'type': etype,
                      'col': PIPE_COLORS.get(etype,'#666'), 'dash': etype == 'conforms'})

    for f in files:
        nid  = node_id(f, root)
        text = file_texts[str(f)]
        for t in parse_types(text):
            for conf in t['conformances']:
                tf = type_to_file.get(conf)
                if tf:
                    etype = 'inherits' if t['kind']=='class' else 'conforms'
                    add_edge(nid, node_id(tf, root), etype)

    from .source_edges import add_source_edges
    add_source_edges(nodes, edges, {node_id(f, root): file_texts[str(f)] for f in files})

    return {
        'nodes': nodes, 'edges': edges,
        'meta': {'language': 'Swift', 'project': str(root), 'files': len(files)}
    }
