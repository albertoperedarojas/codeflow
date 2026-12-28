import unittest
from pathlib import Path

from scanners.flutter_actions import find_flutter_actions


def actions(source):
    return find_flutter_actions({'page': source}, [], {'page': Path('page.dart')})


class FlutterActionsTests(unittest.TestCase):
    def test_cross_file_wiring_and_expression_body(self):
        sources = {
            'port': 'abstract class Port { Future<void> send(); }',
            'live': """
class Live implements Port {
  final SupabaseClient _client;
  Live(this._client);
  Future<void> send() => guard(() async {
    await _client.from('orders').update({}).eq('id', 1);
  });
  Future<void> guard(Future<void> Function() action) async { await action(); }
}
""",
            'use': 'class Use { final Port repo; Use(this.repo); Future<void> run() => repo.send(); }',
            'app': "import 'use.dart'; import 'live.dart'; Use make() => Use(Live(client));",
            'page': """
class Page {
  final Use use;
  Page(this.use);
  void send() { use.run(); }
  Widget build() => CupertinoButton(onPressed: send, child: Text('Send'));
}
""",
        }
        edges = [{'from': 'app', 'to': name, 'type': 'import'} for name in ('use', 'live')]
        found = find_flutter_actions(sources, edges, {name: Path(name+'.dart') for name in sources})
        labels = [s['label'] for s in found[0]['steps']]
        self.assertTrue(any('Live.send' in label for label in labels))
        self.assertTrue(any('SupabaseClient.from' in label and 'update' in label for label in labels))

    def test_wired_implementations_are_alternatives(self):
        found = actions("""
abstract class Port { void send(); }
class Live implements Port { void send() { Supabase.instance.save(); } }
class Demo implements Port { void send() { remember(); } }
class Unused implements Port { void send() { ignore(); } }
class UseCases {
  final Port _repo;
  UseCases(this._repo);
  void run() { _repo.send(); }
}
class App {
  final Live _repo;
  App(this._repo);
  UseCases buildLive() => UseCases(_repo);
  factory App.demo() => App(Demo());
  UseCases buildDemo() => UseCases(Demo());
}
class Page {
  final UseCases use;
  Page(this.use);
  void send() { use.run(); }
  Widget build() => CupertinoButton(onPressed: send, child: Text('Send'));
}
""")
        action, = found
        self.assertEqual({p['label'] for p in action['paths']}, {'Via Live', 'Via Demo'})
        for path in action['paths']:
            dispatch = [s for s in path['steps'] if s['type'] == 'dispatch']
            self.assertEqual(len(dispatch), 1)
            self.assertIn(path['label'].split()[-1]+'.send', dispatch[0]['label'])
            self.assertEqual(dispatch[0]['wiring']['file'], 'page')
            self.assertFalse(any('Unused' in s['label'] for s in path['steps']))

    def test_conditional_callback_and_exception_paths(self):
        found = actions("""
class Gate {
  bool _busy = false;
  String _error = '';
  Future<void> _submit() async {
    setState(() { _busy = true; });
    try {
      await Supabase.instance.client.auth.signInWithPassword();
    } catch (_) {
      setState(() => _error = 'Failed');
    } finally {
      setState(() => _busy = false);
    }
  }
  Widget build() => CupertinoButton.filled(
    onPressed: _busy ? null : _submit, child: const Text('Entrar'));
}
""")
        action, = found
        self.assertEqual(action['name'], 'Entrar')
        self.assertEqual(len(action['paths']), 2)
        success, error = action['paths']
        labels = lambda path: [step['label'] for step in path['steps']]
        self.assertTrue(any('signInWithPassword' in s for s in labels(success)))
        self.assertNotIn('Set _error', labels(success))
        self.assertIn('Set _error', labels(error))
        self.assertEqual(labels(success).count('Set _busy'), 2)
        self.assertEqual(labels(error).count('Set _busy'), 2)

    def test_labels_do_not_come_from_callback_content(self):
        found = actions("""
class Page {
  void open() { Navigator.of(context).pop(); }
  Widget build() => Column(children: [
    FloorButton(label: ready ? 'Continue' : 'Wait', onPressed: open),
    CupertinoButton(onPressed: () => open(), child: Text('Mesa ${items.map((x) => x).join(', ')}')),
    CupertinoTextField(placeholder: 'Password', onSubmitted: (_) => open()),
  ]);
}
""")
        self.assertEqual([a['name'] for a in found], ['Continue', 'Mesa …', 'Password'])
        self.assertIn('Navigator.of(context).pop()', [s['label'] for s in found[0]['steps']])

    def test_no_widget_constructors_in_action_trace(self):
        found = actions("""
class Page {
  void open() { showModal(builder: () => Text('Hello')); }
  Widget build() => CupertinoButton(onPressed: open, child: Text('Open'));
}
""")
        self.assertFalse(any('_Page.Text' in step['label'] for step in found[0]['steps']))


if __name__ == '__main__':
    unittest.main()
