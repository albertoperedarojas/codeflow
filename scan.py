#!/usr/bin/env python3
"""
scan.py — Universal code graph scanner
Usage: python3 scan.py <project_folder> [--out graph.json]

Detects supported languages and combines their graphs.
Outputs graph.json that flow-visualizer.html can load.
"""

import sys
import os
import json
import argparse
from pathlib import Path

# ── import the language scanners ──────────────────────────────────────────────
from scanners.dart_scanner       import scan as scan_dart
from scanners.python_scanner     import scan as scan_python
from scanners.typescript_scanner import scan as scan_typescript
from scanners.swift_scanner      import scan as scan_swift
from scanners.kotlin_scanner     import scan as scan_kotlin

from scanners.csharp_scanner import scan as scan_csharp, collect_files as collect_csharp
from scanners.graph_contract import normalize_graph, annotate_roles
from scanners.class_graph import build_class_graph
from scanners.android_structure import add_android_structure
from scanners.project_overview import index_project, overview_graph, SUPPORTED, DETAIL_LIMIT
from scanners.native_scanner import scan as scan_native, EXTENSIONS as NATIVE_EXTENSIONS

SCANNERS = {
    '.kt': scan_kotlin,
    '.cs': scan_csharp,
    '.dart':  scan_dart,
    '.py':    scan_python,
    '.ts':    scan_typescript,
    '.tsx':   scan_typescript,
    '.swift': scan_swift,
}

LANGUAGE_NAMES = {
    '.kt': 'Kotlin',
    '.cs': 'C#',
    '.dart':  'Dart',
    '.py':    'Python',
    '.ts':    'TypeScript',
    '.tsx':   'TypeScript (React)',
    '.swift': 'Swift',
}
for ext in sorted(NATIVE_EXTENSIONS):
    SCANNERS[ext] = scan_native
    LANGUAGE_NAMES[ext] = 'C++ / CUDA'

def detect_language(root: Path) -> str:
    """Count source files per extension and pick the winner."""
    counts = {}
    for ext in SCANNERS:
        files = collect_csharp(root) if ext == '.cs' else list(root.rglob(f'*{ext}'))
        # ignore build/cache folders
        files = [f for f in files if f.is_file() and not f.is_symlink() and not any(
            part in f.parts for part in
            ['.dart_tool', 'build', '__pycache__', 'node_modules', '.git',
             '.idea', 'dist', '.next', 'DerivedData', '.build']
        )]
        if files:
            counts[ext] = len(files)
    if not counts:
        return ''
    return max(counts, key=counts.get)

def detect_languages(root: Path, indexed_counts=None) -> list[str]:
    """Return one representative extension per scanner found in the project."""
    found = []
    seen = set()
    for ext in SCANNERS:
        if ext in NATIVE_EXTENSIONS and indexed_counts is not None:
            files = [True] if indexed_counts.get(ext) else []
        else:
            files = collect_csharp(root) if ext == '.cs' else list(root.rglob(f'*{ext}'))
        if files == [True]:
            if SCANNERS[ext] not in seen:
                found.append(ext)
                seen.add(SCANNERS[ext])
            continue
        files = [f for f in files if f.is_file() and not f.is_symlink() and not any(
            part in f.relative_to(root).parts for part in
            ['.dart_tool', 'build', '__pycache__', 'node_modules', '.git',
             '.idea', '.gradle', '.kotlin', 'generated', 'dist', '.next', 'DerivedData', '.build', 'bin', 'obj'])]
        scanner = SCANNERS[ext]
        if files and scanner not in seen:
            found.append(ext)
            seen.add(scanner)
    return found

