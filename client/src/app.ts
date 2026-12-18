import './style.css'
import {Caller,stereoWav, type Endpoint, type Capture} from './audio'

type Trial={id:string,worker:string,setting:string,question:string,answer:string,gap:number|null,status:string,
  end:number,first:number|null,seconds:number,peaks:number[][],history:string}
type Summary={worker:string,label:string,attempts:number,valid:number,passed:number,early:number,inconclusive:number,stable_passed:number,
  speech_p50:number|null,valid_p50:number|null,valid_p95:number|null,model_p50:number|null,tts_p50:number|null}
type Dialogue={id:string,worker:string,seconds:number,turns:{question:string,answer:string,gap:number,start:number,end:number}[]}
type Section={title:string,description:string,rows:Summary[],trials:Trial[],dialogues?:Dialogue[]}
type Settings={paid:boolean,clips:Record<string,{text:string,end:number,history:string}>}
type Trace={event:string,state?:string,text?:string,kind?:string}
const el=<T extends HTMLElement=HTMLElement>(id:string)=>document.getElementById(id) as T
const select=(id:string)=>el<HTMLSelectElement>(id)
const button=(id:string)=>el<HTMLButtonElement>(id)
const fmt=(x:number|null)=>x==null?'–':Math.round(x).toLocaleString('en-US')
const ms=(x:number|null)=>x==null?'Unavailable':fmt(x)+' ms'
const agent=(id:string)=>id==='livekit'?'LiveKit':id==='pipecat'?'Pipecat':'Realtime'
const option=(name:string,id:string)=>new Option(name,id)
const set=(id:string,value:string)=>{el(id).textContent=value}

