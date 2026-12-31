'use strict';
const $ = id => document.getElementById(id);
const icons = {
  folder:'M3 19V5h7l2 3h9v3H6l-3 8h16l3-8',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  film:'M3 4h18v16H3zM7 4v16m10-16v16M3 9h4m-4 6h4m10-6h4m-4 6h4',
  back:'M6 5v14M19 5 9 12l10 7z',next:'M18 5v14M5 5l10 7-10 7z',
  play:'M6 4v16l13-8z',pause:'M6 5h4v14H6zm8 0h4v14h-4z',
  wave:'M2 10v4m4-7v10m4-14v18m4-15v12m4-10v8m4-6v4',
  plus:'M10 6v8m-4-4h8m2 6 5 5M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0',
  minus:'M6 10h8m2 6 5 5M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0',
  fit:'M3 9V4h5m8 0h5v5m0 6v5h-5m-8 0H3v-5M6 12h12',
  scan:'M3 8V4h4m10 0h4v4M3 16v4h4m10 0h4v-4M6 12h12m-9-3v6m6-6v6',
  sound:'M3 9h4l5-5v16l-5-5H3zM16 8q4 4 0 8m3-11q6 7 0 14',
  mute:'M3 9h4l5-5v16l-5-5H3zM16 9l6 6m0-6-6 6',
  cross:'M6 6l12 12M6 18 18 6',check:'m4 12 5 5L20 6',
  mic:'M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10a7 7 0 0 0 14 0M12 17v4m-4 0h8',
  swap:'M4 8h15l-4-4m5 12H5l4 4',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3v.2',
  list:'M4 6h16M4 12h9m-9 6h7m3-1 2 2 5-6'
};
function icon(name) {
  return '<svg width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="'+
    (['play','pause'].includes(name)?'currentColor':'none')+'" aria-hidden="true"><path d="'+icons[name]+'"/></svg>';
}
document.querySelectorAll('[data-icon]').forEach(x=>x.innerHTML=icon(x.dataset.icon));
const video=$('player'), canvas=$('wave'), audio=$('audition'), modal=$('modal');
let voiceAllowed=false;
let project=null, busy=false, draft=null, picking='open', tab='file', stop=null, drag=null;
let view=0, span=1, min=0, max=1, a=0, b=1, fallback=false;
const clamp=(x,l,r)=>Math.max(l, Math.min(x,r));
function clock(t){
  const c=Math.max(0,Math.round(t*100));
  return String(Math.floor(c/6000)).padStart(2,'0')+':'+((c%6000)/100).toFixed(2).padStart(5,'0');
}
function notice(message='', error=false){
  const output=project?$('notice'):$('introStatus');
  output.role=error?'alert':'status';
  output.textContent=message;
}
async function request(action, data={}){
  const file=data instanceof File;
  const headers={'X-Editor':document.querySelector('meta[name=editor-key]').content,
    'X-Project':project?.project||'', 'Content-Type':file?'application/octet-stream':'application/json'};
  if(file) headers['X-Name']=encodeURIComponent(data.name);
  const res=await fetch('/api/'+action,{method:'POST',body:file?data:JSON.stringify(data),headers});
  const json=await res.json();
  if(!res.ok) throw Error(json.error||'操作失败，请稍后再试。');
  return json;
}
async function run(label, action){
  if(busy) return;
  busy=true; document.body.classList.add('busy');
  document.querySelector('main').inert=true;
  notice(label);
  try { await action(); if($(project?'notice':'introStatus').textContent===label) notice(); }
  catch(error){
    const message=error.message==='Failed to fetch'?'连接中断，请检查本机编辑服务。':error.message;
    if(modal.open) $('scanInfo').textContent=message;
    notice(message,true);
  } finally {
    busy=false; document.body.classList.remove('busy');
    document.querySelector('main').inert=false;
  }
}
function popup(id,title){
  for(const part of ['manual','search','downloads']) $(part).hidden=part!==id;
  $('title').textContent=title; modal.showModal();
}
$('close').onclick=()=>modal.close();
$('help').onclick=()=>popup('manual','使用帮助');
$('demo').onclick=()=>{modal.close();openFile();};
function pick(kind){
  picking=kind; const p=$('picker'); p.value='';
  p.accept=kind==='open'?'video/*,audio/*,.mkv,.m4v,.aiff':'audio/*,.m4a,.aiff,.aac,.flac';
  p.click();
}
$('import').onclick=$('empty').onclick=()=>pick('open');
$('take').onclick=()=>pick('take');
$('bed').onclick=()=>pick('bed');
$('picker').onchange=e=>{if(e.target.files[0]) filePicked(e.target.files[0],picking);};
document.ondragover=e=>{e.preventDefault();};
document.ondrop=e=>{
  e.preventDefault();
  if(!busy&&!modal.open&&e.dataTransfer.files.length)filePicked(e.dataTransfer.files[0],'open');
};
for(const [id,kind] of [['empty','open'],['viewer','open'],['take','take'],['bed','bed']]){
  const target=$(id);
  const hover=on=>{target.classList.toggle('over',on);if(id==='viewer')$('dropHint').hidden=!on;};
  target.ondragover=e=>{e.preventDefault();hover(true);};
  target.ondragleave=e=>{if(!target.contains(e.relatedTarget))hover(false);};
  target.ondrop=e=>{
    e.preventDefault();e.stopPropagation();hover(false);
    const file=e.dataTransfer.files[0];
    if(file&&!busy&&!modal.open)filePicked(file,file.type.startsWith('video/')||/\.(mp4|mov|mkv|m4v|webm)$/i.test(file.name)?'open':kind);
  };
}
function filePicked(file,kind){
  if(kind==='open') return openFile(file);
  run('正在读取音频…',async()=>{
    const data=await request(kind,file);invalidate();
    project[kind]=data.name;files();
  });
}
function files(){
  $('takeName').textContent=project.take||'拖入替换录音';
  $('takeSub').textContent=project.take?'点击更换或拖入新录音':'WAV、MP3、M4A 等 · 最长 45 秒';
  $('bedName').textContent=project.bed||'导入与原片同步的背景轨';
}
function openFile(file){
  if((project?.edits.length||draft)&&!confirm('切换素材将清空当前修改。已保存好需要的成品吗？'))return;
  run('正在载入素材并绘制波形…',async()=>load(await request(file?'open':'demo',file||{})));
}
function showSupport(c){
  $('support').textContent='本机可用功能包括'+[c.qwen&&'原声改词（Qwen3-TTS）','录音替换',c.asr&&'中文定位',c.isolation&&'自动保留背景音'].filter(Boolean).join('、')+'。';
  if(!c.qwen)$('introHint').textContent='原声改词尚未就绪。可框选台词，导入录音替换。';
}
function load(data){
  halt();
  $('time').textContent=clock(0);$('lang').value='zh';$('speed').textContent='1.0×';
  video.playbackRate=1;
  project=data;const c=project.capabilities, m=data.meta;
  invalidate();$('intro').hidden=true;document.body.classList.remove('starting');
  document.querySelector('main').hidden=false;fallback=false;
  $('filename').textContent=data.name;
  $('example').hidden=!data.demo;
  $('spec').textContent=[m.video?m.width+' × '+m.height:'音频',m.video.toUpperCase(),m.channels===1?'MONO':'STEREO'].filter(Boolean).join('  ·  ');
  $('audioOnly').hidden=!!m.video;video.src=data.clip;video.load();
  min=Math.max(0,m.offset);max=m.duration;
  $('length').textContent='/ '+clock(max);
  showSupport(c);
  const tones=data.demo==='tones';
  $('autoMode').disabled=!c.isolation||tones;
  $('autoMode').hidden=tones;
  $('autoMode').textContent=c.isolation?'自动保留背景音':'自动保留背景音（未就绪）';
  $('mode').value=tones?'replace':'auto';
  $('scan').hidden=!c.asr;
  const voiceReady=c.qwen&&!data.demo;
  $('tabText').disabled=!voiceReady;
  $('voiceUnavailable').hidden=voiceReady;
  $('voiceUnavailable').textContent=data.demo?'这是提示音练习。导入有对白的原片后即可使用原声改词。':
    '本机原声改词引擎未就绪。可以导入自己的录音进行替换。';
  voiceAllowed=false;
  $('strictRange').checked=false;
  $('advanced').open=$('manualRef').open=false;
  $('text').value=$('original').value=$('target').value=$('aliases').value='';
  $('rows').replaceChildren();
  $('gain').value=0;
  files();showTab(voiceReady?'text':'file');setMode();setGain();edits(data.edits);
  view=min;span=max-min;
  select(data.demo?2.78:min,data.demo?5.22:Math.min(max,min+3));
  if(data.demo)notice('点击「生成对比试听」，听中间一段提示音的变化。');
}
video.onerror=()=>{
  stop=null;
  if(!project)return;
  if(fallback){notice('浏览器不支持预览音频，请尝试 WAV 或 MP4。',true);return;}
  fallback=true; $('audioOnly').hidden=false;
  video.src=project.audio;video.load();
  notice('浏览器无法直接播放原片，已切到音轨预览。导出仍沿用原画面。');
};
// Native playback begins at the first stream. WAV fallback begins at the audio stream.
const origin=()=>fallback?project.meta.offset:Math.min(0,project.meta.offset);
const playbackTime=()=>project?video.currentTime+origin():0;
video.onended=()=>{stop=null;};
function seek(t){
  if(!project)return;
  video.currentTime=Math.max(0,clamp(t,min,max)-origin());
  draw();
}
function halt(){audio.pause();video.pause();stop=null;}
function audition(url){
  if(!audio.paused&&audio.getAttribute('src')===url){halt();return;}
  halt();audio.src=url;audio.play().catch(()=>notice('试听失败，请重试。',true));
}
function play(region){
  if(!project||busy)return;
  if(!video.paused&&!region){halt();return;}
  halt();
  if(region){seek(a);stop=b;}
  else if(playbackTime()>=max-.01)seek(min);
  video.play().catch(()=>notice('浏览器未能开始播放，请检查素材。',true));
}
function tick(){
  if(!project)return;
  if(stop!==null&&playbackTime()>=stop){video.pause();seek(stop);stop=null;}
  $('time').textContent=clock(playbackTime());draw();
  if(!video.paused)requestAnimationFrame(tick);
}
video.onplay=()=>{$('play').innerHTML=icon('pause');tick();};
video.onpause=()=>{$('play').innerHTML=icon('play');};
video.onseeked=()=>{if(video.paused)tick();};
$('play').onclick=video.onclick=()=>play(false);
$('rewind').onclick=()=>seek(playbackTime()-1);
$('forward').onclick=()=>seek(playbackTime()+1);
$('listen').onclick=()=>stop!==null?halt():play(true);
$('speed').onclick=()=>{
  const rates=[1,1.25,1.5,.5,.75];video.playbackRate=rates[(rates.indexOf(video.playbackRate)+1)%rates.length];
  $('speed').textContent=video.playbackRate+'×';
};
$('volume').onclick=()=>{video.muted=!video.muted;$('volume').innerHTML=icon(video.muted?'mute':'sound');};
function invalidate(){
  draft=null;$('comparison').hidden=true;audio.pause();notice();
}
function select(left,right){
  a=clamp(left,min,max-.1);b=clamp(right,a+.1,max);
  $('original').value='';$('manualRef').open=false;
  $('rangeLabel').textContent=clock(a)+' – '+clock(b);
  if(project)settingsSummary();
  $('start').value=a.toFixed(3);$('end').value=b.toFixed(3);
  $('duration').textContent=(b-a).toFixed(2)+' s';
  invalidate(); draw();
}
function setEdge(start,t){
  if(!project||!Number.isFinite(t))return;
  const length=b-a;
  if(start){
    t=clamp(t,min,max-.1);select(t,t>b-.1?t+length:b);
  }else{
    t=clamp(t,min+.1,max);select(t<a+.1?t-length:a,t);
  }
  if(t<view||t>view+span) zoom(span,t);
}
for(const id of ['start','end']){
  $(id).onchange=()=>setEdge(id==='start',Number($(id).value));
}
$('markIn').onclick=()=>setEdge(true,playbackTime());
$('markOut').onclick=()=>setEdge(false,playbackTime());
function zoom(newSpan,center){
  span=clamp(newSpan,Math.min(.6,max-min),max-min);
  view=clamp(center-span/2,min,max-span);draw();
}
$('minus').onclick=()=>zoom(span*2,(a+b)/2);
$('plus').onclick=()=>zoom(span*.5,(a+b)/2);
$('fit').onclick=()=>zoom(max-min,min);
function draw(){
  if(!project||span<=0)return;
  const w=canvas.clientWidth,h=canvas.clientHeight,r=devicePixelRatio||1;
  if(!w||!h)return;
  if(canvas.width!==Math.round(w*r)||canvas.height!==Math.round(h*r)){
    canvas.width=Math.round(w*r);canvas.height=Math.round(h*r);
  }
  const ctx=canvas.getContext('2d'),x=t=>(t-view)*w/span;
  ctx.setTransform(r,0,0,r,0,0);ctx.clearRect(0,0,w,h);
  const left=x(a),right=x(b), top=23, mid=(top+h)*.5;
  ctx.fillStyle='#121419';ctx.fillRect(0,top,w,h-top);
  const tick=[.05,.1,.2,.5,1,2,5,10,15,30,60,120,300,600,1200,3600].find(s=>s*w/span>=63)||7200;
  ctx.font='10px Menlo,monospace';ctx.fillStyle='#9699a9';
  for(let i=Math.ceil(view/tick);i*tick<=view+span;i++){
    const p=x(i*tick);
    ctx.fillStyle='#9194a5';
    if(p<w-20)ctx.fillText(clock(i*tick).slice(0,tick<1?undefined:-3),Math.max(0,p-16),12);
    ctx.fillStyle='#272832';ctx.fillRect(p,top,1,h-top);
  }
  ctx.fillStyle='#303d2b';ctx.fillRect(left,top,right-left,h-top);
  const data=project.peaks, windowSize=Math.ceil(project.meta.frames/data.length);
  const index=p=>Math.floor((view+p*span/w-project.meta.offset)*44100/windowSize);
  for(let p=1;p<w;p+=3){
    let peak=0;const lo=Math.max(index(p-1),0),hi=Math.min(data.length,Math.max(index(p+2),lo+1));
    for(let j=lo;j<hi;j++)peak=Math.max(peak,data[j]);
    const amp=Math.max(1,peak*(h-top-9)/2);
    ctx.fillStyle=(p>=left&&p<=right)?'#bcf173':'#8583aa';
    ctx.fillRect(p,mid-amp,1.9,2*amp);
  }
  ctx.fillStyle='#c0f674';
  for(const [pos,sign] of [[left,1],[right,-1]]){
    ctx.fillRect(pos,top,2*sign,h-top);ctx.fillRect(pos,top,8*sign,16);
    ctx.fillStyle='#344326';ctx.fillRect(pos+sign*3.5,top+4,sign*1.2,8);ctx.fillStyle='#c0f674';
  }
  for(const edit of project.edits)ctx.fillRect(x(edit.start),h-3,x(edit.end)-x(edit.start),3);
  const p=x(playbackTime());
  ctx.fillStyle='#fff';ctx.fillRect(p,top-4,1.25,h);
  ctx.beginPath();ctx.moveTo(p-4,top-4);ctx.lineTo(p+5,top-4);ctx.lineTo(p+.5,top+3);ctx.fill();
}
new ResizeObserver(draw).observe(canvas);
function at(e){return clamp((e.clientX-canvas.getBoundingClientRect().left)/canvas.clientWidth,0,1)*span+view;}
canvas.onpointerdown=e=>{
  if(!project)return;
  halt();canvas.setPointerCapture(e.pointerId);
  const t=at(e),edge=10*span/canvas.clientWidth;
  const nearest=Math.abs(t-a)<Math.abs(t-b)?'a':'b';
  const side=Math.min(Math.abs(t-a),Math.abs(t-b))<edge?nearest:'new';
  drag={t,side,moved:false};
};
canvas.onpointermove=e=>{
  if(!drag)return;
  const t=at(e);
  if(!drag.moved&&Math.abs(t-drag.t)<span*2/canvas.clientWidth)return;
  drag.moved=true;
  if(drag.side==='new')select(Math.min(drag.t,t),Math.max(drag.t,t));
  else if(drag.side==='a')select(Math.min(t,b-.1),b);
  else select(a,Math.max(t,a+.1));
};
canvas.onpointercancel=()=>{drag=null;};
canvas.onpointerup=e=>{if(drag)seek(drag.moved?a:at(e));drag=null;};
canvas.onwheel=e=>{if(span<max-min){e.preventDefault();zoom(span,view+span/2+(e.deltaX||e.deltaY)*span/900);}};
document.onkeydown=e=>{
  if(!project||busy||modal.open||e.target.matches('input,textarea,select')||e.altKey||e.ctrlKey||e.metaKey)return;
  const hotkeys={Space:()=>play(false),KeyI:()=>$('markIn').click(),KeyO:()=>$('markOut').click(),
    ArrowLeft:()=>seek(playbackTime()-.04),ArrowRight:()=>seek(playbackTime()+.04)};
  if(hotkeys[e.code]){e.preventDefault();hotkeys[e.code]();}
};
const cloning=()=>tab==='text';
function settingsSummary(){
  const gain=Number($('gain').value);
  const level=gain?'增益 '+(gain>0?'+':'')+gain.toFixed(1)+' dB':'自动匹配音量';
  const language=$('lang').selectedOptions[0].textContent;
  $('settingBrief').textContent=(tab==='text'?language+' · ':'')+level;
  $('permission').hidden=!cloning()||voiceAllowed;
  $('draftText').textContent=cloning()?(voiceAllowed?'用原声生成试听':'确认授权并试听'):'生成对比试听';
  const manual=$('manualRef').open&&$('original').value.trim();
  $('ttsInfo').textContent=manual?'按校正后的原台词提取选区音色。':
    $('strictRange').checked?'只参考选区音色，替换范围不变。':'自动匹配选区人声，短词会参考前后连贯的说话声。';
}
function showTab(kind){
  if(kind==='text'&&$('tabText').disabled)return;
  tab=kind;invalidate();
  $('fromFile').hidden=kind!=='file';$('fromText').hidden=kind==='file';
  $('speechSettings').hidden=kind==='file';
  $('tabFile').classList.toggle('selected',kind==='file');
  $('tabText').classList.toggle('selected',kind!=='file');
  settingsSummary();
}
$('tabFile').onclick=()=>showTab('file');
$('tabText').onclick=()=>showTab('text');
$('text').oninput=invalidate;
for(const id of ['original','lang','strictRange']) $(id).oninput=()=>{invalidate();settingsSummary();};
$('manualRef').ontoggle=()=>{
  if(!$('manualRef').open&&$('original').value){$('original').value='';invalidate();}
  settingsSummary();
};
function setMode(){
  invalidate();const mode=$('mode').value;
  const unavailable=mode==='auto'&&$('autoMode').disabled;
  $('draft').disabled=$('ref').disabled=unavailable;
  $('modeInfo').classList.toggle('caution',unavailable||mode==='replace'&&!project.demo);
  $('bed').hidden=mode!=='bed';settingsSummary();
  $('modeInfo').textContent={
    auto:unavailable?'分离模型未就绪。请重启安装程序或手动改选其他方式。':
      '尽量保留音乐和环境音，试听时留意残音和音效变化。',
    replace:project.demo?'提示音练习不使用人声分离。':'选区内所有原声都会被覆盖，包括音乐和音效。',
    bed:'使用整条纯背景音，与原音轨从第一帧对齐。'
  }[mode];
}
function setGain(){
  invalidate();settingsSummary();const gain=Number($('gain').value);
  $('gain').style.setProperty('--pct',((gain+12)/24*100)+'%');
  $('resetGain').textContent=(gain>0?'+':'')+gain.toFixed(1)+' dB';
}
$('gain').oninput=setGain;
$('resetGain').onclick=()=>{$('gain').value=0;setGain();};
$('mode').onchange=setMode;
const params=()=>({start:a,end:b,gain:Number($('gain').value),mode:$('mode').value,
  engine:cloning()?'qwen':'file', lang:$('lang').value, text:$('text').value,
  original:$('manualRef').open?$('original').value:'',context:!$('strictRange').checked,
  consent:cloning()&&voiceAllowed});
