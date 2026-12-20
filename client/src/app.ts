import './style.css'
import {Caller,stereoWav, type Endpoint, type Capture} from './audio'
import {callRoute} from './routes'

type Trial={id:string,worker:string,setting:string,question:string,answer:string,gap:number|null,status:string,
  end:number,first:number|null,seconds:number,peaks:number[][],history:string,source?:string,heard?:string}
type Summary={worker:string,label:string,attempts:number,valid:number,passed:number,early:number,inconclusive:number,stable_passed:number,
  speech_p50:number|null,valid_p50:number|null,valid_p95:number|null,model_p50:number|null,tts_p50:number|null,started?:number,
  speech_p95?:number|null,margin?:number,uncertain?:number,missing?:number}
type Dialogue={id:string,worker:string,seconds:number,turns:{question:string,answer:string,gap:number|null,start:number,end:number,rating?:string,reason?:string,heard?:string|null,segments?:number}[]}
type Section={title:string,description:string,rows:Summary[],trials:Trial[],dialogues?:Dialogue[],phase?:string}
type Settings={paid:boolean,cloud?:boolean,strategy?:string,pcm?:boolean,local?:boolean,local_model?:string,training_choice?:boolean,reference_mode?:boolean,grammar?:boolean,clips:Record<string,{text:string,end:number,history:string}>}
type Trace={event:string,state?:string,text?:string,kind?:string}
const el=<T extends HTMLElement=HTMLElement>(id:string)=>document.getElementById(id) as T
const select=(id:string)=>el<HTMLSelectElement>(id)
const button=(id:string)=>el<HTMLButtonElement>(id)
const fmt=(x:number|null)=>x==null?'–':Math.round(x).toLocaleString('en-US')
const ms=(x:number|null)=>x==null?'Unavailable':
  (x>499&&x<500?x.toLocaleString('en-US',{maximumFractionDigits:3}):fmt(x))+' ms'
const agent=(id:string)=>id==='livekit'?'LiveKit':id==='pipecat'?'Pipecat':'Realtime'
const option=(name:string,id:string)=>new Option(name,id)
const set=(id:string,value:string)=>{el(id).textContent=value}

