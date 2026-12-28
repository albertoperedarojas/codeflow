"""Index source paths for large projects without parsing their contents."""
import os
from collections import Counter, defaultdict
from pathlib import Path

CUDA = {'.cu', '.cuh'}
NATIVE = {'.c', '.cc', '.cpp', '.cxx', '.h', '.hh', '.hpp', '.hxx', '.inl'} | CUDA
SUPPORTED = {'.py', '.dart', '.kt', '.cs', '.ts', '.tsx', '.swift'} | NATIVE
SKIP = {'.git', '.dart_tool', 'build', '__pycache__', 'node_modules', '.next',
        'DerivedData', '.build', '.gradle', '.kotlin', '.idea', '.venv',
        'venv', 'env', 'dist', 'bin', 'obj', '.tox', '.mypy_cache',
        'site-packages', 'generated'}
DETAIL_LIMIT = 150
PAGE_SIZE = 80


def index_project(root):
    def source_paths():
        for base, dirs, names in os.walk(root, followlinks=False):
            base = Path(base)
            dirs[:] = sorted(d for d in dirs if d not in SKIP and not (base / d).is_symlink())
            for name in names:
                path = base / name
                if path.suffix.lower() in SUPPORTED | NATIVE and not path.is_symlink() and path.is_file():
                    yield path.relative_to(root)
    return index_paths(source_paths())


def index_paths(paths):
    counts, children, files = defaultdict(Counter), defaultdict(list), defaultdict(list)
    counts['.']
    for path in paths:
        path = Path(path)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('Source paths must be relative to the project.')
        ext = path.suffix.lower()
        if ext not in SUPPORTED | NATIVE:
            continue
        files[path.parent.as_posix()].append((path.name, ext))
        current = path.parent
        while True:
            counts[current.as_posix()][ext] += 1
            if current == Path('.'):
                break
            current = current.parent
    for rel in counts:
        if rel != '.':
            parent = Path(rel).parent.as_posix()
            children[parent].append(Path(rel).name)
    return counts, children, files


def overview_graph(root, index, page=0):
    counts, children, files = index
    total = counts['.']
    entries = [('folder', name) for name in sorted(children['.'])]
    entries += [('file', name) for name, _ in sorted(files['.'])]
    pages = max(1, (len(entries) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    nodes = []
    for kind, name in entries[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        if kind == 'folder':
            sub = counts[name]
            supported = sum(n for ext, n in sub.items() if ext in SUPPORTED)
            native = sum(sub.values()) - supported
            info = f'{sum(sub.values())} source files · {supported} supported · {native} native'
            roles = [{'type': 'folder', 'icon': '📁', 'label': 'Folder'}]
        else:
            ext = Path(name).suffix.lower()
            info = 'CUDA source' if ext in CUDA else 'C++/C source' if ext in NATIVE else 'Supported source file'
            roles = []
        nodes.append({'id': f'overview:{kind}:{name}', 'path': name, 'sub': name,
                      'displayName': name, 'label': name, 'kind': 'folderSummary' if kind == 'folder' else 'overviewFile',
                      'info': info, 'roles': roles, 'phase': 'overview',
                      **({'fileCount': sum(counts[name].values())} if kind == 'folder' else {}),
                      'x': 0, 'y': 0, 'z': 0})
    supported = sum(n for ext, n in total.items() if ext in SUPPORTED)
    native = sum(total.values()) - supported
    return {'nodes': nodes, 'edges': [], 'actions': [],
            'meta': {'project': str(root), 'language': 'Folder overview', 'files': sum(total.values()),
                     'overview': {'page': page, 'pages': pages, 'supported': supported, 'native': native,
                                  'cpp': sum(n for ext, n in total.items() if ext in NATIVE - CUDA),
                                  'cuda': sum(n for ext, n in total.items() if ext in CUDA),
                                  'canAnalyze': 0 < supported <= DETAIL_LIMIT}}}
