"""Static Dart callback walkthroughs. Never execute scanned code.

Follow the continuing path past early exits. A loop body is illustrated once.
Resolve only unambiguous declarations, with bounded recursion.
"""
import re
from collections import defaultdict
from dataclasses import dataclass

from .injection import closing, parts

DECL = re.compile(r'(?m)(?:^|(?<=[;{}]))\s*(?:static\s+)?([\w?]+(?:<[^;(){}]+>)?\??)\s+(\w+)\s*\(')
CALL = re.compile(r'(?<![\w.])([a-zA-Z_]\w*(?:\.\w+)*)\s*\(')
FIELD = re.compile(r'\b(\w+)(?:<[^;{}()]+>)?\??\s+(\w+)\s*(?:;|=(?!>))')


@dataclass
class Method:
    file: str
    owner: str
    name: str
    params: list
    types: dict
    result: str
    body: str
    offset: int


def parameter_names(text):
    for group in parts(text):
        for param in parts(group.strip('{}[]')):
            name = re.search(r'(\w+)\s*$', param.split('=')[0])
            if name:
                yield name[1]


def continuing_path(body):
    # Keep the tests themselves, but skip their alternative early returns.
    chars = list(body)
    for guard in re.finditer(r'\bif\s*\(', body):
        end = closing(body, guard.end()-1)
        if end is None:
            continue
        start = end+1
        branch = body[start:].lstrip()
        if branch.startswith('{'):
            stop = closing(body, start+body[start:].index('{'))
            if stop is None:
                continue
            branch = body[start+body[start:].index('{')+1:stop].lstrip()
        else:
            stop = body.find(';', start)
        if stop >= start and re.match(r'(?:return|throw)\b', branch):
            chars[start:stop+1] = ' '*(stop+1-start)
    return ''.join(chars)


def exception_variants(body):
    """Split a single try/catch into illustrative success and error paths.

    Preserve offsets so source links remain accurate. The error path includes
    attempted work in the try block, whose exact stopping point is unknown.
    """
    matches = list(re.finditer(r'\btry\s*\{', body))
    if len(matches) != 1:
        return []
    start = matches[0].end()-1
    end = closing(body, start)
    if end is None:
        return []
    catch = re.match(r'\s*(?:on\s+[\w.]+\s*)?catch\s*\([^)]*\)\s*\{', body[end+1:])
    if not catch:
        return []
    catch_start = end+1+catch.end()-1
    catch_end = closing(body, catch_start)
    if catch_end is None:
        return []
    def blank(text):
        return re.sub(r'[^\n]', ' ', text)
    success = body[:end+1] + blank(body[end+1:catch_end+1]) + body[catch_end+1:]
    return [('Completes without exception', success),
            ('Exception caught', body)]


def expression_end(code, start):
    """Find a Dart expression body's semicolon outside nested closures."""
    depth = 0
    for pos in range(start, len(code)):
        char = code[pos]
        if char == ';' and depth == 0:
            return pos
        depth += (char in '([{') - (char in ')]}')
        if depth < 0:
            return None
    return None


# Common Flutter presentation constructors add considerable noise to a
# walkthrough. Their callbacks are discovered separately as actions.
UI_CONSTRUCTORS = {
    'Text', 'RichText', 'TextSpan', 'TextStyle', 'Icon', 'SizedBox',
    'Container', 'Row', 'Column', 'Padding', 'Expanded', 'Flexible',
    'CupertinoActionSheet', 'CupertinoActionSheetAction', 'CupertinoButton',
    'CupertinoPageScaffold', 'CupertinoPageRoute', 'CupertinoAlertDialog',
}


