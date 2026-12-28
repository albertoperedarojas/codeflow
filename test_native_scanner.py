import tempfile
import unittest
from pathlib import Path

from scanners.native_scanner import scan, declarations
from scanners.class_graph import build_class_graph


class NativeScannerTests(unittest.TestCase):
    def test_cpp_and_cuda_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'include').mkdir()
            (root/'src').mkdir()
            (root/'include/base.hpp').write_text(
                'class Base { public: virtual void run(); };\n'
                'class Worker : public Base { public: void run() override; };\n')
            (root/'include/kernels.cuh').write_text('__global__ void scale(float* data);\n')
            (root/'src/kernels.cu').write_text(
                '#include "../include/kernels.cuh"\n'
                '__global__ void scale(float* data) { data[0] *= 2; }\n')
            (root/'src/main.cpp').write_text(
                '#include "../include/base.hpp"\n'
                '#include "../include/kernels.cuh"\n'
                'void execute(Worker* worker, float* data) {\n'
                '  worker->run();\n  scale<<<1, 32>>>(data);\n}\n'
                '// fake<<<1, 2>>>(data);\n')
            (root/'src/worker.cpp').write_text(
                '#include "../include/base.hpp"\nvoid Worker::run() {}\n')
            graph = scan(root)
            names = {n['id']: n['path'] for n in graph['nodes']}
            links = {(names[e['from']], names[e['to']], e['type']) for e in graph['edges']}
            self.assertIn(('src/main.cpp', 'include/base.hpp', 'import'), links)
            self.assertIn(('src/main.cpp', 'src/worker.cpp', 'calls'), links)
            self.assertIn(('src/main.cpp', 'src/kernels.cu', 'launches'), links)
            self.assertFalse(any('fake' in e['label'] for e in graph['edges']))
            classes = build_class_graph(graph, tmp)
            self.assertTrue(any(e['type']=='launches' for e in classes['edges']))
            self.assertTrue(any(e['type']=='extends' for e in classes['edges']))

    def test_symbols_ignore_comments_and_strings(self):
        source = '// class Fake {};\nconst char* s = "class Hidden {};";\nstruct Real {};\n'
        self.assertEqual([d['name'] for d in declarations(source)], ['Real'])

    def test_namespaces_and_templated_kernel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'kernels.cu').write_text(
                'namespace gpu {\ntemplate <typename T>\n'
                '__global__ void scale(T* data) { data[0] *= 2; }\n}\n')
            (root/'host.cpp').write_text(
                'void run(float* data) {\n  gpu::scale<float><<<1, 32>>>(data);\n}\n')
            graph = scan(root)
            self.assertTrue(any(e['type']=='launches' and e['targetSymbol']=='scale'
                                for e in graph['edges']))


if __name__ == '__main__':
    unittest.main()