el('app').innerHTML=`
<header><div class="wrap top">
  <div class="wordmark"><svg width="35" height="35" viewBox="0 0 36 36" aria-hidden="true">
  <rect width="36" height="36" rx="11" fill="currentColor"/>
  <path d="M8 16v4m5-9v14m5-18v22m5-16v10m5-7v4" stroke="#c3f77d" stroke-width="2.8" stroke-linecap="round"/></svg>Half Second</div>
  <nav aria-label="View"><button id="live" aria-pressed="false">Live demo</button><button id="benchmark" aria-pressed="false">Benchmark</button><button id="review" aria-pressed="true">Results</button><button id="calls" aria-pressed="false" hidden>Recordings</button></nav>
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
        <div><span id="attempt-label">Attempted turns</span><strong id="attempted"></strong></div>
        <div><span id="valid-label">Valid answers</span><strong id="valid"></strong></div>
        <div><span id="pass-label">Correct in under 500 ms</span><strong id="passed"></strong></div>
        <div><span>Early replies</span><strong id="early"></strong></div>
      </div>
      <div class="grid">
        <article class="card charts">
          <div class="cap"><h2>First reply audio</h2><div class="legend"><i></i>Median <i></i>95th percentile</div></div>
          <div id="bars"></div>
          <div class="chart-note" id="chart-note"></div>
        </article>
        <article class="card listen" id="player">
          <div class="cap"><h2>Listen to a trial</h2><select aria-label="Saved trial" id="trial"></select></div>
          <div class="wave"><canvas id="waves" role="img" aria-label="Caller above, agent below. White lines mark caller end and reply onset. The dashed line marks 500 ms."></canvas><span id="gap"></span></div>
          <div class="wavekey"><span>Caller</span><span>Agent</span><span>500 ms goal</span></div>
          <audio id="sound" controls preload="metadata" aria-label="Conversation"></audio>
          <p id="history"></p><div class="quote"><b>Caller</b><span id="question"></span></div>
          <div class="quote" id="asr" hidden><b>Heard</b><span id="heard"></span></div>
          <div class="quote"><b id="who"></b><span id="reply"></span></div>
          <small id="status"></small>
        </article>
      </div>
      <article class="card detail"><h2>Turn breakdown</h2>
        <span class="scroll-note">Scroll horizontally for timing →</span>
        <div class="table-scroll" role="region" aria-label="Results by setting" tabindex="0"><table><thead><tr id="columns"></tr></thead>
        <tbody id="details"></tbody></table></div>
        <p id="sensitivity" hidden></p>
        <p id="method"></p>
        <p id="stages">¹ Request to first exposed text token. &nbsp; ² First synthesis request to first audio chunk. Stage medians can overlap. A dash means unavailable.</p>
        <p id="criteria"></p>
      </article>
    </div>
  </section>
  <section id="recordings" hidden>
    <div class="heading">
      <div><div class="eyebrow" id="medium"></div><h1>Call recordings</h1></div>
      <label class="experiment">Conversation <select id="call-set"></select></label>
    </div>
    <div class="listen-controls">
      <p class="sub" id="scenario"></p>
      <label>Listen to
        <select id="voices">
          <option value="both">Both voices</option>
          <option value="agent">Agent only</option>
          <option value="caller">Caller only</option>
        </select>
      </label>
    </div>
    <div class="grid" id="dialogs"></div>
    <p class="sub">Select a turn to play from that point. Each recording is one continuous call with two synthetic voices. The gap runs from the last sound of the question to the first sound of the new reply. Use the audio to check interruptions and pronunciation.</p>
  </section>
  <section id="test" hidden>
    <div class="eyebrow" id="call-kind"></div><h1 id="call-title"></h1>
    <p class="sub" id="intro"></p>
    <div class="grid lab">
      <article class="card">
        <h2>Call settings</h2>
        <fieldset id="config">
          <label>Agent<select id="worker"><option value="livekit">LiveKit Agents</option><option value="pipecat">Pipecat</option><option value="livekit_realtime">OpenAI Realtime via LiveKit</option></select></label>
          <label id="turn-option"><span id="turn-label">Turn detection</span><select id="setting"></select></label>
          <label id="training-option" hidden>Language model
            <select id="training"><option value="">Original 2B</option><option value="conversation">Fine-tuned 2B · Experimental</option></select>
          </label>
          <label id="recording-option">Caller recording<select id="clip"></select></label>
          <label id="notes-option" hidden>Call context <span>(optional)</span>
            <textarea id="notes" rows="3" maxlength="600" placeholder="Try your own scenario, such as a bike shop with weekend repairs."></textarea>
          </label>
        </fieldset>
        <fieldset id="live-pause" hidden>
          <legend>Change eagerness during this call</legend>
          <div><button type="button" data-level="low">Low</button><button type="button" data-level="medium">Medium</button><button type="button" data-level="high">High</button><button type="button" data-level="adaptive" hidden>Adaptive</button></div>
          <p id="pause-status" role="status"></p>
        </fieldset>
        <p id="prompt"></p>
        <button class="primary" id="call" disabled>Start call</button>
        <p id="notice" role="alert" hidden></p>
        <p class="notice" id="policy"></p>
      </article>
      <article class="card monitor">
        <div class="cap"><h2 id="phase" aria-live="polite">Ready</h2><small id="elapsed">0:00</small></div>
        <div class="meters"><div>Caller<meter aria-label="Caller volume" id="in" value="0" max="0.14"></meter></div><div>Agent<meter aria-label="Agent volume" id="out" value="0" max="0.14"></meter></div></div>
        <p id="timing" aria-live="polite" hidden></p>
        <div id="chat" aria-label="Call transcript" role="log" tabindex="0">The transcript will appear here.</div>
        <div id="download" hidden><audio controls id="take" aria-label="Last recording"></audio><a id="save" download="call.wav">Download stereo WAV</a></div>
      </article>
    </div>
  </section>
  <footer>Half Second <span>Local voice lab &nbsp; · &nbsp; No carrier calls</span></footer>
</div>`

