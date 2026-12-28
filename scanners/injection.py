"""Conservative constructor-injection inference on masked source text."""
import re
from pathlib import Path


def closing(code, start):
    left = code[start]
    right = {'(': ')', '{': '}'}[left]
    depth = 0
    for i in range(start, len(code)):
        depth += (code[i] == left) - (code[i] == right)
        if not depth:
            return i
    return None


def parts(text):
    """Split arguments without breaking nested calls, lists or closures."""
    depth = start = 0
    for i, char in enumerate(text):
        depth += (char in '([{') - (char in ')]}')
        if char == ',' and not depth:
            yield text[start:i].strip()
            start = i + 1
    if text[start:].strip():
        yield text[start:].strip()


def class_body(code, name, ext):
    if ext == '.py':
        match = re.search(r'(?m)^class\s+' + name + r'\b[^\n]*:', code)
        if match:
            return re.split(r'\n(?=\S)', code[match.end():], 1)[0]
    else:
        match = re.search(r'\b(?:class|struct)\s+' + name + r'\b[^{};]*\{', code)
        if match:
            end = closing(code, match.end()-1)
            if end is not None:
                return code[match.end():end]
    return ''


class InjectionIndex:
    def __init__(self, sources, imports, types):
        self.sources = sources
        self.imports = imports
        self.types = types
        self.contracts = {}
        self.cache = {}
        self.bindings = {}
        for key, code in sources.items():
            self.contracts[key] = set(re.findall(
                r'\b(?:abstract\s+class|interface(?:\s+class)?|protocol|implements)\s+(\w+)', code))

    def parameters(self, target, name, ext):
        body = class_body(self.sources[target], name, ext)
        ctor = {'.py': '__init__', '.swift': 'init', '.ts': 'constructor',
                '.tsx': 'constructor'}.get(ext, name)
        signatures = list(re.finditer(r'\b' + ctor + r'\s*\(', body))
        if len(signatures) != 1:
            return []
        start = signatures[0].end()
        end = closing(body, start-1)
        if end is None:
            return []
        params = []
        for group in parts(body[start:end]):
            # Dart permits a final group of optional or named parameters.
            for param in parts(group[1:-1]) if group.startswith(('{','[')) else [group]:
                if param in ('self', '*', '/'):
                    continue
                params.append(self.parameter(param, body, ext, target))
        return params

    def parameter(self, param, body, ext, target):
        param = param.split('=')[0].strip()
        field = None
        if ext == '.dart':
            match = re.search(r'(this\.)?(\w+)$', param)
            if not match:
                return None
            arg = match[2]
            if match[1]:
                field = arg
                declaration = re.search(r'\b(\w+)\??\s+'+arg+r'\s*[;=]', body)
                kind = declaration[1] if declaration else ''
            else:
                kind = param[:match.start()].strip().split()
                kind = kind[-1].rstrip('?') if kind else ''
        else:
            match = re.search(r'(\w+)\??\s*(?::\s*(\w+))?$', param)
            if not match:
                return None
            arg, kind = match.groups()
            if ext in ('.ts','.tsx') and re.search(r'\b(private|public|protected|readonly)\b', param):
                field = arg
        if not field:
            stored = re.search(r'\b(?:self\.|this\.)?(\w+)\s*=\s*'+arg+r'\b(?![.\w(])', body)
            if not stored:
                return None
            field = stored[1]
        # A retained value alone is not sufficient. Look for a contract,
        # invocation of the collaborator, or a callable object passed in.
        used = re.search(r'\b'+field+r'\s*(?:\??\.\w+\s*)?\(', body)
        # Replacing a field with the result of its own transformation is
        # characteristic of mutable state rather than a supplied service.
        if re.search(r'\b'+field+r'\s*=\s*(?:this\.|self\.)?'+field+r'\.', body):
            return None
        scope = self.imports[target] | {target}
        if ext == '.swift':
            scope |= self.types.get(kind, set())
        contract = any(kind in self.contracts[key] for key in scope)
        owners = scope & self.types.get(kind, set())
        callable_object = False
        if len(owners) == 1:
            collaborator = class_body(self.sources[next(iter(owners))], kind, ext)
            callable_object = re.search(r'\b(?:call|__call__|callAsFunction)\s*\(', collaborator)
        if used or contract or callable_object:
            return (arg, field)
        return None

    def factory_result(self, scope, name):
        """Recognize a single unambiguous factory with a direct constructor return."""
        matches = []
        for owner in scope:
            code = self.sources[owner]
            for m in re.finditer(r'\b'+name+r'\s*\([^()]*\)\s*\{', code):
                end = closing(code, m.end()-1)
                if end is None:
                    continue
                body = code[m.end():end]
                if len(re.findall(r'\breturn\b', body)) != 1:
                    continue
                result = re.search(r'\breturn\s+(?:(?:new|const)\s+)?(\w+)\s*\(', body)
                if not result:
                    continue
                close = closing(body, result.end()-1)
                if close is None or body[close+1:].strip() not in (';', ''):
                    continue
                candidates = self.types.get(result[1], set()) & (self.imports[owner] | {owner})
                if len(candidates) == 1:
                    matches.append(result[1])
        return matches[0] if len(matches) == 1 else None

    def implementation(self, source, value, before, ext):
        """Follow local assignments back to a known constructor, never guess from an interface."""
        code = self.sources[source]
        scope = self.imports[source] | {source}
        while True:
            value = value.strip()
            ctor = re.match(r'(?:(?:new|const)\s+)?(\w+)\s*\(', value)
            if ctor:
                if closing(value, ctor.end()-1) != len(value)-1:
                    return None
                owners = self.types.get(ctor[1], set())
                if ext != '.swift':
                    owners = owners & scope
                if len(owners) == 1:
                    return ctor[1]
                return self.factory_result(scope, ctor[1]) if not owners else None
            if not re.fullmatch(r'\w+', value):
                return None
            prefix = code[:before]
            # Remove closed sibling blocks so a different function's local
            # variable cannot supply the implementation for this call.
            if ext == '.py':
                start = list(re.finditer(r'(?m)^\s*(?:async\s+)?def\s+', prefix))
                if start:
                    prefix = ' '*start[-1].start() + prefix[start[-1].start():]
            else:
                stack = []
                chars = list(prefix)
                for i, char in enumerate(prefix):
                    if char == '{':
                        stack.append(i)
                    elif char == '}' and stack:
                        pos = stack.pop()
                        chars[pos:i+1] = ' '*(i+1-pos)
                prefix = ''.join(chars)
            assignments = list(re.finditer(r'(?<![.\w])'+value+r'\s*(?::\s*\w+\s*)?=(?![=>])\s*', prefix))
            if len(assignments) != 1:
                return None
            assignment = assignments[0]
            rhs = code[assignment.end():before]
            match = re.match(r'(?:(?:new|const)\s+)?\w+\s*\(', rhs)
            if match:
                end = closing(rhs, match.end()-1)
                if end is None or not re.match(r'[ \t]*(?:;|\n|$)', rhs[end+1:]):
                    return None
                value = rhs[:end+1]
            else:
                value = re.split(r'[;\n]', rhs, 1)[0]
            before = assignment.start()

    def detect(self, source, call, target, name, ext):
        code = self.sources[source]
        key = target, name, ext
        if key not in self.cache:
            self.cache[key] = self.parameters(*key)
        params = self.cache[key]
        if not params:
            return []
        end = closing(code, call.end()-1)
        if end is None:
            return []
        named = {p[0]: p for p in params if p}
        found = []
        for i, value in enumerate(parts(code[call.end():end])):
            keyword = re.match(r'(\w+)\s*' + ('=' if ext == '.py' else ':') + r'\s*', value)
            if keyword:
                param = named.get(keyword[1])
                value = value[keyword.end():]
            else:
                param = params[i] if i < len(params) else None
            if not param or not re.match(r'(?:new\s+|const\s+)?[A-Za-z_]\w*', value):
                continue
            if value in ('null','true','false','None','True','False','nil'):
                continue
            if keyword or not re.fullmatch(r'\w+(?:\.\w+)*', value):
                label = param[0].lstrip('_')
            else:
                label = value
            concrete = self.implementation(source, value, call.start(), ext)
            self.bindings.setdefault((target, name, param[1]), set()).add(concrete)
            found.append((label, concrete))
        return found

    def resolve_calls(self, calls, files):
        """Follow injected fields and simple local helper arguments after all wiring is scanned."""
        for source, items in calls.items():
            code = self.sources[source]
            ext = Path(files[source]['sub']).suffix
            fields = []
            for (owner, cls, field), values in self.bindings.items():
                if owner != source:
                    continue
                body = class_body(code, cls, ext)
                if body:
                    start = code.index(body)
                    fields.append((start, start+len(body), field, values))

            def lookup(pos, receiver):
                for begin, end, field, values in fields:
                    if begin <= pos < end and receiver == field:
                        return values
                return {None}

            # A helper may receive the same field from multiple callers.
            # Require every observed caller to agree on a concrete class.
            helpers = []
            for match in re.finditer(r'(?m)^\w[\w<>?, ]*?\s+(\w+)\s*\(', code):
                close = closing(code, match.end()-1)
                if close is None:
                    continue
                block = re.match(r'\s*(?:async\s*)?\{', code[close+1:])
                if not block:
                    continue
                end = closing(code, close+block.end())
                if end is None:
                    continue
                args = list(parts(code[match.end():close]))
                for i, arg in enumerate(args):
                    param = re.fullmatch(r'[\w<>?]+\s+(\w+)', arg)
                    if not param:
                        continue
                    values = set()
                    for use in re.finditer(r'\b'+match[1]+r'\s*\(', code):
                        if use.end() == match.end():
                            continue
                        last = closing(code, use.end()-1)
                        if last is None:
                            continue
                        supplied = list(parts(code[use.end():last]))
                        if i < len(supplied):
                            values.update(lookup(use.start(), supplied[i]))
                    if values:
                        helpers.append((close, end, param[1], values))
            fields.extend(helpers)
            for edge, call in items:
                values = lookup(call.start(), call[1])
                if None in values or len(values) != 1:
                    continue
                concrete = next(iter(values))
                owners = self.types.get(concrete, set())
                if len(owners) != 1:
                    continue
                owner = next(iter(owners))
                body = class_body(self.sources[owner], concrete, ext)
                if not re.search(r'\b'+call[2]+r'\s*\(', body):
                    continue
                if owner == source:
                    continue
                edge['declaredTarget'] = edge['to']
                edge['to'] = owner
                edge['resolvedCall'] = re.sub(r'\b'+call[1]+r'\.', concrete+'.', edge['label'], count=1)
