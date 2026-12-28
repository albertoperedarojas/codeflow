"""Source based C++ and CUDA analysis. No compiler or CUDA SDK is required."""
import re
from collections import defaultdict
from pathlib import Path
import posixpath
from bisect import bisect_right

from .injection import closing
from .project_overview import index_project

CPP = {'.c', '.cc', '.cpp', '.cxx', '.h', '.hh', '.hpp', '.hxx', '.inl'}
CUDA = {'.cu', '.cuh'}
EXTENSIONS = CPP | CUDA

LEX = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|R"(?P<raw>[^ ()\\\t\r\n]{0,16})\([\s\S]*?\)(?P=raw)"'
                 r'|"(?:\\[\s\S]|[^"\\])*"|\'(?:\\.|[^\'\\\n]){1,8}\'')
TYPE = re.compile(r'\b(class|struct|enum(?:\s+class)?)\s+'
                  r'(?:[A-Z_][A-Z_0-9]*\s+)?([A-Za-z_]\w*)\s*'
                  r'(?:<[^;{}\n]*>\s*)?(?:final\s*)?(?::([^;{}]+))?\{')
FUNCTION = re.compile(
    r'(?m)^[ \t]*(?:(?P<prefix>[A-Za-z_][\w:<>,*& \t]*?[\s*&])'
    r'(?P<name>(?:\w+::)*~?\w+)|(?P<ctor>(?:\w+::)+~?\w+))'
    r'(?:\s*<[^;{}()\n]*>)?\s*\(')
CALL = re.compile(r'(?<![\w.:>])(?P<name>(?:\w+::)*\w+)'
                  r'(?:\s*<[^;{}()\n]*>)?\s*\(')
MEMBER = re.compile(r'\b(?P<receiver>\w+)\s*(?:\.|->)\s*(?P<name>\w+)\s*\(')
LAUNCH = re.compile(r'(?P<name>(?:\w+::)*\w+)(?:\s*<[^;{}()\n]*>)?\s*<<<[^;{}]*?>>>\s*\(')
INCLUDE = re.compile(r'(?m)^[ \t]*#\s*include\s*[<"]([^>"\n]+)[>"]')
CONTROL = {'if', 'for', 'while', 'switch', 'catch', 'return', 'sizeof', 'alignof',
           'decltype', 'static_cast', 'reinterpret_cast', 'const_cast', 'new', 'delete'}


def mask_native(source):
    return LEX.sub(lambda m: re.sub(r'[^\n]', ' ', m[0]), source)


def line_at(code, offset):
    return code.count('\n', 0, offset) + 1


def symbols(code):
    """Return type and function spans from masked source."""
    types, functions, namespaces = [], [], []
    for m in re.finditer(r'\bnamespace\s+([\w:]+)\s*\{', code):
        end = closing(code, m.end()-1)
        if end is not None:
            namespaces.append((m.end()-1, end, m[1]))
    for m in TYPE.finditer(code):
        opening = m.end()-1
        end = closing(code, opening)
        if end is None:
            continue
        bases = []
        if m[3] and not m[1].startswith('enum'):
            for base in m[3].split(','):
                name = re.search(r'(?:[A-Za-z_]\w*::)*([A-Za-z_]\w*)', re.sub(r'\b(public|private|protected|virtual)\b', '', base))
                if name:
                    bases.append(('base', name[1]))
        types.append({'name': m[2], 'kind': 'enum' if m[1].startswith('enum') else m[1],
                      'start': m.start(), 'open': opening, 'stop': end, 'bases': bases})
    for m in FUNCTION.finditer(code):
        name = m['name'] or m['ctor']
        prefix = (m['prefix'] or '').strip()
        if prefix.split() and prefix.split()[0] in CONTROL | {'using', 'typedef', 'case', 'throw'}:
            continue
        if name.split('::')[-1] in CONTROL:
            continue
        if m['ctor'] and name.split('::')[-1].lstrip('~') != name.split('::')[-2]:
            continue
        end_args = closing(code, m.end()-1)
        if end_args is None:
            continue
        tail = re.match(r'\s*(?:(?:const|noexcept|override|final|__attribute__\s*\(\([^)]*\)\))\s*)*'
                        r'(?:->\s*[^;{]+)?(?:\s*:\s*[^;{]+)?([;{])', code[end_args+1:end_args+240])
        if not tail:
            continue
        marker = end_args+1+tail.end()-1
        end = closing(code, marker) if code[marker] == '{' else marker
        if end is None:
            continue
        owner = next((t['name'] for t in reversed(types) if t['open'] < m.start() < t['stop']), None)
        parts = name.split('::')
        if not owner and len(parts) > 1:
            owner = parts[-2] if (any(t['name']==parts[-2] for t in types) or parts[-2][0].isupper()) else None
        namespace = '::'.join(n for start, stop, n in namespaces if start < m.start() < stop)
        qualified = (namespace+'::' if namespace else '') + (owner+'::' if owner and len(parts)==1 else '') + name
        functions.append({'name': parts[-1], 'qualified': qualified, 'owner': owner,
                          'kind': 'kernel' if '__global__' in prefix else 'function',
                          'start': m.start(), 'nameStart': m.start('name') if m['name'] else m.start('ctor'),
                          'open': marker, 'stop': end, 'defined': code[marker] == '{'})
    return types, functions