$('ref').onclick=()=>run('正在提取选区内的声音…',async()=>{
  const data=await request('reference',params());
  const link=document.createElement('a');link.href=data.url;link.download='reference.wav';link.click();notice(data.note);
});
$('draft').onclick=()=>{
  halt();invalidate();
  if(tab==='text'&&!$('text').value.trim()){
    notice('请先填入选区要说的新词或新台词。',true);$('text').focus();return;
  }
  if($('mode').value==='bed'&&!project.bed){
    notice('请导入同步背景轨，或更换背景处理方式。',true);$('bed').focus();return;
  }
  // Only an explicit click on the labelled consent button grants this clip permission.
  if(cloning()&&!voiceAllowed){voiceAllowed=true;settingsSummary();}
  const processing=$('mode').value==='auto'?'正在分离原对白并准备试听，首次运行可能需要几分钟…':
    cloning()?'正在用选区的声音合成新台词，首次运行可能需要几分钟…':'正在准备对比试听…';
  run(processing,async()=>{
    const data=await request('draft',params());
    draft=data.draft;$('comparison').hidden=false;
    const ref=data.voice;
    const source=ref?.source?(ref.source==='audio'?'仅参考原声音色':'已参考原声')+' '+ref.seconds+' 秒。':'';
    $('note').textContent=source+data.note;
    $('comparison').scrollIntoView({block:'nearest',behavior:'smooth'});
  });
};
$('before').onclick=()=>audition(draft.before);
$('after').onclick=()=>audition(draft.after);
$('keep').onclick=()=>run('正在添加…',async()=>{
  const data=await request('keep',{id:draft.id});invalidate();edits(data.edits);
  notice('已添加到修改列表。可继续选取下一处，或直接导出。');
});
function button(label, action, style='', symbol){
  const el=document.createElement('button');
  el.type='button';el.className=style;el.onclick=action;
  if(symbol){el.innerHTML=icon(symbol);el.title=label;el.setAttribute('aria-label',label);}
  else el.textContent=label;
  return el;
}
function elem(parent,tag,text,cls=''){
  const el=document.createElement(tag);el.className=cls;el.textContent=text;parent.append(el);return el;
}
function edits(items){
  project.edits=items;$('count').textContent=items.length;
  $('export').disabled=!items.length;$('amount').textContent=items.length?'('+items.length+')':'';
  const list=$('list');list.replaceChildren();
  if(!items.length) list.innerHTML='<div class="empty"><i>'+icon('list')+'</i>确认试听后，修改会出现在这里</div>';
  for(const item of items){
    const el=elem(list,'div','','row edit');
    el.append(button('试听改配',()=>audition(item.after),'square','play'));
    const label=elem(el,'div','');elem(label,'b',item.label,'el');elem(label,'small',clock(item.start)+' – '+clock(item.end));
    el.append(button('定位',()=>{select(item.start,item.end);zoom(Math.max(4,2*(b-a)),(a+b)/2);seek(a);},'bare square','scan'));
    el.append(button('移除',()=>run('正在移除…',async()=>{
      halt();edits((await request('remove',{id:item.id})).edits);
    }),'bare square','cross'));
  }
  draw();
}
// Destination tokens only refer to a folder picked in the local system panel.
// Original browser downloads remain available when no folder is selected.
let exported=null, locationBusy=false, browserOnly=false;
const usingFolder=()=>Boolean(exported?.folder?.token)&&!browserOnly;
function saveMessage(message='',error=false){
  $('saveResult').textContent=message;
  $('saveResult').classList.toggle('bad',error);
}
function exportName(){
  return $('exportName').value.normalize('NFC').trim()
    .replace(/(?:\.(?:mp4|mov|m4v|mkv|wav|mp3|flac|aiff?|aac|m4a|ogg|webm))+$/i,'').trim();
}
function validName(name){
  if(!name||/^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:LPT|COM)[0-9¹²³]) *(?:\.|$)/i.test(name)||/^\.|\.$|[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/.test(name)){
    saveMessage('请输入有效的 Windows 文件名，不要输入路径或保留名称。',true);
    $('exportName').focus();return false;
  }
  if(new TextEncoder().encode(name).length>210){
    saveMessage('文件名太长，请缩短后再保存。',true);
    $('exportName').focus();return false;
  }
  return true;
}
function updateDownloads(){
  const name=exportName();
  for(const [id,kind,ext] of [['saveVideo','video',exported.videoExt],['saveWav','wav','.wav']]){
    const el=$(id);
    el.hidden=!exported[kind];
    if(el.hidden){el.removeAttribute('href');continue;}
    if(usingFolder()){
      el.href='#';el.removeAttribute('download');
    }else{
      el.download=name+ext;
      el.href=exported[kind]+'?name='+encodeURIComponent(name);
    }
  }
}
function showDestination(){
  const chosen=usingFolder(), video=Boolean(exported.video);
  $('chooseFolder').hidden=!exported.folder?.available;
  $('chooseFolder').textContent=chosen?'更换文件夹':'选择文件夹';
  $('useDownloads').hidden=!chosen;
  const path=chosen?exported.folder.path:'浏览器默认下载位置';
  $('exportPath').textContent=path;$('exportPath').title=path;
  $('saveBoth').hidden=!chosen||!video;
  $('saveVideo').classList.toggle('primary',!chosen);
  $('saveWav').classList.toggle('primary',!video);
  $('saveVideo').textContent=chosen?'只存视频':'保存视频';
  $('saveWav').textContent=chosen&&video?'只存 WAV 音轨':'保存 WAV 音轨';
  $('exportNote').textContent=chosen?'遇到同名文件会自动编号，已有文件会保留。':
    (exported.folder?.available&&video?'选择文件夹后可一次保存视频和 WAV 音轨。':'文件会按浏览器的下载设置保存。');
  updateDownloads();
}
async function destinationTask(hint,action){
  if(locationBusy)return;
  locationBusy=true;
  $('close').disabled=true;
  $('downloads').inert=true;
  $('downloads').setAttribute('aria-busy','true');
  saveMessage(hint);
  try{await action();}
  catch(e){saveMessage(e.message==='Failed to fetch'?'连接已断开，请检查本机编辑器。':e.message,true);}
  finally{
    $('downloads').inert=false;
    $('downloads').removeAttribute('aria-busy');
    $('close').disabled=false;locationBusy=false;
  }
}
modal.addEventListener('cancel',e=>{if(locationBusy)e.preventDefault();});
$('chooseFolder').onclick=()=>destinationTask('请在系统窗口中选择保存位置…',async()=>{
  const folder=await request('choose-folder');
  if(folder.cancelled){saveMessage('已取消选择，保存位置未变。');return;}
  exported.folder=folder;browserOnly=false;
  showDestination();saveMessage();
});
$('useDownloads').onclick=()=>{browserOnly=true;showDestination();saveMessage();};
$('exportName').oninput=()=>{saveMessage();updateDownloads();};
function writeExport(e,kind){
  const name=exportName();
  if(locationBusy||!validName(name)){e.preventDefault();return;}
  if(!usingFolder()){updateDownloads();return;}
  e.preventDefault();
  destinationTask('正在保存到所选文件夹…',async()=>{
    const saved=await request('save',{kind,name,folder:exported.folder.token,export:exported.export});
    saveMessage('已保存 '+saved.names.join('、'));
  });
}
$('saveVideo').onclick=e=>writeExport(e,'video');
$('saveWav').onclick=e=>writeExport(e,'wav');
$('saveBoth').onclick=e=>writeExport(e,'both');
$('export').onclick=()=>run('正在合并已确认的修改…',async()=>{
  if(draft&&!confirm('当前试听尚未确认。只导出列表内的修改吗？'))return;
  const data=await request('export');
  const previous=exported?.project===project.project?exportName():'';
  exported={...data,project:project.project};
  $('report').textContent='已合并 '+project.edits.length+' 处修改，请在换片或退出前保存。';
  $('exportName').value=previous||data.name;
  $('extHint').textContent='自动添加 '+(data.video?data.videoExt+' / ':'')+'.wav';
  showDestination();saveMessage();popup('downloads','导出完成');
});
$('scan').onclick=()=>{
  if(!project)return;
  const ready=project.capabilities.asr;
  $('runScan').disabled=!ready;
  $('scanInfo').textContent=ready?'支持单个汉字、词语或人名。留空可浏览全部中文台词。':
    '未启用中文识别，请直接在时间轴上拖选台词。';
  popup('search','查找错读');
};
function applyHit(row,word){
  modal.close();
  const l=word?row.name_start:row.start, r=word?row.name_end:row.end;
  select(l,r);zoom(Math.max(5,(b-a)*2),(a+b)/2);seek(a);
  $('original').value='';
  $('text').value=word?$('target').value.trim():row.suggest||row.text;
  if(!$('tabText').disabled)showTab('text');
  play(true);
}
$('runScan').onclick=()=>run('正在识别中文台词…',async()=>{
  $('scanInfo').textContent='正在识别中文台词…';
  const target=$('target').value.trim(),aliases=$('aliases').value.split(/[，,、\s]+/).filter(Boolean);
  const results=$('rows'); results.replaceChildren();
  const data=await request('scan',{target,aliases});
  const hits=data.rows.filter(r=>!target||r.name_text);
  $('scanInfo').textContent=hits.length?'找到 '+hits.length+' 段，选择字词或整句即可回听。':'未找到匹配，试试留空查询或手动选区。';
  for(const row of hits){
    const el=elem(results,'div','',row.flag?'hit warn':'hit');
    elem(el,'small',clock(row.name_start ?? row.start)+(row.flag?' · 疑似错读':''));
    elem(el,'b',row.text);
    if(row.name_text)el.append(button('选「'+row.name_text+'」',()=>applyHit(row,true)));
    el.append(button('选整句',()=>applyHit(row,false)));
  }
});
for(const id of ['target','aliases'])$(id).oninput=()=>$('rows').replaceChildren();
run('正在准备本机编辑器…',async()=>{
  const saved=await request('status');
  if(saved.project)load(saved);
  else showSupport(saved.capabilities);
});
