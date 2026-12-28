const editor=typeof acquireVsCodeApi==='function'?acquireVsCodeApi():null;
// ════════════════════════════════════════════════════════
//  CANVAS
// ════════════════════════════════════════════════════════
const canvas=document.getElementById('canvas');
const ctx=canvas.getContext('2d');
// Popovers sit above the whole dock, including the selection bar and wrapped
// navigation. Track its actual height as the selection and window change.
const bottomDock=document.getElementById('bottomDock');
const updateDockHeight=()=>bottomDock.style.setProperty('--dock-height',bottomDock.offsetHeight+'px');
new ResizeObserver(updateDockHeight).observe(bottomDock);
updateDockHeight();
let W,H;
const resize=()=>{ W=canvas.width=innerWidth; H=canvas.height=innerHeight; };
resize(); addEventListener('resize',resize);

// ════════════════════════════════════════════════════════
//  CAMERA
// ════════════════════════════════════════════════════════
const homePitch=.58;
const homeRotation=()=>[Math.sin(homePitch/2),0,0,Math.cos(homePitch/2)];
let cam={rotation:homeRotation(),zoom:1,px:0,py:0,pivot:{x:0,y:0,z:0}};
let fitted=true, preserveCameraDuringLayout=false;

let autoRot=false;
const toggleAR=()=>{
  autoRot=!autoRot;
  if(autoRot) fitted=false;
  const b=document.getElementById('rotBtn');
  b.textContent='Auto-rotate: '+(autoRot?'ON':'OFF');
  b.setAttribute('aria-pressed',String(autoRot));
  b.classList.toggle('active',autoRot);
};
function viewport(){
  const reserve=document.body.dataset.tab==='actions'?90:0;
  const clean=document.body.classList.contains('clean');
  if(!clean && W<=950 && document.body.dataset.tab==='actions'){
    const left=W>750?274:218;
    return {width:Math.max(140,W-left-18),height:Math.max(100,H-200-reserve),x:(W+left-18)/2,y:(H-reserve)/2+18};
  }
  const margin=clean?18:284;
  return {width:Math.max(180,W-2*margin),height:Math.max(100,H-184-reserve),x:W/2,y:(H-reserve)/2+18};
}

// Quaternions keep rotations continuous through a full turn.
function multiplyRotation(a,b){
  const [x,y,z,w]=a,[X,Y,Z,W]=b;
  const q=[w*X+x*W+y*Z-z*Y,w*Y-x*Z+y*W+z*X,
    w*Z+x*Y-y*X+z*W,w*W-x*X-y*Y-z*Z];
  const length=Math.hypot(...q);
  return q.map(v=>v/length);
}
function axisRotation(x,y,z,angle){
  const length=Math.hypot(x,y,z);
  if(!length || !angle) return [0,0,0,1];
  const s=Math.sin(angle/2)/length;
  return [x*s,y*s,z*s,Math.cos(angle/2)];
}
function rotatePoint(x,y,z){
  const [a,b,c,w]=cam.rotation;
  const tx=2*(b*z-c*y),ty=2*(c*x-a*z),tz=2*(a*y-b*x);
  return [x+w*tx+b*tz-c*ty,y+w*ty+c*tx-a*tz,z+w*tz+a*ty-b*tx];
}
function atHomeRotation(){
  return Math.abs(cam.rotation.reduce((sum,v,i)=>sum+v*homeRotation()[i],0))>1-1e-10;
}
// Keep the camera outside the graph even when orbiting a file at the perimeter.
let radius=400, projectionRadius=400, floorY=0;
function cameraDistance(){
  return projectionRadius*2.45+Math.hypot(cam.pivot.x,cam.pivot.y,cam.pivot.z);
}
function nearDistance(){return Math.max(.5,cameraDistance()*.001);}
function cameraDepth(q){
  return rotatePoint(q.x-cam.pivot.x,q.y-cam.pivot.y,q.z-cam.pivot.z)[2]+cameraDistance()/cam.zoom;
}
function project(x,y,z){
  x-=cam.pivot.x; y-=cam.pivot.y; z-=cam.pivot.z;
  const [x1,y1,depth]=rotatePoint(x,y,z);
  const distance=cameraDistance(),cameraZ=distance/cam.zoom+depth;
  const scale=distance/Math.max(nearDistance(),cameraZ);
  return {sx:W/2+cam.px+x1*scale,sy:H/2+cam.py+y1*scale,
    s:Math.min(12,scale),depth,cameraZ,perspective:scale,visible:cameraZ>=nearDistance()};
}
function nearIntersection(a,b,az,bz){
  const t=(nearDistance()-az)/(bz-az);
  return {x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t,z:a.z+(b.z-a.z)*t};
}
function clipWorldSegment(a,b){
  const az=cameraDepth(a),bz=cameraDepth(b),near=nearDistance();
  if(az<near && bz<near) return null;
  if(az<near) a=nearIntersection(a,b,az,bz);
  else if(bz<near) b=nearIntersection(a,b,az,bz);
  return [a,b];
}
function clipWorldPolygon(vertices){
  if(!vertices.length) return [];
  const result=[],near=nearDistance();
  let a=vertices.at(-1),az=cameraDepth(a);
  for(const b of vertices){
    const bz=cameraDepth(b);
    if((az>=near)!==(bz>=near)) result.push(nearIntersection(a,b,az,bz));
    if(bz>=near) result.push(b);
    a=b;az=bz;
  }
  return result;
}

function fitGraph(){
  if(!NODES.length) return;
  if(autoRot) toggleAR();
  fitted=true;
  projectionRadius=radius;
  const view=viewport();
  Object.assign(cam,{zoom:1,px:0,py:0,pivot:{x:0,y:0,z:0}});
  let left=Infinity,top=Infinity,right=-Infinity,bottom=-Infinity;
  for(const n of sceneNodes()){
    const {sx,sy,s}=project(n.x,n.y,n.z);
    left=Math.min(left,sx-112*s); right=Math.max(right,sx+112*s);
    top=Math.min(top,sy-54*s); bottom=Math.max(bottom,sy+54*s);
  }
  // Include the height of connection routes when fitting the scene.
  for(const edge of visibleEdges){
    if(!NM[edge.from] || !NM[edge.to] || edge.from===edge.to) continue;
    for(const q of worldRoute(edge.from,edge.to,currentTab==='relationships'?connectionKey(edge):'')){
      const {sx,sy}=project(q.x,q.y,q.z);
      left=Math.min(left,sx-8);right=Math.max(right,sx+8);
      top=Math.min(top,sy-8);bottom=Math.max(bottom,sy+8);
    }
  }
  for(const frame of folderFrames) for(const q of folderCorners(frame)){
    const {sx,sy}=project(q.x,q.y,q.z);
    left=Math.min(left,sx-12);right=Math.max(right,sx+12);
    top=Math.min(top,sy-20);bottom=Math.max(bottom,sy+12);
  }
  cam.zoom=Math.min(1.65,view.width/(right-left+12),view.height/(bottom-top+12));
  cam.px=view.x-W/2-(left+right-W)*cam.zoom/2;
  cam.py=view.y-H/2-(top+bottom-H)*cam.zoom/2;
}
function resetCam(){
  cam.rotation=homeRotation();
  fitGraph();
}
function togglePanels(){
  const hidden=document.body.classList.toggle('clean');
  document.getElementById('panels').textContent=hidden?'Show panels':'Hide panels';
  if(fitted && atHomeRotation()) autoLayout(); else if(fitted) fitGraph();
}
function zoomBy(factor,x=W/2,y=H/2){
  fitted=false;
  const next=Math.min(200,Math.max(Math.min(.025,cam.zoom),cam.zoom*factor));
  const ratio=next/cam.zoom;
  cam.px+=(x-W/2-cam.px)*(1-ratio);
  cam.py+=(y-H/2-cam.py)*(1-ratio);
  cam.zoom=next;
  tipEl.style.display='none';
}
function hitAt(x,y){
  // Pick the nearest visible card using its projected solid outline.
  for(let i=boxes.length-1;i>=0;i--){
    const box=boxes[i],outline=box.outline;
    if(outline){
      if(x<outline.left || x>outline.right || y<outline.top || y>outline.bottom) continue;
      let inside=false;
      for(let j=outline.hull.length-1,k=0;k<outline.hull.length;j=k++){
        const a=outline.hull[k],b=outline.hull[j];
        if((a.y>y)!==(b.y>y) && x<(b.x-a.x)*(y-a.y)/(b.y-a.y)+a.x) inside=!inside;
      }
      if(inside) return NM[box.id];
    }else if(NM[box.id]?.kind==='fileGroup' && box.p.visible &&
      Math.abs(x-box.x)<=box.w && Math.abs(y-box.y)<=box.h) return NM[box.id];
  }
  return null;
}

let pickedConnection=null;
function focusFolder(key){
  clearConnection();
  changeFolderHighlights(()=>{activeFolder=activeFolder===key?null:key;});
}
let folderPickCache={frames:null,key:'',segments:[]};
function fileOutline(frame){
  const {u,v,w,h,tabWidth}=frame;
  return [[u,v],[u+tabWidth,v],[u+tabWidth+18,v+22],[u+w,v+22],[u+w,v+h],[u,v+h]]
    .map(([x,y])=>folderPoint(x,y,-48));
}
function pickFolderBorder(x,y){
  if(!folderLayout) return null;
  const key=[W,H,...cam.rotation,cam.zoom,cam.px,cam.py,cam.pivot.x,cam.pivot.y,cam.pivot.z,projectionRadius].join('/');
  if(folderPickCache.frames!==folderFrames || folderPickCache.key!==key){
    const segments=[];
    for(const frame of folderFrames){
      const corners=frame.kind==='file'?fileOutline(frame):folderCorners(frame);
      const edges=frame.kind==='file'?corners.map((_,i)=>[i,(i+1)%corners.length]):
        [[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7],[0,1],[1,2],[2,3],[3,0]];
      for(const [i,j] of edges){
        const line=clipWorldSegment(corners[i],corners[j]);
        if(!line) continue;
        const [a,b]=line.map(q=>project(q.x,q.y,q.z));
        segments.push({frame,a,b,left:Math.min(a.sx,b.sx)-7,right:Math.max(a.sx,b.sx)+7,
          top:Math.min(a.sy,b.sy)-7,bottom:Math.max(a.sy,b.sy)+7});
      }
    }
    folderPickCache={frames:folderFrames,key,segments};
  }
  let best=null,bestDistance=7,bestDepth=Infinity;
  for(const {frame,a,b,left,right,top,bottom} of folderPickCache.segments){
    if(x<left || x>right || y<top || y>bottom) continue;
    const dx=b.sx-a.sx,dy=b.sy-a.sy;
    const t=Math.max(0,Math.min(1,((x-a.sx)*dx+(y-a.sy)*dy)/(dx*dx+dy*dy||1)));
    const d=Math.hypot(x-a.sx-t*dx,y-a.sy-t*dy),z=a.depth+(b.depth-a.depth)*t;
    if(d<bestDistance-.5 || (d<=bestDistance+.5 && (z<bestDepth-1 || (Math.abs(z-bestDepth)<=1 && frame.depth>(best?.depth??-1))))){
      best=frame;bestDistance=d;bestDepth=z;
    }
  }
  return best;
}

