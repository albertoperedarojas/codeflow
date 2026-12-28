"""Analyze saved C# source in a separate Roslyn process, without loading project files."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

SKIP = {'bin', 'obj', '.git', '.vs', 'node_modules', 'packages', 'Library', 'Temp', 'build'}


def collect_files(root):
    return sorted(f for f in root.rglob('*.cs')
                  if not SKIP.intersection(f.relative_to(root).parts)
                  and not f.name.lower().endswith(('.g.cs', '.generated.cs', '.g.i.cs'))
                  and f.is_file() and not f.is_symlink())


def scan(root):
    files = collect_files(root)
    if not files:
        return {'nodes': [], 'edges': [], 'meta': {'language': 'C#', 'project': str(root), 'files': 0}}
    home = Path(__file__).resolve().parents[1]
    runtime = next((p for p in (shutil.which('dotnet'), Path.home()/'.dotnet/dotnet',
                                '/usr/local/share/dotnet/dotnet', '/usr/share/dotnet/dotnet')
                    if p and Path(p).is_file()), None)
    if not runtime:
        raise RuntimeError('C# analysis needs the .NET 10 runtime or SDK.')
    if getattr(sys, 'frozen', False):
        dll = Path(sys.executable).parent / 'csharp/CodeFlow.dll'
    else:
        project = home / 'csharp/CodeFlow.csproj'
        dll = project.parent / 'bin/Release/net10.0/CodeFlow.dll'
        sources = [project, *project.parent.glob('*.cs')]
        if not dll.exists() or any(source.stat().st_mtime > dll.stat().st_mtime for source in sources):
            subprocess.run([runtime, 'build', str(project), '-c', 'Release', '--nologo'],
                           cwd=home, check=True, stdout=sys.stderr)
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_NOLOGO='1')
    result = subprocess.run([runtime, str(dll), str(root)], cwd=dll.parent,
                            input=json.dumps([f.relative_to(root).as_posix() for f in files]),
                            text=True, capture_output=True, env=env)
    if result.returncode:
        raise RuntimeError('C# analysis failed. Check the .NET 10 runtime. '+result.stderr[:400])
    return json.loads(result.stdout)
