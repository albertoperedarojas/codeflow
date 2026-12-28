import unittest
import tempfile
from pathlib import Path

from scanners.graph_contract import normalize_graph, annotate_roles
from scan import merge_graphs


class GraphContractTests(unittest.TestCase):
    def test_normalize_adds_version_and_checks_edges(self):
        graph = normalize_graph({'nodes': [{'id': 'a'}],
                                 'edges': [{'from': 'a', 'to': 'a', 'type': 'calls'}]},
                                'Python', '/project')
        self.assertEqual(graph['meta']['schemaVersion'], 1)
        self.assertEqual(graph['meta']['files'], 1)

    def test_rejects_duplicate_node_ids(self):
        with self.assertRaisesRegex(ValueError, 'duplicate node id'):
            normalize_graph({'nodes': [{'id': 'a'}, {'id': 'a'}], 'edges': []}, 'Python', '.')

    def test_rejects_dangling_edges(self):
        with self.assertRaisesRegex(ValueError, 'missing node'):
            normalize_graph({'nodes': [{'id': 'a'}],
                             'edges': [{'from': 'a', 'to': 'missing'}]}, 'Python', '.')

    def test_merge_namespaces_colliding_ids_and_remaps_edges(self):
        source = {'nodes': [{'id': 'main'}],
                  'edges': [{'from': 'main', 'to': 'main', 'type': 'calls'}]}
        graph = merge_graphs([source, source], ['Python', 'TypeScript'], '.')
        self.assertEqual({node['id'] for node in graph['nodes']},
                         {'python::main', 'typescript::main'})
        self.assertEqual({edge['from'] for edge in graph['edges']},
                         {'python::main', 'typescript::main'})

    def test_role_hints_include_source_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'main.py').write_text('def main():\n    requests.get("https://example.test")\n')
            graph = {'nodes': [{'id': 'main', 'path': 'main.py'}], 'edges': []}
            annotate_roles(graph, tmp)
            roles = {role['type']: role for role in graph['nodes'][0]['roles']}
            self.assertEqual(roles['start']['confidence'], 'high')
            self.assertIn('requests.get', roles['network']['evidence'])


if __name__ == '__main__':
    unittest.main()