const offline=document.getElementById('evidence')
const sounds:Record<string,string>=offline?JSON.parse(el('media').textContent||'{}'):{}
const sound=el<HTMLAudioElement>('sound')
const experiment=select('experiment'), trial=select('trial')
let current:Trial|undefined
let data:Section[]=[]
let settings:Settings={paid:false,clips:{}}
const views={review:'results',calls:'recordings',live:'test',benchmark:'test'}
let mic=true
function show(id:string){
  document.querySelectorAll('audio').forEach(a=>a.pause())
  for(const [tab,panel] of Object.entries(views)){
    button(tab).setAttribute('aria-pressed',String(id===tab))
    el(panel).hidden=panel!==views[id as keyof typeof views]
  }
  if(id==='live'||id==='benchmark'){
    const changed=mic!==(id==='live')
    mic=id==='live'
    set('call-kind',settings.local?'On this Mac · '+(settings.local_model||'Voice agent'):mic?'Microphone · WebRTC':'Recorded input · Fictional appointment desk')
    set('call-title',mic?'Talk to the agent':'Run a benchmark')
    set('intro',mic?'Ask a question, interrupt or change your mind. Each new call starts with a blank conversation.':'Replay a fixed question with different turn settings. The short replies and time limits match the original study.')
    el('recording-option').hidden=mic
    el('notes-option').hidden=!mic
    if(changed){
      resetTake()
      set('phase','Ready')
      set('elapsed','0:00')
      set('chat','The transcript will appear here.')
      notice('')
    }
    choices()
    question()
  }
  if(id==='review')draw()
}
// The initial status selects a default tab and determines which modes exist.
// A click before it resolves could be overwritten while the user is typing.
for(const tab of Object.keys(views)){
  button(tab).disabled=true
  button(tab).onclick=()=>show(tab)
}

// Route only the saved, stereo review files. The live microphone graph is independent.
const voices=select('voices')
let playback:AudioContext|undefined
const reviewNodes=new Map<HTMLAudioElement,{source:MediaElementAudioSourceNode,split:ChannelSplitterNode}>()
function routeReview(){
  if(!playback)return
  for(const audio of document.querySelectorAll<HTMLAudioElement>('#dialogs audio')){
    let nodes=reviewNodes.get(audio)
    if(!nodes){
      nodes={source:playback.createMediaElementSource(audio),split:playback.createChannelSplitter(2)}
      reviewNodes.set(audio,nodes)
    }
    const {source,split}=nodes
    source.disconnect()
    split.disconnect()
    if(voices.value==='both')source.connect(playback.destination)
    else{
      source.connect(split)
      split.connect(playback.destination,voices.value==='caller'?0:1)
    }
  }
}
voices.onchange=async()=>{
  playback??=new AudioContext()
  await playback.resume()
  routeReview()
}
function clearReview(){
  for(const {source,split} of reviewNodes.values()){
    source.disconnect()
    split.disconnect()
  }
  reviewNodes.clear()
}

