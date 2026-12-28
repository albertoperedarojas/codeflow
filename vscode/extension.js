'use strict';
const vscode = require('vscode');
const path = require('node:path');
const fs = require('node:fs/promises');
const {execFile} = require('node:child_process');
const {randomBytes} = require('node:crypto');

// Move the trusted template's inline listeners into the nonce-bearing script.
// Scanned project data always arrives separately through postMessage.
function render(template, webview, context) {
  const nonce = randomBytes(18).toString('base64');
  const handlers = [];
  const html = template.replace(/ on(click|change|input)="([^"]*)"/g, (_, event, body) => {
    const id = 'data-action-' + handlers.length;
    handlers.push(`document.querySelector('[${id}]').addEventListener('${event}',function(event){${body}});`);
    return ' ' + id;
  });
  const css = webview.asWebviewUri(vscode.Uri.joinPath(context.extensionUri, 'visualizer/visualizer.css'));
  const js = webview.asWebviewUri(vscode.Uri.joinPath(context.extensionUri, 'visualizer/visualizer.js'));
  return html.replace('<head>', `<head>
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline' ${webview.cspSource}; script-src 'nonce-${nonce}' ${webview.cspSource};">`)
    .replace('href="visualizer.css"', `href="${css}"`)
    .replace('<script src="visualizer.js"></script>',
      `<script nonce="${nonce}">${handlers.join('\n')}</script>\n<script nonce="${nonce}" src="${js}"></script>`);
}

async function pickFolder() {
  const picked = await vscode.window.showOpenDialog({
    canSelectFolders:true, canSelectFiles:false, canSelectMany:false, openLabel:'Visualize folder'
  });
  return picked?.[0];
}

