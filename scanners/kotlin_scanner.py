"""Source based Kotlin and Android graph scanner."""
import re
from pathlib import Path

from .injection import closing
from .source_edges import add_source_edges, kotlin_functions, mask

SKIP = {'.git', '.gradle', '.idea', '.kotlin', 'build', 'out', 'generated', 'node_modules'}
TYPE_DECL = re.compile(r'(?m)^[ \t]*(?:(?:public|private|internal|protected|data|sealed|abstract|open|enum|annotation|value|inner|expect|actual)\s+)*(class|interface|object)\s+(\w+)')


def declarations(source):
    code = mask(source, False)
    result = []
    for m in TYPE_DECL.finditer(code):
        pos, parens, opening = m.end(), 0, None
        while pos < len(code):
            c = code[pos]
            if c == '(':
                parens += 1
            elif c == ')':
                parens = max(0, parens-1)
            elif c == '{' and not parens:
                opening = pos
                break
            elif c in ';}' and not parens:
                break
            elif c == '\n' and not parens:
                rest = code[pos+1:].lstrip()
                if not rest.startswith((':', '{', ',', 'where ')):
                    break
            pos += 1
        end = closing(code, opening) if opening is not None else None
        stop = end+1 if end is not None else pos
        header = code[m.end():opening if opening is not None else pos]
        # Only the colon outside the primary constructor introduces supertypes.
        level, colon = 0, None
        for i, c in enumerate(header):
            level += (c == '(') - (c == ')')
            if c == ':' and level == 0:
                colon = i
                break
        bases = []
        if colon is not None:
            supers = header[colon+1:]
            depth, start = 0, 0
            for i, c in enumerate(supers + ','):
                depth += (c in '(<') - (c in ')>')
                if c == ',' and depth == 0:
                    name = re.match(r'\s*(\w+)', supers[start:i])
                    if name:
                        bases.append(('base', name[1]))
                    start = i+1
        kind = 'enum' if re.search(r'\benum\s+class\b', m[0]) else m[1]
        result.append({'name': m[2], 'kind': kind, 'line': code.count('\n', 0, m.start())+1,
                       'end': code.count('\n', 0, stop)+1, 'bases': bases,
                       'bodyLine': code.count('\n', 0, m.end())+1, 'body': code[m.end():stop]})
    return result


def scan(root: Path):
    files = sorted(f for f in root.rglob('*.kt') if f.is_file() and not f.is_symlink()
                   and not any(p in SKIP for p in f.relative_to(root).parts))
    def fid(f):
        return f.relative_to(root).with_suffix('').as_posix().replace('/', '_')
    sources = {fid(f): f.read_text(errors='replace') for f in files}
    packages, symbols, file_packages = {}, {}, {}
    for f in files:
        code = mask(sources[fid(f)], False)
        pkg = re.search(r'^\s*package\s+([\w.]+)', code, re.M)
        package = pkg[1] if pkg else ''
        file_packages[fid(f)] = package
        packages.setdefault(package, set()).add(fid(f))
        names = [d['name'] for d in declarations(sources[fid(f)])]
        names += kotlin_functions(code)
        for name in names:
            symbols.setdefault(package+'.'+name, set()).add(fid(f))
    nodes, edges, seen = [], [], set()
    def link(a, b, kind):
        if a != b and (a,b,kind) not in seen:
            seen.add((a,b,kind));edges.append({'from':a,'to':b,'type':kind})
    for f in files:
        key, source = fid(f), sources[fid(f)]
        code = mask(source, False)
        parts = {p.lower() for p in f.relative_to(root).parts}
        phase = ('composition' if f.stem in ('MainActivity','Application','App') else
                 'compile' if 'domain' in parts and re.search(r'\b(?:data class|enum class|interface)\b', source) else 'runtime')
        layer = 'presentation' if 'presentation' in parts else 'data' if 'data' in parts else 'domain' if 'domain' in parts else ''
        colors = {'presentation':('#111c50','#4466ff','🖥'), 'data':('#180a08','#7a2a10','💾'),
                  'domain':('#0a1f0a','#38a038','🧠')}
        col,bord,emoji = colors.get(layer, ('#141414','#787878','📄'))
        decls = declarations(source)
        nodes.append({'id':key,'label':f.stem,'sub':f.name,'path':f.relative_to(root).as_posix(),
                      'col':col,'bord':bord,'emoji':emoji,'phase':phase,
                      'info':f.name+ ('\nClasses: '+', '.join(d['name'] for d in decls) if decls else ''),
                      'x':0,'y':0,'z':0})
        for imported in re.findall(r'^\s*import\s+([\w.*]+)', code, re.M):
            if imported.endswith('.*'):
                targets = packages.get(imported[:-2], set())
            else:
                targets = symbols.get(imported, set())
            if len(targets)==1 or imported.endswith('.*'):
                for target in targets:
                    link(key,target,'import')
        for decl in decls:
            for _, base in decl['bases']:
                matches = set().union(*(v for k,v in symbols.items() if k.endswith('.'+base)))
                if len(matches)==1:
                    link(key,next(iter(matches)),'extends')
    scopes = {key: packages[package] - {key} for key, package in file_packages.items()}
    add_source_edges(nodes, edges, sources, scopes)
    return {'nodes':nodes,'edges':edges,'meta':{'language':'Kotlin','project':str(root),'files':len(nodes)}}