function selectFolderBorder(frame){
  if(frame.kind==='file'){
    if(frame.anchorId && NM[frame.anchorId]) focusCard(frame.anchorId===focused?null:frame.anchorId);
  }else focusFolder(frame.key);
}
function connectionKey(e){
  return JSON.stringify([e.from,e.to,e.type||'import',e.line??null,e.label??null]);
}
function clearConnection(){
  pickedConnection=null;
  document.getElementById('connectionInspector').hidden=true;
}
function pickConnection(x,y){
  if(currentTab!=='relationships') return null;
  let best=null,bestDistance=8,bestDepth=Infinity;
  for(const edge of referencesFor(selected)){
    if(!NM[edge.from] || !NM[edge.to] || edge.from===edge.to) continue;
    const route=routeFor(edge);
    if(!route.world) continue;
    if(!route.pickSegments){
      route.pickSegments=[];
      for(let i=0;i<route.world.length-1;i++){
        const segment=clipWorldSegment(route.world[i],route.world[i+1]);
        if(segment) route.pickSegments.push(segment.map(q=>project(q.x,q.y,q.z)));
      }
    }
    for(const [a,b] of route.pickSegments){
      const dx=b.sx-a.sx,dy=b.sy-a.sy;
      const t=Math.max(0,Math.min(1,((x-a.sx)*dx+(y-a.sy)*dy)/(dx*dx+dy*dy||1)));
      const distance=Math.hypot(x-a.sx-t*dx,y-a.sy-t*dy);
      const depth=a.depth+(b.depth-a.depth)*t;
      if(distance<bestDistance-.5 || (distance<=bestDistance+.5 && depth<bestDepth)){
        best=edge;bestDistance=distance;bestDepth=depth;
      }
    }
  }
  return best;
}
function selectConnection(edge){
  pickedConnection=edge;
  const panel=document.getElementById('connectionInspector');
  const type=relationshipType(edge);
  const title=document.getElementById('connectionType');
  title.textContent=relationshipStyles[type]?.[0]||type;title.style.color=relationshipColor(type);
  document.getElementById('connectionNotation').textContent=umlNotationName(type,edge);
  for(const end of ['from','to']){
    const n=NM[edge[end]],button=document.getElementById(end==='from'?'connectionFrom':'connectionTo');
    button.textContent=nodeDisplayName(n);
    button.title=(n?.path||'')+(n?.line?':'+n.line:'');
  }
  document.getElementById('connectionDetail').textContent=[
    edge.label,
    edge.type==='creates' && edge.injections?.length
      ?'Constructor arguments: '+edge.injections.map(arg=>edge.implementations?.[arg]||arg).join(', '):'',
    edge.line?'Source line '+edge.line:'',edge.sites?.length>1?edge.sites.length+' occurrences':''
  ].filter(Boolean).join(' · ');
  document.getElementById('connectionSource').hidden=!editor;
  panel.hidden=false;
}
function focusConnectionEnd(end){
  if(!pickedConnection) return;
  const id=pickedConnection[end];clearConnection();
  if(NM[id]) focusCard(id);
}
function openConnectionSource(){
  if(!editor || !pickedConnection) return;
  const n=NM[pickedConnection.from];
  if(n) editor.postMessage({type:'open',id:n.kind==='fileGroup'?n.fileId:n.id,line:pickedConnection.line||n.line});
}
canvas.addEventListener('dblclick',e=>{
  const n=hitAt(e.clientX,e.clientY);
  if(!n || fileGraph?.meta?.overview) return;
  fitted=false;
  if(autoRot) toggleAR();
  if(focused!==n.id) focusCard(n.id);
  Object.assign(cam,{pivot:n,px:0,py:18,zoom:Math.max(1.6,cam.zoom)});
  tipEl.style.display='none';
});
let focused=null, press=null, compileDirection='both';
function setCompileDirection(direction){
  compileDirection=direction;
  setTab('relationships');
}
function renderCompositionDetails(links){
  const box=document.getElementById('compositionDetails');
  box.replaceChildren();
  if(focused===null)return;
  const groups=new Map();
  function add(label,id,detail='',name=''){
    if(!groups.has(label))groups.set(label,new Map());
    groups.get(label).set(id+'|'+name,{id,detail,name});
  }
  const inputs=edge=>(edge.injections||[]).map(name=>edge.implementations?.[name]).filter(Boolean).join(', ');
  for(const edge of links){
    if(edge.from===edge.to)continue;
    if(['implements','conforms','extends','inherits'].includes(edge.type)){
      const implementation=edge.type==='implements'||edge.type==='conforms';
      if(edge.from===focused)add(implementation?'Implements':'Extends',edge.to);
      if(edge.to===focused)add(implementation?'Implemented by':'Extended by',edge.from);
      continue;
    }
    if(edge.from===focused){
      const label=edge.type==='creates'?'Creates':edge.type==='inject'?(showingClasses?'Receives':'Provides to'):'Connects to';
      const className=edge.type==='creates'?(edge.constructorName||edge.label?.match(/^([\w.]+)\s*\(/)?.[1]||''):'';
      add(label,edge.to,edge.type==='creates'&&inputs(edge)?'receives '+inputs(edge):'',className);
    }
    if(edge.to===focused){
      const label=edge.type==='creates'?'Created by':edge.type==='inject'?(showingClasses?'Provided to':'Receives from'):'Connected from';
      add(label,edge.from);
      if(inputs(edge))add('Receives',inputs(edge));
    }
  }
  for(const [label,entries] of groups){
    const row=document.createElement('div');row.className='relation';
    const title=document.createElement('strong');title.textContent=label;row.append(title);
    for(const {id,detail,name} of entries.values()){
      if(NM[id]){
        const button=document.createElement('button');button.textContent=(showingClasses&&name)||nodeDisplayName(NM[id]);
        button.title=NM[id].path||NM[id].sub||id;
        button.onclick=()=>focusCard(id);row.append(button);
      }else{
        const text=document.createElement('span');text.className='inputs';text.textContent=id;row.append(text);
      }
      if(detail){const text=document.createElement('span');text.className='inputs';text.textContent=detail;row.append(text);}
    }
    box.append(row);
  }
  if(!groups.size)box.textContent='No construction or wiring links found for this block.';
}
let selectionHistory=[],selectionIndex=-1,restoringSelection=false;
function actionHistoryKey(action){
  return action?JSON.stringify([action.from,action.to,action.line,action.event]):null;
}
function selectionSnapshot(id){
  return {id,tab:currentTab,neighbors:neighborhoodOnly,resources:resourcesExpanded,
    activeFolder,pinnedFolders:[...pinnedFolders].sort(),
    action:currentTab==='actions'?actionHistoryKey(selected):null};
}
function updateSelectionButtons(){
  function available(direction){
    for(let i=selectionIndex+direction;i>=0 && i<selectionHistory.length;i+=direction){
      const entry=selectionHistory[i];
      if(!neighborhoodOnly || (entry.id!==null && entry.tab!=='actions')) return true;
    }
    return false;
  }
  document.getElementById('selectionBack').disabled=!available(-1);
  document.getElementById('selectionForward').disabled=!available(1);
}
function rememberSelection(id){
  if(restoringSelection || id===focused) return;
  pushSelectionSnapshot(selectionSnapshot(id),selectionSnapshot(focused));
}
function pushSelectionSnapshot(next,before){
  if(restoringSelection || JSON.stringify(next)===JSON.stringify(before)) return;
  if(!selectionHistory.length){
    selectionHistory.push(before);selectionIndex=0;
  }
  const previous=selectionHistory[selectionIndex];
  if(previous && JSON.stringify(previous)===JSON.stringify(next)) return;
  selectionHistory.splice(selectionIndex+1);
  selectionHistory.push(next);selectionIndex=selectionHistory.length-1;
  updateSelectionButtons();
}
function changeFolderHighlights(change,record=true){
  const before=record?selectionSnapshot(focused):null;
  change();refreshFolderHighlights();
  if(record) pushSelectionSnapshot(selectionSnapshot(focused),before);
}
function navigateSelection(direction){
  const keepNeighborhood=neighborhoodOnly && folderLayout;
  const previousResources=resourcesExpanded;
  let index=selectionIndex+direction,entry,action;
  const fileIds=new Set((fileGraph?.nodes||[]).map(n=>n.id));
  const classNodes=fileGraph?.classGraph?.nodes||[];
  const structureIds=new Set([...classNodes.filter(n=>n.kind!=='module').map(n=>n.id),
    ...[...fileIds].map(fileGroupId)]);
  while(index>=0 && index<selectionHistory.length){
    entry=selectionHistory[index];
    if(keepNeighborhood && (entry.id===null || entry.tab==='actions')){index+=direction;continue;}
    const ids=entry.tab==='relationships' && fileGraph?.classGraph?structureIds:fileIds;
    if(entry.tab==='relationships' && fileGraph?.classGraph && !ids.has(entry.id)){
      const symbol=classNodes.find(n=>n.id===entry.id);
      if(symbol && !showSymbols) entry={...entry,id:fileGroupId(symbol.fileId)};
    }
    if(!showSymbols && entry.tab==='relationships' && entry.id && !entry.id.startsWith('file-group::')){
      const symbol=classNodes.find(n=>n.id===entry.id);
      if(symbol) entry={...entry,id:fileGroupId(symbol.fileId)};
    }
    action=entry.action?projectActions.find(a=>actionHistoryKey(a)===entry.action):null;
    if((entry.id===null || ids.has(entry.id)) && (!entry.action || action)) break;
    index+=direction;
  }
  if(index<0 || index>=selectionHistory.length) return;
  restoringSelection=true;
  try{
    selectionIndex=index;focused=null;neighborhoodOnly=false;
    resourcesExpanded=Boolean(entry.resources);
    activeFolder=entry.activeFolder??null;pinnedFolders=new Set(entry.pinnedFolders||[]);refreshFolderHighlights();
    setTab(entry.tab);
    if(action){
      const button=[...document.getElementById('references').children].find(b=>b.reference===action);
      button?.click();
    }
    neighborhoodOnly=Boolean(keepNeighborhood && folderLayout && entry.tab!=='actions');
    if(entry.id!==null) focusCard(entry.id);
    else if(neighborhoodOnly) setTab(entry.tab);
    if(previousResources!==resourcesExpanded) autoLayout();
  }finally{restoringSelection=false;updateSelectionButtons();}
}
function focusCard(id){
  clearConnection();
  rememberSelection(id);
  if(id!==focused) compileDirection='both';
  if(currentTab==='actions'){
    if(!selected) return;
    focused=id;
    const links=selected.sequence.filter(e=>e.from===id||e.to===id);
    document.getElementById('focusBar').hidden=id===null;
    if(id!==null){
      document.getElementById('focusName').textContent=nodeDisplayName(NM[id]);
      document.getElementById('incoming').textContent=links.filter(e=>e.to===id).length+' in';
      document.getElementById('outgoing').textContent=links.filter(e=>e.from===id).length+' out';
    }
    return;
  }
  focused=id;
  tipEl.style.display='none';
  setTab(currentTab);
}
const pointers=new Map();
canvas.addEventListener('pointerup',e=>{
  if(press && press.pointerId===e.pointerId && e.detail<2 && Math.hypot(e.clientX-press.clientX,e.clientY-press.clientY)<5){
    const hit=hitAt(e.clientX,e.clientY);
    if(hit && fileGraph?.meta?.overview){
      if(editor){
        editor.postMessage(hit.kind==='folderSummary'
          ?{type:'scopeOpen',path:hit.path}:{type:'open',id:hit.id});
      }else document.getElementById('scopeInfo').textContent='Open this folder in VS Code to explore it.';
      press=null;return;
    }
    const border=!hit?pickFolderBorder(e.clientX,e.clientY):null;
    if(border){selectFolderBorder(border);press=null;return;}
    const edge=!hit?pickConnection(e.clientX,e.clientY):null;
    if(edge){selectConnection(edge);press=null;return;}
    if(pickedConnection && !hit){clearConnection();press=null;return;}
    const folder=!hit && folderLayout?hitFolder(e.clientX,e.clientY):null;
    if(folder!==null){focusFolder(folder);}
    else if(hit) focusCard(hit.id===focused?null:hit.id);
    else{if(activeFolder!==null) changeFolderHighlights(()=>{activeFolder=null;});focusCard(null);}
  }
  press=null;
});
canvas.addEventListener('pointerdown',e=>{
  if(autoRot) toggleAR();
  press=!pointers.size && e.button===0 && !e.shiftKey ? e : null;
  canvas.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId,e);
  tipEl.style.display='none';
});
canvas.addEventListener('contextmenu',e=>e.preventDefault());
canvas.addEventListener('lostpointercapture',e=>pointers.delete(e.pointerId));
canvas.addEventListener('pointerleave',()=>tipEl.style.display='none');
canvas.addEventListener('pointermove',e=>{
  const prev=pointers.get(e.pointerId);
  if(!prev){doHover(e);return;}
  if(press && Math.hypot(e.clientX-press.clientX,e.clientY-press.clientY)<5) return;
  press=null;
  fitted=false;
  pointers.set(e.pointerId,e);
  const dx=e.clientX-prev.clientX,dy=e.clientY-prev.clientY;
  if(pointers.size===2){
    const other=[...pointers.values()].find(p=>p!==e);
    const distance=p=>Math.max(1,Math.hypot(p.clientX-other.clientX,p.clientY-other.clientY));
    zoomBy(distance(e)/distance(prev),(prev.clientX+other.clientX)/2,(prev.clientY+other.clientY)/2);
    cam.px+=dx/2; cam.py+=dy/2;
  }else if(e.shiftKey || e.buttons&6){
    cam.px+=dx; cam.py+=dy;
  }else{
    // Rotate around the screen axes so dragging stays intuitive upside down.
    const angle=Math.hypot(dx,dy)*.005;
    cam.rotation=multiplyRotation(axisRotation(dy,-dx,0,angle),cam.rotation);
  }
});
canvas.addEventListener('wheel',e=>{
  e.preventDefault();
  const delta=e.deltaY*(e.deltaMode?16:1);
  zoomBy(Math.exp(Math.max(-.45,Math.min(.45,-delta*(e.ctrlKey ? .012 : .002)))),e.clientX,e.clientY);
},{passive:false});
addEventListener('keydown',e=>{
  if(e.altKey && !e.ctrlKey && !e.metaKey && (e.key==='ArrowLeft'||e.key==='ArrowRight')){
    e.preventDefault();navigateSelection(e.key==='ArrowLeft'?-1:1);return;
  }
  if(e.metaKey||e.ctrlKey||e.altKey||e.target.tagName==='INPUT') return;
  if(e.key==='Escape') pickedConnection?clearConnection():focused!==null?focusCard(null):resetCam();
  if(e.key.toLowerCase()==='f') fitGraph();
  if(e.key.toLowerCase()==='h') togglePanels();
});
addEventListener('resize',()=>{if(fitted) autoLayout();});


let NODES=[], EDGES=[], NM={};
let fileGraph=null, showingClasses=false, showingFileClasses=false, showSymbols=false;
function nodeDisplayName(n){
  if(!n) return '';
  if(n.displayName) return n.displayName;
  return n.fileId?(n.label||n.id):((n.path||n.sub||'').split(/[\\/]/).pop()||n.label||n.id);
}
let projectActions=[];
let actionNodes=null;
const phaseNames={compile:'Compile',composition:'Composition',runtime:'Runtime'};
const phaseTypes={
  compile:['import','from','extends','inherits','implements','conforms','usesType','configures','resource','contains','declares'],
  composition:['wires','creates','inject'],
  runtime:['callback','calls','uses','launches']
};

let resourcesExpanded=false;
function toggleAndroidResources(){
  resourcesExpanded=!resourcesExpanded;
  if(!resourcesExpanded && NM[focused]?.hiddenResource) focused=null;
  setTab(currentTab);
  autoLayout();
}
function openFocusedSource(){
  if(NM[focused]?.kind==='resources'){if(!resourcesExpanded) toggleAndroidResources();return;}
  if(editor && focused!==null) editor.postMessage({type:'open',id:NM[focused]?.kind==='fileGroup'?NM[focused].fileId:focused,line:NM[focused]?.line});
}
function syncAndroidControls(){
  const button=document.getElementById('androidResources');
  button.hidden=!fileGraph?.androidStructure?.resources;
  button.textContent=resourcesExpanded?'Hide resources':'Show resources';
  button.setAttribute('aria-pressed',String(resourcesExpanded));
  const open=document.getElementById('openSource');
  open.textContent=NM[focused]?.kind==='resources'?'Show resources':'Open source';
}

// Find the file nearest the center of the current view before its layout changes.
function structureViewAnchor(){
  const view=viewport();
  let best=null,score=Infinity;
  for(const n of sceneNodes()){
    const p=project(n.x,n.y,n.z);
    if(!p.visible || !Number.isFinite(p.sx) || !Number.isFinite(p.sy) ||
      Math.abs(p.sx-view.x)>view.width/2 || Math.abs(p.sy-view.y)>view.height/2) continue;
    const distance=(p.sx-view.x)**2+(p.sy-view.y)**2;
    const priority=distance*(n.id===focused?.25:1);
    if(priority<score){
      best={fileId:n.fileId||n.id,x:p.sx,y:p.sy};score=priority;
    }
  }
  return best;
}
function syncStructureModes(){
  document.getElementById('filesMode').setAttribute('aria-pressed',String(!showSymbols));
  const symbols=document.getElementById('symbolsMode');
  symbols.setAttribute('aria-pressed',String(showSymbols));
  symbols.disabled=!fileGraph?.classGraph;
}
function setShowSymbols(enabled){
  if(enabled && !fileGraph?.classGraph) return;
  if(Boolean(enabled)===showSymbols && currentTab==='relationships') return;
  const anchor=currentTab==='relationships'?structureViewAnchor():null;
  showSymbols=Boolean(enabled);
  relationshipFilter=showSymbols?symbolRelationshipFilter:fileRelationshipFilter;
  syncStructureModes();
  if(currentTab!=='relationships'){setTab('relationships');return;}
  const saved={...cam,rotation:[...cam.rotation],pivot:{...cam.pivot}};
  preserveCameraDuringLayout=true;
  try{
    setTab(currentTab);
  }finally{
    cam=saved;
    const target=anchor && NM[fileGroupId(anchor.fileId)];
    if(target){
      const p=project(target.x,target.y,target.z);
      cam.px+=anchor.x-p.sx;cam.py+=anchor.y-p.sy;
    }
    fitted=false;
    preserveCameraDuringLayout=false;
  }
}
function fileGroupId(id){return 'file-group::'+id;}
function buildFileClassGraph(){
  const files=fileGraph.nodes||[], classes=fileGraph.classGraph?.nodes||[];
  const anchors=files.map(f=>({...f,id:fileGroupId(f.id),fileId:f.id,kind:'fileGroup',
    displayName:(f.path||f.sub||f.label||f.id).split(/[\\/]/).pop(),line:1}));
  const remap=new Map(classes.filter(n=>n.kind==='module').map(n=>[n.id,fileGroupId(n.fileId)]));
  const nodes=[...anchors,...(showSymbols?classes.filter(n=>n.kind!=='module'):[])];
  const ids=new Set(nodes.map(n=>n.id)),edges=[],seen=new Set();
  function add(edge,from,to){
    const key=JSON.stringify([from,to,edge.type]);
    if(from===to || !ids.has(from) || !ids.has(to) || seen.has(key)) return;
    seen.add(key);edges.push({...edge,from,to});
  }
  if(showSymbols) for(const e of fileGraph.classGraph?.edges||[]) add(e,remap.get(e.from)||e.from,remap.get(e.to)||e.to);
  for(const e of fileGraph.edges||[]){
    // File-to-file lines represent imports. Type relationships belong to symbols.
    const type=relationshipType(e);
    if(['import','from'].includes(type) || (showSymbols && ['contains','declares','configures','resource'].includes(type)))
      add(e,fileGroupId(e.from),fileGroupId(e.to));
  }
  return {nodes,edges};
}