function activate(context) {
  const panels = new Map();
  const scanner = context.asAbsolutePath('bin/code-flow-scanner');
  const template = vscode.Uri.joinPath(context.extensionUri, 'flow-visualizer.html');

  async function show(uri) {
    if (!uri || uri.scheme !== 'file') throw new Error('Choose a local project folder.');
    const root = await fs.realpath(uri.fsPath);
    if (!(await fs.stat(root)).isDirectory()) throw new Error('Select a folder in Explorer.');
    const existing = panels.get(root);
    if (existing) {
      existing.panel.reveal();
      return existing.scan();
    }
    const panel = vscode.window.createWebviewPanel('codeFlow.graph', 'Code Flow · '+path.basename(root),
      vscode.ViewColumn.Active, {enableScripts:true,
        localResourceRoots:[vscode.Uri.joinPath(context.extensionUri, 'visualizer')], retainContextWhenHidden:true});
    const html = render(await fs.readFile(template.fsPath, 'utf8'), panel.webview, context);
    let child, timer, disposed = false, pending = false;
    let scopeRoot=root, overviewPage=null, analyze=false;
    const scopeHistory=[];
    function saveScope(){
      scopeHistory.push({scopeRoot,overviewPage,analyze});
    }
    const saves = vscode.workspace.onDidSaveTextDocument(async doc=>{
      if(doc.uri.scheme!=='file' || !/\.(kt|dart|py|tsx?|swift|cs|xaml|xml|gradle|kts|c|cc|cpp|cxx|h|hh|hpp|hxx|inl|cu|cuh)$/i.test(doc.fileName)) return;
      const saved=await fs.realpath(doc.fileName).catch(()=>null);
      if(!saved || disposed) return;
      const rel=path.relative(root,saved);
      if(rel==='..'||rel.startsWith('..'+path.sep)||path.isAbsolute(rel)) return;
      clearTimeout(timer);
      timer=setTimeout(scan,350);
    });
    let paths = new Map();
    // Keep only the latest scan result while the source tab covers the graph.
    let deferred;
    function send(message) {
      if(disposed) return;
      if(!panel.visible){
        if(message.type!=='scanning') deferred=message;
        return;
      }
      panel.webview.postMessage(message);
    }
    panel.onDidChangeViewState(()=>{
      if(panel.visible && deferred){
        send(deferred);
        deferred=undefined;
      }
    });
    function scan() {
      if (disposed) return;
      clearTimeout(timer);
      if (child) { pending=true; return; }
      send({type:'scanning'});
      const scanRoot=scopeRoot, page=overviewPage, full=analyze;
      const args=[scanRoot,'--out','-'];
      if(page!==null) args.push('--overview-page',String(page));
      if(full) args.push('--analyze');
      child = execFile(scanner, args, {
        cwd:context.extensionPath, timeout:120000, maxBuffer:64*1024*1024
      }, (error, stdout) => {
        child = undefined;
        if (disposed) return;
        if (pending) { pending=false; scan(); return; }
        try {
          if (error) throw new Error(stdout.startsWith('ERROR:') ? stdout.trim() : error.message);
          const graph = JSON.parse(stdout);
          if (!graph.nodes.length) throw new Error('No supported files in this folder. Try a source subfolder.');
          paths = new Map([...graph.nodes,...(graph.classGraph?.nodes||[])].map(n=>[n.id,path.resolve(scanRoot,n.path)]));
          send({type:'graph',graph,navigation:{path:path.relative(root,scanRoot),canBack:scopeHistory.length>0}});
        } catch (err) {
          send({type:'error',message:err.message});
          if(paths.size) vscode.window.showWarningMessage('Code Flow kept the previous graph. '+err.message);
        }
      });
    }
    panels.set(root,{panel,scan});
    panel.onDidDispose(()=>{
      disposed=true;
      clearTimeout(timer);
      saves.dispose();
      child?.kill();
      panels.delete(root);
    });
    panel.webview.onDidReceiveMessage(async message=>{
      try {
        if (message.type==='ready' || message.type==='rescan') scan();
        if (message.type==='scopeOpen' && typeof message.path==='string') {
          const next=await fs.realpath(path.resolve(scopeRoot,message.path));
          if(!next.startsWith(root+path.sep) || !(await fs.stat(next)).isDirectory())
            throw new Error('Folder is outside the project.');
          saveScope();scopeRoot=next;overviewPage=null;analyze=false;scan();
        }
        if (message.type==='scopeBack' && scopeHistory.length) {
          ({scopeRoot,overviewPage,analyze}=scopeHistory.pop());scan();
        }
        if (message.type==='scopePage' && Number.isInteger(message.page) && message.page>=0) {
          overviewPage=message.page;analyze=false;scan();
        }
        if (message.type==='scopeAnalyze') {
          saveScope();overviewPage=null;analyze=true;scan();
        }
        if (message.type==='scopeBrowse') {
          saveScope();overviewPage=0;analyze=false;scan();
        }
        if (message.type==='choose') {
          const folder = await pickFolder();
          if (folder) await show(folder);
        }
        if (message.type==='open' && paths.has(message.id)) {
          const file = await fs.realpath(paths.get(message.id));
          if (!file.startsWith(root+path.sep)) throw new Error('File is outside the scanned folder.');
          const stat=await fs.stat(file);
          if(stat.isDirectory()){
            await vscode.commands.executeCommand('revealInExplorer',vscode.Uri.file(file));
            return;
          }
          if(/\.(png|jpe?g|webp|gif|ico|ttf|otf|pdf)$/i.test(file)){
            await vscode.commands.executeCommand('vscode.open',vscode.Uri.file(file));
            return;
          }
          const document = await vscode.workspace.openTextDocument(vscode.Uri.file(file));
          const line = Math.max(0,Math.min(document.lineCount-1,Number(message.line||1)-1));
          await vscode.window.showTextDocument(document,{
            viewColumn:vscode.ViewColumn.Beside,selection:new vscode.Range(line,0,line,0)
          });
        }
      } catch (err) { vscode.window.showErrorMessage('Code Flow · '+err.message); }
    });
    panel.webview.html = html;
  }
  async function run(uri, browse=false) {
    try {
      const folders = vscode.workspace.workspaceFolders || [];
      if (browse || (!uri && !folders.length)) uri = await pickFolder();
      else if (!uri) uri = (folders.length===1 ? folders[0] : await vscode.window.showWorkspaceFolderPick())?.uri;
      if (uri) await show(uri);
    } catch (err) { vscode.window.showErrorMessage('Code Flow · '+err.message); }
  }
  context.subscriptions.push(
    vscode.window.registerUriHandler({
      async handleUri(uri) {
        if(uri.path!=='/visualize') return;
        const folder=new URLSearchParams(uri.query).get('path');
        if(!folder || !path.isAbsolute(folder)) return;
        try { await show(vscode.Uri.file(folder)); }
        catch(err) { vscode.window.showErrorMessage('Code Flow · '+err.message); }
      }
    }),
    vscode.commands.registerCommand('codeFlow.visualize', uri=>run(uri)),
    vscode.commands.registerCommand('codeFlow.folder', ()=>run(undefined,true)),
    {dispose(){for(const {panel} of panels.values()) panel.dispose();}}
  );
}
module.exports = {activate,render};