el('app').innerHTML=`
<header><div class="wrap top">
  <div class="wordmark"><svg width="35" height="35" viewBox="0 0 36 36" aria-hidden="true">
  <rect width="36" height="36" rx="11" fill="currentColor"/>
  <path d="M8 16v4m5-9v14m5-18v22m5-16v10m5-7v4" stroke="#c3f77d" stroke-width="2.8" stroke-linecap="round"/></svg>Half Second</div>
  <nav aria-label="View"><button id="review" aria-pressed="true">Results</button><button id="calls" aria-pressed="false" hidden>AI calls</button><button id="live" aria-pressed="false">Test a call</button></nav>
  <span id="mode" class="mode">Connecting</span>
</div></header>
<div class="wrap content">
  <section id="results">
    <div class="heading">
     <div><div class="eyebrow">LiveKit Agents &nbsp; / &nbsp; Pipecat</div><h1>Voice response time</h1></div>
     <label class="experiment">Experiment <select id="experiment"></select></label>
    </div>
    <p class="sub" id="description">Loading measurements…</p>
    <div id="observations" hidden>
      <div class="metrics">
        <div><span>Attempted turns</span><strong id="attempted"></strong></div>
        <div><span>Valid answers</span><strong id="valid"></strong></div>
        <div><span>Correct in under 500 ms</span><strong id="passed"></strong></div>
        <div><span>Early replies</span><strong id="early"></strong></div>
      </div>
      <div class="grid">
        <article class="card charts">
          <div class="cap"><h2>First answer word</h2><div class="legend"><i></i>Median <i></i>95th percentile</div></div>
          <div id="bars"></div>
          <div class="chart-note">Measured from the caller’s last sound. The bars include valid answers only. The pass rate includes every attempt.</div>
        </article>
        <article class="card listen" id="player">
          <div class="cap"><h2>Listen to a trial</h2><select aria-label="Saved trial" id="trial"></select></div>
          <div class="wave"><canvas id="waves" role="img" aria-label="Caller above, agent below. White lines mark caller end and reply onset. The dashed line marks 500 ms."></canvas><span id="gap"></span></div>
          <div class="wavekey"><span>Caller</span><span>Agent</span><span>500 ms goal</span></div>
          <audio id="sound" controls preload="metadata" aria-label="Conversation"></audio>
          <p id="history"></p><div class="quote"><b>Caller</b><span id="question"></span></div>
          <div class="quote"><b id="who"></b><span id="reply"></span></div>
          <small id="status"></small>
        </article>
      </div>
      <article class="card detail"><h2>Turn breakdown</h2>
        <span class="scroll-note">Scroll horizontally for timing →</span>
        <div class="table-scroll" role="region" aria-label="Results by setting" tabindex="0"><table><thead><tr><th>Setting</th><th>Valid</th><th>Under 500</th><th>Early</th><th>First audio</th><th>Valid p50</th><th>Valid p95</th><th>Model¹</th><th>Speech²</th></tr></thead>
        <tbody id="details"></tbody></table></div>
        <p id="sensitivity" hidden></p>
        <p>First audio is the median across timed replies. Valid p50 and p95 show the median and 95th percentile for valid replies.</p>
        <p>¹ Request to first exposed text token. &nbsp; ² First synthesis request to first audio chunk. Stage medians can overlap. A dash means unavailable.</p>
        <p>Valid answers contain the requested fact or clarification. An extra claim such as “daily” is flagged separately in the trial details. A negative gap means speech overlapped the caller.</p>
      </article>
    </div>
  </section>
  <section id="recordings" hidden>
    <div class="eyebrow">Local SIP &nbsp; / &nbsp; 8 kHz telephone audio</div>
    <h1>AI-to-AI calls</h1>
    <p class="sub">An AI caller tries to find an appointment that fits the office hours. It hears the agent’s voice and decides what to ask next. Both voices are synthetic. Each recording is one continuous call.</p>
    <div class="grid" id="dialogs"></div>
    <p class="sub">Select any turn to jump to it. The gap runs from the last sound of the question to the first sound of the reply. The caller’s own thinking time is separate. These conversations stay outside the scored trials.</p>
  </section>
  <section id="test" hidden>
    <div class="eyebrow">Fictional appointment desk</div><h1>Test a call</h1>
    <p class="sub">Ask when the office opens, try a correction, or replay the same question on both agents.</p>
    <div class="grid lab">
      <article class="card">
        <h2>Call settings</h2>
        <fieldset id="config">
          <label>Agent<select id="worker"><option value="livekit">LiveKit Agents</option><option value="pipecat">Pipecat</option><option value="livekit_realtime">OpenAI Realtime via LiveKit</option></select></label>
          <label>Turn detection<select id="setting"></select></label>
          <label>Caller<select id="clip"></select></label>
        </fieldset>
        <p id="prompt"></p>
        <button class="primary" id="call" disabled>Start call</button>
        <p class="notice" id="policy"></p>
      </article>
      <article class="card monitor">
        <div class="cap"><h2 id="phase" aria-live="polite">Ready</h2><small id="elapsed">00.0 s</small></div>
        <div class="meters"><div>Caller<meter id="in" value="0" max="0.14"></meter></div><div>Agent<meter id="out" value="0" max="0.14"></meter></div></div>
        <p id="timing" aria-live="polite" hidden></p>
        <div id="chat" aria-live="polite">The transcript will appear here.</div>
        <div id="download" hidden><audio controls id="take" aria-label="Last recording"></audio><a id="save" download="call.wav">Download stereo WAV</a></div>
      </article>
    </div>
  </section>
  <footer>Half Second <span>Local voice lab &nbsp; · &nbsp; Synthetic test callers &nbsp; · &nbsp; No carrier calls</span></footer>
</div>`

const offline=document.getElementById('evidence')
const sounds:Record<string,string>=offline?JSON.parse(el('media').textContent||'{}'):{}
const sound=el<HTMLAudioElement>('sound')
const experiment=select('experiment'), trial=select('trial')
let current:Trial|undefined
let data:Section[]=[]
let settings:Settings
const views={review:'results',calls:'recordings',live:'test'}
function show(id:string){
  document.querySelectorAll('audio').forEach(a=>a.pause())
  for(const [tab,panel] of Object.entries(views)){
    button(tab).setAttribute('aria-pressed',String(id===tab))
    el(panel).hidden=tab!==id
  }
  if(id==='review')draw()
}
for(const tab of Object.keys(views))button(tab).onclick=()=>show(tab)

