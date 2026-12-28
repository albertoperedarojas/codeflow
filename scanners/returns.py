"""Read declared result types from masked source, without running the project."""
import re
from pathlib import Path

from .injection import class_body, closing


def result_type(code, method, ext):
    results = set()
    for match in re.finditer(r'\b'+re.escape(method)+r'\s*\(', code):
        prefix = code[code.rfind('\n', 0, match.start())+1:match.start()].strip()
        end = closing(code, match.end()-1)
        if end is None:
            continue
        tail = code[end+1:].lstrip()
        if ext == '.dart':
            if not re.match(r'(?:async\s*)?(?:=>|\{|;)', tail):
                continue
            decl = re.search(r'(?:^|[;{}])\s*(?:(?:static|external|abstract)\s+)*'
                             r'([\w.]+(?:<[^;{}]+>)?\??)$', prefix)
        elif ext == '.py':
            if not re.search(r'\bdef$', prefix):
                continue
            decl = re.match(r'->\s*([^:\n]+):', tail)
        elif ext == '.swift':
            if not re.search(r'\bfunc$', prefix):
                continue
            decl = re.match(r'(?:(?:async|throws)\s+)*->\s*([^\n{]+)', tail)
        else:
            decl = re.match(r':\s*([^;{\n]+)\s*[{;]', tail)
        if not decl:
            continue
        value = ' '.join(decl[1].split())
        wrapper = re.fullmatch(r'(?:Future|Promise)<(.+)>', value)
        results.add(wrapper[1] if wrapper else value)
    if len(results) == 1:
        value = next(iter(results))
        if value not in {'void','Void','()','None','Never','never','return','await','new','const','dynamic','Future','Promise'}:
            return value


def annotate_returns(edges, sources, files):
    cache = {}
    for edge in edges:
        if edge['type'] != 'calls':
            continue
        label = edge.get('resolvedCall', edge.get('label',''))
        call = re.match(r'(?:await\s+)?(?:(\w+)\.)?(\w+)\s*\(', label)
        if not call:
            continue
        receiver, method = call.groups()
        target = edge['to']
        cls = receiver if 'resolvedCall' in edge else None
        key = (target, cls, method)
        if key not in cache:
            ext = Path(files[target]['sub']).suffix
            code = sources[target]
            if cls:
                code = class_body(code, cls, ext)
            cache[key] = result_type(code, method, ext)
        if cache[key]:
            edge['returnType'] = cache[key]
