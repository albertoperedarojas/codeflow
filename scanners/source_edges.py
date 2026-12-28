"""Best-effort cross-file references. Never execute the scanned project."""
import re
from collections import defaultdict
from pathlib import Path
from .injection import InjectionIndex
from .returns import annotate_returns

TYPE = re.compile(r'\b(?:class|struct|enum|interface|protocol|record)\s+(\w+)')
FUNCTION = re.compile(r'\b(?:def|func|function|fun)\s+(\w+)\s*\('
                      r'|^(?:[ \t]*export\s+)?(?:async\s+)?\w+(?:<[\w<>,? \t]+>)?\??[ \t]+(\w+)\s*\([^;{}]*?\)\s*(?:async\s*)?(?:=>|\{)'
                      r'|\bconst\s+(\w+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>', re.M)
CALL = re.compile(r'(?<![.\w])(?:await\s+)?(?:new\s+)?(\w+)(?:\.(\w+))?\s*\(')
BIND = re.compile(r'\b(on[A-Z]\w*)\s*:\s*(\w+)\.(\w+)\s*(?=[,})])')


def kotlin_functions(code):
    """Names of package functions, excluding methods inside classes."""
    depth, names = 0, []
    for line in code.splitlines():
        if depth == 0:
            match = re.match(r'\s*(?:(?:private|internal|public|suspend|inline|tailrec|operator|infix)\s+)*fun\s+(\w+)\s*\(', line)
            if match:
                names.append(match[1])
        depth = max(0, depth + line.count('{') - line.count('}'))
    return names


def mask(text, python):
    # Preserve offsets and line numbers without putting literals in graph labels.
    comments = r'#[^\n]*' if python else r'//[^\n]*|/\*[\s\S]*?\*/'
    strings = r"""(?P<quote>'''|"{3}|['"`])(?:\\[\s\S]|(?!(?P=quote))[\s\S])*?(?P=quote)"""
    def replace(m):
        blank = re.sub(r'[^\n]', ' ', m[0])
        return '…' + blank[1:] if m['quote'] else blank
    return re.sub(strings + '|' + comments, replace, text)


def expression(code, match):
    depth = 1
    for i in range(match.end(), min(len(code), match.end()+180)):
        depth += (code[i]=='(') - (code[i]==')')
        if not depth:
            label = ' '.join(code[match.start():i+1].split())
            if len(label) <= 68:
                return label
            break
    return code[match.start():match.end()].strip() + '…)'