function selectGraphForTab(tab){
  const useFileClasses=Boolean(fileGraph?.classGraph && tab==='relationships');
  const useClasses=Boolean(useFileClasses && showSymbols);
  syncStructureModes();
  if(!fileGraph || (useClasses===showingClasses && useFileClasses===showingFileClasses))return;
  const previous=NM[focused];
  const graph=useFileClasses?buildFileClassGraph():fileGraph;
  NODES=graph.nodes||[]; EDGES=graph.edges||[];
  NM=Object.fromEntries(NODES.map(n=>[n.id,n]));
  showingClasses=useClasses;showingFileClasses=useFileClasses;
  if(previous){
    const fid=previous.fileId||previous.id;
    if(NM[previous.id]) focused=previous.id;
    else if(useFileClasses) focused=NM[fileGroupId(fid)]?.id??null;
    else focused=NM[fid]?.id??null;
  }else focused=null;
  actionNodes=null;
  if(!preserveCameraDuringLayout) cam.pivot={x:0,y:0,z:0};
  autoLayout();
}

function actionList(graph){
  const entries=(graph.actions||[]).map(a=>({
    type:'callback',event:a.name,label:a.name,screen:a.screen,control:a.control,
    from:a.from,to:a.to,line:a.line,flow:a.steps||[],paths:a.paths,limited:a.limited,partial:a.partial
  }));
  for(const edge of EDGES){
    if(edge.event && edge.flow?.length && !entries.some(a=>a.from===edge.from && a.line===edge.line))
      entries.push({...edge});
  }
  return entries.filter(a=>NM[a.from] && NM[a.to])
    .sort((a,b)=>(a.screen||NM[a.from].sub).localeCompare(b.screen||NM[b.from].sub)||a.line-b.line);
}
function openActionSource(){
  if(editor && selected) editor.postMessage({type:'open',id:selected.from,line:selected.line});
}

// Static context is file-level. Walk construction backwards from the runtime
// participants, then include type references between the participating files.
function actionSteps(action){
  if(action.control){
    return [{from:action.from,to:action.from,line:action.line,type:'callback',
      label:action.label,phase:'runtime'}, ...action.flow.map(step=>({...step,phase:'runtime'}))];
  }
  const entry=action.invocation||{from:action.from,to:action.to,line:action.line,type:'callback',label:action.label};
  const runtime=[entry,...action.flow].filter(e=>NM[e.from]&&NM[e.to]);
  const files=new Set(runtime.flatMap(e=>[e.from,e.to]));
  files.add(action.from);
  const setup=EDGES.filter(e=>phaseTypes.composition.includes(e.type)&&NM[e.from]&&NM[e.to]);
  // A single file can declare several services. If the trace identifies
  // one by class name, omit constructors for sibling services in that file.
  const invoked=new Set(runtime.map(e=>e.label?.match(/^(?:await )?(\w+)\./)?.[1]).filter(Boolean));
  const matchedFiles=new Set(setup.filter(e=>invoked.has(e.constructorName)).map(e=>e.to));
  const creation=[];
  const visited=new Set();
  function includeSetup(id){
    if(visited.has(id)) return;
    visited.add(id);
    for(const e of setup){
      if(e.to!==id) continue;
      if(e.binding && (e.from!==action.from || e.to!==action.to || e.line!==action.line)) continue;
      if(matchedFiles.has(id) && e.constructorName && !invoked.has(e.constructorName)) continue;
      files.add(e.from);
      includeSetup(e.from);
      creation.push(e);
    }
  }
  for(const id of [...files]) includeSetup(id);
  for(const edge of EDGES){
    if(files.has(edge.from) && edge.declaredTarget) files.add(edge.declaredTarget);
    if(files.has(edge.from) && ['implements','conforms','inherits'].includes(edge.type)) files.add(edge.to);
  }
  const compile=EDGES.filter(e=>phaseTypes.compile.includes(e.type)&&files.has(e.from)&&files.has(e.to));
  const phases={compile,composition:creation,runtime};
  return Object.entries(phases).flatMap(([phase,edges])=>edges.map(edge=>({
    ...edge,phase,label:travelLabel(edge,edge.type)
  })));
}

function showAction(action){
  const steps=actionSteps(action);
  action.sequence=steps;
  if(NODES.length>35){
    const ids=new Set([action.from,...steps.flatMap(s=>[s.from,s.to])]);
    const next=[...ids].map(id=>NM[id]).filter(Boolean);
    if(!actionNodes || next.length!==actionNodes.length || next.some((n,i)=>actionNodes[i]!==n)){
      actionNodes=next;
      autoLayout();
    }
  }
  const jumps=document.getElementById('phaseJumps');
  jumps.replaceChildren();
  jumps.hidden=Boolean(action.control);
  if(action.control) return;
  for(const [phase,name] of Object.entries(phaseNames)){
    const index=steps.findIndex(s=>s.phase===phase);
    const button=document.createElement('button');
    button.dataset.phase=phase;
    button.textContent=name+' · '+steps.filter(s=>s.phase===phase).length;
    button.disabled=index<0;
    button.title=index<0?'No matching references found':'Jump to '+name;
    button.onclick=()=>{
      seekStep(index);
      particles.forEach(pt=>pt.t=0);
      pauseWalk();
    };
    jumps.append(button);
  }
}

function walkLength(){
  return selected?.sequence?.length || (selected?.flow?.length||0)+1;
}


let visibleEdges=[], participants=new Set(), selected=null;

const runtimeMode=document.getElementById('runtimeMode');
function primitive(type){
  const name=(type||'').trim().replace(/^System\./i,'').replace(/\?$/,'');
  return /^(string|str|char|bool|boolean|s?byte|u?short|u?int(8|16|32|64)?|u?long|float(32|64)?|single|double|decimal|num|number|bigint|nint|nuint)$/i.test(name);
}

// Group equivalent calls on the same path without modifying the scanned graph.
// Ordered event walkthroughs retain repeated steps.
function runtimeEdges(edges,mode){
  if(mode==='all') return edges;
  const groups=new Map(), result=[];
  for(const original of edges){
    const edge={...original};
    if(mode==='hide'){
      if(primitive(edge.returnType)) delete edge.returnType;
      if(edge.flow) edge.flow=edge.flow.filter(step=>step.type!=='return'||!primitive(step.label));
    }
    if(edge.type!=='calls'){result.push(edge);continue;}
    const call=(edge.resolvedCall||edge.label||'').replace(/^await\s+/,'');
    const method=call.split('(')[0].trim();
    const key=JSON.stringify([edge.from,edge.to,edge.methodKey||method,original.returnType,edge.handler]);
    if(!method || !groups.has(key)){
      edge.sites=[edge.line];
      groups.set(key,edge);
      result.push(edge);
    }else{
      const group=groups.get(key);
      group.sites.push(edge.line);
      if((group.resolvedCall||group.label)!==(edge.resolvedCall||edge.label)) group.summary=method+'(…)';
    }
  }
  return result;
}
function countSuffix(edge){
  return edge.sites?.length>1?' ×'+edge.sites.length:'';
}

function referencesFor(edge){
  if(currentTab==='actions'){
    if(!edge || !edge.sequence) return [];
    const phase=edge.sequence[Math.max(0,pulseIndex-1)]?.phase;
    return edge.sequence.filter(s=>s.phase===phase && (focused===null || s.from===focused || s.to===focused));
  }
  if(!edge) return visibleEdges;
  if(edge.flow?.length) return [edge.invocation||edge,...edge.flow];
  if(!edge.method) return [edge];
  return [edge,...visibleEdges.filter(e=>e.from===edge.to && e.handler===edge.method)];
}

let walkPaused=false;
const walkControls=document.getElementById('walkControls');
const walkStep=document.getElementById('walkStep');
const walkPause=document.getElementById('walkPause');

function startWalk(){
  walkControls.hidden=false;
  walkStep.max=walkLength();
  walkPaused=false;
  walkPause.disabled=false;
  walkPause.textContent='Pause';
  particles=[];
  pulseIndex=0;
  spawnAmbient();
}
function seekStep(index){
  pulseIndex=Math.max(0,Math.min(index,walkLength()-1));
  particles=[];
  walkPaused=true;
  walkPause.disabled=false;
  walkPause.textContent='Resume';
  spawnAmbient();
  particles.forEach(pt=>pt.t=.5);
}
function pauseWalk(){
  if(!particles.length){startWalk();return;}
  walkPaused=!walkPaused;
  walkPause.textContent=walkPaused?'Resume':'Pause';
}
function choosePath(index){
  const paths=selected.paths;
  const path=paths[index]||paths[0];
  selected.path=path;
  selected.flow=path.steps;
  const effects=document.getElementById('effectChoice');
  const choices=document.getElementById('pathChoice');
  effects.replaceChildren();
  choices.replaceChildren();
  const groups=new Map();
  paths.forEach((p,i)=>{
    if(!groups.has(p.label)) groups.set(p.label,i);
  });
  for(const [label,i] of groups) effects.add(new Option(label,i,false,label===path.label));
  effects.title=path.label;
  const variants=paths.filter(p=>p.label===path.label);
  paths.forEach((p,i)=>{
    if(p.label!==path.label) return;
    const diff=p.conditions.filter(c=>variants.some(other=>!other.conditions.includes(c)));
    const unique=diff.filter(c=>variants.every(other=>other===p||!other.conditions.includes(c)));
    const checks=unique.length?unique:diff.length?diff:p.conditions;
    const description=[...checks].sort((a,b)=>Number(b.endsWith('→ true'))-Number(a.endsWith('→ true'))).slice(0,2).join(' · ');
    choices.add(new Option((choices.length+1)+' / '+variants.length+'  '+description,i,false,p===path));
  });
  choices.title=path.conditions.join('\n');
  const details=document.getElementById('pathDetails');
  details.hidden=false;
  details.querySelector('summary').textContent=paths.length+' inferred paths'+
    (selected.limited?' · limit reached':selected.partial?' · partial':'')+' · checks';
  details.querySelector('div').replaceChildren(...path.conditions.map(c=>{
    const line=document.createElement('div');
    line.textContent=c;
    return line;
  }));
  showAction(selected);
  if(focused!==null) focusCard(focused);
  startWalk();
}

function filterActions(){
  const query=document.getElementById('actionSearch').value.trim().toLowerCase();
  const row=document.getElementById('references');
  let count=0;
  for(const button of row.children){
    const ref=button.reference;
    button.hidden=![button.textContent,ref.from,ref.to].some(value=>value.toLowerCase().includes(query));
    if(!button.hidden) count++;
  }
  document.getElementById('noActions').hidden=count>0 || !query;
  row.scrollLeft=0;
}

function renderReferences(){
  walkControls.hidden=true;
  walkPaused=false;
  const row=document.getElementById('references');
  const result=document.getElementById('result');
  if(currentTab==='relationships'){
    selected=null;row.replaceChildren();result.textContent='';
    document.getElementById('events').hidden=true;
    document.getElementById('outcomes').hidden=true;
    return;
  }
  const actions=currentTab==='actions';
  const outcomes=document.getElementById('outcomes');
  outcomes.hidden=true;
  document.getElementById('pathDetails').hidden=true;
  const search=document.getElementById('actionSearch');
  search.hidden=!actions;
  if(search.hidden) search.value='';
  walkControls.before(row);
  document.getElementById('actionSource').hidden=true;
  document.getElementById('referenceTitle').textContent=actions?'User actions':
    currentTab==='composition'?'Explore object creation':'Explore calls and returns';
  document.getElementById('phaseJumps').hidden=!actions;
  document.getElementById('walkDescription').textContent=actions?'Inferred flow · no code runs':'Inferred path · assumes checks pass';
  row.replaceChildren();
  selected=null;
  result.textContent='';
  document.getElementById('walkNow').replaceChildren();
  document.getElementById('events').hidden=currentTab==='compile'||(!actions&&!visibleEdges.length);
  if(actions&&!visibleEdges.length) result.textContent='No user actions were identified in this scan.';
  if(document.getElementById('events').hidden) return;
  function option(title,edge){
    const button=document.createElement('button');
    button.reference=edge;
    button.textContent=title;
    if(actions && edge){
      const screen=document.createElement('small');
      screen.textContent=edge.screen||NM[edge.from].sub;
      button.append(screen);
    }
    button.style.maxWidth='100%';
    const lines=edge?.sites?.length>1?edge.sites.join(', '):edge?.line;
    const location=edge ? NM[edge.from].sub+(lines?':'+lines:'')+' → '+NM[edge.to].sub : '';
    if(edge?.sites?.length>1) button.title=location;
    else button.title=edge?.resolvedCall || edge?.injections ? location+' · '+edge.label : location;
    button.onclick=()=>{
      selected=edge;
      walkControls.hidden=true;
      walkPaused=false;
      if(actions){
        focused=null;
        document.getElementById('focusBar').hidden=true;
        outcomes.hidden=!edge.paths?.length;
        document.getElementById('pathDetails').hidden=true;
        document.getElementById('walkDescription').textContent=edge.limited||edge.partial?'Partial static trace · no code runs':'Inferred flow · no code runs';
        document.getElementById('actionSource').hidden=!editor;
        if(outcomes.hidden && edge.flow?.length) showAction(edge);
      }
      else if(edge) simultaneousTabs.delete(currentTab);
      syncPlayback();
      pulseIndex=0;
      particles=[];
      ambientTimer=0;
      result.textContent=actions && !edge.flow?.length?'No code path was identified for this control.':
        edge ? location+' · '+(actions?edge.label:travelLabel(edge,edge.type)) : '';
      for(const b of row.children) b.classList.toggle('active',b===button);
      if(actions && !outcomes.hidden) choosePath(edge.paths.indexOf(edge.path));
      else if(edge?.flow?.length) startWalk();
      else spawnAmbient();
    };
    row.append(button);
  }
  if(!actions) option('All',null);
  const counts=new Map();
  if(actions) for(const e of visibleEdges) counts.set(e.event,(counts.get(e.event)||0)+1);
  for(const edge of visibleEdges.filter(e=>e.event)){
    const suffix=counts.get(edge.event)>1?' · '+NM[edge.from].sub+':'+edge.line:'';
    option(edge.event+suffix,edge);
  }
  if(actions) filterActions();
  for(const edge of visibleEdges.filter(e=>!e.event)) option(travelLabel(edge,edge.type)+(edge.returnType?' → '+edge.returnType:''),edge);
}