function dialogue(call:Dialogue){
  const card=document.createElement('article')
  card.className='card'
  card.innerHTML='<div class="cap"><h2></h2><small></small></div><audio controls preload="metadata"></audio>'
  const label=agent(call.worker)
  card.querySelector('h2')!.textContent=label
  card.querySelector('small')!.textContent=call.seconds+' s · '+call.turns.length+' turns'
  const audio=card.querySelector('audio')!
  audio.setAttribute('aria-label','AI caller and '+label)
  audio.src=offline?sounds[call.id]:'/audio/'+call.id+'.wav'
  audio.onplay=()=>document.querySelectorAll('#dialogs audio').forEach(a=>{
    if(a!==audio)(a as HTMLAudioElement).pause()
  })
  const turns=call.turns.map((turn,i)=>{
    const b=document.createElement('button')
    b.innerHTML='<small></small><span></span><strong></strong>'
    b.querySelector('small')!.textContent='Turn '+(i+1)+' · '+ms(turn.gap)+' gap'
    b.querySelector('span')!.textContent='Caller · '+turn.question
    b.querySelector('strong')!.textContent=label+' · '+turn.answer
    b.onclick=()=>{audio.currentTime=turn.start;void audio.play()}
    card.append(b)
    return b
  })
  audio.ontimeupdate=()=>turns.forEach((b,i)=>{
    const t=call.turns[i]
    b.classList.toggle('active',audio.currentTime>=t.start&&audio.currentTime<=t.end)
  })
  el('dialogs').append(card)
}

function draw(){
  const canvas=el<HTMLCanvasElement>('waves'),t=current
  if(!t||!canvas.clientWidth) return
  const ratio=devicePixelRatio||1,w=canvas.clientWidth,h=canvas.clientHeight
  canvas.width=w*ratio
  canvas.height=h*ratio
  const c=canvas.getContext('2d')!
  c.scale(ratio,ratio)
  if(t.first!=null){
    c.fillStyle='#ffffff11'
    c.fillRect(t.end*w,0,(t.first-t.end)*w,h)
  }
  t.peaks.forEach((series,ch)=>{
    c.fillStyle=ch?'#b4b1ff':'#c4f77b'
    const y=(ch?.74:.26)*h
    c.fillRect(0,y,w,.45)
    for(let i=0;i<series.length;i++){
      const size=series[i]*h*.39
      c.fillRect(i*w/series.length,y-size/2,Math.max(1,w/series.length-.4),size)
    }
  })
  for(const pos of [t.end,t.first]){
    if(pos==null)continue
    c.fillStyle='#ffffff80'
    c.fillRect(pos*w,0,1,h)
  }
  const goal=(t.end+.5/t.seconds)*w
  c.strokeStyle='#ffb17c'
  c.setLineDash([4,4])
  c.lineWidth=1.5
  c.beginPath()
  c.moveTo(goal,0)
  c.lineTo(goal,h)
  c.stroke()
  if(sound.currentTime>0){
    c.fillStyle='white'
    c.fillRect(sound.currentTime/t.seconds*w,0,2,h)
  }
}

function replay(){
  const section=data[+experiment.value]
  const t=current=section.trials[+trial.value]
  el('player').hidden=!t
  if(!t)return
  sound.src=offline?sounds[t.id]:'/audio/'+encodeURIComponent(t.id)+'.wav'
  set('gap',t.gap!=null&&t.gap<0?ms(-t.gap)+' early':ms(t.gap))
  set('question',t.question)
  set('history',t.history?'Previous offer · '+t.history:'')
  set('who',agent(t.worker))
  set('reply',t.answer||'No answer recorded.')
  set('status',t.id+'   /   '+t.status.replaceAll('_',' '))
  draw()
}
sound.ontimeupdate=draw
window.addEventListener('resize',draw)
trial.onchange=replay