def add_source_edges(nodes, edges, sources, scopes=None):
    imports = defaultdict(set)
    for edge in edges:
        if edge['type'] in ('import', 'from'):
            imports[edge['from']].add(edge['to'])
    types, functions = defaultdict(set), defaultdict(set)
    files = {n['id']: n for n in nodes}
    masked = {}
    for key, text in sources.items():
        path = Path(files[key]['sub'])
        code = masked[key] = mask(text, path.suffix == '.py')
        for name in TYPE.findall(code):
            types[name].add(key)
        if path.suffix == '.kt':
            for name in re.findall(r'\bobject\s+(\w+)', code):
                types[name].add(key)
        if path.suffix == '.kt':
            for name in kotlin_functions(code):
                functions[name].add(key)
        else:
            for groups in FUNCTION.findall(code):
                functions[next(filter(None, groups))].add(key)

    calls = defaultdict(list)
    injection = InjectionIndex(masked, imports, types)
    for key, code in masked.items():
        node = files[key]
        swift = node['sub'].endswith('.swift')
        def resolve(candidates):
            matches = candidates if swift else candidates & (imports[key] | (scopes or {}).get(key, set()))
            if key not in candidates and len(matches)==1:
                return next(iter(matches))

        # Typed fields, parameters, and simple constructor assignments.
        fields = defaultdict(set)
        for name, var in re.findall(r'\b([A-Z]\w*)\??[ \t]+(\w+)\b', code):
            fields[var].add(name)
        if node['sub'].endswith('.kt'):
            for var, name in re.findall(r'\b(\w+)\s*:\s*([A-Z]\w*)', code):
                fields[var].add(name)
        for var, name in re.findall(r'\b(\w+)\s*(?::|=(?!=))\s*(?:new\s+)?([A-Z]\w*)\b', code):
            fields[var].add(name)
        modules = defaultdict(set)
        for target in imports[key]:
            modules[Path(files[target]['sub']).stem].add(target)

        def receiver(name):
            candidates = set(types.get(name, ())) | modules.get(name, set())
            for cls in fields.get(name, ()):
                candidates.update(types.get(cls, ()))
            return resolve(candidates)

        def emit(m, target, kind, label, **extra):
            edges.append({'from':key, 'to':target, 'type':kind, 'label':label,
                          'line':code.count('\n',0,m.start())+1,
                          'col':'#9393cc' if kind=='creates' else '#6688ff', **extra})

        for m in BIND.finditer(code):
            event, obj, method = m.groups()
            target = receiver(obj)
            if target:
                emit(m, target, 'callback', m[0].strip(), event=event, method=method)
        # Dart tear-offs pass a method as a value rather than invoking it.
        if node['sub'].endswith('.dart'):
            for m in re.finditer(r'\b(\w+)\.\w+\.call\b(?!\s*\()', code):
                target = receiver(m[1])
                if target:
                    emit(m, target, 'uses', m[0])
        for m in CALL.finditer(code):
            name, member = m.groups()
            if name in ('if','for','while','switch','catch','return','assert','super','this'):
                continue
            if member:
                target = receiver(name)
            else:
                target = resolve(types.get(name,set()) | functions.get(name,set()))
            if not target:
                continue
            kind = 'calls'
            # Dart switch patterns resemble constructors but do not call them.
            if node['sub'].endswith('.dart') and re.match(r'[^();]*\)\s*=>', code[m.end():m.end()+500]):
                continue
            if not member and target in types.get(name,()) and node['phase']=='composition':
                kind = 'creates'
            elif not member and node['phase']=='composition':
                kind = 'wires'
            extra = {}
            if kind == 'creates':
                dependencies = injection.detect(key, m, target, name, Path(node['sub']).suffix)
                if dependencies:
                    extra = {'constructorName': name, 'injections': [arg for arg, _ in dependencies]}
                    implementations = {arg: cls for arg, cls in dependencies if cls}
                    if implementations:
                        extra['implementations'] = implementations
            emit(m, target, kind, expression(code,m), **extra)

            if kind == 'calls' and member:
                calls[key].append((edges[-1], m))

    injection.resolve_calls(calls, files)
    annotate_returns(edges, masked, files)

    callbacks = [e for e in edges if e['type']=='callback' and files[e['to']]['sub'].endswith('.dart')]
    if callbacks:
        from .dart_flow import Walk
        walk = Walk(masked, injection)
        for edge in callbacks:
            walk.attach(edge)

    # Connect callback bindings to references in a unique expression-bodied
    # handler. Avoid inferring execution order across branches or other methods.
    outgoing = defaultdict(list)
    for edge in edges:
        if edge['type'] in ('calls', 'uses'):
            outgoing[edge['from']].append(edge)
    for binding in edges:
        if binding['type'] != 'callback':
            continue
        code = masked[binding['to']]
        handler = re.escape(binding['method'])
        matches = list(re.finditer(r'\b'+handler+r'\s*\([^;{}]*?\)\s*(?:async\s*)?=>[^;]+;', code))
        if len(matches) != 1:
            continue
        first = code.count('\n', 0, matches[0].start()) + 1
        last = first + matches[0][0].count('\n')
        for edge in outgoing[binding['to']]:
            if first <= edge['line'] <= last:
                edge['handler'] = binding['method']