let currentTab='relationships';
let actionsReturnFocus=null,actionsReturnNeighbors=false;
function toggleActions(){
  if(currentTab==='actions'){
    focused=null;
    setTab('relationships');
    if(actionsReturnFocus && NM[actionsReturnFocus]){
      focused=actionsReturnFocus;
      neighborhoodOnly=Boolean(actionsReturnNeighbors && folderLayout);
      setTab('relationships');
    }
    actionsReturnFocus=null;
    actionsReturnNeighbors=false;
  }else{
    actionsReturnFocus=focused;
    actionsReturnNeighbors=neighborhoodOnly;
    setTab('actions');
  }
}
const simultaneousTabs=new Set(['relationships']);
function playingAll(){
  return simultaneousTabs.has(currentTab);
}
function syncPlayback(){
  for(const [id,all] of [['playAll',true],['playSingle',false]]){
    const button=document.getElementById(id);
    button.disabled=!visibleEdges.length;
    button.setAttribute('aria-pressed',String(playingAll()===all));
    button.title=currentTab==='actions' && all?'Animate all steps in each phase together':'';
  }
}
function setPlayback(all){
  if(all) simultaneousTabs.add(currentTab);
  else simultaneousTabs.delete(currentTab);
  syncPlayback();
  if(currentTab==='actions'){
    if(selected) startWalk();
    return;
  }
  if(selected) renderReferences();
  particles=[];
  ambientTimer=0;
  pulseIndex=0;
  spawnAmbient();
}

// ── Tab phase descriptions (generic, works for any language) ─────────────────
function togglePhaseHelp(open){
  const panel=document.getElementById('phase-box');
  const button=document.getElementById('phaseHelpButton');
  const show=open??panel.hidden;
  panel.hidden=!show;
  button.setAttribute('aria-expanded',String(show));
  if(!show) button.focus();
}
document.addEventListener('keydown',e=>{
  const relationships=document.getElementById('relationshipMenu');
  if(e.key==='Escape' && relationships.open){
    e.stopPropagation();relationships.open=false;relationships.querySelector('summary').focus();return;
  }
  const settings=document.getElementById('viewSettings');
  if(e.key==='Escape' && settings.open){
    e.stopPropagation();settings.open=false;settings.querySelector('summary').focus();return;
  }
  if(e.key==='Escape' && !document.getElementById('phase-box').hidden){
    e.stopPropagation();togglePhaseHelp(false);
  }
},true);
document.addEventListener('pointerdown',e=>{
  const relationships=document.getElementById('relationshipMenu');
  if(relationships.open && !relationships.contains(e.target)) relationships.open=false;
  const settings=document.getElementById('viewSettings');
  if(settings.open && !settings.contains(e.target)) settings.open=false;
  const panel=document.getElementById('phase-box');
  if(!panel.hidden && !panel.contains(e.target) && !document.getElementById('phaseHelpButton').contains(e.target)){
    panel.hidden=true;
    document.getElementById('phaseHelpButton').setAttribute('aria-expanded','false');
  }
});
const PHASE_INFO = {
  relationships:{
    title:'Relationships',
    desc:'Choose which connections to show in the Relationships menu. Arrows point from the source to the target. Colors identify each relationship type. Select a box to inspect its connections. The scanner infers these links from source code.'
  },
  actions:{
    title:'Actions',
    desc:'Choose an action to explore its file dependencies, setup, then calls and returns. Choose an outcome and a path at the bottom. Expand checks to inspect the conditions. A partial trace can omit branches or include infeasible paths. It never runs the action.<br><br>Play all shows each phase together. One by one follows individual steps.'
  },
  compile: {
    title: '🔨 What the code is made of',
    desc: `The language reads your code and checks the types.<br><br>
<span class="ptag" style="background:#1a1240;color:#8080ff">type files</span>
<span class="ptag" style="background:#0a1808;color:#40a040">interfaces</span>
<span class="ptag" style="background:#0a1808;color:#40a040">enums</span>
<span class="ptag" style="background:#0a1808;color:#40a040">models</span><br><br>
These files define the vocabulary every other layer shares.
Nothing runs yet. No objects exist. The compiler just verifies all the pieces agree.`
  },
  composition: {
    title: '🔧 How the pieces connect',
    desc: 'This view shows which parts create or connect other parts. Choose Actions to follow one thing happening, one step at a time.'
  },
  runtime: {
    title: '▶ Who talks to whom',
    desc: 'A moving marker shows one part calling another. Classes shows the classes involved when the scanner can identify them. Files shows the broader source view. The scanner reads code to infer these calls.'
  }
};

const relationshipGroups=[
  {name:'Dependencies',types:['import','from','implements','conforms','extends','inherits','usesType','declares','contains','configures','resource']},
  {name:'Object setup',types:['creates','inject','wires']},
  {name:'Execution',types:['calls','uses','callback','launches','return']}
];
const relationshipStyles={
  import:['Imports','#a99bff'],from:['From imports','#a99bff'],
  implements:['Implements','#5ed8ae'],conforms:['Conforms','#5ed8ae'],
  extends:['Extends','#6bbaff'],inherits:['Inherits','#6bbaff'],usesType:['Uses type','#dc9cff'],
  declares:['Declares','#c3a7e4'],contains:['Contains','#8ca9db'],configures:['Configures','#e5bb79'],
  resource:['Resources','#c0a58c'],creates:['Creates','#ffb56b'],inject:['Injects','#f18bba'],
  wires:['Wires','#e1a375'],calls:['Calls','#62d9ed'],uses:['Uses','#7ec5d0'],
  callback:['Callbacks','#f39b8e'],launches:['Launches','#e5d478'],return:['Returns','#7be5a2']
};
const relationshipPresets={
  Dependencies:relationshipGroups[0].types,
  'Object setup':relationshipGroups[1].types,
  Execution:relationshipGroups[2].types,
  All:relationshipGroups.flatMap(g=>g.types)
};
const fileRelationshipFilter=new Set(),symbolRelationshipFilter=new Set();
let relationshipFilter=fileRelationshipFilter,relationshipMenuScope='';
function activeRelationshipPresets(){
  return showSymbols?{None:[],Imports:['import','from'],...relationshipPresets}:{None:[],Imports:['import','from']};
}
function relationshipType(edge){return edge.type||'import';}
function relationshipColor(type){return relationshipStyles[type]?.[1]||'#a9b8dc';}
function openRelationships(){
  if(currentTab==='actions') setTab('relationships');
}
function setRelationships(types){
  relationshipFilter.clear();
  for(const type of types) relationshipFilter.add(type);
  if(currentTab!=='relationships') setTab('relationships');
  else setTab(currentTab);
}
function initRelationshipMenu(){
  const scope=showSymbols?'symbols':'files';
  if(relationshipMenuScope===scope) return;
  relationshipMenuScope=scope;
  const presets=document.getElementById('relationshipPresets');
  const options=document.getElementById('relationshipOptions');
  presets.replaceChildren();options.replaceChildren();
  for(const [name,types] of Object.entries(activeRelationshipPresets())){
    const button=document.createElement('button');button.textContent=name;
    button.onclick=()=>setRelationships(types);presets.append(button);
  }
  const groups=showSymbols?relationshipGroups:[{name:'File imports',types:['import','from']}];
  for(const group of groups){
    const section=document.createElement('fieldset');
    const title=document.createElement('legend');title.textContent=group.name;section.append(title);
    for(const type of group.types){
      const label=document.createElement('label');
      const input=document.createElement('input');input.type='checkbox';input.value=type;
      input.checked=relationshipFilter.has(type);
      input.onchange=()=>{
        if(input.checked) relationshipFilter.add(type);else relationshipFilter.delete(type);
        setTab('relationships');
      };
      const swatch=document.createElement('span');swatch.className='relationshipSwatch';
      swatch.style.background=relationshipColor(type);
      label.append(input,swatch,document.createTextNode(relationshipStyles[type][0]));section.append(label);
    }
    options.append(section);
  }
}
function syncRelationshipMenu(){
  initRelationshipMenu();
  const presets=activeRelationshipPresets();
  for(const input of document.querySelectorAll('#relationshipOptions input')) input.checked=relationshipFilter.has(input.value);
  for(const button of document.querySelectorAll('#relationshipPresets button')){
    const types=presets[button.textContent];
    button.setAttribute('aria-pressed',String(types.length===relationshipFilter.size && types.every(t=>relationshipFilter.has(t))));
  }
  document.getElementById('relationshipMenu').classList.toggle('active',currentTab==='relationships');
}
function filteredRelationships(edges){
  let result=edges.filter(e=>e.from!==e.to && relationshipFilter.has(relationshipType(e)));
  if(relationshipFilter.has('return')){
    for(const e of edges){
      if(e.from===e.to || !['calls','uses'].includes(e.type) || !e.returnType || /^(void|unit|nothing|none|never)$/i.test(e.returnType.trim())) continue;
      if(runtimeMode.value==='hide' && primitive(e.returnType)) continue;
      result.push({...e,from:e.to,to:e.from,type:'return',label:e.returnType,returnType:undefined,
        flow:undefined,dash:true});
    }
  }
  if(runtimeMode.value!=='all'){
    const calls=result.filter(e=>e.type==='calls');
    result=[...result.filter(e=>e.type!=='calls'),...runtimeEdges(calls,runtimeMode.value)];
  }
  return result;
}

function setTab(tab) {
  if(!folderLayout || tab==='actions' || focused===null) neighborhoodOnly=false;
  if(actionNodes){
    actionNodes=null;
    autoLayout();
  }
  document.body.dataset.tab=tab;
  const currentTabBefore=currentTab;
  currentTab = tab;
  selectGraphForTab(tab);
  if(focused===null) neighborhoodOnly=false;
  if(tab!=='relationships') compileDirection='both';
  document.getElementById('playback').hidden=tab!=='actions';
  ambientTimer=Infinity;
  pulseIndex=0;
  particles  = [];
  if(tab==='actions' && currentTabBefore!=='actions'){
    focused=null;
    if(document.body.classList.contains('clean')) togglePanels();
    else if(fitted) autoLayout();
  }
  if(tab!=='actions' && currentTabBefore==='actions' && W<=950 && !document.body.classList.contains('clean')) togglePanels();
  if(tab!=='actions' && currentTabBefore==='actions' && fitted && W>950) autoLayout();
  document.getElementById('tab-actions').classList.toggle('active',tab==='actions');
  document.getElementById('tab-actions').setAttribute('aria-pressed',String(tab==='actions'));
  syncRelationshipMenu();
  visibleEdges=tab==='actions'?projectActions:filteredRelationships(EDGES);
  visibleEdges=visibleEdges.filter(e=>NM[e.from] && NM[e.to] &&
    (resourcesExpanded || (!NM[e.from].hiddenResource && !NM[e.to].hiddenResource)));
  if(pickedConnection && (tab!=='relationships' || !visibleEdges.some(e=>connectionKey(e)===connectionKey(pickedConnection)))) clearConnection();
  document.getElementById('focusBar').hidden=focused===null;
  const compileFocus=tab==='relationships' && focused!==null;
  const compositionFocus=false;
  document.getElementById('compileDirections').hidden=!compileFocus;
  document.getElementById('compositionDetails').hidden=!compositionFocus;
  document.getElementById('incoming').hidden=compileFocus||compositionFocus;
  document.getElementById('outgoing').hidden=compileFocus||compositionFocus;
  if(focused!==null && tab!=='actions'){
    visibleEdges=visibleEdges.filter(e=>e.from===focused || e.to===focused);
    document.getElementById('focusName').textContent=nodeDisplayName(NM[focused]);
    document.getElementById('incoming').textContent=visibleEdges.filter(e=>e.to===focused).length+' in';
    document.getElementById('outgoing').textContent=visibleEdges.filter(e=>e.from===focused).length+' out';
    if(compositionFocus)renderCompositionDetails(visibleEdges);
    if(compileFocus){
      const uses=new Set(visibleEdges.filter(e=>e.from===focused && e.to!==focused).map(e=>e.to)).size;
      const usedBy=new Set(visibleEdges.filter(e=>e.to===focused && e.from!==focused).map(e=>e.from)).size;
      document.getElementById('usesFilter').textContent='Uses ('+uses+')';
      document.getElementById('usedByFilter').textContent='Used by ('+usedBy+')';
      for(const [id,direction] of [['usesFilter','uses'],['usedByFilter','usedBy'],['bothFilter','both']])
        document.getElementById(id).setAttribute('aria-pressed',String(compileDirection===direction));
      if(compileDirection==='uses') visibleEdges=visibleEdges.filter(e=>e.from===focused);
      if(compileDirection==='usedBy') visibleEdges=visibleEdges.filter(e=>e.to===focused);
    }
  }
  syncNeighborhoodButton();
  syncAndroidControls();
  updateSelectionButtons();
  if((folderLayout && neighborhoodOnly && focused!==null) || folderSubsetActive) autoLayout();
  const legend=document.getElementById('packet-legend');
  legend.replaceChildren();
  const symbols={circle:'●',diamond:'◆',square:'▪',star:'★'};
  document.getElementById('legendTitle').textContent=tab==='relationships'?'UML relationships':'Packet shapes';
  for(const type of new Set(visibleEdges.map(e=>e.type||'import'))){
    const item=document.createElement('div');
    item.style.color=relationshipColor(type);
    if(tab==='relationships') item.append(umlLegendIcon(type),document.createTextNode(relationshipStyles[type]?.[0]||type));
    else item.textContent=symbols[EDGE_STYLE[type]?.shape||'circle']+' '+(relationshipStyles[type]?.[0]||type);
    legend.append(item);
  }
  renderReferences();
  syncPlayback();
  participants=new Set(visibleEdges.flatMap(e=>[e.from,e.to]));
  if(!preserveCameraDuringLayout && fitted && focused===null && tab!=='actions') fitGraph();
  const info = {...PHASE_INFO[tab]};
  if(tab==='runtime'){
    info.desc+='<br><br>'+({
      grouped:'× counts source occurrences on the same path, not executions.',
      all:'Each call site has its own animation.',
      hide:'Calls stay grouped. Primitive returns are hidden. Objects and collections still travel back.'
    })[runtimeMode.value];
  }
  legend.parentElement.hidden=tab==='actions';
  if(!visibleEdges.length && tab!=='actions') info.desc='No selected relationships '+(focused===null?'found in this scan.':'for this box.');
  document.getElementById('phase-title').innerHTML = info.title;
  document.getElementById('phase-desc').innerHTML  = info.desc;
}

