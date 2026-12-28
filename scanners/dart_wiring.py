"""Find concrete Dart collaborators supplied to constructor-injected fields.

Only use direct implementations and identifiable constructor arguments. Multiple
composition sites remain alternatives because static analysis cannot know which
app entry point or runtime configuration was used.
"""
import re
from collections import defaultdict

from .injection import closing, parts


def injected_implementations(sources, walk, index):
    declarations = {}
    spans = defaultdict(list)
    for file, code in sources.items():
        for m in re.finditer(r'\b(abstract\s+)?class\s+(\w+)([^;{}]*)\{', code):
            end = closing(code, m.end()-1)
            if end is None:
                continue
            name = m[2]
            spans[file].append((m.end(), end, name))
            declarations.setdefault(name, []).append((file, bool(m[1]), m[3]))

    def declaration(name):
        entries = declarations.get(name, ())
        return entries[0] if len(entries) == 1 else None

    def implements(name, contract):
        entry = declaration(name)
        return bool(entry and not entry[1] and re.search(
            r'\b(?:implements|extends|with)\s+[^{}]*\b'+re.escape(contract)+r'\b', entry[2]))

    parameters = {}
    for name, entries in declarations.items():
        if len(entries) != 1:
            continue
        file, abstract, _ = entries[0]
        if abstract:
            continue
        params = index.parameters(file, name, '.dart')
        if any(params):
            parameters[name] = params

    found = defaultdict(dict)
    for file, code in sources.items():
        for call in re.finditer(r'\b(?:const\s+|new\s+)?(\w+)\s*\(', code):
            name = call[1]
            if name not in parameters:
                continue
            end = closing(code, call.end()-1)
            if end is None:
                continue
            owner = next((cls for start, stop, cls in spans[file]
                          if start <= call.start() < stop), None)
            params = parameters[name]
            named = {p[0].lstrip('_'): p for p in params if p}
            for position, arg in enumerate(parts(code[call.end():end])):
                keyword = re.match(r'(\w+)\s*:\s*', arg)
                param = named.get(keyword[1]) if keyword else params[position] if position < len(params) else None
                if not param:
                    continue
                value = arg[keyword.end():] if keyword else arg
                field = param[1]
                contract = walk.fields.get((name, field))
                if not contract:
                    continue
                value = value.strip().rstrip('!').strip()
                concrete = index.implementation(file, value, call.start(), '.dart')
                if not concrete and owner:
                    field_name = re.fullmatch(r'(?:this\.)?(\w+)', value)
                    if field_name:
                        concrete = walk.fields.get((owner, field_name[1]))
                if not concrete or not implements(concrete, contract):
                    continue
                # Prefer ordinary wiring over explicitly named demo factories.
                prefix = code[max(0, call.start()-200):call.start()]
                demo = bool(re.search(r'\bfactory\s+\w+\.(?:demo|test|mock)\s*\([^;]*=>[^;]*$', prefix))
                evidence = {'file': file, 'line': code.count('\n', 0, call.start())+1}
                key = (name, field)
                previous = found[key].get(concrete)
                if not previous or (previous[0] and not demo):
                    found[key][concrete] = (demo, evidence)
    return {key: sorted(((name, evidence) for name, (_, evidence) in values.items()),
                        key=lambda item: (values[item[0]][0], item[0]))
            for key, values in found.items()}