def declarations(source):
    code = mask_native(source)
    types, functions = symbols(code)
    type_names = {t['name'] for t in types}
    result = []
    for item in types + [f for f in functions if f['defined'] and
                          (f['kind']=='kernel' or not f['owner'] and
                           not (len(f['qualified'].split('::')) > 1 and
                                f['qualified'].split('::')[-2] in type_names))]:
        result.append({'name': item['name'], 'kind': item['kind'],
                       'line': line_at(code, item['start']), 'end': line_at(code, item['stop']),
                       'bases': item.get('bases', []), 'bodyLine': line_at(code, item['open']),
                       'body': code[item['open']+1:item['stop']]})
    return result


def scan(root):
    _, _, indexed = index_project(root)
    paths = sorted(Path(directory) / name for directory, entries in indexed.items()
                   for name, ext in entries if ext in EXTENSIONS)
    nodes, edges, sources, parsed = [], [], {}, {}
    ids, suffixes = {}, defaultdict(set)
    for path in paths:
        rel = path.as_posix()
        fid = 'native::'+rel
        ids[rel] = fid
        for i in range(len(path.parts)):
            suffixes[Path(*path.parts[i:]).as_posix()].add(fid)
        source = (root / path).read_text(errors='replace')
        code = sources[fid] = mask_native(source)
        types, functions = symbols(code)
        parsed[fid] = (types, functions)
        kernels = [f['name'] for f in functions if f['kind']=='kernel']
        gpu = path.suffix.lower() in CUDA or bool(re.search(r'\b__(?:global|device|host)__\b', code))
        roles = [{'type': 'gpu', 'icon': '▣', 'label': 'CUDA source', 'confidence': 'high'}] if gpu else []
        api = re.search(r'\b(?:cuda(?:Memcpy\w*|Malloc\w*|Free\w*|Launch\w*|Stream\w*|Device\w*)|'
                        r'cu(?:Mem\w*|Launch\w*|Ctx\w*))\s*\(', code)
        if api:
            roles.append({'type': 'gpuApi', 'icon': '↔', 'label': 'CUDA API',
                          'confidence': 'high', 'evidence': api[0].strip()})
        nodes.append({'id': fid, 'path': rel, 'sub': path.name, 'label': path.name,
                      'phase': 'runtime', 'kind': 'file', 'roles': roles,
                      'info': ('CUDA' if gpu else 'C++/C') +
                              ('\nKernels: '+', '.join(kernels[:8]) if kernels else '')})

    by_name, type_names = defaultdict(list), defaultdict(list)
    for fid, (types, functions) in parsed.items():
        for typ in types:
            type_names[typ['name']].append((fid, typ))
        for f in functions:
            by_name[f['name']].append((fid, f))
    by_id = {n['id']: n for n in nodes}
    includes, seen = defaultdict(set), set()
    def emit(src, dst, kind, label, line, **extra):
        key = (src, dst, kind, line, label)
        if key not in seen:
            seen.add(key)
            edges.append({'from': src, 'to': dst, 'type': kind, 'label': label,
                          'line': line, 'native': True, **extra})

    for fid, code in sources.items():
        rel = Path(by_id[fid]['path'])
        original = (root / rel).read_text(errors='replace')
        for m in INCLUDE.finditer(original):
            if not code[m.start():m.start()+20].lstrip().startswith('#'):
                continue
            local = posixpath.normpath((rel.parent / m[1]).as_posix())
            target = ids.get(local) or ids.get(m[1])
            candidates = suffixes.get(m[1], set())
            if not target and len(candidates)==1:
                target = next(iter(candidates))
            if target and target != fid:
                includes[fid].add(target)
                emit(fid, target, 'import', '#include '+m[1], line_at(code, m.start()))

    def resolve(name, src, kernel=False, owner=None):
        parts = name.split('::')
        candidates = [(fid, f) for fid, f in by_name.get(parts[-1], [])
                      if (not kernel or f['kind']=='kernel') and (not owner or f['owner']==owner)]
        if len(parts)>1:
            exact = [(fid, f) for fid, f in candidates
                     if f['qualified'] == name or f['qualified'].endswith('::'+name)]
            if exact:
                candidates = exact
            else:
                candidates = []
        defined = [(fid, f) for fid, f in candidates if f['defined']]
        candidates = defined or candidates
        local = [(fid, f) for fid, f in candidates if fid==src]
        if local:
            candidates = local
        elif len(candidates)>1:
            visible = [(fid, f) for fid, f in candidates if fid in includes[src]]
            if visible:
                candidates = visible
        # Overloads in one file still identify the same source destination.
        destinations = {fid for fid, _ in candidates}
        if len(destinations)==1:
            return candidates[0]

    for fid, code in sources.items():
        types, functions = parsed[fid]
        for typ in types:
            for _, base in typ['bases']:
                candidates = type_names.get(base, [])
                if len(candidates)==1 and candidates[0][0]!=fid:
                    emit(fid, candidates[0][0], 'extends', typ['name']+' : '+base,
                         line_at(code, typ['start']), targetSymbol=base)
            body = code[typ['open']+1:typ['stop']]
            for name in set(re.findall(r'\b[A-Za-z_]\w*\b', body)):
                candidates = type_names.get(name, [])
                if len(candidates)==1 and candidates[0][0]!=fid and name not in {b for _, b in typ['bases']}:
                    emit(fid, candidates[0][0], 'usesType', typ['name']+' uses '+name,
                         line_at(code, typ['open']+1+body.find(name)), targetSymbol=name)
        signatures = [(f['nameStart'], f['open']) for f in functions]
        fields = defaultdict(set)
        for typ, var in re.findall(r'\b([A-Z]\w*)\s*[*&]?\s+(\w+)\b', code):
            fields[var].add(typ)
        launches = list(LAUNCH.finditer(code))
        launch_spans = [(m.start(), m.end()) for m in launches]
        spans = sorted(signatures + launch_spans)
        starts, ends, furthest = [], [], -1
        for start, end in spans:
            starts.append(start)
            furthest = max(furthest, end)
            ends.append(furthest)
        for m in launches:
            target = resolve(m['name'], fid, kernel=True)
            if target:
                dst, symbol = target
                emit(fid, dst, 'launches', m['name']+'<<<…>>>(…)', line_at(code, m.start()),
                     targetSymbol=symbol['name'])
        for pattern in (CALL, MEMBER):
            for m in pattern.finditer(code):
                span = bisect_right(starts, m.start())-1
                if span >= 0 and m.start() <= ends[span]:
                    continue
                name = m['name']
                if name.split('::')[-1] in CONTROL:
                    continue
                owner = None
                if pattern is MEMBER:
                    candidates = fields.get(m['receiver'], set())
                    if len(candidates)!=1:
                        continue
                    owner = next(iter(candidates))
                target = resolve(name, fid, owner=owner)
                if target:
                    dst, symbol = target
                    emit(fid, dst, 'calls', name+'(…)', line_at(code, m.start()),
                         targetSymbol=symbol['owner'] or symbol['name'])
                elif pattern is CALL and len(type_names.get(name.split('::')[-1], [])) == 1:
                    dst, typ = type_names[name.split('::')[-1]][0]
                    if dst != fid:
                        emit(fid, dst, 'creates', name+'(…)', line_at(code, m.start()),
                             targetSymbol=typ['name'])
        for m in re.finditer(r'\b(?:make_unique|make_shared)\s*<\s*(?:\w+::)*(\w+)\s*>\s*\(', code):
            candidates = type_names.get(m[1], [])
            if len(candidates)==1 and candidates[0][0]!=fid:
                dst, typ = candidates[0]
                emit(fid, dst, 'creates', 'make '+m[1], line_at(code, m.start()), targetSymbol=typ['name'])
    return {'nodes': nodes, 'edges': edges,
            'meta': {'language': 'C++ / CUDA', 'project': str(root), 'files': len(nodes)}}