// ════════════════════════════════════════════════════════
//  LOAD GRAPH
// ════════════════════════════════════════════════════════
let scopeOverviewPage=0,scopeViewKey='';
function scopeCommand(type){
  if(editor) editor.postMessage({type});
}
function scopePage(direction){
  if(editor) editor.postMessage({type:'scopePage',page:scopeOverviewPage+direction});
}
function syncScopeNavigation(graph,navigation={}){
  const overview=graph.meta?.overview;
  scopeOverviewPage=overview?.page||0;
  document.body.classList.toggle('overviewMode',Boolean(overview));
  document.getElementById('scopeNav').hidden=!(overview || navigation.canBack || graph.meta?.nativeFilesSkipped);
  document.getElementById('scopeBack').hidden=!navigation.canBack;
  document.getElementById('scopePath').textContent=navigation.path || (graph.meta?.project||'Project').split(/[\\/]/).filter(Boolean).at(-1);
  document.getElementById('scopeInfo').textContent=overview
    ?overview.supported.toLocaleString()+' source files · '+(overview.cpp||0).toLocaleString()+' C/C++ · '+(overview.cuda||0).toLocaleString()+' CUDA · Select a folder or file'
    :'Links within this folder'+(graph.meta?.nativeFilesSkipped?' · '+graph.meta.nativeFilesSkipped+' native files skipped':'');
  document.getElementById('scopeAnalyze').hidden=!(editor && overview?.canAnalyze);
  document.getElementById('scopeBrowse').hidden=!(editor && !overview);
  document.getElementById('scopePages').hidden=!(overview && overview.pages>1 && editor);
  document.getElementById('scopePageLabel').textContent=overview?(overview.page+1)+' / '+overview.pages:'';
  document.getElementById('scopePrev').disabled=!overview || overview.page===0;
  document.getElementById('scopeNext').disabled=!overview || overview.page+1>=overview.pages;
}
function loadGraph(graph,refresh=false) {
  if(!refresh) clearConnection();
  if(!editor) syncScopeNavigation(graph);
  if(!refresh){selectionHistory=[];selectionIndex=-1;updateSelectionButtons();clearFolderHighlights();resourcesExpanded=false;}
  worldRoutes.clear();
  const oldNodes=NM, oldRef=selected;
  const oldStep=pulseIndex-1, paused=walkPaused;
  const oldScroll=document.getElementById('references').scrollTop;
  const oldHorizontal=document.getElementById('references').scrollLeft;
  const oldPanelScroll=document.getElementById('ui').scrollTop;
  const previousCamera={...cam}, wasFitted=fitted, rotating=autoRot;
  if(!refresh) focused=null;
  else if(showingClasses && oldNodes[focused]) focused=oldNodes[focused].fileId;
  fileGraph=graph;
  if(!graph.classGraph){showSymbols=false;relationshipFilter=fileRelationshipFilter;}
  showingClasses=false;showingFileClasses=false;
  const wasIsolated=!!actionNodes;
  actionNodes=null;
  NODES = graph.nodes || [];
  EDGES = graph.edges || [];
  NM    = Object.create(null);
  NODES.forEach(n => NM[n.id] = n);
  projectActions=actionList(graph);
  if(!NM[focused]) focused=null;
  autoLayout();
  if(refresh){
    cam={...previousCamera};
    cam.pivot=NM[cam.pivot.id] || cam.pivot;
    fitted=wasFitted;
    if(autoRot!==rotating) toggleAR();
    tipEl.style.display='none';
  }

  const meta = graph.meta || {};
  document.getElementById('lang-badge').textContent =
    meta.language || '?';
  document.getElementById('project-name').textContent =
    (meta.project || '').split('/').slice(-2).join('/');
  document.getElementById('stats').textContent =
    meta.overview?`${meta.files} source files`:`${NODES.length} nodes · ${EDGES.length} edges · ${meta.files || '?'} files`;

  document.getElementById('loading').style.display = 'none';
  setTab(refresh?currentTab:'relationships');
  if(refresh){
    const oldFocus=focused;
    const row=document.getElementById('references');
    if(oldRef){
      const matches=[...row.children].filter(({reference:e})=>e && e.from===oldRef.from &&
        e.to===oldRef.to && e.type===oldRef.type && e.label===oldRef.label);
      const button=matches.find(b=>b.reference.line===oldRef.line)||matches[0];
      if(button){
        if(oldRef.path) button.reference.path=button.reference.paths?.find(p=>
          p.label===oldRef.path.label && JSON.stringify(p.conditions)===JSON.stringify(oldRef.path.conditions));
        button.click();
        if(wasIsolated && actionNodes && !wasFitted){
          cam={...previousCamera};
          cam.pivot=NM[cam.pivot.id] || cam.pivot;
          fitted=false;
          if(autoRot!==rotating) toggleAR();
        }
        if(selected.flow?.length){
          seekStep(oldStep);
          if(!paused) pauseWalk();
        }
      }
    }
    if(currentTab==='actions' && oldFocus!==null) focusCard(oldFocus);
    row.scrollTop=oldScroll;
    row.scrollLeft=oldHorizontal;
    document.getElementById('ui').scrollTop=oldPanelScroll;
  }
}

// ════════════════════════════════════════════════════════
const folderLayout=true;
let folderFrames=[];
let neighborhoodOnly=false,folderSubsetActive=false;
let activeFolder=null,pinnedFolders=new Set(),highlightKeys=[];
function sceneNodes(){
  const available=(actionNodes||NODES).filter(n=>resourcesExpanded || !n.hiddenResource);
  if(actionNodes || !folderLayout || !neighborhoodOnly || focused===null) return available;
  const ids=new Set([focused]);
  for(const edge of visibleEdges){ids.add(edge.from);ids.add(edge.to);}
  if(showingFileClasses && NM[focused]){
    const n=NM[focused],fid=n.fileId;
    if(fid) ids.add(fileGroupId(fid));
    if(n.kind==='fileGroup') for(const item of available) if(item.fileId===fid) ids.add(item.id);
  }
  return available.filter(n=>ids.has(n.id));
}
function syncNeighborhoodButton(){
  const button=document.getElementById('neighborhoodToggle');
  button.hidden=!(folderLayout && focused!==null && currentTab!=='actions');
  button.textContent=neighborhoodOnly?'Show all folders':'Show connected only';
  button.setAttribute('aria-pressed',String(neighborhoodOnly));
}
function toggleNeighborhood(){
  if(!folderLayout || focused===null) return;
  neighborhoodOnly=!neighborhoodOnly;
  const entry=selectionHistory[selectionIndex];
  if(entry && entry.id===focused && entry.tab===currentTab) entry.neighbors=neighborhoodOnly;
  setTab(currentTab);
  updateSelectionButtons();
}
// Swap occupied positions within each layout's allowed groups when doing so
// shortens connections. The slots themselves stay fixed, preserving spacing
// and the shape of grids, layers, rings and spirals.
function improvePlacement(nodes,groups,anchor=null){
  const allowed=new Set(nodes.map(n=>n.id)), adjacent=new Map(nodes.map(n=>[n.id,new Map()]));
  for(const edge of EDGES){
    if(edge.from===edge.to || !allowed.has(edge.from) || !allowed.has(edge.to)) continue;
    const weight=['calls','callback','creates','inject','implements','extends','conforms'].includes(edge.type)?1.4:
      edge.type==='usesType'?1:.7;
    const a=adjacent.get(edge.from),b=adjacent.get(edge.to);
    a.set(edge.to,Math.max(a.get(edge.to)||0,weight));
    b.set(edge.from,Math.max(b.get(edge.from)||0,weight));
  }
  const lookup=new Map(nodes.map(n=>[n.id,n]));
  function squared(a,b){return (a.x-b.x)**2+(a.y-b.y)**2+(a.z-b.z)**2;}
  function change(a,b){
    let delta=0;
    for(const [id,w] of adjacent.get(a.id)) if(id!==b.id){
      const n=lookup.get(id);delta+=w*(squared(b,n)-squared(a,n));
    }
    for(const [id,w] of adjacent.get(b.id)) if(id!==a.id){
      const n=lookup.get(id);delta+=w*(squared(a,n)-squared(b,n));
    }
    return delta;
  }
  for(let pass=0;pass<6;pass++){
    let changed=false;
    for(const group of groups){
      const ids=group.filter(id=>id!==anchor && lookup.has(id)),count=ids.length;
      for(let i=0;i<count;i++){
        const a=lookup.get(ids[i]);
        // Limit the number of candidates for very large groups.
        const candidates=count<=80?count:32;
        for(let k=1;k<candidates;k++){
          const j=count<=80?k:(i+1+Math.floor(k*(count-1)/32))%count;
          if(j===i || (count<=80 && j<=i)) continue;
          const b=lookup.get(ids[j]);
          if(change(a,b)>=-1) continue;
          [a.x,b.x]=[b.x,a.x];[a.y,b.y]=[b.y,a.y];[a.z,b.z]=[b.z,a.z];
          changed=true;
        }
      }
    }
    if(!changed) break;
  }
}

// Folder rectangles are measured in the home view and remain fixed in 3D.
function folderPoint(u,v,d){
  const cs=Math.cos(homePitch),sn=Math.sin(homePitch);
  return {x:u,y:v*cs+d*sn,z:-v*sn+d*cs};
}
function folderCorners(f){
  return [-48,48].flatMap(d=>[[f.u,f.v],[f.u+f.w,f.v],[f.u+f.w,f.v+f.h],[f.u,f.v+f.h]]
    .map(([u,v])=>folderPoint(u,v,d)));
}

