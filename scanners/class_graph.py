"""Build a source-linked class view alongside the file graph.

References are resolved only when a name identifies a single declaration.
The file graph remains available for action playback and file views.
"""
import ast
from collections import defaultdict
from pathlib import Path
import re

from .injection import closing
from .source_edges import mask

DECL = re.compile(r'\b(class|interface|struct|enum|protocol|actor|record)\s+([A-Za-z_]\w*)')


def declarations(source, suffix):
    from .native_scanner import EXTENSIONS, declarations as native_declarations
    if suffix in EXTENSIONS:
        return native_declarations(source)
    if suffix == '.kt':
        from .kotlin_scanner import declarations as kotlin_declarations
        return kotlin_declarations(source)
    if suffix == '.py':
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        masked_lines = mask(source, True).splitlines()
        return [{'name': n.name, 'kind': 'class', 'line': n.lineno,
                 'end': n.end_lineno or n.lineno,
                 'bases': [('extends', b.id) for b in n.bases if isinstance(b, ast.Name)],
                 'bodyLine': n.lineno,
                 'body': '\n'.join(masked_lines[n.lineno-1:n.end_lineno])}
                for n in tree.body if isinstance(n, ast.ClassDef)]
    code = mask(source, False)
    result = []
    for match in DECL.finditer(code):
        opening = code.find('{', match.end())
        if opening < 0 or opening-match.end() > 500 or ';' in code[match.end():opening]:
            continue
        end = closing(code, opening)
        if end is None:
            continue
        header = code[match.end():opening]
        bases = []
        for kind, pattern in [('extends', r'\bextends\s+(.+?)(?=\bimplements\b|\bwith\b|$)'),
                              ('implements', r'\bimplements\s+(.+?)(?=\bwith\b|$)')]:
            section = re.search(pattern, header, re.S)
            if section:
                bases.extend((kind, name) for name in re.findall(r'(?:^|,)\s*(\w+)', section[1]))
        colon = re.match(r'\s*(?:<[^>]*>\s*)?:\s*(.+)', header, re.S)
        if colon and not bases:
            bases.extend(('base', name) for name in re.findall(r'(?:^|,)\s*(\w+)', colon[1]))
        result.append({'name': match[2], 'kind': match[1],
                       'line': code.count('\n', 0, match.start())+1,
                       'end': code.count('\n', 0, end)+1, 'bases': bases,
                       'bodyLine': code.count('\n', 0, opening)+1, 'body': code[opening+1:end]})
    return result


