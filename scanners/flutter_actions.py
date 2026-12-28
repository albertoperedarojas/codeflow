"""Find visible Flutter controls and trace their handlers when resolvable."""
import re
from collections import defaultdict
from dataclasses import replace
from itertools import product, islice
from math import prod
from pathlib import Path

from .dart_flow import Method, Walk, exception_variants
from .dart_wiring import injected_implementations
from .injection import InjectionIndex, closing
from .source_edges import mask

CONTROL = re.compile(
    r'\b((?:\w*Button|CupertinoActionSheetAction|PopupMenuItem|GestureDetector|InkWell|'
    r'ListTile|Switch|Checkbox|Slider|CupertinoSwitch|CupertinoSlider|'
    r'CupertinoTextField|TextField)(?:\.\w+)?)\s*\('
)
HANDLER = re.compile(r'^(onPressed|onTap|onClick|onSelected|onChanged|onLongPress|onSubmitted)\s*:\s*')


def dart_literal(source, start):
    """Read one quoted label, skipping expressions inside Dart interpolation."""
    quote = source[start:start+1]
    if quote not in ("'", '"'):
        return ''
    pos, result = start+1, ''
    while pos < len(source):
        if source[pos] == '\\':
            result += source[pos+1:pos+2]
            pos += 2
        elif source.startswith('${', pos):
            depth, pos = 1, pos+2
            while pos < len(source) and depth:
                depth += (source[pos] == '{') - (source[pos] == '}')
                pos += 1
            result += '…'
        elif source[pos] == quote:
            return ' '.join(re.sub(r'\$\w+', '…', result).split())
        else:
            result += source[pos]
            pos += 1
    return ''


def visible_label(source, spans):
    """Only inspect the control's own label or direct Text child."""
    for a, b in spans:
        raw = source[a:b]
        match = re.match(r'(?:label|title|tooltip|placeholder|hintText)\s*:\s*(?:const\s+)?', raw)
        if match:
            value = raw[match.end():]
            literals = list(re.finditer(r"""['"]""", value))
            # For a conditional label, use the first readable literal.
            for literal in literals:
                name = dart_literal(value, literal.start())
                if name:
                    return name
        child = re.match(r'child\s*:\s*(?:const\s+)?Text\s*\(\s*', raw)
        if child:
            name = dart_literal(raw, child.end())
            if name:
                return name
    return ''


def callback_reference(value):
    """Resolve a method tear-off, including a disabled-state ternary."""
    value = value.strip()
    conditional = re.fullmatch(r'.+\?\s*(null|(?:this\.)?\w+)\s*:\s*(null|(?:this\.)?\w+)', value, re.S)
    if conditional:
        values = [part for part in conditional.groups() if part != 'null']
        value = values[0] if len(values) == 1 else ''
    match = re.fullmatch(r'(?:this\.)?(\w+)', value)
    return match[1] if match and match[1] != 'null' else None


def arguments(code, start, end):
    """Yield argument spans, preserving offsets into the masked source."""
    depth, begin = 0, start
    for pos in range(start, end + 1):
        char = code[pos] if pos < end else ','
        if char == ',' and depth == 0:
            left = begin
            while left < pos and code[left].isspace():
                left += 1
            if left < pos:
                yield left, pos
            begin = pos + 1
        else:
            depth += (char in '([{') - (char in ')]}')


