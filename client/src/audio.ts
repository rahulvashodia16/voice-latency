import { Room, RoomEvent, Track, type RemoteAudioTrack } from 'livekit-client'

export type Endpoint = {url: string; room: string; token: string; seconds:number|null; warning?:string}
export type Run = {
  endpoint?: Endpoint
  clip?: string
  end?: number
  gap?: number
  interrupt?: string
  mic?: boolean
  sendPCM?: boolean
  monitor?: boolean
}
type Stamp = [number,number,number,number]
type Tick = (elapsed:number, caller:number, agent:number, gap?:number) => void
export type Capture = {meta: Record<string,unknown>, pcm:Int16Array<ArrayBuffer>}

async function loadAudio(ctx:AudioContext,id:string) {
  const res = await fetch('/fixtures/'+encodeURIComponent(id)+'.wav')
  if(!res.ok) throw Error('Caller recording unavailable')
  return (await ctx.decodeAudioData(await res.arrayBuffer())).getChannelData(0).slice()
}

function rms(x:Int16Array,ch:number) {
  let sum=0
  for(let i=ch;i<x.length;i+=2)sum+=x[i]*x[i]
  return Math.sqrt(2*sum/x.length)/32768
}

const delay=(ms:number)=>new Promise<void>(ok=>setTimeout(ok,ms))

// A headphone mic estimate only. Publish scores from the aligned caller recording instead.
class GapMeter {
  private frame=0
  private lastSpeech=0
  private lastReply=-48000
  private start=0
  private voiced=0
  read(samples:Int16Array){
    let gap:number|undefined
    for(let i=0;i<samples.length;i+=512){
      const block=samples.subarray(i,i+512)
      if(rms(block,0)>.005)this.lastSpeech=this.frame+block.length/2
      if(rms(block,1)>.003){
        if(!this.voiced)this.start=this.frame
        this.voiced+=block.length/2
        if(this.voiced>=960){
          if(this.lastSpeech>0&&this.start-this.lastReply>9600&&this.start>=this.lastSpeech){
            gap=Math.round((this.start-this.lastSpeech)/48)
          }
          this.lastReply=this.frame
          this.lastSpeech=0
        }
      }else this.voiced=0
      this.frame+=block.length/2
    }
    return gap
  }
}