function update(){
  const section=data[+experiment.value]
  set('description',section.description)
  const rows=section.rows
  const sum=(key:'attempts'|'passed'|'valid'|'early')=>rows.reduce((a,x)=>a+x[key],0)
  set('attempted',fmt(sum('attempts')))
  set('valid',fmt(sum('valid')))
  set('passed',fmt(sum('passed'))+' / '+sum('attempts'))
  set('early',fmt(sum('early')))
  const sensitive=rows.filter(r=>r.inconclusive)
  el('sensitivity').hidden=!sensitive.length
  set('sensitivity',sensitive.map(r=>
    r.label+' · '+r.inconclusive+' inconclusive at the 500 ms boundary. '+r.stable_passed+'/'+r.attempts+' clear the target across all tested thresholds.'
  ).join(' '))
  const count=Math.max(2,Math.ceil(Math.max(...rows.map(r=>r.valid_p95||0))/500))
  const width=(val:number|null)=>Math.min(100,(val||0)/5/count)+'%'
  const bars=el('bars')
  bars.replaceChildren()
  el('details').replaceChildren()
  for(const row of rows){
    const bar=document.createElement('div')
    bar.className='bar '+(row.worker==='pipecat'?'purple':'')
    bar.innerHTML=`<div class="cap"><b></b><span></span></div><div class="track"><div></div><i></i><em></em></div>`
    bar.querySelector('b')!.textContent=row.label
    bar.querySelector('span')!.textContent=ms(row.valid_p50)
    bar.querySelector<HTMLElement>('.track div')!.style.width=width(row.valid_p95)
    bar.querySelector('i')!.style.width=width(row.valid_p50)
    bar.querySelector('em')!.style.left=width(500)
    bars.append(bar)
    const tr=document.createElement('tr')
    for(const x of [row.label, row.valid+'/'+row.attempts, row.passed+'/'+row.attempts,fmt(row.early), ...[row.speech_p50,row.valid_p50,row.valid_p95,row.model_p50,row.tts_p50].map(v=>v==null?'–':ms(v))]){
      const td=document.createElement('td')
      td.textContent=x
      tr.append(td)
    }
    el('details').append(tr)
  }
  const axis=document.createElement('div')
  axis.className='axis'
  axis.innerHTML=`0 <span>500 ms goal</span><b></b>`
  axis.querySelector('span')!.style.left=width(500)
  axis.querySelector('b')!.textContent=ms(count*500)
  bars.append(axis)
  trial.replaceChildren(...section.trials.map((t,i)=>option([t.id,agent(t.worker),t.setting].filter(Boolean).join(' · '),String(i))))
  replay()
}

experiment.onchange=update
const worker=select('worker'), clip=select('clip'), setting=select('setting')
const rt=()=>worker.value==='livekit_realtime'
function choices(){
  const modes=rt()?['low','medium','high']:['A · Baseline','B1 · Prepare early at 0.60','B2 · Prepare early at 0.40','C1 · End at 0.50','C2 · End at 0.90']
  if(worker.value==='livekit')modes.push('E · Prepare speech early')
  if(!rt())modes.push('F · Draft office hours while listening','G · Draft and check for a pause','G5 · Pause check with priority processing','H · General draft with priority processing','H5 · General draft with short replies','N · Office hours control')
  setting.replaceChildren(...modes.map(m=>option(m,m.split(' ')[0])))
  if(rt())setting.value='medium'
}
function question(){
  const sample=settings.clips[clip.value]
  set('prompt',sample?[sample.history,'“'+sample.text+'”'].filter(Boolean).join(' '):'Use headphones. You can interrupt the answer or ask a follow-up.')
}
worker.onchange=choices
clip.onchange=question

async function post(url:string,params:object){
  const res=await fetch('/api/'+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params)})
  if(!res.ok)throw Error((await res.text()).slice(0,160))
  return res.json()
}

let caller:Caller|undefined, saved='', room=''
function chat(events:Trace[]){
  const turns=events.filter(e=>['final','answer','provider_error','error'].includes(e.event)&&!!(e.text||e.kind))
  const draft=events.at(-1)
  if(draft?.event==='interim'&&draft.text)turns.push(draft)
  if(!turns.length)return
  el('chat').replaceChildren(...turns.map(turn=>{
    const p=document.createElement('p'),label=document.createElement('b')
    label.textContent=turn.kind?'Error':turn.event==='answer'?'Agent':'Caller'
    p.append(label,turn.text||turn.kind||'')
    return p
  }))
}

async function measure({pcm,meta}:Capture){
  if(meta.rate!==48000||typeof meta.inputEnd!=='number'||!Array.isArray(meta.gaps)||meta.gaps.length)
    return 'Timing unavailable · check the recording'
  const agentTrack=new Int16Array(pcm.length/2)
  for(let i=0;i<agentTrack.length;i++)agentTrack[i]=pcm[2*i+1]
  const response=await fetch('/api/onset',{method:'POST',
    headers:{'Content-Type':'application/octet-stream','X-Session-Id':room},
    body:agentTrack.buffer,signal:AbortSignal.timeout(3000)})
  if(!response.ok)return 'Timing unavailable'
  const frame=await response.json()
  if(frame===null)return 'No agent speech detected'
  const gap=Math.round((frame-meta.inputEnd)/48)
  return 'First agent audio · '+ms(Math.abs(gap))+(gap<0?' early':' after caller')
}

