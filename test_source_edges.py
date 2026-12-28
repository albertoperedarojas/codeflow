import tempfile
import unittest
from pathlib import Path

from scan import SCANNERS


class SourceEdgesTest(unittest.TestCase):
    def scan(self, ext, page, worker):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / ('page.' + ext)).write_text(page)
            (root / ('worker.' + ext)).write_text(worker)
            return SCANNERS['.' + ext](root)['edges']

    def test_cross_file_labels(self):
        examples = [
            ('py', 'from worker import bake\nbake(item)', 'def bake(item): pass'),
            ('ts', "import { bake } from './worker';\nbake(item);", 'export function bake(item: string) {}'),
            ('swift', 'func run() { bake(item) }', 'func bake(_ item: String) {}'),
            ('dart', "import 'worker.dart';\nvoid run() { bake(item); }", 'void bake(String item) {}'),
        ]
        for ext, page, worker in examples:
            with self.subTest(ext=ext):
                for name in ('bake', 'freeze'):
                    edges = self.scan(ext, page.replace('bake', name), worker.replace('bake', name))
                    self.assertEqual([e['label'] for e in edges if e['type']=='calls'], [name+'(item)'])

    def test_callback_and_comments(self):
        edges = self.scan('dart', """import 'worker.dart';
final Worker service = Worker();
void show() {
  // service.skip();
  print('service.skip()');
  Button(onBake: service.bake);
}""", 'class Worker { void bake() {} }')
        self.assertEqual([e['label'] for e in edges if e.get('event')], ['onBake: service.bake'])
        self.assertFalse(any('skip' in e.get('label', '') for e in edges))

    def composition(self, ext, main, types):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / ('main.' + ext)).write_text(main)
            (root / ('worker.' + ext)).write_text(types)
            return [e for e in SCANNERS['.'+ext](root)['edges'] if e['type']=='creates']

    def test_injected_arguments(self):
        worker = """
abstract class Clock { void tick(); }
class Alarm {
  final Clock _source;
  final int limit;
  final Clock fallback;
  Alarm(this._source, this.limit, {required this.fallback});
}
"""
        for variable in ('timer', 'watch'):
            edges = self.composition('dart', "import 'worker.dart';\n"
                f"void main() {{ Alarm({variable}, count, fallback: build(a, b)); }}", worker)
            self.assertEqual(edges[0]['injections'], [variable, 'fallback'])
            self.assertEqual(edges[0]['constructorName'], 'Alarm')
            self.assertIn('build(a, b)', edges[0]['label'])

    def test_data_is_not_injection(self):
        edges = self.composition('dart', """import 'worker.dart';
void main() { Point(x, y); Editor(seed()); }""", """
class Point { final int x; final int y; Point(this.x, this.y); }
class Editor {
  State _state;
  Editor(State initial) : _state = initial;
  void edit() { _state = _state.next(); }
}""")
        self.assertEqual(len(edges), 2)
        self.assertFalse(any('injections' in edge for edge in edges))

    def test_stored_collaborators(self):
        examples = [
            ('py', 'from worker import Alarm\nAlarm(clock)',
             'class Alarm:\n    def __init__(self, service):\n        self.source = service\n    def run(self): self.source.tick()'),
            ('ts', "import { Alarm } from './worker';\nnew Alarm(clock);",
             'export class Alarm { constructor(private service: Clock) {} run() { this.service.tick(); } }'),
            ('swift', 'let alarm = Alarm(service: clock)',
             'class Alarm { let source: Clock; init(service: Clock) { self.source = service }; func run() { source.tick() } }'),
        ]
        for ext, main, worker in examples:
            with self.subTest(ext=ext):
                edges = self.composition(ext, main, worker)
                self.assertEqual(edges[0]['injections'], ['service' if ext=='swift' else 'clock'])

    def test_concrete_implementation_tracks_source(self):
        worker = """
abstract class Clock {}
class WallClock implements Clock {}
class TestClock implements Clock {}
class Alarm { final Clock clock; Alarm(this.clock); }
"""
        for name in ('WallClock', 'TestClock'):
            edges = self.composition('dart', f"""import 'worker.dart';
void unrelated() {{ final clock = WallClock(); }}
void main() {{
  final clock = {name}();
  final alias = clock;
  Alarm(alias);
  Alarm({name}());
}}""", worker)
            alarms = [e for e in edges if e.get('constructorName') == 'Alarm']
            self.assertEqual([e['implementations'] for e in alarms],
                             [{'alias': name}, {'clock': name}])

    def test_factory_and_unknown_binding(self):
        edges = self.composition('dart', """import 'worker.dart';
void main() { Alarm(make()); Alarm(unknown()); }
""", """
abstract class Clock {}
class Sundial implements Clock {}
Clock make() { return Sundial(); }
class Alarm { final Clock clock; Alarm(this.clock); }
""")
        self.assertEqual(edges[0]['implementations'], {'clock': 'Sundial'})
        self.assertNotIn('implementations', edges[1])

    def test_runtime_follows_wiring_and_skips_ambiguous_bindings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / 'port.dart').write_text('abstract class Clock { void tick(); }')
            (root / 'adapters.dart').write_text("""import 'port.dart';
class Sundial implements Clock { void tick() {} }
class Watch implements Clock { void tick() {} }""")
            (root / 'alarm.dart').write_text("""import 'port.dart';
void notify(Clock source) { source.tick(); }
class Alarm {
  final Clock clock;
  Alarm(this.clock);
  void run() { clock.tick(); notify(clock); }
}""")
            for bindings in [('Watch',), ('Sundial',), ('Watch','Sundial')]:
                (root / 'main.dart').write_text("import 'alarm.dart';\nimport 'adapters.dart';\n"
                    + 'void main() {' + ''.join(f'Alarm({name}());' for name in bindings) + '}')
                edges = SCANNERS['.dart'](root)['edges']
                calls = [e for e in edges if e['type']=='calls' and 'tick(' in e['label']]
                self.assertEqual(len(calls), 2)
                for edge in calls:
                    if len(bindings)==1:
                        self.assertEqual(edge['resolvedCall'], bindings[0]+'.tick()')
                        self.assertEqual(edge['to'], 'adapters')
                    else:
                        self.assertNotIn('resolvedCall', edge)
                        self.assertEqual(edge['to'], 'port')

    def test_return_types_from_source(self):
        examples = [
            ('dart', "import 'worker.dart';\nvoid run() { fetch(); }", 'Future<Map<String, int>> fetch() async => {};', 'Map<String, int>'),
            ('py', 'from worker import fetch\nfetch()', 'def fetch() -> list[str]: pass', 'list[str]'),
            ('ts', "import { fetch } from './worker';\nfetch();", 'export async function fetch(): Promise<Receipt> {}', 'Receipt'),
            ('swift', 'func run() { fetch() }', 'func fetch() -> Invoice {}', 'Invoice'),
            ('dart', "import 'worker.dart';\nvoid run() { fetch(); }", 'Future<void> fetch() async {}', None),
        ]
        for ext, page, worker, result in examples:
            with self.subTest(ext=ext, result=result):
                calls = [e for e in self.scan(ext, page, worker) if e['type']=='calls']
                self.assertEqual([e.get('returnType') for e in calls], [result])

    def test_callback_walk_follows_nested_closure_in_order(self):
        for action in ('deliver', 'publish'):
            edges = self.scan('dart', f"""import 'worker.dart';
final Sender sender = Sender();
void main() {{ Button(onSend: sender.{action}); }}""", f"""
class Sender {{
  void {action}() => _wrap(() => _send());
  void _wrap(String Function() operation) {{
    _start();
    final response = operation();
    _finish();
  }}
  void _start() {{}}
  String _send() => 'done';
  void _finish() {{}}
  void unrelated() => _send();
}}""")
            event = next(e for e in edges if e.get('event')=='onSend')
            self.assertEqual([s['label'] for s in event['flow']],
                             ['Sender._wrap(…)', 'Sender._start()', 'operation()',
                              'Sender._send()', 'String', 'Sender._finish()'])