function folderParts(n){
  let path=(n.path||n.sub||'').replace(/\\/g,'/');
  const project=(fileGraph?.meta?.project||'').replace(/\\/g,'/').replace(/\/$/,'');
  if(project && path.startsWith(project+'/')) path=path.slice(project.length+1);
  const parts=path.split('/').filter(p=>p && p!=='.');parts.pop();
  return parts;
}
function nodeFolderKey(n){return n._folderKey??=('/'+folderParts(n).join('/'));}
function folderContains(parent,child){return parent==='/' || parent===child || child.startsWith(parent+'/');}
function folderStrength(key,frame=false){
  if(!folderLayout || !highlightKeys.length) return 1;
  if(highlightKeys.some(k=>folderContains(k,key))) return 1;
  if(frame && highlightKeys.some(k=>folderContains(key,k))) return .65;
  return .32;
}
function edgeFolderStrength(edge){
  if(!folderLayout || !highlightKeys.length || !NM[edge.from] || !NM[edge.to]) return 1;
  return Math.max(folderStrength(nodeFolderKey(NM[edge.from])),folderStrength(nodeFolderKey(NM[edge.to])));
}
function shadeHex(hex,strength){
  if(strength===1 || !/^#[\da-f]{6}$/i.test(hex)) return hex;
  const value=parseInt(hex.slice(1),16),base=[7,7,26];
  const rgb=[value>>16,(value>>8)&255,value&255].map((c,i)=>Math.round(base[i]+(c-base[i])*strength));
  return 'rgb('+rgb.join(',')+')';
}
function refreshFolderHighlights(){
  highlightKeys=[...new Set([...pinnedFolders,...(activeFolder!==null?[activeFolder]:[])])];
  for(const input of document.querySelectorAll('#folderMenuList input')) input.checked=pinnedFolders.has(input.value);
}
function clearFolderHighlights(record=false){
  changeFolderHighlights(()=>{activeFolder=null;pinnedFolders.clear();},record);
}
function filterFolderMenu(){
  const query=document.getElementById('folderSearch').value.trim().toLowerCase();
  for(const row of document.getElementById('folderMenuList').children) row.hidden=!row.dataset.path.toLowerCase().includes(query);
}
function buildFolderMenu(){
  const root=(fileGraph?.meta?.project||'Project').split(/[\\/]/).filter(Boolean).at(-1)||'Project';
  const keys=new Set(['/']);
  for(const n of NODES.filter(n=>resourcesExpanded || !n.hiddenResource)){
    let key='';for(const part of folderParts(n)){key+='/'+part;keys.add(key);}
  }
  const list=document.getElementById('folderMenuList');list.replaceChildren();
  for(const key of [...keys].sort((a,b)=>a.localeCompare(b))){
    const row=document.createElement('label');row.dataset.path=key==='/'?root:root+key;
    const input=document.createElement('input');input.type='checkbox';input.value=key;input.checked=pinnedFolders.has(key);
    input.onchange=()=>{
      changeFolderHighlights(()=>{
        if(input.checked) pinnedFolders.add(key);else{pinnedFolders.delete(key);if(activeFolder===key) activeFolder=null;}
      });
    };
    const text=document.createElement('span');text.textContent='📁 '+(key==='/'?root:key.slice(1));
    row.append(input,text);list.append(row);
  }
  filterFolderMenu();
}
function hitFolder(x,y){
  if(!folderLayout) return null;
  function inside(points){
    let yes=false;
    for(let i=0,j=points.length-1;i<points.length;j=i++){
      const a=points[i],b=points[j];
      if((a.y>y)!==(b.y>y) && x<(b.x-a.x)*(y-a.y)/(b.y-a.y)+a.x) yes=!yes;
    }
    return yes;
  }
  for(const f of [...folderFrames].filter(f=>f.kind!=='file').sort((a,b)=>b.depth-a.depth)){
    const points=folderCorners(f).slice(4).map(q=>{const p=project(q.x,q.y,q.z);return {x:p.sx,y:p.sy};});
    if(inside(points)) return f.key;
  }
  return null;
}

function layoutFolders(view){
  const nodes=sceneNodes();
  const projectName=(fileGraph?.meta?.project||'Project').split(/[\\/]/).filter(Boolean).at(-1)||'Project';
  const root={name:projectName,children:new Map(),files:new Map(),nodes:[]};
  for(const n of nodes){
    let folder=root;
    for(const name of folderParts(n)){
      if(!folder.children.has(name)) folder.children.set(name,{name,children:new Map(),files:new Map(),nodes:[]});
      folder=folder.children.get(name);
    }
    if(showingFileClasses && !actionNodes && n.fileId){
      if(!folder.files.has(n.fileId)) folder.files.set(n.fileId,{
        name:(n.path||n.sub||'').split(/[\\/]/).pop(),isFile:true,anchor:null,nodes:[]
      });
      const file=folder.files.get(n.fileId);
      if(n.kind==='fileGroup') file.anchor=n;
      else file.nodes.push(n);
    }else folder.nodes.push(n);
  }
  const compact=showingFileClasses && !showSymbols && !actionNodes;
  const gap=compact?16:28,pad=compact?24:36,header=compact?48:58,groups=[];
  function measure(f){
    if(f.isFile){
      f.cols=Math.max(1,Math.ceil(Math.sqrt(f.nodes.length*1.5)));
      const rows=Math.ceil(f.nodes.length/f.cols);
      ctx.save();ctx.font='600 18px "Segoe UI",sans-serif';
      f.tabWidth=Math.ceil(ctx.measureText(f.name).width)+32;ctx.restore();
      f.w=compact?f.tabWidth+18:Math.max(f.cols*270+2*pad,f.tabWidth+36);
      f.h=compact?58:88+pad+(rows?rows*125:0);
      return;
    }
    const items=[];
    if(f.nodes.length){
      const cols=Math.ceil(Math.sqrt(f.nodes.length*1.5)),rows=Math.ceil(f.nodes.length/cols);
      items.push({kind:'nodes',w:cols*270,h:rows*125,cols});
    }
    for(const child of [...f.children.values(),...f.files.values()]){
      measure(child);items.push({kind:'folder',child,w:child.w,h:child.h});
    }
    items.sort((a,b)=>b.h-a.h || b.w-a.w);
    const area=items.reduce((s,i)=>s+(i.w+gap)*(i.h+gap),0);
    const target=Math.max(0,...items.map(i=>i.w),Math.sqrt(area*Math.max(.8,view.width/view.height)));
    let x=0,y=0,row=0,width=0;
    for(const item of items){
      if(x && x+item.w>target){x=0;y+=row+gap;row=0;}
      item.x=x;item.y=y;x+=item.w+gap;row=Math.max(row,item.h);width=Math.max(width,x-gap);
    }
    f.items=items;f.w=width+2*pad;f.h=y+row+header+pad;
  }
  measure(root);
  function place(f,u,v,depth,key){
    if(f.isFile){
      folderFrames.push({name:f.name,u,v,w:f.w,h:f.h,depth,key,kind:'file',tabWidth:f.tabWidth,anchorId:f.anchor?.id});
      if(f.anchor) Object.assign(f.anchor,folderPoint(u+f.tabWidth/2,v+25,-48));
      groups.push(f.nodes.map(n=>n.id));
      f.nodes.forEach((n,i)=>Object.assign(n,folderPoint(u+pad+135+(i%f.cols)*270,
        v+88+62.5+Math.floor(i/f.cols)*125,(i%3-1)*18)));
      return;
    }
    folderFrames.push({name:f.name,u,v,w:f.w,h:f.h,depth,key});
    for(const item of f.items){
      const x=u+pad+item.x,y=v+header+item.y;
      if(item.kind==='folder') place(item.child,x,y,depth+1,(key==='/'?'':key)+'/'+item.child.name);
      else{
        groups.push(f.nodes.map(n=>n.id));
        f.nodes.forEach((n,i)=>{
          const q=folderPoint(x+135+(i%item.cols)*270,y+62.5+Math.floor(i/item.cols)*125,(i%3-1)*18);
          Object.assign(n,q);
        });
      }
    }
  }
  place(root,-root.w/2,-root.h/2,0,'/');
  buildFolderMenu();
  improvePlacement(nodes,groups);
  radius=300;floorY=0;
  for(const f of folderFrames) for(const p of folderCorners(f)) radius=Math.max(radius,Math.hypot(p.x,p.y,p.z)+75);
  if(!preserveCameraDuringLayout) resetCam();
}

// Folder layout is used for every view.
function autoLayout(){
  layoutKey="";
  worldRoutes.clear();
  folderFrames=[];
  folderSubsetActive=Boolean(neighborhoodOnly && focused!==null);
  if(NODES.length) layoutFolders(viewport());
}

// ◆ diamond = function call / wiring forward
// ▪ square  = data object / implementation
// ★ star    = type / vocabulary reference
// ● circle  = import / general dependency
let particles=[], pid=0;
let showLabels=true;
function toggleLabels(){
  showLabels=!showLabels;
  const button=document.getElementById('labelsToggle');
  button.textContent=showLabels?'Hide labels':'Show labels';
  button.setAttribute('aria-pressed',String(showLabels));
}
const EDGE_STYLE = {
  configures: { shape:'diamond', label:'configures' },
  resource:   { shape:'square',  label:'resources' },
  contains:   { shape:'square',  label:'contains' },
  launches:   { shape:'diamond', label:'launches' },
  declares:   { shape:'square',  label:'declares' },
  import:     { shape:'circle',  label:'import'     },
  from:       { shape:'circle',  label:'import'     },
  extends:    { shape:'diamond', label:'extends'    },
  inherits:   { shape:'diamond', label:'inherits'   },
  implements: { shape:'square',  label:'implements' },
  conforms:   { shape:'square',  label:'conforms'   },
  calls:      { shape:'diamond', label:'calls'      },
  uses:       { shape:'circle',  label:'uses'       },
  dispatch:   { shape:'diamond', label:'wired implementation' },
  wires:      { shape:'diamond', label:'wire'     },
  creates:    { shape:'square',  label:'creates'    },
  inject:     { shape:'diamond', label:'inject'     },
  usesType:   { shape:'circle',  label:'uses type'  },
};
function travelLabel(edge,verb){
  if(edge.sites?.length>1) return (edge.summary||edge.resolvedCall||edge.label)+countSuffix(edge);
  if(edge.type==='calls' && edge.resolvedCall) return edge.resolvedCall;
  if(edge.type==='creates' && edge.injections?.length){
    const dependencies=edge.injections.map(arg=>{
      const concrete=edge.implementations?.[arg];
      return typeof concrete==='string' ? arg+' ← '+concrete : arg;
    });
    return 'Create '+edge.constructorName+' · Inject '+dependencies.join(', ');
  }
  // The scanner classifies setup function calls as wiring. Only explicit
  // injection edges establish that a dependency was injected.
  const action={creates:'Create',wires:edge.label?.includes('(')?'Call':'Wire',inject:'Inject'}[edge.type];
  if(edge.label) return action ? action+' '+edge.label : edge.label;
  const target=NM[edge.to];
  const file=target.sub || target.label || target.id;
  if(!edge.type || edge.type==='import' || edge.type==='from') return 'import '+file;
  const classes=target.info?.match(/Classes: ([^\n]+)/)?.[1];
  const name=classes && !classes.includes(',') ? classes : target.label || file;
  return (action||verb)+' '+name;
}

let pulseIndex=0;
function spawnAmbient() {
  if (!visibleEdges.length || (currentTab==='actions' && !selected)) return;
  const pool=currentTab==='relationships'
    ?visibleEdges.filter(e=>['creates','inject','wires','calls','uses','callback','launches','return'].includes(e.type))
    :selected?.sequence||referencesFor(selected);
  if(!pool.length) return;
  if(selected?.flow?.length){
    if(pulseIndex>=pool.length) return;
    const step=pool[pulseIndex++];
    if(selected.sequence){
      for(const b of document.querySelectorAll('#phaseJumps button')) b.classList.toggle('active',b.dataset.phase===step.phase);
      if(playingAll()){
        const group=pool.filter(s=>s.phase===step.phase);
        pulseIndex=pool.lastIndexOf(group[group.length-1])+1;
        walkStep.value=pulseIndex;
        document.getElementById('result').textContent=phaseNames[step.phase]+' · '+group.length+' steps';
        group.forEach(e=>spawnPacket(e,0));
        return;
      }
    }
    walkStep.value=pulseIndex;
    const source=NM[step.from].sub+(step.line?':'+step.line:'');
    const location=step.from===step.to?source:source+' → '+NM[step.to].sub;
    const action=step.type==='return'?'Return ':'';
    document.getElementById('result').textContent=pulseIndex+' / '+pool.length+' · '+action+step.label+' · '+location;
    showWalkStep(step,location,pulseIndex,pool.length);
    spawnPacket(step,0);
  }else if(playingAll()){
    pool.forEach((edge,i)=>spawnPacket(edge,(i*.618034)%1));
  }else spawnPacket(pool[pulseIndex++ % pool.length],0);
}

function showWalkStep(step,location,index,total){
  const box=document.getElementById('walkNow');
  if(!box) return;
  const isReturn=step.type==='return';
  box.replaceChildren();
  const badge=document.createElement('span'); badge.className='walk-kind';
  badge.textContent=step.type==='dispatch'?'◇ Wired implementation · inferred':isReturn?'↩ Result coming back':'→ Calling';
  const text=document.createElement('strong'); text.textContent=(step.label||'').replace(/^Return\\s+/i,'').trim()|| (isReturn?'Result':'Call');
  box.append(badge,text);
  const type=step.returnType||step.valueType||'';
  if(type){const detail=document.createElement('div');detail.textContent='Returns '+type;box.append(detail);}
  const where=document.createElement('div');where.style.cssText='color:#9eafd6;font-size:10px;margin-top:4px';
  where.textContent='Step '+index+' of '+total+' · '+location;box.append(where);
  if(step.type==='dispatch' && step.wiring){
    const source=NM[step.wiring.file];
    const detail=document.createElement('div');
    detail.textContent='Wiring: '+(source?.sub||step.wiring.file)+':'+step.wiring.line;
    box.append(detail);
    if(editor && source){
      const open=document.createElement('button');open.textContent='Open wiring source';
      open.onclick=()=>editor.postMessage({type:'open',id:step.wiring.file,line:step.wiring.line});
      box.append(open);
    }
  }
}

function spawnPacket(e,progress){
  if(!NM[e.from] || !NM[e.to]) return;
  const etype = e.type || 'import';
  const style = EDGE_STYLE[etype] || { shape:'circle', label:etype };

  particles.push({
    id:pid++, from:e.from, to:e.to, call:e, returning:false,
    color: currentTab==='relationships'?relationshipColor(relationshipType(e)):
      e.type==='dispatch'?'#ffbe70':e.type==='return'?'#65efb0':focused!==null?directionColor(e):'#acd7ff',
    label: travelLabel(e,style.label),
    shape: e.type==='return'?'square':style.shape,
    t:progress, speed:selected?.sequence && playingAll() ? .009 : selected?.flow?.length ? .032 : .0075,
    size:3.5+Math.random()*2, done:false,
  });
}

// ════════════════════════════════════════════════════════
//  FILE INPUT
// ════════════════════════════════════════════════════════
if(!editor){
document.getElementById('file-input').addEventListener('change', e => {
  const file = e.target.files[0]; if (!file) return;
  const r = new FileReader();
  r.onload = ev => { try { loadGraph(JSON.parse(ev.target.result)); } catch(err) { alert('Invalid JSON: '+err); } };
  r.readAsText(file);
});
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', e => {
  e.preventDefault();
  const file = e.dataTransfer.files[0]; if (!file) return;
  const r = new FileReader();
  r.onload = ev => { try { loadGraph(JSON.parse(ev.target.result)); } catch(err) { alert('Invalid JSON: '+err); } };
  r.readAsText(file);
});
}
function loadDemo() {
  fetch('graph.json')
    .then(r => { if (!r.ok) throw new Error(); return r.json(); })
    .then(loadGraph)
    .catch(() => alert('No graph.json found.\nRun: python3 scan.py /path/to/project'));
}

// ════════════════════════════════════════════════════════
//  TOOLTIP
// ════════════════════════════════════════════════════════
const tipEl=document.getElementById('tip');
function doHover(e) {
  if (!NODES.length) { tipEl.style.display='none'; return; }
  const mx=e.clientX, my=e.clientY;
  const hit=hitAt(mx,my);
  if (hit) {
    tipEl.style.display='block';
    tipEl.style.left=(mx+16)+'px'; tipEl.style.top=(my-8)+'px';
    const out=EDGES.filter(e=>e.from===hit.id).length;
    const inn=EDGES.filter(e=>e.to===hit.id).length;
    const phaseLabel={'compile':'🔨 Compile','composition':'🔧 Composition','runtime':'▶ Runtime'};
    const roles=(hit.roles||[]).map(role=>role.icon+' '+role.label+' · '+role.evidence).join('\n');
    tipEl.textContent=[(hit.emoji||'📄')+' '+nodeDisplayName(hit),(hit.path||hit.sub)+(hit.line?':'+hit.line:''),
      phaseLabel[hit.phase||'runtime']||hit.phase,roles,hit.info||'',out+' out · '+inn+' in'].filter(Boolean).join('\n');
  } else {
    const border=pickFolderBorder(mx,my);
    const edge=border?null:pickConnection(mx,my);
    tipEl.style.display=border || edge?'block':'none';
    if(border){
      tipEl.style.left=(mx+16)+'px';tipEl.style.top=(my-8)+'px';
      tipEl.textContent=border.kind==='file'?'File · '+border.name:'Folder · '+border.key;
    }else if(edge){
      tipEl.style.left=(mx+16)+'px';tipEl.style.top=(my-8)+'px';
      tipEl.textContent=nodeDisplayName(NM[edge.from])+' → '+nodeDisplayName(NM[edge.to])+' · '+(relationshipStyles[relationshipType(edge)]?.[0]||edge.type);
    }
  }
  canvas.style.cursor=hit || tipEl.style.display==='block'?'pointer':'grab';
}

// ════════════════════════════════════════════════════════
//  DRAW
// ════════════════════════════════════════════════════════
function directionColor(edge){
  return edge.to===focused?'#65e6cb':'#c4adff';
}
function nodeAlpha(node) {
  if(fileGraph?.meta?.overview || !visibleEdges.length) return 1;
  if(showingFileClasses && currentTab==='relationships' && focused===null && !selected) return 1;
  if(currentTab==='actions'){
    if(!selected) return 1;
    const links=referencesFor(selected);
    if(focused!==null && node.id===focused) return 1;
    return links.some(e=>(focused===null||e.from===focused||e.to===focused)&&(e.from===node.id||e.to===node.id))?1:.15;
  }
  if(selected?.flow?.length) return referencesFor(selected).some(e=>node.id===e.from || node.id===e.to)?1:.14;
  if(focused!==null && node.id===focused) return 1;
  if(focused!==null && !participants.has(node.id)) return .1;
  if(selected) return referencesFor(selected).some(e=>node.id===e.from || node.id===e.to) ? 1 : 0.18;
  return participants.has(node.id) || (!participants.size && node.phase===currentTab) ? 1 : 0.18;
}

// Project the card center in 3D, keeping its text upright in screen space.
function cardGeometry(n,p){
  // Keep cards and their captions proportional to the map at every zoom.
  const size=18*p.s;
  const font='600 '+size+'px "Segoe UI",sans-serif';
  ctx.font=font;
  const lines=[];
  const limit=200*p.s;
  const words=n.kind==='fileGroup'?[nodeDisplayName(n)]:n.fileId?nodeDisplayName(n).replace(/([a-z])([A-Z])/g,'$1 $2').split(/\s+/):[nodeDisplayName(n)];
  for(const word of words){
    const i=lines.length-1;
    if(i>=0 && ctx.measureText(lines[i]+' '+word).width<=limit) lines[i]+=' '+word;
    else lines.push(word);
  }
  if(n.kind==='folderSummary') lines.push(n.fileCount.toLocaleString()+' files');
  const measured=Math.max(...lines.map(line=>ctx.measureText(line).width));
  const width=(n.kind==='fileGroup'?measured:Math.min(limit,measured))+size;
  const height=lines.length*size*1.2+size*.55;
  const caption={lines,size,font,width,height};
  const w=n.kind==='fileGroup'?width/2+size*.5:Math.max(width/2+size*.5,108*p.s);
  const h=n.kind==='fileGroup'?24*p.s:Math.max(height/2+size*.42,43*p.s);
  return {id:n.id,x:p.sx,y:p.sy,w,h,s:p.s,caption,p};
}

// Shared solid card geometry.
const cardFaces=[[0,1,2,3],[4,5,6,7],[0,4,7,3],[1,2,6,5],[0,1,5,4],[3,2,6,7]];
function cardVertices(n,box){
  const w=box.w/box.p.s,h=box.h/box.p.s,d=9;
  return [[-w,-h,-d],[w,-h,-d],[w,h,-d],[-w,h,-d],
    [-w,-h,d],[w,-h,d],[w,h,d],[-w,h,d]].map(([x,y,z])=>({x:n.x+x,y:n.y+y,z:n.z+z}));
}
// Route in screen space because orbiting changes which files obstruct a link.
let boxes=[],routes=new Map(),layoutKey='';
function projectedCardOutline(n,box){
  if(n.kind==='fileGroup') return null;
  const vertices=cardVertices(n,box),points=[];
  for(const face of cardFaces) for(const q of clipWorldPolygon(face.map(i=>vertices[i]))){
    const p=project(q.x,q.y,q.z);points.push({x:p.sx,y:p.sy});
  }
  if(points.length<3) return null;
  points.sort((a,b)=>a.x-b.x || a.y-b.y);
  const cross=(a,b,c)=>(b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x);
  function half(list){
    const result=[];
    for(const p of list){
      while(result.length>1 && cross(result.at(-2),result.at(-1),p)<=0) result.pop();
      result.push(p);
    }
    result.pop();return result;
  }
  const hull=[...half(points),...half([...points].reverse())];
  if(hull.length<3) return null;
  return {hull,left:Math.min(...hull.map(p=>p.x)),right:Math.max(...hull.map(p=>p.x)),
    top:Math.min(...hull.map(p=>p.y)),bottom:Math.max(...hull.map(p=>p.y))};
}
function updateBoxes(sorted){
  const key=[W,H,...cam.rotation,cam.zoom,cam.px,cam.py,cam.pivot.id].join('/');
  if(key===layoutKey) return;
  layoutKey=key;
  routes.clear();
  boxes=sorted.map(({n,p})=>{
    const box=cardGeometry(n,p);box.outline=projectedCardOutline(n,box);return box;
  });
}

