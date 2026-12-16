// The microphone never feeds the local speakers. Downmixing and echo
// cancellation happen on the browser's input track. Emit at most one
// unacknowledged 100 ms packet and discard samples if the page falls behind.
class CallMicrophone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.reset(0);
    this.port.onmessage=({data})=>{
      if('enable' in data)this.reset(data.enable);
      else if(data.ack===this.generation)this.ready=true;
    };
  }
  reset(generation) {
    this.generation=generation;
    this.ready=true;
    this.chunk=new DataView(new ArrayBuffer(3200));
    this.offset=this.sum=this.weight=this.sequence=0;
  }
  process(inputs) {
    const input=inputs[0]?.[0];
    if(!input || !this.generation)return true;
    // Weighted averages handle both 44.1 kHz and 48 kHz capture clocks.
    for(let i=0;i<input.length;i++) {
      let remaining=16000;
      while(remaining>0) {
        const amount=Math.min(sampleRate-this.weight,remaining);
        this.sum+=input[i]*amount;
        this.weight+=amount;
        remaining-=amount;
        if(this.weight<sampleRate)continue;
        const sample=Math.max(-1,Math.min(1,this.sum/sampleRate));
        this.chunk.setInt16(this.offset,Math.round(sample*32767),true);
        this.sum=this.weight=0;
        this.offset+=2;
        if(this.offset===this.chunk.byteLength) {
          this.offset=0;
          this.sequence++;
          if(this.ready) {
            const bytes=this.chunk.buffer;
            this.port.postMessage({bytes,generation:this.generation,sequence:this.sequence,at:currentTime},[bytes]);
            this.ready=false;
            this.chunk=new DataView(new ArrayBuffer(3200));
          }
        }
      }
    }
    return true;
  }
}
registerProcessor('call-microphone',CallMicrophone);