def build_class_graph(graph, project):
    root = Path(project).resolve()
    files = {n['id']: n for n in graph['nodes']}
    by_file, by_name = defaultdict(list), defaultdict(list)
    nodes, edges, seen = [], [], set()
    for fid, file in files.items():
        path = (root / (file.get('path') or file.get('sub') or '')).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        source = path.read_text(errors='replace')
        for decl in declarations(source, path.suffix.lower()):
            cid = f'{fid}::type::{decl["name"]}@{decl["line"]}'
            node = {**file, 'id': cid, 'fileId': fid, 'label': decl['name'],
                    'sub': path.name, 'line': decl['line'], 'kind': decl['kind'],
                    'entry': False, 'info': f'{decl["kind"]} · line {decl["line"]}'}
            node.pop('roles', None)
            nodes.append(node)
            record = {**decl, 'id': cid, 'file': fid}
            by_file[fid].append(record)
            by_name[decl['name']].append(record)

    modules = {}
    def module(fid):
        if fid not in modules:
            file = files[fid]
            cid = fid+'::module'
            modules[fid] = cid
            nodes.append({**file, 'id': cid, 'fileId': fid, 'kind': 'module', 'line': 1,
                          'label': (file.get('label') or file.get('sub') or fid)+' · module'})
        return modules[fid]

    def resolve(name, fid=None):
        candidates = by_name.get(name, [])
        local = [r for r in candidates if r['file']==fid]
        return local[0] if len(local)==1 else candidates[0] if len(candidates)==1 else None

    def link(a, b, kind, **extra):
        key = (a, b, kind)
        if a != b and key not in seen:
            seen.add(key)
            edges.append({'from': a, 'to': b, 'type': kind, **extra})

    def owner_at(fid, line):
        owners = [r for r in by_file[fid] if r['line'] <= line <= r['end']]
        return min(owners, key=lambda r: r['end']-r['line']) if owners else None

    # Resolve simple typed fields and parameters within their declaring class.
    # Ambiguous names are left unresolved so the file view can retain them.
    bindings = {}
    for records in list(by_file.values()):
        for record in records:
            fields = defaultdict(set)
            for typ, var in re.findall(r'\b([A-Z]\w*)\??[ \t]+([A-Za-z_]\w*)', record['body']):
                target = resolve(typ, record['file'])
                if target:
                    fields[var].add(target['id'])
            for var, typ in re.findall(r'\b([A-Za-z_]\w*)\s*:\s*([A-Z]\w*)', record['body']):
                target = resolve(typ, record['file'])
                if target:
                    fields[var].add(target['id'])
            bindings[record['id']] = {var: next(iter(ids)) for var, ids in fields.items() if len(ids)==1}
    records_by_id = {r['id']: r for records in by_file.values() for r in records}

    def receiver_target(owner, receiver):
        if owner and receiver in bindings.get(owner['id'], {}):
            return records_by_id[bindings[owner['id']][receiver]]
        return resolve(receiver, owner['file'] if owner else None)

    for fid, records in list(by_file.items()):
        for decl in records:
            bases = set()
            for kind, name in decl['bases']:
                target = resolve(name, fid)
                if not target:
                    continue
                if kind == 'base':
                    kind = 'implements' if target['kind'] in ('interface', 'protocol') else 'extends'
                if kind == 'extends' and decl['kind'] == 'protocol':
                    kind = 'conforms'
                link(decl['id'], target['id'], kind)
                bases.add(name)
            referenced = set()
            for word in re.finditer(r'\b[A-Za-z_]\w*\b', decl['body']):
                name = word[0]
                if name in bases or name in referenced:
                    continue
                target = resolve(name, fid)
                if target and target['kind'] not in ('function', 'kernel'):
                    referenced.add(name)
                    line = decl['bodyLine'] + decl['body'].count('\n', 0, word.start())
                    link(decl['id'], target['id'], 'usesType', line=line)
    for fid in files:
        if not by_file[fid]:
            module(fid)

    for edge in graph['edges']:
        if edge.get('native'):
            if edge.get('type') == 'import':
                link(module(edge['from']), module(edge['to']), 'import')
            elif edge.get('type') in ('calls', 'launches', 'creates'):
                owner = owner_at(edge['from'], edge.get('line') or 1)
                target = resolve(edge.get('targetSymbol', ''), edge['to'])
                src = owner['id'] if owner else module(edge['from'])
                dst = target['id'] if target and target['file']==edge['to'] else module(edge['to'])
                link(src, dst, edge['type'], label=edge.get('label'), line=edge.get('line'))
            continue
        if edge.get('type') in ('import', 'from') and not by_file[edge['from']]:
            target = by_file[edge['to']][0]['id'] if len(by_file[edge['to']])==1 else module(edge['to'])
            link(module(edge['from']), target, 'import')
        if edge.get('type') in ('calls', 'callback', 'uses'):
            fid, tid = edge['from'], edge['to']
            line = edge.get('line') or 1
            owner = owner_at(fid, line)
            label = edge.get('resolvedCall') or edge.get('label') or ''
            match = re.search(r'(?:^|:\s*|await\s+)(?:this\.)?(\w+)\.', label)
            target = receiver_target(owner, match[1]) if match else None
            if not target or target['file'] != tid:
                target = by_file[tid][0] if len(by_file[tid])==1 else None
            if target:
                details = {k: edge[k] for k in ('label', 'line', 'returnType', 'resolvedCall',
                                                'methodKey', 'handler', 'event', 'method') if k in edge}
                edges.append({'from': owner['id'] if owner else module(fid), 'to': target['id'],
                              'type': edge['type'], **details})
        if edge.get('type') not in ('creates', 'wires', 'inject'):
            continue
        fid, tid = edge['from'], edge['to']
        line = edge.get('line') or 1
        owner_record = owner_at(fid, line)
        owner = owner_record['id'] if owner_record else module(fid)
        name = edge.get('constructorName') or (re.match(r'(\w+)\s*\(', edge.get('label') or '') or [None, ''])[1]
        targets = [r for r in by_file[tid] if r['name']==name]
        target = targets[0] if len(targets)==1 else by_file[tid][0] if len(by_file[tid])==1 else None
        if not target:
            continue
        details = {k: edge[k] for k in ('constructorName', 'injections', 'implementations') if k in edge}
        link(owner, target['id'], edge['type'], label=edge.get('label'), line=line, **details)
        # Constructor arguments describe the composition site's wiring. They do
        # not establish a dependency from the receiving class to the concrete
        # implementation. Its declared type references are collected above.
        # Keep the argument metadata on the source graph's creates edge.

    # File-level scanning omits calls between classes in the same file.
    # Add calls with a clearly typed receiver for those cases as well.
    for record in records_by_id.values():
        for call in re.finditer(r'(?<![\w.])(?:this\.)?(\w+)\.(\w+)\s*\(', record['body']):
            target = receiver_target(record, call[1])
            if not target or target['file'] != record['file'] or target['id'] == record['id']:
                continue
            line = record['bodyLine'] + record['body'].count('\n', 0, call.start())
            edges.append({'from': record['id'], 'to': target['id'], 'type': 'calls',
                          'line': line, 'label': call[1]+'.'+call[2]+'(…)'} )
    return {'nodes': nodes, 'edges': edges}
