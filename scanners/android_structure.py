"""Add Android project configuration and resource groups to both graph views."""
import re
from pathlib import Path
import xml.etree.ElementTree as ET

SKIP = {'.git', '.gradle', '.idea', '.kotlin', 'build', 'out', 'generated', 'node_modules'}
ANDROID = '{http://schemas.android.com/apk/res/android}'


def add_android_structure(graph, root):
    root = Path(root).resolve()
    def files(pattern):
        return sorted(p for p in root.rglob(pattern) if p.is_file() and not p.is_symlink()
                      and not any(part in SKIP for part in p.relative_to(root).parts))

    manifests = files('AndroidManifest.xml')
    if not manifests:
        return
    configs = files('build.gradle.kts') + files('build.gradle') + files('settings.gradle.kts') + files('settings.gradle')
    nodes, file_edges, class_edges, resources = [], [], [], []
    class_nodes = graph['classGraph']['nodes']
    source_files = {n.get('path'): n for n in graph['nodes']}
    def node(path, kind, label=None, hidden=False):
        rel = path.relative_to(root).as_posix()
        ident = 'android::'+kind+'::'+rel
        return {'id': ident, 'path': rel, 'sub': path.name, 'label': label or path.name,
                'displayName': label or path.name, 'kind': kind, 'phase': 'compile',
                'projectStructure': True, 'hiddenResource': hidden, 'emoji': '📄',
                'info': rel, 'x': 0, 'y': 0, 'z': 0}
    def edge(a, b, kind, **extra):
        if a != b:
            return {'from': a, 'to': b, 'type': kind, **extra}
    def add(a, b, kind, class_target=None, **extra):
        e = edge(a,b,kind,**extra)
        if e:
            file_edges.append(e)
            class_edges.append({**e, 'to': class_target or b})

    by_path = {}
    for p in configs + manifests:
        n = node(p, 'manifest' if p.name == 'AndroidManifest.xml' else 'gradle')
        if n['path'] in by_path:
            continue
        by_path[n['path']] = n
        nodes.append(n)
        if n['kind'] == 'gradle':
            text = p.read_text(errors='replace')
            deps = re.findall(r'\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|debugImplementation)\s*\(\s*[\'"]([^\'"]+)', text)
            n['info'] += ('\nDependencies: '+', '.join(deps[:12])) if deps else '\nGradle configuration'
        else:
            n['info'] += '\nAndroid manifest'

    # Each res directory gets one card. Its files appear when expanded.
    res_dirs = set()
    for manifest in manifests:
        candidate = manifest.parent/'res'
        if candidate.is_dir() and not candidate.is_symlink():
            res_dirs.add(candidate)
    groups = {}
    for directory in sorted(res_dirs):
        group = node(directory, 'resources', 'res/ · resources')
        groups[directory] = group
        nodes.append(group)
        for p in sorted(directory.rglob('*')):
            if p.is_file() and not p.is_symlink() and not any(x in SKIP for x in p.relative_to(root).parts):
                item = node(p, 'resource', hidden=True)
                resources.append(item)
                e = edge(group['id'], item['id'], 'contains')
                file_edges.append(e);class_edges.append(e.copy())

    for manifest in manifests:
        mnode = by_path[manifest.relative_to(root).as_posix()]
        build = next((p for p in configs if p.parent == manifest.parent.parent.parent and p.name.startswith('build.gradle')), None)
        namespace = ''
        if build:
            match = re.search(r'\bnamespace\s*(?:=\s*)?[\'"]([^\'"]+)', build.read_text(errors='replace'))
            namespace = match[1] if match else ''
            add(by_path[build.relative_to(root).as_posix()]['id'], mnode['id'], 'configures')
        if manifest.parent/'res' in groups:
            add(mnode['id'], groups[manifest.parent/'res']['id'], 'resource')
        try:
            tree = ET.parse(manifest).getroot()
        except (ET.ParseError, OSError):
            continue
        permissions = [p.get(ANDROID+'name', '').rsplit('.', 1)[-1] for p in tree.findall('uses-permission')]
        components = [e.tag for e in tree.findall('./application/*') if e.tag in ('activity', 'service', 'receiver', 'provider')]
        mnode['info'] += ('\nPermissions: '+', '.join(permissions)) if permissions else ''
        mnode['info'] += ('\nComponents: '+', '.join(sorted(set(components)))) if components else ''
        namespace = tree.get('package') or namespace
        for activity in tree.findall('./application/activity'):
            name = activity.get(ANDROID+'name', '')
            full = namespace+name if name.startswith('.') else name
            short = full.rsplit('.', 1)[-1]
            targets = [n for n in class_nodes if n.get('label') == short and n.get('fileId') in {v['id'] for v in source_files.values()}]
            if len(targets) != 1:
                continue
            target = targets[0]
            launcher = any(any(a.get(ANDROID+'name') == 'android.intent.action.MAIN' for a in f.findall('action'))
                           and any(c.get(ANDROID+'name') == 'android.intent.category.LAUNCHER' for c in f.findall('category'))
                           for f in activity.findall('intent-filter'))
            add(mnode['id'], target['fileId'], 'launches' if launcher else 'declares', target['id'],
                label='Launcher activity' if launcher else 'Activity declaration')
            if launcher:
                target['entry'] = True
                target['roles'] = [r for r in target.get('roles', []) if r.get('type') != 'start'] + [
                    {'type':'start','icon':'▶️','label':'Android app start','confidence':'high',
                     'evidence':'MAIN and LAUNCHER in AndroidManifest.xml'}]
                source = next((n for n in graph['nodes'] if n['id'] == target['fileId']), None)
                if source:
                    source['entry'] = True
                    source['roles'] = target['roles']
    # Show source references to Android's generated R resources as links to res/.
    from .kotlin_scanner import declarations
    for rel, source_node in source_files.items():
        if not rel or not rel.endswith('.kt'):
            continue
        source_path = root/rel
        candidates = [(directory, group) for directory, group in groups.items() if directory.parent in source_path.parents]
        if not candidates:
            continue
        _, group = max(candidates, key=lambda pair: len(pair[0].parts))
        text = source_path.read_text(errors='replace')
        matches = list(re.finditer(r'\bR\.(?:string|drawable|mipmap|style|color|layout|dimen|id|raw)\.\w+', text))
        if not matches:
            continue
        file_edges.append({'from':source_node['id'], 'to':group['id'], 'type':'resource'})
        decls = declarations(text)
        seen_owners = set()
        for match in matches:
            line = text.count('\n', 0, match.start())+1
            owners = [d for d in decls if d['line'] <= line <= d['end']]
            if not owners:
                continue
            owner = min(owners, key=lambda d:d['end']-d['line'])
            target = next((n for n in class_nodes if n.get('fileId')==source_node['id'] and n.get('line')==owner['line'] and n.get('label')==owner['name']), None)
            if target and target['id'] not in seen_owners:
                seen_owners.add(target['id'])
                class_edges.append({'from':target['id'], 'to':group['id'], 'type':'resource'})
    settings = [n for n in nodes if n['kind']=='gradle' and n['sub'].startswith('settings.gradle')]
    builds = [n for n in nodes if n['kind']=='gradle' and n['sub'].startswith('build.gradle')]
    for s in settings:
        for b in builds:
            add(s['id'], b['id'], 'configures')
    all_nodes = nodes + resources
    graph['nodes'].extend(all_nodes)
    graph['edges'].extend(file_edges)
    class_graph = graph['classGraph']
    class_graph['nodes'].extend({**n, 'fileId':n['id']} for n in all_nodes)
    class_graph['edges'].extend(class_edges)
    graph['androidStructure'] = {'resources':len(resources), 'configuration':len(nodes)}