function dialogue(call:Dialogue){
  const card=document.createElement('article')
  card.className='card'
  card.innerHTML='<div class="cap"><h2></h2><small></small></div><audio controls preload="metadata"></audio>'
  const label=agent(call.worker)
  card.querySelector('h2')!.textContent=label
  card.querySelector('small')!.textContent=call.seconds+' s · '+call.turns.length+' turns'
  const audio=card.querySelector('audio')!
  audio.setAttribute('aria-label','Synthetic caller and '+label)
  audio.src=offline?sounds[call.id]:call.id.startsWith('dialogue/')?'/audio/'+call.id+'.wav':'/'+call.id+'.flac'
  audio.onplay=()=>document.querySelectorAll('#dialogs audio').forEach(a=>{
    if(a!==audio)(a as HTMLAudioElement).pause()
  })
  const turns=call.turns.map((turn,i)=>{
    const b=document.createElement('button')
    b.innerHTML='<small></small><span></span><strong></strong>'
    const gap=turn.gap===null?'Timing uncertain':turn.gap<0?ms(-turn.gap)+' early':ms(turn.gap)+' gap'
    b.querySelector('small')!.textContent='Turn '+(i+1)+' · '+gap
    b.querySelector('span')!.textContent='Caller · '+turn.question
    const normalized=(text:string)=>text.toLowerCase().replace(/[^a-z0-9]/g,'')
    if(turn.heard!=null && ((turn.segments||0)>1||normalized(turn.heard)!==normalized(turn.question))){
      const heard=document.createElement('span')
      heard.className='heard'
      heard.textContent=(turn.segments&&turn.segments>1?'Heard in parts · ':'Heard · ')+(turn.heard||'No final transcript')
      b.insertBefore(heard,b.querySelector('strong'))
    }
    b.querySelector('strong')!.textContent=label+' · '+turn.answer
    if(turn.rating==='failed'&&turn.reason){
      const why=document.createElement('span')
      why.className='verdict'
      why.textContent='Review · '+turn.reason
      b.append(why)
    }
    b.onclick=async()=>{
      audio.currentTime=turn.start
      try{await audio.play()}
      catch(error){
        if(!(error instanceof DOMException&&error.name==='AbortError'))
          card.querySelector('small')!.textContent='Playback blocked. Try the audio controls.'
      }
    }
    card.append(b)
    return b
  })
  audio.onpause=audio.onplaying=audio.ontimeupdate=()=>turns.forEach((b,i)=>{
    const t=call.turns[i]
    b.classList.toggle('active',!audio.paused&&audio.currentTime>=t.start&&audio.currentTime<t.end)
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
  sound.src=offline?sounds[t.id]:t.source?'/'+t.source:'/audio/'+encodeURIComponent(t.id)+'.wav'
  set('gap',t.gap!=null&&t.gap<0?ms(-t.gap)+' early':ms(t.gap))
  set('question',t.question)
  el('asr').hidden=t.heard===undefined||t.question===t.heard
  set('heard', t.heard||'No final transcript')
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
  const device=section.phase==='device'
  set('attempt-label',device?'Started under 500 ms':'Attempted turns')
  el('stages').hidden=device
  set('method',device?
    'All p50 and p95 show the median and 95th percentile of timed replies. The margin requires the start to stay in the target window if the estimated speech end moves 30 ms either way.':
    'First audio is the median across timed replies. Valid p50 and p95 show the median and 95th percentile for valid replies.')
  const headers=device?['Framework','Started <500','Useful <500','Early','All p50','All p95','Useful p50','Useful p95','With margin']:
    ['Setting','Valid','Under 500','Early','First audio','Valid p50','Valid p95','Model¹','Speech²']
  el('columns').replaceChildren(...headers.map(text=>{const th=document.createElement('th');th.textContent=text;return th}))
  set('valid-label',device?'Useful replies':'Valid answers')
  set('pass-label',device?'Useful and under 500 ms':'Correct in under 500 ms')
  set('chart-note',device?
    `Bars include all timed replies. ${rows.reduce((a,r)=>a+(r.uncertain||0)+(r.missing||0),0)} missing or uncertain. Every attempt counts toward both scores.`:
    'Measured from the caller’s last sound. The bars include valid answers only. The pass rate includes every attempt.')
  set('criteria',device?
    'Useful replies address the request or explain a real limitation. The review flags unsupported answers, early speech and uncertain claims. Timing starts at the estimated end of the public recording’s speech. Each clip is credited to Pipecat AI under CC BY 4.0.':
    'Valid answers contain the requested fact or clarification. An extra claim such as “daily” is flagged separately in the trial details. A negative gap means speech overlapped the caller.')
  const sum=(key:'attempts'|'passed'|'valid'|'early')=>rows.reduce((a,x)=>a+x[key],0)
  set('attempted',device?rows.reduce((a,r)=>a+(r.started||0),0)+' / '+sum('attempts'):fmt(sum('attempts')))
  set('valid',fmt(sum('valid')))
  set('passed',fmt(sum('passed'))+' / '+sum('attempts'))
  set('early',fmt(sum('early')))
  const sensitive=rows.filter(r=>r.inconclusive)
  el('sensitivity').hidden=!sensitive.length
  set('sensitivity',sensitive.map(r=>
    r.label+' · '+r.inconclusive+' inconclusive at the 500 ms boundary. '+r.stable_passed+'/'+r.attempts+' clear the target across all tested thresholds.'
  ).join(' '))
  const p95=(r:Summary)=>device?(r.speech_p95??null):r.valid_p95
  const count=Math.max(2,Math.ceil(Math.max(...rows.map(r=>p95(r)||0))/500))
  const width=(val:number|null)=>Math.min(100,(val||0)/5/count)+'%'
  const bars=el('bars')
  bars.replaceChildren()
  el('details').replaceChildren()
  for(const row of rows){
    const bar=document.createElement('div')
    bar.className='bar '+(row.worker==='pipecat'?'purple':'')
    bar.innerHTML=`<div class="cap"><b></b><span></span></div><div class="track"><div></div><i></i><em></em></div>`
    bar.querySelector('b')!.textContent=row.label
    const p50=device?row.speech_p50:row.valid_p50
    bar.querySelector('span')!.textContent=ms(p50)
    bar.querySelector<HTMLElement>('.track div')!.style.width=width(p95(row))
    bar.querySelector('i')!.style.width=width(p50)
    bar.querySelector('em')!.style.left=width(500)
    bars.append(bar)
    const tr=document.createElement('tr')
    const measures=device?[row.speech_p50,row.speech_p95,row.valid_p50,row.valid_p95]:[row.speech_p50,row.valid_p50,row.valid_p95,row.model_p50,row.tts_p50]
    for(const x of [row.label, (device?row.started:row.valid)+'/'+row.attempts, row.passed+'/'+row.attempts,fmt(row.early), ...measures.map(v=>v==null?'–':ms(v)),...(device?[row.margin+'/'+row.attempts]:[])]){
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
  if(settings.cloud){
    el('turn-option').hidden=false
    set('turn-label','Eagerness')
    const current=setting.value
    setting.replaceChildren(option('Low','low'),option('Medium','medium'),option('High','high'))
    setting.value=['low','medium','high'].includes(current)?current:'high'
    return
  }
  if(settings.local){
    el('turn-option').hidden=false
    set('turn-label','Eagerness')
    const current=setting.value
    setting.replaceChildren(
      option('Adaptive · Balanced','balanced'),option('Adaptive · Fast','adaptive'),
      ...(settings.grammar?[
        option('Adaptive · Direct requests','direct'),
        option('Direct requests · Check restarts','direct-guarded'),
      ]:[]),
      option('High · 176 ms pause','high'),option('Medium · 248 ms pause','medium'),
      option('Low · 640 ms pause','low'))
    setting.value=current||(settings.reference_mode?'adaptive':'balanced')
    return
  }
  el('turn-option').hidden=mic&&!rt()
  set('turn-label',rt()?'Eagerness':'Turn detection')
  const modes=rt()?['low','medium','high']:['A · Baseline','B1 · Prepare early at 0.60','B2 · Prepare early at 0.40','C1 · End at 0.50','C2 · End at 0.90']
  if(worker.value==='livekit')modes.push('E · Prepare speech early')
  if(!rt())modes.push('F · Draft office hours while listening','G · Draft and check for a pause','G5 · Pause check with priority processing','H · General draft with priority processing','H5 · General draft with short replies','N · Office hours control')
  setting.replaceChildren(...modes.map(m=>option(m,m.split(' ')[0])))
  if(rt())setting.value='medium'
}
function question(){
  if(mic){
    set('prompt','Wear headphones. Speak when you see Listening. Two minutes of silence ends the call.'+
      (settings.local?' Choose Low if you pause mid-sentence.':rt()?' Realtime shows agent replies only.':''))
    return
  }
  const sample=settings.clips[clip.value]
  set('prompt',sample?[sample.history,'“'+sample.text+'”'].filter(Boolean).join(' '):'Use headphones. You can interrupt the answer or ask a follow-up.')
}
worker.onchange=()=>{choices();question()}
clip.onchange=question

class SessionEnded extends Error {}
async function post(url:string,params:object){
  const res=await fetch('/api/'+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params),
    signal:AbortSignal.timeout(url==='start'?75000:5000)})
  if(res.status===410)throw new SessionEnded((await res.text()).slice(0,160))
  if(!res.ok)throw Error((await res.text()).slice(0,160))
  return res.json()
}

let caller:Caller|undefined, saved='', room=''
const switches=el<HTMLFieldSetElement>('live-pause')
const levels=Array.from(switches.querySelectorAll('button'))
function applied(level:string,label:string){
  levels.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.level===level)))
  set('pause-status',label)
}
for(const item of levels)item.onclick=async()=>{
  const id=room
  if(!id||switches.disabled)return
  switches.disabled=true
  const level=item.dataset.level!
  set('pause-status','Waiting for the audio worker…')
  try{
    const ack=await post('pause',{room:id,level})
    if(room!==id)return
    if(ack.level!==level||!Number.isFinite(ack.pause_ms))throw Error()
    setting.value=level
    applied(level,level==='adaptive'?'Adaptive · '+ack.pause_ms+' ms for questions, 560 ms otherwise':
      item.textContent+' active · '+ack.pause_ms+' ms pause target')
  }catch{
    if(room===id)applied('','Change unconfirmed. Select a level to retry.')
  }finally{
    if(room===id)switches.disabled=false
  }
}
function notice(message:string){
  set('notice',message)
  el('notice').hidden=!message
}
function resetTake(){
  if(saved)URL.revokeObjectURL(saved)
  saved=''
  const take=el<HTMLAudioElement>('take')
  take.pause()
  take.removeAttribute('src')
  el('save').removeAttribute('href')
  el('download').hidden=el('timing').hidden=true
}
function chat(events:Trace[]){
  const turns=events.filter(e=>['final','answer','provider_error','error'].includes(e.event)&&!!(e.text||e.kind))
  const draft=events.at(-1)
  if(draft?.event==='interim'&&draft.text)turns.push(draft)
  if(!turns.length)return
  const log=el('chat')
  const follow=log.scrollHeight-log.scrollTop-log.clientHeight<60
  const lines=turns.map(turn=>{
    const p=document.createElement('p'),label=document.createElement('b')
    label.textContent=turn.kind?'Error':turn.event==='answer'?'Agent':'Caller'
    p.append(label,turn.text||turn.kind||'')
    return p
  })
  if(!lines.every((p,i)=>p.textContent===log.children[i]?.textContent)||log.children.length!==lines.length){
    log.replaceChildren(...lines)
    if(follow)log.scrollTop=log.scrollHeight
  }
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
  const sample=mic?undefined:settings.clips[clip.value]
  const lock=(busy:boolean)=>{
    el<HTMLFieldSetElement>('config').disabled=busy
    for(const id of Object.keys(views))button(id).disabled=busy
    button('call').classList.toggle('on-air',busy)
    set('call',busy?'End call':'Start call')
  }
  let timer=0
  let failures=0
  lock(true)
  notice('')
  resetTake()
  set('elapsed','0:00')
  set('chat','Waiting for speech…')
  try{
    const session=caller=new Caller((s,a,b,gap)=>{
      set('elapsed',Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0'))
      el<HTMLMeterElement>('in').value=a
      el<HTMLMeterElement>('out').value=b
      if((settings.local||settings.cloud)&&gap!==undefined){
        set('timing','Estimated mic gap · '+ms(gap))
        el('timing').hidden=false
      }
    },state=>set('phase',state))
    await session.ctx.resume()
    if(mic&&!session.cancelled)await session.openMic(settings.cloud)
    if(session.cancelled)throw Error('Call cancelled')
    set('phase','Preparing agent')
    const endpoint:Endpoint=await post('start',{
      worker:worker.value,condition:mic?'live':rt()?'D':setting.value,
      eagerness:rt()||settings.local||settings.cloud?setting.value:'medium',clip:mic?'mic':clip.value,
      notes:mic?el<HTMLTextAreaElement>('notes').value:'',
      ...(mic&&settings.training_choice&&select('training').value?{training:select('training').value}:{})
    })
    room=endpoint.room
    if(session.cancelled)throw Error('Call cancelled')
    if(mic&&(settings.local||settings.cloud)){
      switches.disabled=false
      switches.hidden=false
      el('turn-option').hidden=true
      applied(setting.value,setting.selectedOptions[0].text+' active')
      set('prompt','Change the pause between turns. Speak over an answer to interrupt it.')
    }
    const warning=endpoint.warning||''
    notice(warning)
    const poll=async()=>{
      if(session.cancelled||room!==endpoint.room)return
      try{
        const events:Trace[]=await post('session',{room:endpoint.room,action:'poll'})
        if(session.cancelled||room!==endpoint.room)return
        chat(events)
        failures=0
        const last=events.at(-1)
        notice(last?.event==='idle'||last?.event==='slow'?last.text||warning:warning)
        if(mic&&session.finish&&last){
          const phase=last.event==='final'?'thinking':last.state||'listening'
          const label=phase==='speaking'?'Speaking':phase==='thinking'?'Thinking':'Listening'
          if(el('phase').textContent!==label)set('phase',label)
        }
      }catch(error){
        if(session.cancelled||room!==endpoint.room)return
        if(error instanceof SessionEnded){session.stop(error.message);return}
        if(++failures>=3){session.stop('Connection to the voice lab was lost. Reconnect and try again.');return}
        notice('Reconnecting to the voice lab…')
      }
      timer=window.setTimeout(poll,400)
    }
    timer=window.setTimeout(poll,400)
    const take=await session.run({endpoint,mic,sendPCM:settings.pcm,clip:mic?undefined:clip.value,end:sample?.end,monitor:true})
    saved=URL.createObjectURL(stereoWav(take.pcm))
    el<HTMLAudioElement>('take').src=saved
    el<HTMLAnchorElement>('save').href=saved
    el('download').hidden=false
    if(!mic&&!session.cancelled){
      button('call').disabled=true
      set('timing',await measure(take).catch(()=>'Timing unavailable'))
      el('timing').hidden=false
    }
    set('phase',session.reason?'Call ended':'Call complete')
    notice(session.reason)
  }catch(e){
    const denied=e instanceof DOMException&&e.name==='NotAllowedError'
    const message=denied?'Allow microphone access in Chrome and macOS, then try again.':
      e instanceof Error?e.message:'Could not start the call'
    set('phase',caller?.cancelled?'Call ended':'Could not connect')
    notice(caller?.reason||message)
  }finally{
    clearTimeout(timer)
    if(caller?.ctx.state!=='closed')await caller?.close()
    if(room){
      const id=room
      room=''
      try{chat(await post('session',{room:id,action:'stop'}))}
      catch(error){if(error instanceof SessionEnded)notice(error.message)}
    }
    caller=undefined
    if(!switches.hidden){
      switches.hidden=true
      el('turn-option').hidden=false
      question()
    }
    lock(false)
    button('call').disabled=!settings.paid&&!settings.local
    el<HTMLMeterElement>('in').value=el<HTMLMeterElement>('out').value=0
  }
}
button('call').onclick=start
window.addEventListener('pagehide',()=>{
  caller?.stop()
  if(room)navigator.sendBeacon('/api/session',new Blob([JSON.stringify({room,action:'stop'})],{type:'application/json'}))
})

async function boot(){
  const [env,report]=offline?[{paid:false,clips:{},rehearsals:JSON.parse(el('replays').textContent||'[]')},JSON.parse(offline.textContent||'[]')]:
    await Promise.all(['/api/status','/api/report'].map(async u=>(await fetch(u)).json()))
  settings=env
  data=report
  const route=callRoute(settings)
  set('mode',route.mode)
  if(settings.local||settings.cloud){
    button('benchmark').hidden=true
    if(settings.cloud)button('review').hidden=true
    el('training-option').hidden=!settings.training_choice
    levels.find(b=>b.dataset.level==='adaptive')!.hidden=!settings.local
    if(settings.reference_mode){
      if(settings.training_choice)select('training').value='conversation'
      el<HTMLTextAreaElement>('notes').placeholder='Enter the facts for this call. Ask a new question about them.'
    }
    worker.querySelector('[value="livekit_realtime"]')?.remove()
  }
  const calls=data.flatMap(section=>section.dialogues||[])
  const rehearsals:Dialogue[]=env.rehearsals||[]
  const group=select('call-set')
  const sets=new Map<string,{telephone:boolean,description:string,items:Dialogue[]}>()
  const add=(id:string,title:string,description:string,telephone=false,
             items=rehearsals.filter(c=>c.id.startsWith('on-device/'+id+'/')))=>{
    if(!items.length)return
    sets.set(id,{telephone,description,items})
    group.add(option(title,id))
  }
  const comparison='Both agents hear the same eight recorded questions. Listen for the change of plans on turn 5, then the caller interrupting the answer on turn 6.'
  add('browser-balanced','On this Mac · Adaptive balanced',comparison+' The agent waits longer after statements and allows a short pause between questions.')
  add('browser-adaptive','On this Mac · Adaptive fast',comparison+' This earlier setting sometimes interrupted the second half of a question.')
  add('local','On this Mac · Medium',comparison+' A fixed pause confirms the end of each turn.',false,
      rehearsals.filter(c=>/^on-device\/[^/]+$/.test(c.id)))
  add('browser-large','On this Mac · Larger model',comparison+' The same balanced pause policy runs with Qwen 3.5 4B in place of 2B.')
  add('browser-context','On this Mac · Multi-turn training',comparison+' This 2B model was trained on separate conversations involving corrections and topic changes.')
  const parcel='A new voice asks about a parcel, changes its weight and switches topics. The agent was given the weight limit, location and fee. Opening hours were left out.'
  add('parcel-base','Parcel · Original weights',parcel)
  add('parcel-context','Parcel · Multi-turn training',parcel)
  add('guests','AI caller · On-device SIP','An AI visitor plans a planetarium trip. A second model hears the agent through the local telephone connection and decides what to ask next.',true)
  for(const [speed,label] of [['high','High'],['medium','Medium'],['low','Low'],['adaptive','Adaptive fast'],['balanced','Adaptive balanced']]){
    add('phone-'+speed,'Local SIP · '+label,
        'The same eight questions travel through the local SIP bridge. Listen for the difference after each question. No carrier or handset was involved.',true)
  }
  add('phone-context','Local SIP · Multi-turn training',comparison+' This variant uses the 2B multi-turn adapter and balanced pauses over the local SIP bridge.',true)
  add('phone-shorter','Local SIP · Smaller buffer',comparison+' The optional bridge buffers fewer audio frames. Compare with Adaptive balanced on the standard bridge.',true)
  for(const [variant,label] of [['base','Original model'],['prompt','Speech guidance'],['adapter','Single-turn training'],['adaptive','Adaptive fast'],['balanced','Adaptive balanced'],['large','Larger model'],['context','Multi-turn training']]){
    add('transfer-'+variant,'Repair café · '+label,
      'The caller asks about a fictional repair café. Compare the group price, the mid-sentence pause on turn 5 and which item the agent remembers at the end.')
  }
  for(const mode of ['adaptive','balanced','medium','low']){
    add('pause-'+mode,'Hesitations · '+mode,
      'These questions have pauses of 380 to 520 ms in the middle. Negative gaps mark the agent speaking before the question ends.')
  }
  add('demo','Cloud providers · 8 turns',comparison+' Median waits were 1.57 s for LiveKit and 1.28 s for Pipecat. No reply beat 500 ms.',false,
      rehearsals.filter(c=>c.id.startsWith('live-demo/')))
  add('sip','AI caller · Cloud SIP','An AI caller tries to find a suitable appointment. It hears the agent’s voice and decides what to ask next.',true,calls)
  if(location.hash==='#calls'&&calls.length)group.value='sip'
  const recordings=()=>{
    const selected=sets.get(group.value)
    if(!selected)return
    set('medium',selected.telephone?'Local SIP · 8 kHz telephone audio':'Browser · 48 kHz WebRTC')
    set('scenario',selected.description)
    el('dialogs').querySelectorAll('audio').forEach(a=>a.pause())
    clearReview()
    el('dialogs').replaceChildren()
    selected.items.forEach(dialogue)
    routeReview()
  }
  group.onchange=recordings
  recordings()
  button('calls').hidden=!group.length
  if(offline){
    button('benchmark').hidden=button('live').hidden=true
    document.querySelector('nav')!.hidden=!group.length
  }
  const replay=group.length&&['#calls','#replays'].includes(location.hash)
  if(replay)show('calls')
  button('call').disabled=!settings.paid&&!settings.local
  set('policy',route.policy)
  clip.replaceChildren(...Object.entries(settings.clips).map(([k,v])=>option(k+' · '+v.text,k)))
  if((settings.paid||settings.local)&&!replay&&(settings.cloud||location.hash!=='#results')){
    if(location.hash==='#pipecat')worker.value='pipecat'
    show(!settings.local&&!settings.cloud&&location.hash==='#benchmark'?'benchmark':'live')
  }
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
void boot().then(()=>{
  for(const tab of Object.keys(views))button(tab).disabled=false
}).catch(()=>{
  set('mode','Connection failed')
  set('description','Results could not be loaded. Check the local server.')
})