class Walk:
    def __init__(self, sources, injection):
        self.sources = sources
        self.raw_sources = sources
        self.methods = defaultdict(list)
        self.classes = defaultdict(list)
        self.fields = {}
        self.injection = injection
        self.wiring = {}
        self.dispatch_selection = {}
        self.dispatch_choices = {}
        for file, code in sources.items():
            spans = []
            for cls in re.finditer(r'\bclass\s+(\w+)[^;{}]*\{', code):
                end = closing(code, cls.end()-1)
                if end is None:
                    continue
                spans.append((cls.end(), end, cls[1]))
                self.classes[cls[1]].append(file)
                for kind, field in FIELD.findall(code[cls.end():end]):
                    if kind not in ('return','final','var','const'):
                        self.fields[cls[1], field] = kind
            for m in DECL.finditer(code):
                end = closing(code, m.end()-1)
                if end is None:
                    continue
                marker = re.match(r'\s*(?:async\s*)?(=>|\{)', code[end+1:])
                if not marker:
                    continue
                start = end+1+marker.end()
                stop = closing(code,start-1) if marker[1]=='{' else expression_end(code,start)
                if stop is None or stop < start:
                    continue
                owner = next((c for a,b,c in spans if a<=m.start(1)<b), '')
                result = re.sub(r'^Future<(.+)>$', r'\1', m[1])
                signature = code[m.end():end]
                types = {var: kind for kind, var in re.findall(r'\b(\w+)(?:<[^>]+>)?\??\s+(\w+)\s*(?=[,}\]]|$)',signature)}
                fn = Method(file, owner, m[2], list(parameter_names(signature)), types,
                            result, continuing_path(code[start:stop]), start)
                self.methods[owner, m[2]].append(fn)

    def field_type(self, owner, field):
        for file in self.classes.get(owner, ()):
            types = self.injection.bindings.get((file, owner, field))
            if types and len(types)==1 and None not in types:
                return next(iter(types))
        return self.fields.get((owner, field))

    def resolve(self, expr, fn, env):
        chain = expr.split('.')
        first = chain.pop(0)
        kind = env.get(first) or self.field_type(fn.owner, first)
        if first in self.classes:
            kind = first
        if first == 'this':
            kind = fn.owner
        for field in chain:
            kind = self.field_type(kind, field)
        return kind

    def step(self, src, dest, label, kind, pos):
        if len(self.steps)>=250:
            return
        self.steps.append(dict(type=kind, label=label, to=dest, line=self.sources[src].count('\n',0,pos)+1,
                               **{'from':src}))

    def invoke(self, fn, args, callbacks, depth):
        if depth>20 or len(self.steps)>=240:
            return
        env = dict(fn.types)
        env.update({p:a for p,a in zip(fn.params,args) if a})
        self.scan(fn, fn.body, fn.offset, env, callbacks, depth)

    def scan(self, fn, text, base, env, callbacks, depth):
        if depth>24:
            return
        cursor = 0
        while len(self.steps)<240:
            m = CALL.search(text,cursor)
            if not m:
                break
            cursor = m.end()
            expr = m[1]
            if expr=='switch':
                end = closing(text,m.end()-1)
                if end is None:
                    break
                begin = end+1
                while begin<len(text) and text[begin].isspace():
                    begin+=1
                if text[begin:begin+1]!='{':
                    continue
                stop = closing(text,begin)
                if stop is None:
                    break
                # Select only an arm whose type was built on this path.
                for arm in parts(text[begin+1:stop]):
                    pattern, sep, body = arm.partition('=>')
                    if sep and any(t in self.constructed for t in re.findall(r'\b(\w+)\s*\(',pattern)):
                        self.scan(fn,body,base+text.index(arm,begin)+len(pattern)+2,env,callbacks,depth+1)
                        break
                cursor = stop+1
                continue
            if expr in ('if','for','while','catch','return','assert'):
                continue
            end = closing(text,m.end()-1)
            if end is None:
                break
            cursor = end+1
            # Preserve calls such as Navigator.of(context).pop() as one
            # operation instead of stopping at the lookup of the navigator.
            chained = re.match(r'\s*\.(\w+)\s*\(', text[cursor:])
            if chained and re.match(r'^[A-Z]\w*\.', expr):
                last = closing(text, cursor+chained.end()-1)
                if last is not None:
                    label = text[m.start():last+1]
                    self.step(fn.file, fn.file, ' '.join(label.split()), 'calls', base+m.start())
                    cursor = last+1
                    continue
            # Pattern matching inspects existing objects. It does not create them.
            if re.match(r'\s*(?:=>|\|\|)',text[cursor:]):
                continue
            pos = base+m.start()
            prior = text[:m.start()]
            for alias, path in re.findall(r'\b(?:final|var)\s+(\w+)\s*=\s*([\w.]+)\s*;',prior):
                env[alias] = self.resolve(path,fn,env)
            if expr in callbacks:
                parent, body, offset, captured, params = callbacks[expr]
                for param,arg in zip(params,parts(text[m.end():end])):
                    captured[param] = self.resolve(arg,fn,env)
                self.step(fn.file,parent.file,expr+'()', 'callback',pos)
                self.scan(parent,body,offset,captured,{},depth+1)
                if parent.file!=fn.file and self.steps[-1]['type']=='return':
                    self.step(parent.file,fn.file,self.steps[-1]['label'],'return',offset)
                continue
            for item, collection in re.findall(r'for\s*\(final\s+(\w+)\s+in\s+([\w.]+)',prior):
                field = collection.split('.')[-1]
                kinds = set(re.findall(r'List<(\w+)>\s+'+field+r'\b',self.sources[fn.file]))
                if len(kinds)==1:
                    env[item]=next(iter(kinds))
            receiver, _, name = expr.rpartition('.')
            if not receiver and name in UI_CONSTRUCTORS:
                continue
            owner = self.resolve(receiver, fn, env) if receiver else fn.owner
            if receiver and owner in ('SupabaseClient', 'HttpClient', 'Dio'):
                # Preserve the SDK operation chain without claiming to have
                # analyzed the external SDK or the database implementation.
                first = name+'(…)'
                if owner == 'SupabaseClient' and name == 'from':
                    table = re.match(r"""\s*(['"])([A-Za-z_]\w*)\1""",
                                     self.raw_sources[fn.file][base+m.end():])
                    if table:
                        first = "from('"+table[2]+"')"
                operations = [first]
                while chained := re.match(r'\s*\.(\w+)\s*\(', text[cursor:]):
                    last = closing(text, cursor+chained.end()-1)
                    if last is None:
                        break
                    operations.append(chained[1]+'(…)')
                    cursor = last+1
                self.step(fn.file, fn.file, owner+'.'+'.'.join(operations),
                          'calls', pos)
                continue
            options = self.methods.get((owner,name), [])
            if not receiver and not options:
                options = self.methods.get(('',name), [])
            if not options:
                callable_type = self.resolve(expr,fn,env)
                options = self.methods.get((callable_type,'call'), [])
            target = options[0] if len(options)==1 else None
            raw = text[m.end():end]
            args, closures = [], {}
            offset = 0
            for i, arg in enumerate(parts(raw)):
                index = raw.find(arg,offset)
                offset = index+len(arg)
                value = re.sub(r'^\w+\s*:\s*','',arg)
                argpos = base+m.end()+index+len(arg)-len(value)
                closure = re.match(r'\([^)]*\)\s*(?:async\s*)?(?:=>|\{)',value)
                if target and i<len(target.params) and (closure or value.endswith('.call')):
                    start = closure.end() if closure else 0
                    body = value[start:] if closure else value+'()'
                    names = list(parameter_names(value[1:value.index(')')])) if closure else []
                    closures[target.params[i]] = (fn,body,argpos+start,dict(env),names)
                elif not closure:
                    self.scan(fn,value,argpos,env,callbacks,depth+1)
                args.append(self.resolve(value,fn,env))
            if target:
                dest = target.file
                title = (target.owner+'.' if target.owner else '')+target.name
                if target.name=='call' and target.owner:
                    title = target.owner+'.call'
            elif name in self.classes and len(self.classes[name])==1:
                dest = self.classes[name][0]
                title = name
                self.constructed.add(name)
            elif receiver and owner in self.classes and len(self.classes[owner])==1 and re.search(
                    r'(?m)(?:^|[;{}])\s*(?:[\w?]+(?:<[^;{}()]+>)?\??\s+)'
                    +re.escape(name)+r'\s*\([^;{}]*\)\s*;',
                    self.sources[self.classes[owner][0]]):
                # A contract can identify the call without identifying the
                # concrete implementation selected at runtime.
                dest = self.classes[owner][0]
                title = owner+'.'+name
            elif receiver and re.match(r'^[A-Z]\w*\.', expr):
                # External SDK chains can be shown verbatim without inventing
                # a project file or claiming a concrete implementation.
                dest = fn.file
                title = expr
            elif not receiver:
                # A call inherited from a framework stays on the caller's card.
                self.step(fn.file,fn.file,expr+'(…)' if raw.strip() else expr+'()', 'calls',pos)
                if expr == 'setState':
                    for assignment in re.finditer(r'\b(_?\w+)\s*=(?!=|>)', raw):
                        self.step(fn.file, fn.file, 'Set '+assignment[1], 'calls',
                                  base+m.end()+assignment.start())
                continue
            else:
                continue
            short = ' '.join(raw.split())
            if len(short)>38 or closures:
                short='…'
            self.step(fn.file,dest,title+'('+short+')','calls',pos)
            if expr == 'setState':
                for assignment in re.finditer(r'\b(_?\w+)\s*=(?!=|>)', raw):
                    self.step(fn.file, fn.file, 'Set '+assignment[1], 'calls',
                              base+m.end()+assignment.start())
            if target:
                self.invoke(target,args,closures,depth+1)
                result = target.result
                variable = re.search(r'(\w+)\s*=\s*(?:await\s*)?$',prior)
                if variable:
                    env[variable[1]]=result.rstrip('?')
                if result not in ('void','Never','Future'):
                    self.step(dest,fn.file,result,'return',target.offset)
            elif receiver and owner:
                key = (fn.owner, receiver.split('.')[-1])
                choices = self.wiring.get(key, ())
                if not choices:
                    continue
                self.dispatch_choices[key] = choices
                selected = self.dispatch_selection.get(key, choices[0][0])
                concrete = next((item for item in choices if item[0] == selected), None)
                methods = self.methods.get((selected, name), [])
                if not concrete or len(methods) != 1:
                    continue
                implementation = methods[0]
                site = re.search(r'\b'+re.escape(name)+r'\s*\(', self.sources[dest])
                self.step(dest, implementation.file,
                          selected+'.'+name+'(…) · wired implementation', 'dispatch',
                          site.start() if site else 0)
                if self.steps and self.steps[-1]['type'] == 'dispatch':
                    self.steps[-1]['wiring'] = concrete[1]
                self.invoke(implementation, args, closures, depth+1)

    def invocation(self, edge):
        """Find where a widget invokes the callback assigned in composition."""
        source = edge['from']
        code = self.sources[source]
        offset = sum(map(len, code.splitlines(keepends=True)[:edge['line']-1]))
        pos = code.find(edge['event'],offset)
        if pos<0:
            return
        containers = list(CALL.finditer(code,0,pos))
        for call in reversed(containers):
            owners = self.classes.get(call[1],[])
            if len(owners)!=1 or owners[0] not in self.injection.imports[source]:
                continue
            end = closing(code,call.end()-1)
            if end is None or end<pos:
                continue
            file = owners[0]
            uses = list(re.finditer(r'\b'+edge['event']+r'\s*\(', self.sources[file]))
            if len(uses)==1:
                site = uses[0]
                close = closing(self.sources[file],site.end()-1)
                if close is not None:
                    args = self.sources[file][site.end():close]
                    return {'from':file,'to':edge['to'],'type':'callback',
                            'line':self.sources[file].count('\n',0,site.start())+1,
                            'label':edge['event']+'('+args+') → '+edge['method']+'()'}
            break

    def attach(self, edge):
        candidates = [fn for (_,name),methods in self.methods.items() if name==edge['method']
                      for fn in methods if fn.file==edge['to']]
        if len(candidates)!=1:
            return
        self.steps=[]
        self.constructed=set()
        self.invoke(candidates[0],[],{},0)
        if self.steps:
            edge['flow']=self.steps
            invocation = self.invocation(edge)
            if invocation:
                edge['invocation'] = invocation