const distance=(a,b)=>Math.hypot(b.x-a.x,b.y-a.y);
const mix=(a,b,t)=>({x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t});

// Routes live in scene coordinates. Camera changes only project these points.
const worldRoutes=new Map();
function worldRoute(from,to,kind=''){
  const key=JSON.stringify([from,to,kind]);
  if(worldRoutes.has(key)) return worldRoutes.get(key);
  const a=NM[from],b=NM[to];
  if(!a || !b) return [];
  const dx=b.x-a.x,dy=b.y-a.y,dz=b.z-a.z;
  const length=Math.hypot(dx,dy,dz)||1, horizontal=Math.hypot(dx,dz)||1;
  let nx=-dz/horizontal,nz=dx/horizontal;
  if(Math.hypot(nx,nz)<.1){nx=1;nz=0;}
  let hash=2166136261;
  for(const ch of key) hash=Math.imul(hash^ch.charCodeAt(0),16777619);
  const above=(hash>>>0)%4!==0?-1:1;
  const side=(hash>>>2)%2?1:-1;
  const height=Math.min(700,Math.max(62,length*(.27+((hash>>>4)%5)*.025)));
  const lane=side*(32+((hash>>>7)%5)*12);
  const obstacles=sceneNodes().filter(n=>n.id!==from && n.id!==to).map(n=>({
    n, x:Math.min(145,Math.max(54,nodeDisplayName(n).length*3.2))+16, y:40, z:26
  }));
  const steps=Math.max(24,Math.min(140,Math.ceil(length/22)));
  function curve(lift,offset){
    const points=[];
    for(let i=0;i<=steps;i++){
      const t=i/steps,u=1-t,bend=3*u*t;
      points.push({x:a.x+dx*t+nx*offset*bend,y:a.y+dy*t+lift*bend,z:a.z+dz*t+nz*offset*bend});
    }
    return points;
  }
  function collisions(points){
    let cost=0;
    for(let i=2;i<points.length-2;i++){
      const p=points[i];
      for(const o of obstacles){
        const gap=Math.max(Math.abs(p.x-o.n.x)/o.x,Math.abs(p.y-o.n.y)/o.y,Math.abs(p.z-o.n.z)/o.z);
        if(gap<1) cost+=(1-gap)* (1-gap);
      }
    }
    return cost;
  }
  // Try higher and lower paths around cards, preferring the original height
  // when it is clear. The height varies by connection to spread long routes.
  const candidates=[[above*height,lane],[above*height*1.55,lane],[-above*height,lane],
    [above*height*2.15,-lane],[-above*height*1.55,-lane],[above*height,-lane]];
  let best=null,bestCost=Infinity;
  for(const [lift,offset] of candidates){
    const points=curve(lift,offset),cost=collisions(points);
    if(cost<bestCost){best=points;bestCost=cost;}
    if(cost===0) break;
  }
  worldRoutes.set(key,best);
  return best;
}

function routeFor(edge){
  const kind=currentTab==='relationships'?connectionKey(edge):'';
  const key=JSON.stringify([edge.from,edge.to,kind]);
  if(routes.has(key)) return routes.get(key);
  const source=NM[edge.from],target=NM[edge.to];
  const a=boxes.find(b=>b.id===edge.from),b=boxes.find(b=>b.id===edge.to);
  if(!source||!target||!a||!b) return {points:[],at:()=>({x:0,y:0}),arrow:null};
  const world=worldRoute(edge.from,edge.to,kind);
  const points=world.map((point,i)=>{
    const p=project(point.x,point.y,point.z),box=i===0?a:i===world.length-1?b:null;
    return {x:p.sx,y:p.sy,...(box?{w:box.w*p.perspective/box.p.s,h:box.h*p.perspective/box.p.s}:{})};
  });
  const route={points,
    world,
    worldAt(t){
      const pos=Math.max(0,Math.min(1,t))*(world.length-1),i=Math.min(world.length-2,Math.floor(pos)),f=pos-i;
      const a=world[i],b=world[i+1];
      return {x:a.x+(b.x-a.x)*f,y:a.y+(b.y-a.y)*f,z:a.z+(b.z-a.z)*f};
    },
    depthAt(t){const q=this.worldAt(t);return cameraDepth(q)-cameraDistance()/cam.zoom;},
    visibleAt(t){return cameraDepth(this.worldAt(t))>=nearDistance();},
    at(t){const q=this.worldAt(t),p=project(q.x,q.y,q.z);return {x:p.sx,y:p.sy};},
    };
  route.reverse={get points(){return route.points.slice().reverse();},get world(){return route.world.slice().reverse();},
    at:t=>route.at(1-t),depthAt:t=>route.depthAt(1-t),visibleAt:t=>route.visibleAt(1-t),
    };
  routes.set(key,route);
  return route;
}

function labelY(x,y,width,height,gap){
  const above=y-height-gap,below=y+gap;
  function score(top){
    let cost=top<0 || top+height>H ? width*height : 0;
    for(const b of boxes){
      const overlapX=Math.min(x+width,b.x+b.w)-Math.max(x,b.x-b.w);
      const overlapY=Math.min(top+height,b.y+b.h)-Math.max(top,b.y-b.h);
      if(overlapX>0 && overlapY>0) cost+=overlapX*overlapY;
    }
    return cost;
  }
  // Short links often have no room between their endpoint cards.
  // Try a nearby clear lane above or below the cards before hiding a label.
  for(const offset of [0,16,32,48]){
    if(!score(above-offset)) return above-offset;
    if(!score(below+offset)) return below+offset;
  }
  return Math.max(4,score(above)<=score(below)?above:below);
}

// UML class-diagram notation. Only explicit inheritance and conformance
// establish generalization or realization. Other links are dependencies.
function umlNotation(type,edge=null){
  const contract=n=>['protocol','interface','trait'].includes(n?.kind);
  if(edge && contract(NM[edge.from]) && contract(NM[edge.to]) &&
    ['implements','conforms','extends','inherits'].includes(type)) return {line:'solid',head:'triangle'};
  if(type==='extends' || type==='inherits') return {line:'solid',head:'triangle'};
  if(type==='implements' || type==='conforms') return {line:'dashed',head:'triangle'};
  return {line:'dashed',head:'open'};
}
function umlNotationName(type,edge=null){
  const notation=umlNotation(type,edge);
  if(notation.line==='solid' && notation.head==='triangle') return 'UML · Generalization';
  if(type==='implements' || type==='conforms') return 'UML · Realization';
  return 'UML · Dependency';
}
function umlLegendIcon(type){
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox','0 0 64 18');svg.setAttribute('class','umlLegendIcon');
  const notation=umlNotation(type);
  const line=document.createElementNS(ns,'path');
  line.setAttribute('d',notation.head==='triangle'?'M1 9H49':'M1 9H62');
  if(notation.line==='dashed') line.setAttribute('stroke-dasharray','6 4');
  svg.append(line);
  const head=document.createElementNS(ns,'path');
  head.setAttribute('d',notation.head==='triangle'?'M49 2L62 9L49 16Z':'M51 3L62 9L51 15');
  svg.append(head);return svg;
}
function targetOutline(id){
  const box=boxes.find(b=>b.id===id);
  if(!box) return null;
  if(box.outline) return box.outline.hull;
  return [{x:box.x-box.w,y:box.y-box.h},{x:box.x+box.w,y:box.y-box.h},
    {x:box.x+box.w,y:box.y+box.h},{x:box.x-box.w,y:box.y+box.h}];
}
// Find the intersection with the actual projected card boundary.
function arrowPose(points,targetId){
  const outline=targetOutline(targetId);
  if(!outline || points.length<2) return null;
  const cross=(x,y,X,Y)=>x*Y-y*X;
  for(let i=points.length-2;i>=0;i--){
    const a=points[i],b=points[i+1],dx=b.x-a.x,dy=b.y-a.y;
    let last=-1;
    for(let j=0;j<outline.length;j++){
      const c=outline[j],d=outline[(j+1)%outline.length],ex=d.x-c.x,ey=d.y-c.y;
      const den=cross(dx,dy,ex,ey);
      if(Math.abs(den)<1e-8) continue;
      const t=cross(c.x-a.x,c.y-a.y,ex,ey)/den,u=cross(c.x-a.x,c.y-a.y,dx,dy)/den;
      if(t>=0 && t<=1 && u>=0 && u<=1) last=Math.max(last,t);
    }
    if(last>=0) return {...mix(a,b,last),angle:Math.atan2(dy,dx)};
  }
  return null;
}
function dashOffset(route,first,period){
  if(!route.dashLengths){
    route.dashLengths=[0];
    for(let i=0;i<route.world.length-1;i++){
      const line=clipWorldSegment(route.world[i],route.world[i+1]);
      const length=line?distance(...line.map(q=>{const p=project(q.x,q.y,q.z);return {x:p.sx,y:p.sy};})):0;
      route.dashLengths.push(route.dashLengths.at(-1)+length);
    }
  }
  return -(route.dashLengths[first] % period);
}
function drawRelationshipHead(tip,notation,sc){
  const size=Math.max(12,Math.min(21,14*sc)),half=size*.52;
  ctx.save();ctx.translate(tip.x,tip.y);ctx.rotate(tip.angle);
  ctx.setLineDash([]);ctx.shadowBlur=0;
  ctx.beginPath();ctx.moveTo(-size,-half);ctx.lineTo(0,0);ctx.lineTo(-size,half);
  if(notation.head==='triangle'){
    ctx.closePath();ctx.fillStyle='#101832';ctx.fill();
  }
  ctx.stroke();ctx.restore();
}
function drawEdge(edge,active=false,portion=null) {
  if(edge.from===edge.to) return;
  const a=NM[edge.from], b=NM[edge.to]; if(!a||!b) return;
  const pa=project(a.x,a.y,a.z),pb=project(b.x,b.y,b.z),sc=(pa.s+pb.s)/2;
  const strength=edgeFolderStrength(edge);
  const notation=currentTab==='relationships'?umlNotation(relationshipType(edge),edge):null;
  ctx.save();
  ctx.strokeStyle=currentTab==='relationships'?relationshipColor(relationshipType(edge)):
    active?edge.color:focused!==null?directionColor(edge):'#879bd4';
  const highlighted=pickedConnection && connectionKey(edge)===connectionKey(pickedConnection);
  ctx.globalAlpha=(pickedConnection?(highlighted?1:.13):(active ? .96 : focused!==null ? .82 : selected ? .66 : .36))*strength;
  ctx.lineWidth=highlighted?Math.max(3,3.2*sc):active?Math.max(2.2,2.3*sc):Math.max(1.25,1.35*sc);
  ctx.lineJoin='round';
  if(highlighted){ctx.shadowColor=ctx.strokeStyle;ctx.shadowBlur=8;}
  const route=edge.returning?routeFor(edge.call).reverse:routeFor(edge),points=route.points;
  if(!route.world || !points.length){ctx.restore();return;}
  const first=portion?.first??0,last=portion?.last??points.length-1;
  if(notation?.line==='dashed'){
    const dash=[7,5];ctx.setLineDash(dash);ctx.lineDashOffset=dashOffset(route,first,12);
  }else if(!notation && edge.dash && !active) ctx.setLineDash([4,7]);
  ctx.beginPath();let previous=null;
  for(let i=first;i<last;i++){
    const segment=clipWorldSegment(route.world[i],route.world[i+1]);
    if(!segment){previous=null;continue;}
    const [a,b]=segment.map(q=>project(q.x,q.y,q.z));
    if(!previous || Math.hypot(previous.sx-a.sx,previous.sy-a.sy)>1e-5) ctx.moveTo(a.sx,a.sy);
    ctx.lineTo(b.sx,b.sy);previous=b;
  }
  ctx.stroke();
  const tip=last===points.length-1 && route.visibleAt(1)?arrowPose(points,edge.to):null;
  if(tip && notation) drawRelationshipHead(tip,notation,sc);
  else if(tip){
    const size=Math.max(7,Math.min(12,9*sc));
    ctx.translate(tip.x,tip.y);ctx.rotate(tip.angle);ctx.fillStyle=ctx.strokeStyle;
    ctx.beginPath();ctx.moveTo(0,0);ctx.lineTo(-size,-size*.46);
    ctx.lineTo(-size*.76,0);ctx.lineTo(-size,size*.46);ctx.closePath();ctx.fill();
  }
  ctx.restore();
}

function drawNode({id,p,w,h,caption}){
  const node=NM[id];
  const strength=folderStrength(nodeFolderKey(node));
  const compileNeighbor=currentTab==='relationships' && focused!==null && id!==focused
    ? (visibleEdges.some(e=>e.from===focused&&e.to===id)?'#c4adff'
      :visibleEdges.some(e=>e.to===focused&&e.from===id)?'#65e6cb':null) : null;
  const active=!playingAll() && particles.find(pt=>!pt.done &&
    (focused===null||currentTab!=='actions'||pt.from===focused||pt.to===focused) && (pt.from===id || pt.to===id));
  const {width,size,font,lines}=caption;
  if(node.kind==='fileGroup'){
    if(!p.visible) return;
    ctx.save();ctx.font=font;ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.fillStyle=shadeHex(id===focused?'#ffffff':'#bcd7ff',strength);
    ctx.fillText(nodeDisplayName(node),p.sx,p.sy);
    ctx.restore();return;
  }
  ctx.save();
  ctx.globalAlpha=1;
  const vertices=cardVertices(node,{w,h,p});
  const colors=['#0b1227',id===focused?'#30467a':active?'#22325a':node.kind==='folderSummary'?'#26375a':'#151f39',
    '#101a34','#0d172f','#1a2948','#0a1124'];
  const faces=cardFaces.map((ids,i)=>{
    const world=clipWorldPolygon(ids.map(j=>vertices[j]));
    return {color:colors[i],points:world.map(q=>project(q.x,q.y,q.z))};
  }).filter(f=>f.points.length>=3).sort((a,b)=>
    b.points.reduce((sum,q)=>sum+q.depth,0)/b.points.length-a.points.reduce((sum,q)=>sum+q.depth,0)/a.points.length);
  for(const face of faces){
    ctx.beginPath();ctx.moveTo(face.points[0].sx,face.points[0].sy);
    for(const point of face.points.slice(1))ctx.lineTo(point.sx,point.sy);
    ctx.closePath();ctx.fillStyle=shadeHex(face.color,strength);ctx.fill();
    ctx.lineWidth=active?1.8:1;
    ctx.strokeStyle=shadeHex(id===focused?'#f1f5ff':compileNeighbor|| (active?active.color:'#405379'),strength);ctx.stroke();
  }
  if(!p.visible){ctx.restore();return;}
  ctx.font=font;
  ctx.fillStyle=shadeHex(active?'#ffffff':'#cdd9f4',strength);
  ctx.textAlign='center';ctx.textBaseline='middle';
  lines.forEach((line,i)=>ctx.fillText(line,p.sx,p.sy+(i-(lines.length-1)/2)*size*1.2,width-size));
  const roleIcons=(node.roles||[]).slice(0,3).map(role=>role.icon).join(' ');
  if(roleIcons){
    ctx.globalAlpha=strength;
    ctx.font=`${11*p.s}px 'Segoe UI Emoji','Segoe UI',sans-serif`;
    ctx.textAlign='right';ctx.textBaseline='top';ctx.fillStyle='#dce8ff';
    ctx.fillText(roleIcons,p.sx+w-7*p.s,p.sy-h+5*p.s);
  }
  ctx.restore();
}

