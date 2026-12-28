import shutil
import tempfile
import unittest
from pathlib import Path

from scan import detect_language, SCANNERS


@unittest.skipUnless(shutil.which("dotnet"), "requires .NET 10 SDK")
class CSharpTest(unittest.TestCase):
    def test_bindings_and_returns(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / 'obj').mkdir()
            (root / 'obj/Generated.cs').write_text('class Generated {}')
            (root / 'Program.cs').write_text('''
                services.AddScoped<IClock, WallClock>();
                var alarm = new Alarm(new WallClock());
                await alarm.Run();
            ''')
            (root / 'IClock.cs').write_text('interface IClock { Task<int> Read(); }')
            (root / 'WallClock.cs').write_text('class WallClock : IClock { public Task<int> Read() => Task.FromResult(5); }')
            (root / 'Alarm.cs').write_text('''
                class Alarm {
                    readonly IClock clock;
                    public Alarm(IClock c) { clock = c; }
                    public async Task<int> Run() => await clock.Read();
                }
            ''')
            self.assertEqual(detect_language(root), '.cs')
            graph = SCANNERS['.cs'](root)
            self.assertEqual(len(graph['nodes']), 4)
            edges = graph['edges']
            self.assertTrue(any(e['type']=='implements' and e['to']=='IClock.cs' for e in edges))
            self.assertTrue(any(e['type']=='wires' and e['to']=='WallClock.cs' for e in edges))
            self.assertTrue(any(e.get('implementations')=={'c':'WallClock'} for e in edges))
            call = next(e for e in edges if e.get('resolvedCall')=='WallClock.Read()')
            self.assertEqual((call['from'],call['to'],call['returnType']),('Alarm.cs','WallClock.cs','int'))

    def test_actions_follow_separate_ui_callbacks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'Window.cs').write_text('''
                class Window {
                    readonly Notes notes = new();
                    void Button(string label, Action callback) {}
                    void Build() {
                        Button("Create note", () => notes.Create());
                        Button("Delete note", () => notes.Delete());
                    }
                }
            ''')
            (root/'Notes.cs').write_text('''
                class Notes {
                    public string Create() => "example";
                    public void Delete() {}
                }
            ''')
            graph=SCANNERS['.cs'](root)
            actions={a['name']:[step['label'] for step in a['steps']] for a in graph['actions']}
            self.assertEqual(actions['Create note'], ['Notes.Create()', 'string'])
            self.assertEqual(actions['Delete note'], ['Notes.Delete()'])
            self.assertTrue(any(e['type']=='creates' and e['to']=='Notes.cs' for e in graph['edges']))

    def test_boolean_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'Window.cs').write_text('''
                class Window {
                    string status;
                    void Button(string label, Action callback) {}
                    void Build() {
                        Button("Publish", async () => {
                            var accepted = await Gate.Check();
                            if (!accepted) { status = "blocked"; return; }
                            Gate.Send();
                        });
                        Button("Preview", () => {
                            if (Gate.Ready()) Gate.Send(); else Gate.Wait();
                        });
                    }
                }
            ''')
            (root/'Gate.cs').write_text('''
                static class Gate {
                    public static Task<bool> Check() => Task.FromResult(Ready());
                    public static bool Ready() => DateTime.Now.Second > 30;
                    public static void Send() {}
                    public static void Wait() {}
                }
            ''')
            actions = {a['name']: a for a in SCANNERS['.cs'](root)['actions']}
            for name in ['Publish', 'Preview']:
                traces = [[s['label'] for s in path['steps']] for path in actions[name]['paths']]
                self.assertEqual(len(traces), 2)
                sent = next(t for t in traces if 'Gate.Send()' in t)
                blocked = next(t for t in traces if 'Gate.Send()' not in t)
                self.assertIn('true', sent)
                self.assertIn('false', blocked)
                self.assertNotIn('Gate.Wait()', sent)
                if name == 'Publish':
                    self.assertEqual(blocked[-2:], ['Set status', 'Return'])
                else:
                    self.assertEqual(blocked[-1], 'Gate.Wait()')

    def test_nested_decisions_and_inverted_result(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'Window.cs').write_text('''
                class Window {
                    bool offline, expired, audit, admin;
                    void Button(string label, Action callback) {}
                    bool Blocked() {
                        if (offline || expired) return true;
                        return false;
                    }
                    void Deny() {}
                    void Log() {}
                    void Publish() {}
                    void Preview() {}
                    void Build() {
                        Button("Send", () => {
                            if (Blocked()) { Deny(); return; }
                            if (audit) Log();
                            if (admin) Publish(); else Preview();
                        });
                        Button("Choose", () => {
                            switch (DateTime.Now.Day) {
                                case 1: Preview(); break;
                                case 2: Publish(); break;
                                default: Deny(); return;
                            }
                            Log();
                        });
                    }
                }
            ''')
            actions = {a['name']: a for a in SCANNERS['.cs'](root)['actions']}
            paths = actions['Send']['paths']
            self.assertEqual(len(paths), 6)
            denied = [p for p in paths if 'Deny()' in p['label']]
            self.assertEqual(len(denied), 2)
            for path in denied:
                self.assertIn('true', [e['label'] for e in path['steps']])
                self.assertNotIn('Log()', path['label'])
            self.assertEqual({p['label'] for p in paths if p not in denied},
                             {'Log() → Publish()', 'Log() → Preview()', 'Preview()', 'Publish()'})
            self.assertEqual({p['label'] for p in actions['Choose']['paths']},
                             {'Preview() → Log()', 'Publish() → Log()', 'Deny() → Return'})

    def test_http_routes_and_registered_services(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'Program.cs').write_text('''
                builder.Services.AddTransient<IQueue, Pending>();
                var group = app.MapGroup("/tasks");
                group.MapPost("/{id}", (int id, IQueue queue) => {
                    if (queue.Exists(id)) return Results.Conflict();
                    return Results.Ok(queue.Add(id));
                });
                app.MapGet("/status", Check);
                static bool Check() => Pending.Available();
            ''')
            (root/'Queue.cs').write_text('''
                interface IQueue { bool Exists(int id); int Add(int id); }
                class Pending : IQueue {
                    public bool Exists(int id) => id > 0;
                    public int Add(int id) => id;
                    public static bool Available() => true;
                }
            ''')
            (root/'Controller.cs').write_text('''
                [ApiController, Route("v1/[controller]")]
                public class JobsController(IQueue queue) : ControllerBase {
                    [HttpDelete("{id}")] public bool Remove(int id) => queue.Exists(id);
                    [NonAction, HttpGet] public void Ignore() {}
                }
            ''')
            actions = {a['name']: a for a in SCANNERS['.cs'](root)['actions']}
            self.assertEqual(set(actions), {'POST /tasks/{id}', 'DELETE /v1/Jobs/{id}', 'GET /status'})
            self.assertEqual(actions['GET /status']['steps'][0]['label'], 'Pending.Available()')
            self.assertEqual(actions['DELETE /v1/Jobs/{id}']['steps'][0]['label'], 'Pending.Exists(id)')
            paths = actions['POST /tasks/{id}']['paths']
            self.assertEqual(len(paths), 2)
            self.assertEqual(sum(any(e['label']=='Pending.Add(id)' for e in p['steps']) for p in paths), 1)

    def test_desktop_and_mobile_views(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'Views.cs').write_text('''
                namespace Demo;
                class App : Application {}
                class Shell : Window {
                    void Pick(object sender, RoutedEventArgs e) { Service.Open(); }
                }
                class Page : ContentPage {
                    void Tap(object sender, EventArgs e) { Service.Open(); }
                }
                class Model { public ICommand Run => new Command(() => Service.Open()); }
            ''')
            (root/'Service.cs').write_text('static class Service { public static void Open() {} }')
            ns = 'xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" xmlns:vm="clr-namespace:Demo"'
            (root/'App.xaml').write_text(f'<Application {ns} x:Class="Demo.App" StartupUri="Window.xaml"/>')
            (root/'Window.xaml').write_text(f'''<Window {ns} x:Class="Demo.Shell">
                <Button Content="Pick file" Click="Pick"/>
                <Button Content="Unbound" Click="Unknown"/>
            </Window>''')
            (root/'Page.xaml').write_text(f'''<ContentPage {ns} x:Class="Demo.Page" x:DataType="vm:Model">
                <Button Text="Start" Clicked="Tap"/>
                <Button Text="Execute" Command="{{Binding Run}}"/>
            </ContentPage>''')
            (root/'Incomplete.xaml').write_text('<Window')
            graph = SCANNERS['.cs'](root)
            actions = {a['name']: a for a in graph['actions']}
            self.assertEqual(set(actions), {'Pick file', 'Start', 'Execute'})
            self.assertEqual(actions['Pick file']['from'], 'Window.xaml')
            self.assertTrue(any(e['from']=='App.xaml' and e['to']=='Window.xaml' for e in graph['edges']))
            for a in actions.values():
                self.assertEqual(a['steps'][0]['label'], 'Service.Open()')

    def test_console_entry_forms(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'Writer.cs').write_text('class Writer { public static void Print() {} }')
            for source in ['Write(); void Write() { Writer.Print(); }',
                           'class Boot { static void Main() { Writer.Print(); } }']:
                (root/'Launch.cs').write_text(source)
                actions = SCANNERS['.cs'](root)['actions']
                self.assertEqual(len(actions), 1)
                self.assertIn('Writer.Print()', [s['label'] for s in actions[0]['steps']])

    def test_chained_route_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'Endpoints.cs').write_text('''
                var api = app.MapGroup("/v").WithTags("service");
                var newer = api.MapGroup("orders").HasApiVersion(3, 1);
                newer.MapGet("/{id}", (int id) => id);
            ''')
            action, = SCANNERS['.cs'](root)['actions']
            self.assertEqual(action['name'], 'GET /v/orders/{id} · v3.1')

    def test_generated_commands_and_bindings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'Panel.cs').write_text('namespace Demo; class Panel {}')
            (root/'Model.cs').write_text('''
                namespace Demo;
                class Model {
                    [RelayCommand] async Task OnPublishAsync() { await Save(); }
                    Task Save() => Task.CompletedTask;
                    public Command Style = new Command();
                    public Command Format { get; } = new Command<string>(FormatAs);
                    string output;
                    void FormatAs(string value) { output = value; }
                }
            ''')
            (root/'Panel.xaml').write_text('''<Page xmlns:x="urn:test" x:Class="Demo.Panel"
                xmlns:local="clr-namespace:Demo" x:DataType="local:Model">
                <Button Text="Send" Command="{Binding PublishCommand, Mode=OneTime}"/>
                <Tap Command="{Binding Format}" CommandParameter="compact"/>
                <Button Command="{Binding PublishCommand, Source={StaticResource Other}}"/>
                <Button Command="{Binding MissingCommand}"/>
            </Page>''')
            graph = SCANNERS['.cs'](root)
            actions = {a['name']: a for a in graph['actions']}
            self.assertEqual(set(actions), {'Send', 'Format · compact'})
            self.assertEqual(actions['Send']['steps'][0]['label'], 'Model.Save()')
            self.assertEqual(actions['Format · compact']['steps'][0]['label'], 'Set output')
            self.assertEqual(sum(bool(e.get('binding')) for e in graph['edges']), 2)

    def test_console_delegate_forwarding(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'Program.cs').write_text('''
                var cli = new Options(background: x => new Job().Wait(),
                    launch: () => { var task = ActivatorUtilities.CreateInstance<Job>(provider); task.Start(); });
            ''')
            (root/'Options.cs').write_text('''
                using System.CommandLine;
                class Options {
                    public Options(Action launch, Action<int> background) {
                        primary.SetAction(launch);
                        secondary.SetAction(x => background(x));
                    }
                }
            ''')
            (root/'Job.cs').write_text('class Job { public void Wait() {} public void Start() {} }')
            actions = {a['name']: a for a in SCANNERS['.cs'](root)['actions']}
            self.assertEqual(actions['primary']['steps'][0]['label'], 'Job.Start()')
            self.assertEqual(actions['secondary']['steps'][0]['label'], 'Job.Wait()')