async function start(){
  if(caller){
    caller.stop()
    button('call').disabled=true
    set('phase','Ending call')
    return
  }
  const mic=clip.value==='mic',sample=settings.clips[clip.value]
  const config=el<HTMLFieldSetElement>('config')
  let timer=0
  try{
    caller=new Caller((s,a,b)=>{
      set('elapsed',s.toFixed(1)+' s')
      el<HTMLMeterElement>('in').value=a
      el<HTMLMeterElement>('out').value=b
    },state=>set('phase',state))
    await caller.ctx.resume()
    set('phase','Preparing agent')
    set('chat','Waiting for speech…')
    el('download').hidden=true
    el('timing').hidden=true
    el<HTMLAudioElement>('take').pause()
    config.disabled=button('review').disabled=button('calls').disabled=true
    set('call','End call')
    const endpoint:Endpoint=await post('start',{worker:worker.value,condition:rt()?'D':setting.value,
      eagerness:rt()?setting.value:'medium',clip:clip.value})
    room=endpoint.room
    if(caller.cancelled)throw Error('Session cancelled')
    const poll=async()=>{
      const id=room
      try{
        const events=await post('session',{room:id,action:'poll'})
        if(room===id)chat(events)
      }catch{if(room===id)caller?.stop()}
    }
    timer=window.setInterval(poll,450)
    const take=await caller.run({endpoint,mic,clip:mic?undefined:clip.value,end:sample?.end,monitor:true})
    if(saved)URL.revokeObjectURL(saved)
    saved=URL.createObjectURL(stereoWav(take.pcm))
    el<HTMLAudioElement>('take').src=saved
    el<HTMLAnchorElement>('save').href=saved
    el('download').hidden=false
    if(!mic&&!caller.cancelled){
      button('call').disabled=true
      set('timing',await measure(take).catch(()=>'Timing unavailable'))
      el('timing').hidden=false
    }
    set('phase','Call complete')
  }catch(e){
    set('phase',e instanceof Error?e.message:'Could not start the call')
  }finally{
    clearInterval(timer)
    if(room){
      const id=room
      room=''
      try{chat(await post('session',{room:id,action:'stop'}))}catch{/* The server expires each session. */}
    }
    if(caller?.ctx.state!=='closed')await caller?.close()
    caller=undefined
    config.disabled=button('review').disabled=button('calls').disabled=button('call').disabled=false
    set('call','Start call')
    el<HTMLMeterElement>('in').value=el<HTMLMeterElement>('out').value=0
  }
}
button('call').onclick=start
window.addEventListener('pagehide',()=>{
  caller?.stop()
  if(room)navigator.sendBeacon('/api/session',new Blob([JSON.stringify({room,action:'stop'})],{type:'application/json'}))
})

async function boot(){
  const [env,report]=offline?[{paid:false,clips:{}},JSON.parse(offline.textContent||'[]')]:
    await Promise.all(['/api/status','/api/report'].map(async u=>(await fetch(u)).json()))
  settings=env
  data=report
  set('mode',settings.paid?'Live enabled':'Replay only')
  const calls=data.flatMap(section=>section.dialogues||[])
  button('calls').hidden=!calls.length
  calls.forEach(dialogue)
  if(offline){
    button('live').hidden=true
    document.querySelector('nav')!.hidden=!calls.length
  }
  if(calls.length&&location.hash==='#calls')show('calls')
  button('call').disabled=!settings.paid
  set('policy',settings.paid?'Calls use paid providers and send them audio or text. For recorded questions, the local server times the agent track in memory. Save your WAV before starting another call.':'Start the server with --paid and provider keys to enable calls. Saved trials need no keys.')
  clip.replaceChildren(...Object.entries(settings.clips).map(([k,v])=>option(k+' · '+v.text,k)),option('Use microphone','mic'))
  choices()
  question()
  if(!data.length){
    set('description','No trials exported yet. Run the benchmark and export the results to review them here.')
    experiment.disabled=true
    return
  }
  experiment.replaceChildren(...data.map((item,i)=>option(item.title,String(i))))
  el('observations').hidden=false
  update()
}
void boot().catch(()=>set('description','Results could not be loaded. Check the local server.'))