def find_flutter_actions(sources, edges, paths):
    masked = {key: mask(text, False) for key, text in sources.items()}
    imports, types = defaultdict(set), defaultdict(set)
    for edge in edges:
        if edge['type'] in ('import', 'from'):
            imports[edge['from']].add(edge['to'])
    for key, code in masked.items():
        for name in re.findall(r'\b(?:class|enum|mixin)\s+(\w+)', code):
            types[name].add(key)
    index = InjectionIndex(masked, imports, types)
    walk = Walk(masked, index)
    walk.raw_sources = sources
    walk.wiring = injected_implementations(masked, walk, index)
    methods = [fn for options in walk.methods.values() for fn in options]
    handlers = defaultdict(list)
    for file, code in masked.items():
        classes = []
        for cls in re.finditer(r'\bclass\s+(\w+)[^;{}]*\{', code):
            end = closing(code, cls.end()-1)
            if end is not None:
                classes.append((cls.end(), end, cls[1]))
        for binding in re.finditer(r'\bon<(\w+)>\s*\(', code):
            end = closing(code, binding.end()-1)
            if end is None:
                continue
            callback = code[binding.end():end]
            body = re.match(r'\s*\([^)]*\)\s*(?:async\s*)?(=>|\{)', callback)
            owner = next((name for start, stop, name in classes
                          if start <= binding.start() < stop), None)
            if not body or not owner:
                continue
            start = binding.end() + body.end()
            stop = closing(code, start-1) if body[1] == '{' else end
            if stop is not None:
                handlers[binding[1]].append(Method(file, owner, 'on<'+binding[1]+'>',
                    [], {}, 'void', code[start:stop], start))

    def add_event_handlers(steps):
        result, seen = [], set()
        for step in steps:
            result.append(step)
            match = re.match(r'(\w+)\(', step['label'])
            event = match[1] if match else ''
            if event in seen or len(handlers[event]) != 1:
                continue
            source = masked[step['from']]
            lines = source.splitlines()
            nearby = '\n'.join(lines[max(0, step['line']-3):step['line']+1])
            if not re.search(r'\.add\s*\(\s*(?:const\s+)?'+re.escape(event)+r'\s*\(', nearby):
                continue
            seen.add(event)
            handler = handlers[event][0]
            result.append({'from': step['from'], 'to': handler.file, 'type': 'callback',
                           'label': handler.name, 'line': masked[handler.file].count('\n', 0, handler.offset)+1})
            walk.steps = []
            walk.invoke(handler, [], {}, 0)
            result.extend(walk.steps)
        return result[:250]
    actions = []
    for file, code in masked.items():
        source = sources[file]
        for control in CONTROL.finditer(code):
            end = closing(code, control.end()-1)
            if end is None:
                continue
            args = list(arguments(code, control.end(), end))
            handler = next(((a, b, m) for a, b in args
                            if (m := HANDLER.match(code[a:b]))), None)
            if not handler:
                continue
            a, b, match = handler
            value_start = a + match.end()
            value = code[value_start:b].strip()
            if not value or value == 'null':
                continue
            # Prefer the control's own label, never text nested in a callback.
            raw_args = source[control.end():end]
            name = visible_label(source, args)
            if name and not re.search(r'[^\W\d_]', name, re.UNICODE):
                name = ''
            closure = re.search(r'(?:\([^)]*\)|\b\w+)\s*(?:async\s*)?(=>|\{)', value)
            if not name:
                hints = re.findall(r'\b(\w+)\s*\(', value)
                hint_name = next((h for h in hints if h not in
                    ('of', 'read', 'add', 'setState', 'context')), '') or callback_reference(value) or ''
                icon = re.search(r'\b(?:CupertinoIcons|Icons)\.(\w+)', raw_args)
                if icon and any(word in icon[1] for word in ('plus', 'minus', 'add', 'remove')):
                    name = 'Increase' if 'plus' in icon[1] or 'add' in icon[1] else 'Decrease'
                else:
                    name = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', hint_name.lstrip('_')).strip()
                    name = re.sub(r'^on\s+', '', name, flags=re.I)
                    if name.lower().replace(' ', '') in ('', 'pressed', 'onpressed', 'add', 'context', 'read', 'setstate', 'state'):
                        continue
            line = source.count('\n', 0, control.start()) + 1
            owner = next((fn for fn in methods if fn.file == file and
                          fn.offset <= control.start() <= fn.offset + len(fn.body)), None)
            steps = []
            paths_found = []
            limited = False
            if owner:
                reference = callback_reference(value) if not closure else None
                targets = walk.methods.get((owner.owner, reference), []) if reference else []
                target = targets[0] if len(targets) == 1 else None
                variants = exception_variants(target.body) if target else []

                def trace(body=None, selection=None):
                    walk.steps, walk.constructed, walk.dispatch_choices = [], set(), {}
                    walk.dispatch_selection = selection or {}
                    if closure:
                        start = value_start + code[value_start:b].find(value) + closure.end()
                        stop = (closing(code, start-1) or b) if closure[1] == '{' else b
                        walk.scan(owner, code[start:stop], start, dict(owner.types), {}, 0)
                    elif target:
                        walk.step(file, target.file, reference+'()', 'calls', value_start)
                        walk.invoke(replace(target, body=body) if body is not None else target, [], {}, 0)
                    return add_event_handlers(list(walk.steps))

                steps = trace(variants[0][1] if variants else None)
                choices = [(key, options) for key, options in walk.dispatch_choices.items() if len(options) > 1]
                limited = prod(len(options) for _, options in choices) > 8
                if choices or variants:
                    combinations = product(*(options for _, options in choices)) if choices else [()]
                    for combination in islice(combinations, 8):
                        selection = {key: item[0] for (key, _), item in zip(choices, combination)}
                        evidence = [Path(paths[item[1]['file']]).name+':'+str(item[1]['line'])
                                    for item in combination]
                        for outcome, body in variants or [('', None)]:
                            label = ' · '.join(filter(None, [outcome, *('Via '+item[0] for item in combination)]))
                            checks = ([outcome] if outcome else []) + ['Wiring at '+e for e in evidence]
                            paths_found.append({'label': label, 'conditions': checks,
                                                'steps': trace(body, selection)})
                    steps = paths_found[0]['steps']
            screen = Path(paths[file]).stem.replace('_', ' ').title()
            actions.append({'name': name, 'from': file, 'to': file, 'line': line,
                            'screen': screen, 'control': control[1], 'steps': steps,
                            'paths': paths_found or None,
                            'limited': limited,
                            'partial': True})
    return actions
