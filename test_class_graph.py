import tempfile
import unittest
from pathlib import Path

from scanners.class_graph import build_class_graph, declarations


class ClassGraphTests(unittest.TestCase):
    def test_constructor_arguments_do_not_reverse_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sources = {
                'app.dart': 'class App { void start() { FloorUseCases(MemoryFloorRepository()); } }',
                'use_cases.dart': 'class FloorUseCases { final FloorRepository repo; FloorUseCases(this.repo); }',
                'repository.dart': 'abstract class FloorRepository {}\nclass MemoryFloorRepository implements FloorRepository {}',
            }
            for path, source in sources.items():
                (root / path).write_text(source)
            graph = {
                'nodes': [{'id': path, 'path': path} for path in sources],
                'edges': [
                    {'from': 'app.dart', 'to': 'use_cases.dart', 'type': 'creates',
                     'constructorName': 'FloorUseCases', 'injections': ['repo'],
                     'implementations': {'repo': 'MemoryFloorRepository'}, 'line': 1},
                    {'from': 'app.dart', 'to': 'repository.dart', 'type': 'creates',
                     'constructorName': 'MemoryFloorRepository', 'line': 1},
                ],
            }
            result = build_class_graph(graph, tmp)
            names = {node['id']: node['label'] for node in result['nodes']}
            links = {(names[e['from']], names[e['to']], e['type']) for e in result['edges']}
            self.assertIn(('FloorUseCases', 'FloorRepository', 'usesType'), links)
            self.assertIn(('MemoryFloorRepository', 'FloorRepository', 'implements'), links)
            self.assertFalse(any(a == 'FloorUseCases' and b == 'MemoryFloorRepository'
                                 for a, b, _ in links))
            self.assertFalse(any(kind == 'inject' for _, _, kind in links))
            construction = next(e for e in result['edges'] if e.get('constructorName') == 'FloorUseCases')
            self.assertEqual(construction['implementations'], {'repo': 'MemoryFloorRepository'})

    def test_runtime_calls_use_receiver_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.dart').write_text('class App {\n  final Service service;\n  void run() => service.load();\n}\nclass Service {\n  void load() {}\n}\n')
            graph = {'nodes': [{'id': 'app', 'path': 'app.dart'}], 'edges': []}
            result = build_class_graph(graph, tmp)
            names = {node['id']: node['label'] for node in result['nodes']}
            self.assertIn(('App', 'Service', 'calls'),
                          [(names[e['from']], names[e['to']], e['type']) for e in result['edges']])

    def test_class_relationships_and_source_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'repo.dart').write_text('abstract class Repo {}\nclass MemoryRepo implements Repo {}\n')
            (root / 'app.dart').write_text('class App {\n  final Repo repo;\n  App() : repo = MemoryRepo();\n}\n')
            graph = {'nodes': [{'id': 'repo', 'path': 'repo.dart'}, {'id': 'app', 'path': 'app.dart'}],
                     'edges': [{'from': 'app', 'to': 'repo', 'type': 'creates',
                                'constructorName': 'MemoryRepo', 'line': 3}]}
            result = build_class_graph(graph, tmp)
            names = {node['id']: node['label'] for node in result['nodes']}
            links = {(names[e['from']], names[e['to']], e['type']) for e in result['edges']}
            self.assertIn(('MemoryRepo', 'Repo', 'implements'), links)
            self.assertIn(('App', 'Repo', 'usesType'), links)
            self.assertIn(('App', 'MemoryRepo', 'creates'), links)
            self.assertEqual(next(n for n in result['nodes'] if n['label'] == 'MemoryRepo')['line'], 2)

    def test_python_and_ambiguous_names(self):
        self.assertEqual(declarations('class A:\n    pass\n', '.py')[0]['name'], 'A')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, source in [('a.py', 'class Repo: pass'), ('b.py', 'class Repo: pass'),
                                 ('c.py', 'class App:\n    repo: Repo')]:
                (root / name).write_text(source)
            graph = {'nodes': [{'id': name, 'path': name} for name in ('a.py', 'b.py', 'c.py')], 'edges': []}
            self.assertFalse(build_class_graph(graph, tmp)['edges'])


if __name__ == '__main__':
    unittest.main()