def merge_graphs(graphs: list[dict], languages: list[str], project: str) -> dict:
    """Merge scanner results while namespacing IDs to prevent cross-language collisions."""
    nodes, edges, summaries, actions = [], [], [], []
    for graph, language in zip(graphs, languages):
        mapping = {node['id']: language.lower().replace(' ', '-')+'::'+node['id']
                   for node in graph['nodes']}
        for node in graph['nodes']:
            nodes.append({**node, 'id': mapping[node['id']], 'language': language})
        for edge in graph['edges']:
            updated = dict(edge)
            updated['from'] = mapping[edge['from']]
            updated['to'] = mapping[edge['to']]
            edges.append(updated)
        def map_action(value):
            if isinstance(value, list):
                return [map_action(item) for item in value]
            if isinstance(value, dict):
                return {key: mapping.get(item, item) if key in ('from', 'to', 'file') and isinstance(item, str)
                        else map_action(item) for key, item in value.items()}
            return value
        actions.extend(map_action(action) for action in graph.get('actions', []))
        summaries.append(graph.get('meta', {}))
    return normalize_graph({'nodes': nodes, 'edges': edges, 'actions': actions,
                            'meta': {'languages': languages, 'scannerMeta': summaries}},
                           ', '.join(languages), project)

def main():
    parser = argparse.ArgumentParser(description='Scan a project and output a graph.json for the flow visualizer.')
    parser.add_argument('project', help='Path to the project folder')
    parser.add_argument('--out',   default='graph.json', help='Output file (default: graph.json)')
    parser.add_argument('--lang',  default='',  help='Scan one language only: kotlin | dart | python | typescript | swift | csharp')
    parser.add_argument('--analyze', action='store_true', help='Analyze source files even for a large folder')
    parser.add_argument('--overview-page', type=int, default=None, help='Show a folder overview page')
    args = parser.parse_args()

    root = Path(args.project).resolve()
    if not root.exists():
        print(f'ERROR: folder not found: {root}')
        sys.exit(1)

    index = index_project(root)
    counts = index[0]['.']
    supported = sum(n for ext, n in counts.items() if ext in SUPPORTED)
    total = sum(counts.values())
    if args.overview_page is not None or (not args.analyze and total > DETAIL_LIMIT) or (total and not supported):
        graph = overview_graph(root, index, args.overview_page or 0)
        if args.out == '-':
            print(json.dumps(graph))
        else:
            Path(args.out).write_text(json.dumps(graph, indent=2))
            print(f'Folder overview: {total} source files · {Path(args.out).resolve()}')
        return

    # detect or force language
    if args.lang:
        ext_map = {'kotlin':'.kt','kt':'.kt','csharp':'.cs','cs':'.cs','c#':'.cs','dart':'.dart','python':'.py','typescript':'.ts','swift':'.swift',
                   'cpp':'.cpp','c++':'.cpp','cuda':'.cu','cu':'.cu','c':'.c'}
        ext = ext_map.get(args.lang.lower(), '')
        if not ext:
            print(f'ERROR: unknown language "{args.lang}". Choose: kotlin dart python typescript swift csharp')
            sys.exit(1)
    else:
        exts = detect_languages(root, counts)
        if not exts:
            print('ERROR: no supported source files found.')
            print('Supported: .kt .dart .py .ts/.tsx .swift .cs .cpp/.hpp .cu/.cuh')
            sys.exit(1)

    if args.lang:
        exts = [ext]
    langs = [LANGUAGE_NAMES[e] for e in exts]
    if args.out != '-':
        print(f'Detected languages: {", ".join(langs)}')
        print(f'Project root      : {root}')

    try:
        parts = [normalize_graph(SCANNERS[e](root), LANGUAGE_NAMES[e], str(root)) for e in exts]
        graph = parts[0] if len(parts) == 1 else merge_graphs(parts, langs, str(root))
        graph['meta']['nativeFilesSkipped'] = total - supported
        graph = annotate_roles(graph, str(root))
        graph['classGraph'] = build_class_graph(graph, str(root))
        add_android_structure(graph, root)
    except (RuntimeError, ValueError) as error:
        print('ERROR:', error)
        sys.exit(1)

    if args.out == '-':
        print(json.dumps(graph))
        return
    out_path = Path(args.out)
    out_path.write_text(json.dumps(graph, indent=2))

    print(f'Nodes             : {len(graph["nodes"])}')
    print(f'Edges             : {len(graph["edges"])}')
    print(f'Output            : {out_path.resolve()}')
    print()
    print('Open flow-visualizer.html in your browser.')
    print('It will auto-load the graph.json from the same folder.')

if __name__ == '__main__':
    main()