export class Caller {
  ctx: AudioContext
  room?:Room
  mic?:MediaStream
  track?:MediaStreamTrack
  playback?:HTMLMediaElement
  remote?:RemoteAudioTrack
  tap?:AudioWorkletNode
  cancelled=false
  reason=''
  finish?:()=>void
  constructor(readonly tick:Tick=()=>{},readonly state:(phase:string)=>void=()=>{}) {
    const bench=new URLSearchParams(location.search).has('bench')
    // A real-time silent sink isolates automated trials from device changes.
    const output=bench?{sinkId:{type:'none'}}:{}
    this.ctx=new AudioContext({sampleRate:48000,latencyHint:'interactive',...output})
  }
  stop(reason=''){
    if(this.cancelled)return
    this.cancelled=true
    this.reason=reason
    this.mic?.getTracks().forEach(t=>t.stop())
    this.finish?.()
  }
  async openMic(raw=false){
    this.state('Allow microphone access')
    const permission=navigator.mediaDevices.getUserMedia({audio:{echoCancellation:!raw,channelCount:1,
      ...(raw?{noiseSuppression:false,autoGainControl:false}:{})}})
      .then(stream=>{
        if(this.cancelled){stream.getTracks().forEach(t=>t.stop());return}
        this.mic=stream
        stream.getAudioTracks()[0].onended=()=>this.stop('Microphone disconnected. Check your input device.')
      })
    try {
      await Promise.race([permission,new Promise<void>(resolve=>{this.finish=resolve})])
    }finally{this.finish=undefined}
  }
  async close(){
    this.mic?.getTracks().forEach(t=>t.stop())
    this.track?.stop()
    this.tap?.disconnect()
    if(this.playback){this.remote?.detach(this.playback);this.playback.remove()}
    await Promise.allSettled([this.room?.disconnect(),this.ctx.close()])
  }
  async run(settings:Run):Promise<Capture>{
    const ctx=this.ctx
    try {
      await ctx.resume()
      if(ctx.sampleRate!==48000)throw Error('Set browser audio to 48 kHz.')
      await ctx.audioWorklet.addModule('/duplex.js')
      this.tap=new AudioWorkletNode(ctx,'duplex',{
        numberOfInputs:2,numberOfOutputs:2,outputChannelCount:[1,1],
        channelCount:1,channelCountMode:'explicit'
      })
      const tap=this.tap
      tap.connect(ctx.destination,0)
      const dest=ctx.createMediaStreamDestination()
      dest.channelCount=1
      tap.connect(dest,1)
      if(settings.monitor&&!settings.mic)tap.connect(ctx.destination,1)
      if(settings.mic){
        if(!this.mic)await this.openMic()
        if(!this.mic||this.cancelled)throw Error('Call cancelled')
        ctx.createMediaStreamSource(this.mic).connect(tap,0,0)
      }
      const pcm=settings.clip?await loadAudio(ctx,settings.clip):undefined
      const correction=settings.interrupt?await loadAudio(ctx,settings.interrupt):undefined
      if(settings.endpoint){
        this.state('Joining room')
        const room=this.room=new Room({adaptiveStream:false,dynacast:false})
        if(settings.mic)room.on(RoomEvent.Disconnected,()=>{
          if(this.finish)this.stop('Audio connection lost. Check your network and reconnect.')
        })
        const subscribed=new Promise<void>((ok,reject)=>{
          room.on(RoomEvent.TrackSubscribed,(track)=>{
            if(track.kind!==Track.Kind.Audio)return
            const audio=track as RemoteAudioTrack
            if(settings.mic)audio.setPlayoutDelay(0)
            // Chromium needs an active media element to pull a remote WebRTC track.
            this.remote=audio
            const el=this.playback=audio.attach()
            el.volume=0
            document.body.appendChild(el)
            const src=el.srcObject as MediaStream
            ctx.createMediaStreamSource(src).connect(tap,0,1)
            void el.play().then(ok).catch(()=>reject(Error('Audio playback blocked. Allow sound and try again.')))
          })
        })
        await room.connect(settings.endpoint.url,settings.endpoint.token,{autoSubscribe:true})
        if(settings.sendPCM){
          // The server can forward data before the agent knows who sent it.
          let ready=false
          room.on(RoomEvent.DataReceived,(data,peer)=>{
            if(peer?.identity.startsWith('agent-')&&data.length===4&&new TextDecoder().decode(data)==='PCM!')ready=true
          })
          const hello=new TextEncoder().encode('PCM?')
          for(let i=0;i<60&&!ready&&!this.cancelled;i++){
            await room.localParticipant.publishData(hello,{reliable:true,topic:'pcm'})
            await delay(100)
          }
          if(!ready)throw Error('Microphone channel unavailable. Reconnect and try again.')
        }else{
          this.track=dest.stream.getAudioTracks()[0]
          await room.localParticipant.publishTrack(this.track,{source:Track.Source.Microphone,dtx:false,red:false})
        }
        await Promise.race([subscribed,delay(5000).then(()=>{throw Error('No returning audio track')})])
      }
      // Let Chromium transition from its initial silent sink to a stable render graph.
      await delay(240)
      if(this.cancelled)throw Error('Session cancelled')
      this.state(settings.mic?'Listening':'Recording')
      const rate=ctx.sampleRate
      const preRoll=settings.gap!==undefined?4800:settings.mic?0:Math.round(.85*rate)
      const endInput=preRoll+(settings.end||0)
      const chunks:Int16Array[]=[]
      const times:Stamp[]=[]
      const gaps:number[][]=[]
      const meter=settings.mic?new GapMeter():undefined
      let start=0, offset=0, interruptAt=0, samples=0, last=0, closed=false
      const finish=()=>{if(!closed){closed=true;tap.port.postMessage({stop:true})}}
      this.finish=finish
      const stamps=()=>{
        if (!ctx.getOutputTimestamp)return
        const t=ctx.getOutputTimestamp()
        if(t.contextTime&&t.performanceTime){
          times.push([ctx.currentTime,performance.now(),t.contextTime,t.performanceTime])
        }
      }
      const timer=setInterval(stamps,100)
      const safety=settings.mic ? undefined : setTimeout(finish,(endInput/rate+(settings.interrupt?18:12))*1000)
      try {
        await new Promise<void>((resolve,reject)=>{
          tap.onprocessorerror=()=>reject(Error('Audio capture failed'))
          tap.port.onmessage=({data})=>{
            if(data.done){resolve();return}
            if(data.voice){
              if(!this.cancelled)this.room!.localParticipant.publishData(new Uint8Array(data.voice),
                {reliable:true,topic:'pcm'}).catch(()=>this.stop('Microphone stream disconnected.'))
              return
            }
            if(data.skipped){
              // Preserve the evidence even if the renderer reports a repeated quantum.
              if(!settings.mic&&Math.abs(data.skipped)>rate){reject(Error('Audio clock discontinuity'));return}
              gaps.push([data.position,data.skipped])
              return
            }
            if(data.start!==undefined){ start=data.start; offset=data.at-start;return }
            if(data.interruptAt){interruptAt=data.interruptAt-start;return}
            const x=data.samples as Int16Array
            chunks.push(x)
            samples+=x.length/2
            const incoming=rms(x,0),returned=rms(x,1)
            this.tick(samples/rate,incoming,returned,meter?.read(x))
            if(returned>.006)last=samples
            if(settings.mic)return
            if(settings.gap!==undefined){
              if(samples>endInput+settings.gap*rate/1000+rate*.25)finish()
              return
            }
            const end=interruptAt&&correction?interruptAt+correction.length:endInput
            if((last>end&&samples-last>1.12*rate) || samples-end>10.2*rate)finish()
          }
          tap.port.postMessage({pcm,preRoll,interrupt:correction,sendPCM:settings.sendPCM,
            reply:settings.gap!==undefined?new Float32Array(4800).fill(.12):undefined,
            replyOffset:(settings.end||0)+Math.round((settings.gap||0)*rate/1000)})
        })
      }finally{
        clearTimeout(safety)
        clearInterval(timer)
        this.finish=undefined
      }
      const output=new Int16Array(samples*2)
      let next=0
      chunks.forEach(chunk=>{output.set(chunk,next);next+=chunk.length})
      return {pcm:output,meta:{rate,samples,start,offset,interruptAt,stamps:times,gaps,
        inputEnd:settings.end?offset+settings.end:null,
        sink:new URLSearchParams(location.search).has('bench')?'silent':'device',
        baseLatency:ctx.baseLatency,outputLatency:ctx.outputLatency||0}}
    }finally{
      await this.close()
    }
  }
}

export function stereoWav(pcm:Int16Array){
  const bytes=new ArrayBuffer(44+pcm.byteLength),v=new DataView(bytes)
  function str(i:number,t:string){for(const ch of t)v.setUint8(i++,ch.charCodeAt(0))}
  str(0,'RIFF');v.setUint32(4,36+pcm.byteLength,true);str(8,'WAVEfmt ')
  v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,2,true)
  v.setUint32(24,48000,true);v.setUint32(28,192000,true)
  v.setUint16(32,4,true);v.setUint16(34,16,true)
  str(36,'data');v.setUint32(40,pcm.byteLength,true)
  new Int16Array(bytes,44).set(pcm)
  return new Blob([bytes],{type:'audio/wav'})
}
