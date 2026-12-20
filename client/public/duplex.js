// Both sides are captured in the same render quantum. No mic monitoring.
class Duplex extends AudioWorkletProcessor {
  constructor() {
    super()
    this.capture = false
    this.port.onmessage = ({data}) => {
      if (data.stop) {
        this.pending = null
        this.capture = false
        this.flush()
        this.port.postMessage({done:true,end:currentFrame})
      } else {
        // A port message can precede the first scheduled audio render quantum.
        this.pending = data
      }
    }
  }
  reset() {
    this.buf = new Int16Array(4096)
    this.cursor = 0
  }
  flush() {
    if (this.cursor) {
      const samples = this.buf.subarray(0, this.cursor)
      this.port.postMessage({samples},[samples.buffer])
    }
    this.reset()
  }
  process(inputs, outputs) {
    const speaker = outputs[0][0], publish = outputs[1][0]
    if (this.pending) {
      const data=this.pending
      this.pending=null
      this.capture=true
      this.start=this.next=currentFrame
      this.at=this.start+data.preRoll
      this.pcm=data.pcm
      this.sendPCM=data.sendPCM
      this.sequence=0
      this.voice=null
      this.reply=data.reply
      this.replyAt=this.at+data.replyOffset
      this.interrupt=data.interrupt
      this.interruptAt=Infinity
      this.reset()
      this.port.postMessage({start:this.start,at:this.at})
    }
    if(this.capture && this.next!==currentFrame) {
      const gap=currentFrame-this.next
      this.port.postMessage({skipped:gap,position:this.next-this.start})
      // Keep the original time axis. The scorer rejects any affected measurement.
      if(gap>0 && gap<=sampleRate) {
        this.flush()
        const missing=new Int16Array(gap*2)
        this.port.postMessage({samples:missing},[missing.buffer])
      }
    }
    this.next=currentFrame+speaker.length
    const mic = inputs[0]?.[0], bot = inputs[1]?.[0]
    for (let i=0; i<speaker.length; i++) {
      const frame = currentFrame+i
      const caller = this.pcm ? this.pcm[frame-this.at] || 0 : mic?.[i] || 0
      const returned = this.reply ? this.reply[frame-this.replyAt] || 0 : bot?.[i] || 0
      if (this.capture && this.interrupt && this.interruptAt===Infinity && Math.abs(returned)>0.035) {
        this.interruptAt=frame+Math.round(sampleRate*0.3)
        this.port.postMessage({interruptAt:this.interruptAt})
      }
      const incoming = this.interrupt?.[frame-this.interruptAt] || caller
      speaker[i] = returned
      publish[i] = this.capture ? incoming : 0
      if (!this.capture) continue
      this.buf[this.cursor++]=Math.min(32767,Math.max(-32768,Math.round(32768*incoming)))
      if(this.sendPCM){
        // Exactly 10 ms of the recorded microphone, independent of the recorder's flush size.
        if(!this.voice){
          this.voice=new Int16Array(484)
          new Uint32Array(this.voice.buffer,0,2).set([0x314d4350,this.sequence++])
          this.used=4
        }
        this.voice[this.used++]=this.buf[this.cursor-1]
        if(this.used===this.voice.length){
          this.port.postMessage({voice:this.voice.buffer},[this.voice.buffer])
          this.voice=null
        }
      }
      this.buf[this.cursor++]=Math.min(32767,Math.max(-32768,Math.round(32768*returned)))
      if(this.cursor===this.buf.length) this.flush()
    }
    return true
  }
}
registerProcessor('duplex',Duplex)