const labelAreas=[];
function drawParticle(pt) {
  const a=NM[pt.from], b=NM[pt.to]; if (!a||!b) return;
  const pa=project(a.x,a.y,a.z), pb=project(b.x,b.y,b.z);
  const t=pt.t;
  const route=pt.returning?routeFor(pt.call).reverse:routeFor(pt);
  if(!route.visibleAt(t)) return;
  const {x:px,y:py}=route.at(t);
  const sc=pa.s+(pb.s-pa.s)*t, r=pt.size*sc;

  ctx.save();
  const strength=edgeFolderStrength(pt);
  ctx.globalAlpha=strength;
  ctx.shadowColor=pt.color; ctx.shadowBlur=12;
  ctx.fillStyle=pt.color;
  ctx.beginPath();

  const shape = pt.shape || 'circle';
  if (shape === 'diamond') {
    const s=r*1.4;
    ctx.moveTo(px,py-s); ctx.lineTo(px+s,py);
    ctx.lineTo(px,py+s); ctx.lineTo(px-s,py);
    ctx.closePath();
  } else if (shape === 'square') {
    ctx.roundRect(px-r*1.1, py-r*1.1, r*2.2, r*2.2, r*0.4);
  } else if (shape === 'star') {
    for (let i=0;i<5;i++) {
      const a1=Math.PI*2*i/5-Math.PI/2;
      const a2=Math.PI*2*(i+.5)/5-Math.PI/2;
      (i===0?ctx.moveTo:ctx.lineTo).call(ctx, px+Math.cos(a1)*r*1.6, py+Math.sin(a1)*r*1.6);
      ctx.lineTo(px+Math.cos(a2)*r*0.7, py+Math.sin(a2)*r*0.7);
    }
    ctx.closePath();
  } else {
    ctx.arc(px, py, r, 0, Math.PI*2);
  }
  ctx.fill();

  // Keep packet labels for ordinary playback. During the guided Actions
  // walkthrough, the same text lives in the fixed step card instead.
  if (showLabels && pt.label && !(currentTab==='actions' && selected?.flow?.length)) {
    ctx.shadowBlur=0;
    const fs=Math.min(14,Math.max(12,Math.round(11*sc)));
    ctx.font=`${fs}px 'Segoe UI',sans-serif`;
    const lines=[''];
    const limit=Math.min(W-24,285);
    for(const word of pt.label.split(' ')){
      const last=lines.length-1;
      const candidate=(lines[last]+' '+word).trim();
      if(lines[last] && ctx.measureText(candidate).width>limit) lines.push(word);
      else lines[last]=candidate;
    }
    const pw=Math.min(limit,Math.max(...lines.map(line=>ctx.measureText(line).width)))+14;
    const ph=(fs+3)*lines.length+6;
    const lx=Math.max(4,Math.min(W-pw-4,px-pw/2));
    // Keep the label attached to its packet. Collision hiding and rerouting
    // made labels blink and jump while packets moved through the graph.
    const ly=Math.max(4,Math.min(H-ph-4,py-ph-r-10));
    ctx.fillStyle='rgba(5,5,20,0.84)';
    ctx.strokeStyle=pt.color+'88'; ctx.lineWidth=1;
    ctx.beginPath(); ctx.roundRect(lx,ly,pw,ph,3*sc);
    ctx.fill(); ctx.stroke();
    ctx.fillStyle=pt.color; ctx.textAlign='left'; ctx.textBaseline='middle';
    lines.forEach((line,i)=>ctx.fillText(line,lx+7,ly+3+(fs+3)*(i+.5),pw-14));
  }

  // trail
  const t2=Math.max(0,t-0.08);
  const {x:px2,y:py2}=route.at(t2);
  if(route.visibleAt(t2)){
    ctx.globalAlpha=0.22*strength; ctx.shadowBlur=6; ctx.fillStyle=pt.color;
    ctx.beginPath(); ctx.arc(px2,py2,r*.5,0,Math.PI*2); ctx.fill();
  }
  ctx.restore();
}

// ════════════════════════════════════════════════════════
//  MAIN LOOP
// ════════════════════════════════════════════════════════
let last=0, ambientTimer=0;
function drawFolderFrames(){
  if(!folderLayout) return;
  const colors=['#8299c4','#78aeb5','#a092bf','#bf9d75','#82ae96'];
  for(const frame of folderFrames){
    if(frame.kind==='file'){
      const strength=folderStrength(frame.key,true);
      const {u,v,w,h,tabWidth}=frame;
      const points=clipWorldPolygon(fileOutline(frame))
        .map(q=>{const p=project(q.x,q.y,q.z);return {x:p.sx,y:p.sy};});
      if(points.length<3) continue;
      ctx.save();ctx.beginPath();ctx.moveTo(points[0].x,points[0].y);
      for(const p of points.slice(1)) ctx.lineTo(p.x,p.y);
      ctx.closePath();ctx.fillStyle='#7496c5';ctx.globalAlpha=.045*strength;ctx.fill();
      ctx.strokeStyle=focused===frame.anchorId?'#d4e6ff':'#7496c5';
      ctx.globalAlpha=(focused===frame.anchorId?.95:.65)*strength;ctx.lineWidth=1.4;ctx.stroke();
      const line=clipWorldSegment(folderPoint(u,v+50,-48),folderPoint(u+tabWidth,v+50,-48));
      if(line){const [a,b]=line.map(q=>project(q.x,q.y,q.z));
        ctx.beginPath();ctx.moveTo(a.sx,a.sy);ctx.lineTo(b.sx,b.sy);ctx.stroke();}
      ctx.restore();continue;
    }
    const color=frame.kind==='file'?'#7496c5':colors[frame.depth%colors.length];
    const strength=folderStrength(frame.key,true),highlighted=highlightKeys.includes(frame.key);
    const corners=folderCorners(frame);
    ctx.save();ctx.strokeStyle=color;ctx.fillStyle=color;
    const face=clipWorldPolygon(corners.slice(4)).map(q=>project(q.x,q.y,q.z));
    if(face.length>=3){
      ctx.beginPath();ctx.moveTo(face[0].sx,face[0].sy);
      for(const p of face.slice(1)) ctx.lineTo(p.sx,p.sy);
      ctx.closePath();ctx.globalAlpha=highlighted ? .065 : .018*strength;ctx.fill();
    }
    function frameLine(a,b){
      const line=clipWorldSegment(corners[a],corners[b]);
      if(!line) return;
      const [p,q]=line.map(v=>project(v.x,v.y,v.z));
      ctx.beginPath();ctx.moveTo(p.sx,p.sy);ctx.lineTo(q.sx,q.sy);ctx.stroke();
    }
    ctx.globalAlpha=(highlighted ? .38 : .20)*strength;ctx.lineWidth=1;
    for(const [a,b] of [[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7]]) frameLine(a,b);
    ctx.globalAlpha=(highlighted ? .82 : .48)*strength;ctx.lineWidth=highlighted?1.5:1;
    for(const [a,b] of [[0,1],[1,2],[2,3],[3,0]]) frameLine(a,b);
    const label=folderPoint(frame.u+18,frame.v+25,-48),s=project(label.x,label.y,label.z);
    if(s.visible){
      const size=21*s.s;
      ctx.globalAlpha=Math.max(.35,strength);ctx.font='700 '+size+'px "Segoe UI",sans-serif';
      ctx.textAlign='left';ctx.textBaseline='middle';ctx.fillStyle=color;
      ctx.strokeStyle='#07071a';ctx.lineWidth=size*.10;ctx.lineJoin='round';
      ctx.strokeText('📁 '+frame.name,s.sx,s.sy);
      ctx.fillText('📁 '+frame.name,s.sx,s.sy);
    }
    ctx.restore();
  }
}

function drawFloor(){
  const step=Math.max(85,radius/7), bound=step*9;
  ctx.save();
  const haze=ctx.createRadialGradient(W/2,H*.6,0,W/2,H*.6,W*.56);
  haze.addColorStop(0,'#172653');haze.addColorStop(1,'#07071a');
  ctx.fillStyle=haze;ctx.fillRect(0,0,W,H);
  ctx.lineWidth=1;
  ctx.globalAlpha=.27*Math.min(1,Math.abs(rotatePoint(0,1,0)[2])*4);
  const grid=ctx.createRadialGradient(W/2+cam.px,H/2+cam.py,0,W/2+cam.px,H/2+cam.py,Math.max(1,bound*cam.zoom));
  grid.addColorStop(0,'#5f83c2');grid.addColorStop(1,'#39599d00');
  ctx.strokeStyle=grid;ctx.beginPath();
  for(let i=-9;i<=9;i++){
    for(const alongX of [true,false]){
      const line=clipWorldSegment(alongX?{x:-bound,y:floorY,z:i*step}:{x:i*step,y:floorY,z:-bound},
        alongX?{x:bound,y:floorY,z:i*step}:{x:i*step,y:floorY,z:bound});
      if(!line) continue;
      const [a,b]=line.map(q=>project(q.x,q.y,q.z));
      ctx.moveTo(a.sx,a.sy);ctx.lineTo(b.sx,b.sy);
    }
  }
  ctx.stroke();
  ctx.restore();
}

function loop(ts) {
  const dt=Math.min((ts-last)/1000,0.05); last=ts;
  const spd=Number(document.getElementById('speed').value)/20;
  if (autoRot) cam.rotation=multiplyRotation(cam.rotation,axisRotation(0,1,0,-dt*.24));

  ctx.fillStyle='#07071a'; ctx.fillRect(0,0,W,H);

  if (NODES.length) {
    const sorted=sceneNodes().map(n=>({n,p:project(n.x,n.y,n.z)})).sort((a,b)=>b.p.depth-a.p.depth);
    drawFloor();
    drawFolderFrames();
    updateBoxes(sorted);
    ambientTimer+=dt*spd;
    const walking=Boolean(selected?.flow?.length);
    if((currentTab!=='actions'||selected) && !particles.length && !walkPaused && (walking || playingAll() || ambientTimer>=2.4)){
      ambientTimer=0;
      spawnAmbient();
    }
    for(const pt of particles){
      if(walkPaused) continue;
      pt.t+=pt.speed*spd*dt*60;
      if(pt.t<1) continue;
      if(walking){
        pt.done=true;
        if(!walkPaused && pulseIndex===walkLength()){
          walkPaused=true;
          walkPause.textContent='Done';
          walkPause.disabled=true;
          document.getElementById('result').textContent+=' · Complete';
        }
        continue;
      }
      const reply=currentTab==='actions' && pt.call.returnType && !pt.returning;
      if(!reply && !playingAll()){pt.done=true;continue;}
      pt.t-=1;
      if(currentTab==='relationships' || !pt.call.returnType) continue;
      pt.returning=Boolean(reply);
      [pt.from,pt.to]=[pt.to,pt.from];
      const style=EDGE_STYLE[pt.call.type];
      pt.label=reply?pt.call.returnType+countSuffix(pt.call):travelLabel(pt.call,style.label);
      pt.color=reply?'#65efb0':focused!==null?directionColor(pt.call):'#acd7ff';
      pt.shape=reply?'square':style.shape;
    }
    particles=particles.filter(pt=>!pt.done);
    const shown=currentTab==='actions' && focused!==null
      ?particles.filter(pt=>pt.from===focused||pt.to===focused):particles;
    labelAreas.length=0;
    const items=sorted.map(({n,p})=>({kind:'node',node:{id:n.id,p,...boxes.find(b=>b.id===n.id)},depth:p.depth}));
    const seenEdges=new Set();
    for(const edge of referencesFor(selected)){
      const key=connectionKey(edge);
      if(seenEdges.has(key))continue;
      seenEdges.add(key);
      const route=routeFor(edge);
      // Sort each part of a long connection by its own depth so cards can
      // cover the part behind them while the raised part stays in front.
      const last=route.points.length-1,parts=Math.min(24,last);
      for(let i=0;i<parts;i++){
        const first=Math.floor(i*last/parts),end=Math.floor((i+1)*last/parts);
        items.push({kind:'edge',edge,portion:{first,last:end},depth:route.depthAt((first+end)/(2*last))});
      }
    }
    for(const pt of shown){
      const route=pt.returning?routeFor(pt.call).reverse:routeFor(pt);
      items.push({kind:'packet',packet:pt,depth:route.depthAt(pt.t)});
    }
    // Painter order now follows the camera depth for every scene object.
    // Cards occlude rear links/data while foreground links remain visible.
    items.sort((a,b)=>b.depth-a.depth);
    for(const item of items){
      if(item.kind==='node') drawNode(item.node);
      else if(item.kind==='edge') drawEdge(item.edge,!playingAll(),item.portion);
      else drawParticle(item.packet);
    }
  }

  requestAnimationFrame(loop);
}

if(editor){
  document.body.classList.add('editor');
  document.getElementById('browserLoading').style.display='none';
  for(const id of ['editorLoading','extensionActions','openSource']) document.getElementById(id).hidden=false;
  addEventListener('message',({data})=>{
    const loading=document.getElementById('loading');
    const status=document.getElementById('editorStatus');
    const retry=document.getElementById('retry');
    if(data.type==='graph'){
      const key=JSON.stringify([data.navigation?.path||'',Boolean(data.graph.meta?.overview),data.graph.meta?.overview?.page||0]);
      const refresh=NODES.length>0 && key===scopeViewKey;
      scopeViewKey=key;
      syncScopeNavigation(data.graph,data.navigation);
      loadGraph(data.graph,refresh);
      document.querySelector('#extensionActions button').textContent='Rescan';
    }else if(data.type==='scanning'||data.type==='error'){
      if(NODES.length){
        document.querySelector('#extensionActions button').textContent=data.type==='error'?'Retry':'Scanning…';
        return;
      }
      loading.style.display='flex';
      retry.hidden=data.type!=='error';
      status.textContent=data.type==='error'?data.message:'Scanning project…';
    }
  });
  editor.postMessage({type:'ready'});
}
initRelationshipMenu();
if(W<950) togglePanels();
setTab('relationships');
requestAnimationFrame(loop);
