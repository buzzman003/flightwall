'use strict';
// Temporary TV handoff only. The separate album uploader owns saved media.
(() => {
  const panel=$('share-tv'), file=$('shareFile'), duration=$('shareDuration');
  const choose=$('shareChoose'), paste=$('sharePaste'), screen=$('shareScreen');
  const send=$('shareSend'), stop=$('shareStop'), clear=$('shareClear');
  const visual=$('shareVisual'), caption=$('shareCaption'), status=$('shareStatus');
  const camera=$('shareCamera'), room=$('callRoom'), talkback=$('callTalkback');
  const startCall=$('callStart'), callEnd=$('callEnd'), remote=$('callRemote');
  const videoOnly=$('callVideoOnly');
  const mic=$('callMic'), sound=$('callSound'), resume=$('callResume');
  const subtitle=$('shareSubtitle').textContent;
  const album=$('familyMedia'), transfer=$('shareToAlbum');
  const picks=mediaPicker('share',choose,file,([item])=>prepare(()=>item));
  const liveCapable=!!navigator.mediaDevices?.getDisplayMedia;
  const MiB=1024*1024;
  let active=null, live=null, pending=null, preview=null, previewURL=null;
  let changed=0, checking=false, first=true, lastBoardCheck=0;
  const retry='Can’t check TV status. Retrying…';

  screen.hidden=!liveCapable;
  paste.hidden=!navigator.clipboard?.read;
  $('shareSupport').textContent=liveCapable?
    'Choose a tab, window or screen and keep this page open. For just one area, use Live share area in the Windows tray. Sound stays off.':
    'Shared videos play without sound. Use Camera + voice to talk to the TV.';

  function note(text,problem=false) {
    status.classList.toggle('problem',problem);
    status.textContent=text;
  }
  // This reports the Flight Wall app, which cannot tell whether the TV has power.
  function boardStatus(state,start) {
    if(start<lastBoardCheck)return;
    lastBoardCheck=start;
    const asleep=state==='sleeping', awake=state==='awake';
    for(const el of [$('shareBoard'),$('callBoard')]) {
      const hide=(!asleep && !awake && state!=='unavailable') || (awake && el.id==='callBoard');
      if(hide){el.hidden=true;el.replaceChildren();continue;}
      if(!el.hidden && el.dataset.state===state)continue;
      const title=document.createElement('strong');
      title.textContent=asleep?'Flight Wall is sleeping':awake?'Flight Wall is awake':'Flight Wall status unavailable';
      el.replaceChildren(title,asleep?'Start on TV wakes Flight Wall for the call. It sleeps again afterward. Turn the TV on separately.':
        awake?'Check that the TV is on.':'Check that Flight Wall is open and the TV is on.');
      el.dataset.state=state;
      el.hidden=false;
    }
  }
  function checkTransfer() {
    transfer.hidden=!preview || !window.familyMedia?.canQueue?.(preview.kind);
    transfer.disabled=!!pending;
  }
  function controls() {
    picks.disable(!!pending);
    for(const el of [camera,paste,screen,send,clear,duration])el.disabled=!!pending;
    checkTransfer();
    $('shareOptions').hidden=!!active;
    $('shareActive').hidden=!active;
    $('sharePreview').hidden=!preview;
    camera.hidden=$('shareSources').hidden=$('shareSupport').hidden=$('shareLimits').hidden=!!preview;
    panel.classList.toggle('sharing',!!active);
    stop.disabled=!!pending;
  }
  function clearPreview() {
    if(previewURL)URL.revokeObjectURL(previewURL);
    preview=previewURL=null;
    visual.replaceChildren();
    caption.textContent='';
    picks.reset();
  }
  function bind(meta) {
    changed=performance.now();
    if(live && live.id!==meta?.id)release();
    active=meta;
    if(active) {
      clearPreview();
      panel.open=true;
      note('');
    }
    $('shareSubtitle').textContent=active?'Sharing now':subtitle;
    $('sharePlaying').textContent=active?.call?'Camera call · '+active.caller:active?{photo:'Photo on TV',video:'Video on TV · Muted loop',
      live:'Screen on TV · Muted'}[active.kind]:'';
    controls();
    countdown();
  }
  function countdown() {
    if(!active)return;
    const seconds=active.until?Math.ceil((Date.parse(active.until)-Date.now())/1000):null;
    $('shareTime').textContent=seconds===null?'Until dismissed':
      Math.floor(Math.max(0,seconds)/60)+':'+String(Math.max(0,seconds)%60).padStart(2,'0');
    if(live?.call)$('callTime').textContent=$('shareTime').textContent;
    if(seconds!==null && seconds<=0) {
      bind(null);
      note('Sharing ended.');
    }
  }
  async function post(path,body,headers={},options={}) {
    const binary=body instanceof Blob, paired=session;
    const abort=options.signal?null:new AbortController();
    const timer=abort?setTimeout(()=>abort.abort(),6000):null;
    try {
      const response=await fetch('/companion/share-'+path,{
        method:'POST',credentials:'same-origin',redirect:'error',signal:abort?.signal,
        headers:{'X-Flight-Wall':'family','Content-Type':binary?'application/octet-stream':'application/json',...headers},
        body:binary?body:JSON.stringify(body),...options
      });
      if(paired!==session)throw Error('Browser pairing changed.');
      if(response.status===401||response.status===403) {
        clearPage();
        throw Error('Pair this browser again.');
      }
      const result=await response.json();
      if((path==='frame' || path==='audio') && response.status===429)return {slow:true};
      if(!response.ok || result.error)throw Error(result.error||'The TV could not confirm this request.');
      return result;
    } finally { clearTimeout(timer); }
  }
  function sync(meta,start) {
    if(pending || start<changed || !data)return;
    if(status.textContent===retry)note('');
    if((meta?.id||null)!==(active?.id||null)) {
      bind(meta||null);
      if(!meta)note('Sharing ended.');
    }
  }
  async function check() {
    if(!data || checking || pending || document.hidden)return;
    const start=performance.now();
    checking=true;
    try {
      const board=await post('state',{});
      boardStatus(board.boardState,start);
      sync(board.share,start);
    } catch(e) {
      if(data && start>=changed) {
        boardStatus('unavailable',start);
        if(active)note(retry,true);
      }
    }
    finally {checking=false;}
  }
  function available() {
    return !!data && !$('home').hidden && !$('editor').open && !active && !pending;
  }
  async function prepare(getFile) {
    if(!available())return;
    clearPreview();
    panel.open=true;
    const job=pending={};
    controls();
    note('Preparing preview…');
    try {
      const selected=await getFile();
      if(job!==pending)return;
      const video=/^video\//.test(selected.type) || /\.(mp4|mov)$/i.test(selected.name);
      const kind=video?'video':'photo';
      if(!selected.size || selected.size>(video?512:20)*MiB)
        throw Error(video?'Choose a video up to 512 MiB.':'Choose an image up to 20 MiB.');
      if(video && !/^video\/(mp4|quicktime)$/i.test(selected.type) && !/\.(mp4|mov)$/i.test(selected.name))
        throw Error('Choose an MP4 or MOV video.');
      if(!video && !/^image\/(jpeg|png|heic|heif)$/i.test(selected.type) && !/\.(jpe?g|png|heic|heif)$/i.test(selected.name))
        throw Error('Choose a JPEG, PNG or HEIC image.');
      const label=selected.name || 'Pasted image';
      caption.textContent=label;
      if(video) {
        const player=document.createElement('video');
        player.controls=player.muted=player.playsInline=true;
        player.preload='metadata';
        player.onloadedmetadata=()=>{
          if(player.isConnected && player.duration>600) {
            clearPreview();controls();
            note('Choose a clip up to 10 minutes long.',true);
          }
        };
        player.onerror=()=>{
          if(player.isConnected)caption.textContent=label+' · No preview in this browser.';
        };
        player.src=previewURL=URL.createObjectURL(selected);
        visual.append(player);
      } else {
        // Draw a small local preview. Upload the original file only on confirmation.
        try {
          const bitmap=await createImageBitmap(selected);
          try {
            if(job!==pending)return;
            const canvas=document.createElement('canvas');
            const scale=Math.min(1,960/Math.max(bitmap.width,bitmap.height));
            canvas.width=Math.max(1,Math.round(bitmap.width*scale));
            canvas.height=Math.max(1,Math.round(bitmap.height*scale));
            canvas.setAttribute('aria-label',label);
            canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);
            visual.append(canvas);
          } finally {bitmap.close();}
        } catch(e) {
          if(job!==pending)return;
          caption.textContent=label+' · No preview in this browser. Check the file before sharing.';
        }
      }
      preview={kind,selected};
      note(video?'The video loops silently until sharing ends.':'');
    } catch(e) {
      if(job===pending)note(e.name==='NotAllowedError'?'Clipboard blocked. Paste with Ctrl+V or choose a file.':e.message,true);
    } finally {
      if(pending===job) {
        pending=null;
        controls();
        panel.scrollIntoView({block:'nearest'});
      }
    }
  }
  transfer.onclick=()=>{
    if(!available() || !preview || !window.familyMedia?.canQueue?.(preview.kind))return;
    if(!window.familyMedia.queue([preview.selected]))return;
    clearPreview();note('');controls();
    panel.open=false;
    album.open=true;
    $('uploadPhotos').focus({preventScroll:true});
    $('sendActions').scrollIntoView({block:'center'});
  };
  clear.onclick=()=>{clearPreview();note('');controls();choose.focus();};
  paste.onclick=()=>prepare(async()=>{
    for(const entry of await navigator.clipboard.read()) {
      const type=entry.types.find(t=>['image/png','image/jpeg'].includes(t));
      if(type)return entry.getType(type);
    }
    throw Error('Copy a screenshot first, then paste again.');
  });
  // Keep Ctrl+Shift+S local to the Companion. Other programs retain Save As.
  document.addEventListener('keydown',event=>{
    if(!event.ctrlKey || !event.shiftKey || event.metaKey || event.altKey ||
       event.code!=='KeyS' || event.repeat || !data || $('home').hidden || $('editor').open || room.open ||
       event.target.isContentEditable || event.target.closest?.('input,textarea'))return;
    event.preventDefault();
    panel.open=true;
    panel.scrollIntoView({block:'start'});
    if(active)stop.focus();
    else if(preview)send.focus();
    else if(!paste.hidden)paste.click();
    else choose.focus();
  });
  document.addEventListener('paste',event=>{
    if(!available() || event.target.isContentEditable || event.target.closest?.('textarea,input'))return;
    const item=Array.from(event.clipboardData?.files||[]).find(entry=>entry.type.startsWith('image/'));
    if(!item)return;
    event.preventDefault();
    prepare(()=>item);
  });
  send.onclick=async()=>{
    if(!available() || !preview)return;
    const job=pending=new AbortController();
    const {kind,selected}=preview;
    visual.querySelector('video')?.pause();
    controls();
    note('Sending to Flight Wall… Keep this page open.');
    try {
      const meta=await post(kind,selected,{'X-Share-Seconds':duration.value},{signal:job.signal});
      if(job===pending)bind(meta);
    } catch(e) {
      if(job===pending)note(e.message,true);
    } finally {
      if(job===pending) {pending=null;controls();if(active)stop.focus();}
    }
  };

  // Only one frame in flight. A slow TV drops frames instead of building a queue.
  function release() {
    const source=live;
    live=null;
    if(!source)return;
    clearTimeout(source.timer);
    source.abort.abort();
    source.stream?.getTracks().forEach(t=>t.stop());
    source.video.srcObject=null;
    if(source.call)releaseCall(source);
  }
  async function end(message='Sharing stopped.') {
    if(!active || pending)return;
    const job=pending={}, id=active.id;
    release();
    controls();
    note('Stopping…');
    try {
      await post('stop',{id},{},{keepalive:true});
      if(job===pending) {bind(null);note(message);}
    } catch(e) {
      if(job===pending)note('Stop not confirmed. Check the TV and try again.',true);
    } finally {
      if(job===pending) {pending=null;controls();if(!active)choose.focus();check();}
    }
  }
  stop.onclick=()=>end();
  async function frame(source) {
    if(source!==live)return;
    const start=performance.now(), {video,canvas,context}=source;
    try {
      const w=video.videoWidth,h=video.videoHeight;
      if(!w || !h || video.readyState<2)throw Error();
      const limit=source.call?1280:1920;
      const scale=Math.min(1,limit*source.fit/Math.max(w,h),limit*9/16*source.fit/Math.min(w,h));
      const width=Math.max(1,Math.round(w*scale)),height=Math.max(1,Math.round(h*scale));
      if(canvas.width!==width || canvas.height!==height) {canvas.width=width;canvas.height=height;}
      context.drawImage(video,0,0,width,height);
      const encode=q=>new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',q));
      let blob=await encode(.82);
      if(blob?.size>MiB)blob=await encode(.62);
      if(blob?.size>MiB)blob=await encode(.44);
      if(source!==live)return;
      if(!blob || blob.size>MiB)throw Error();
      const timeout=setTimeout(()=>source.abort.abort(),source.call?2900:5000);
      try {
        const headers={'X-Share-ID':source.id};
        if(source.call)headers['X-Call-Token']=source.callToken;
        const result=await post('frame',blob,headers,{signal:source.abort.signal});
        if(result.slow){
          if(source===live)source.timer=setTimeout(()=>frame(source),70);
          return;
        }
        if(!result.ok)throw Error();
      } finally {clearTimeout(timeout);}
      if(source!==live)return;
      // A slow link reduces the image size instead of queueing stale frames.
      const finished=performance.now(), spent=finished-start;
      source.frames++;
      source.work+=spent;
      if(finished-source.since>=2000) {
        const fps=Math.round(source.frames*1000/(finished-source.since));
        const cost=source.work/source.frames;
        if(cost>(source.call?80:42))source.fit=Math.max(2/3,source.fit-1/6);
        else if(cost<20)source.fit=Math.min(1,source.fit+1/6);
        if(!source.call)$('sharePlaying').textContent='Live · '+width+' × '+height+' · Sending '+fps+' fps';
        source.since=finished;source.work=source.frames=0;
      }
      source.timer=setTimeout(()=>frame(source),Math.max(0,1000/(source.call?15:30)-spent));
    } catch(e) {
      if(source===live)end(source.call?'The TV call ended.':'The screen connection ended. Select Share screen to start again.');
    }
  }
  screen.onclick=async()=>{
    if(!available() || !liveCapable)return;
    const job=pending={};
    controls();note('Choose what to share in your browser.');
    try {
      const stream=await navigator.mediaDevices.getDisplayMedia({
        video:{frameRate:{ideal:30,max:30}},audio:false,selfBrowserSurface:'exclude'
      });
      if(job!==pending) {stream.getTracks().forEach(t=>t.stop());return;}
      const video=document.createElement('video'), canvas=document.createElement('canvas');
      const source=live={stream,video,canvas,context:canvas.getContext('2d',{alpha:false}),abort:new AbortController()};
      const track=stream.getVideoTracks()[0];
      track.onended=()=>{
        if(source!==live)return;
        if(source.id)end();
        else release();
      };
      video.muted=video.playsInline=true;
      video.srcObject=stream;
      // Never leave a capture running if the browser cannot start playback.
      source.timer=setTimeout(()=>{if(source===live)release();},8000);
      await video.play();
      clearTimeout(source.timer);
      if(source!==live || track.readyState==='ended')throw Error('Screen sharing ended.');
      note('Connecting to Flight Wall…');
      const meta=await post('live',{seconds:Number(duration.value)});
      if(source!==live || track.readyState==='ended') {
        post('stop',{id:meta.id},{},{keepalive:true}).catch(()=>{});
        throw Error('Screen sharing ended.');
      }
      Object.assign(source,{id:meta.id,fit:1,frames:0,work:0,since:performance.now()});
      bind(meta);
      pending=null;controls();stop.focus();
      frame(source);
    } catch(e) {
      if(job===pending) {
        release();pending=null;controls();
        note(e.name==='NotAllowedError'?'Screen sharing was cancelled or blocked by the browser.':e.message,true);
      }
    }
  };
  // Calls have a separate, local-only preview. The dialog keeps dictation
  // controls out of reach until the microphone and camera are both released.
  function callState(text) {
    if($('callState').textContent!==text)$('callState').textContent=text;
  }
  function callControls(source) {
    const missing=!source.input || source.input.readyState==='ended';
    const warning=source.playbackFailed?'TV sound unavailable. Your microphone is off.':
      source.interrupted?'Audio paused. Resume audio, then turn your mic back on.':
      missing?'Microphone unavailable. Video only from this device.':
      source.input.muted?'Microphone interrupted. Check your device before turning it on.':
      source.micLost?'No microphone input. Check your device, then tap Mic off to retry.':'';
    if($('callWarning').textContent!==warning)$('callWarning').textContent=warning;
    mic.disabled=missing || source.interrupted || source.input.muted || source.playbackFailed;
    mic.setAttribute('aria-pressed',String(source.voice));
    mic.querySelector('span').textContent=source.voice?'Mic on':'Mic off';
    sound.hidden=source.reply!=='connected' || source.interrupted;
    sound.setAttribute('aria-pressed',String(source.listen));
    sound.querySelector('span').textContent=source.listen?'Sound on':'Sound off';
    resume.hidden=!source.interrupted;
  }
  function microphone(source,enabled) {
    const input=source.input;
    source.voice=!!(enabled && input && input.readyState==='live' && !input.muted &&
                    !source.interrupted && !source.playbackFailed);
    if(source.voice)source.micLost=false;
    const transmit=source.displayReady===true && source.voice;
    if(input)input.enabled=transmit;
    source.packets.length=0;
    source.generation++;
    source.lastInput=performance.now();
    source.processor?.port.postMessage({enable:transmit?source.generation:0});
    callControls(source);
  }
  function quiet(source) {
    for(const node of source.sounds)node.stop();
    source.sounds.clear();
    source.playAt=0;
  }
  function clearRemote() {
    remote.hidden=true;
    remote.removeAttribute('src');
  }
  function releaseCall(source) {
    if(pending===source)pending=null;
    clearTimeout(source.previewTimer);
    clearTimeout(source.readyTimer);
    clearInterval(source.pulse);
    source.callToken=null;
    source.packets.length=0;
    quiet(source);
    source.micSource?.disconnect();
    source.processor?.port.close();
    source.processor?.disconnect();
    source.audio?.close().catch(()=>{});
    clearRemote();
    talkback.checked=false;
    room.close();
    controls();
  }
  function finishCall(source,message,problem=false) {
    if(source!==live)return;
    if(source.id) {
      end(message);
    } else {
      release();
      note(message,problem);
    }
  }
  function replyAudio(source,encoded) {
    const ctx=source.audio;
    if(!source.listen || ctx.state!=='running' || !encoded || encoded.length>21336)return;
    const bytes=atob(encoded);
    if(!bytes.length || bytes.length>16000 || bytes.length%2)return;
    const buffer=ctx.createBuffer(1,bytes.length/2,16000);
    const samples=buffer.getChannelData(0);
    for(let i=0;i<samples.length;i++) {
      const value=bytes.charCodeAt(i*2) | bytes.charCodeAt(i*2+1)<<8;
      samples[i]=(value>=32768?value-65536:value)/32768;
    }
    // Allow for network jitter but never play a growing queue of old speech.
    if(source.playAt>ctx.currentTime+.28)quiet(source);
    const node=ctx.createBufferSource();
    node.buffer=buffer;
    node.connect(ctx.destination);
    node.onended=()=>{source.sounds.delete(node);node.disconnect();};
    source.sounds.add(node);
    const from=source.playAt>ctx.currentTime?source.playAt:ctx.currentTime+.035;
    node.start(from);
    source.playAt=from+buffer.duration;
  }
  function waitForTV(source) {
    if(source.displayReady===false)return;
    const interrupted=source.displayReady===true;
    source.displayReady=false;
    source.reply=null;
    clearRemote();
    quiet(source);
    microphone(source,interrupted?false:source.voice);
    $('callBadge').textContent='Connecting';
    $('shareSubtitle').textContent='Connecting';
    callState('Waiting for the TV to confirm your picture. Audio is off until then.');
    source.readyTimer=setTimeout(()=>finishCall(source,
      'No reply from Flight Wall. Check that the TV is on and Flight Wall is open in front, then try again.'),10000);
  }
  function receive(source,reply) {
    if(reply.display_ready!==true) {
      waitForTV(source);
      return;
    }
    if(!source.displayReady) {
      clearTimeout(source.readyTimer);
      source.displayReady=true;
      $('callBadge').textContent='On TV';
      $('shareSubtitle').textContent='Sharing now';
      microphone(source,source.voice && reply.playback_ok!==false);
      callState('You’re on TV. The TV camera and microphone are off.');
    }
    if(source.playbackFailed!==(reply.playback_ok===false)) {
      source.playbackFailed=reply.playback_ok===false;
      microphone(source,false);
    }
    if(!source.invited)return;
    const state=reply.return_state;
    if(state!==source.reply) {
      source.reply=state;
      if(state!=='connected') {
        clearRemote();
        quiet(source);
      }
      callControls(source);
      callState(({
        waiting:'Your camera is on TV. Ask someone there to press Y to answer.',
        starting:'Answering at the TV…',
        connected:'Connected · The TV has answered.',
        unavailable:'One-way only. The TV needs a working camera and microphone to reply.',
        declined:'Reply declined. The TV can still see you.'
      })[state]||'One-way only. You’re on TV.');
    }
    if(state!=='connected')return;
    if(reply.picture && reply.picture.length<=1400000) {
      remote.src='data:image/jpeg;base64,'+reply.picture;
      remote.hidden=false;
      source.lastPicture=performance.now();
    }
    replyAudio(source,reply.audio);
  }
  // One upload at a time. Bundle consecutive 100 ms chunks on slower links,
  // dropping old speech rather than letting a conversation fall behind.
  async function exchange(source) {
    if(source!==live || !source.id || source.sending)return;
    const chunks=source.voice && source.displayReady?
      source.packets.filter(packet=>source.audio.currentTime-packet.at<.25).map(packet=>packet.bytes):[];
    source.packets.length=0;
    source.sending=true;
    source.lastSent=performance.now();
    const timeout=setTimeout(()=>source.abort.abort(),2900);
    try {
      const reply=await post('audio',new Blob(chunks.length?chunks:[new Uint8Array(2)]),
        {'X-Share-ID':source.id,'X-Call-Token':source.callToken},{signal:source.abort.signal});
      if(source===live && !reply.slow)receive(source,reply);
    } catch(e) {
      finishCall(source,'The TV call ended. Check your connection before starting again.');
    } finally {
      clearTimeout(timeout);
      source.sending=false;
      if(source===live && source.packets.length)exchange(source);
    }
  }
  function pulse(source) {
    if(source!==live)return;
    const now=performance.now();
    if(!remote.hidden && now-source.lastPicture>2200)clearRemote();
    if(source.displayReady && source.voice && now-source.lastInput>1500) {
      source.micLost=true;
      microphone(source,false);
    }
    if(now-source.lastSent>=(source.displayReady && source.voice?180:90))exchange(source);
  }
  function interrupted(source) {
    if(source!==live)return;
    source.interrupted=true;
    source.listen=false;
    quiet(source);
    microphone(source,false);
  }
  async function prepareAudio(source) {
    if(!source.input && !source.invited)return;
    const audio=source.audio=new AudioContext();
    await audio.resume();
    if(source!==live)return;
    audio.onstatechange=()=>{if(audio.state!=='running')interrupted(source);};
    if(!source.input)return;
    await audio.audioWorklet.addModule('/companion/call-audio.js');
    if(source!==live)return;
    const processor=source.processor=new AudioWorkletNode(audio,'call-microphone',
      {channelCount:1,channelCountMode:'explicit',outputChannelCount:[1]});
    processor.onprocessorerror=()=>finishCall(source,'Microphone error. Start the call again.',true);
    processor.port.onmessage=({data:packet})=>{
      if(source!==live || packet.generation!==source.generation || !source.voice)return;
      processor.port.postMessage({ack:packet.generation});
      if(audio.currentTime-packet.at>=.25)return;
      source.lastInput=performance.now();
      const batch=source.packets;
      if(batch.length && batch[batch.length-1].sequence+1!==packet.sequence)batch.length=0;
      if(batch.length===3)batch.shift();
      batch.push(packet);
      exchange(source);
    };
    source.micSource=audio.createMediaStreamSource(source.stream);
    source.micSource.connect(processor);
    processor.connect(audio.destination); // Its output is silent.
  }
  camera.onclick=()=>{
    if(!available() || document.hidden || live)return;
    if(capture || $('mic').disabled)return note('Finish your voice request first.',true);
    if(!navigator.mediaDevices?.getUserMedia || !window.AudioContext || !window.AudioWorkletNode)
      return note('Open Companion directly in an updated browser with camera and microphone support.',true);
    check();
    const video=$('callLocal'), canvas=document.createElement('canvas');
    const source=live=pending={call:true,video,canvas,context:canvas.getContext('2d',{alpha:false}),
      abort:new AbortController(),generation:0,voice:false,listen:true,interrupted:false,playbackFailed:false,
      sounds:new Set(),playAt:0,packets:[]};
    note('');controls();
    startCall.hidden=false;
    videoOnly.hidden=true;
    startCall.disabled=mic.disabled=talkback.disabled=true;
    callEnd.textContent='Cancel';
    $('callBadge').textContent='Preview';
    $('callTime').textContent=duration.selectedOptions[0].textContent.split(' · ')[0];
    $('callInvite').hidden=false;
    $('callWarning').textContent='';
    mic.setAttribute('aria-pressed','false');
    mic.querySelector('span').textContent='Mic off';
    mic.hidden=false;
    sound.hidden=resume.hidden=true;
    room.classList.remove('onAir');
    room.showModal();
    callEnd.focus();
    callState('Allow camera and microphone access to preview. Nothing is on TV yet.');
    source.previewTimer=setTimeout(()=>finishCall(source,'Camera preview closed after two minutes.'),120000);
    openCamera(source,true);
  };
  videoOnly.onclick=()=>{
    if(!live?.call || live.stream || document.hidden)return;
    videoOnly.hidden=true;
    startCall.hidden=false;
    callState('Allow camera access to preview. Your microphone will stay off.');
    openCamera(live,false);
  };
  async function openCamera(source,voice) {
    const video=source.video;
    try {
      const stream=await navigator.mediaDevices.getUserMedia({
        video:{facingMode:{ideal:'user'},width:{ideal:1280},height:{ideal:720},frameRate:{ideal:15}},
        audio:voice && {echoCancellation:true,noiseSuppression:true,autoGainControl:true,channelCount:{ideal:1}}
      });
      if(source!==live) {stream.getTracks().forEach(t=>t.stop());return;}
      source.stream=stream;
      const [track]=stream.getVideoTracks();
      const [input]=stream.getAudioTracks();
      source.input=input;
      if(input) {
        input.enabled=false;
        input.onended=input.onmute=()=>{if(source===live)microphone(source,false);};
        input.onunmute=()=>{if(source===live)callControls(source);};
      }
      track.onended=track.onmute=()=>finishCall(source,'Camera interrupted. Start again when ready.');
      video.muted=video.playsInline=true;
      video.srcObject=stream;
      await video.play();
      if(source!==live)return;
      if(document.hidden || track.readyState==='ended')throw Error();
      microphone(source,true);
      startCall.disabled=talkback.disabled=false;
      callState('Only you can see this preview. The TV will hear you if your mic is on when you start.');
    } catch(e) {
      if(source!==live)return;
      if(voice && !source.stream) {
        mic.hidden=startCall.hidden=true;
        videoOnly.hidden=false;
        callState('Camera or microphone unavailable. Check browser permissions or try the camera without your mic.');
        return;
      }
      finishCall(source,e.name==='NotAllowedError'?
        'Camera blocked. Allow it in your browser’s site settings, then try again.':
        'Camera or microphone unavailable. Check other apps and try again.',true);
    }
  }
  startCall.onclick=async()=>{
    const source=live;
    if(!source?.call || source.id || startCall.disabled || document.hidden)return;
    source.invited=talkback.checked;
    startCall.disabled=talkback.disabled=true;
    callState('Connecting to Flight Wall…');
    try {
      await prepareAudio(source);
      if(source!==live)return;
      const meta=await post('call',{seconds:Number(duration.value),talkback:source.invited});
      if(source!==live || !meta.call || !meta.id || !meta.call_token) {
        if(meta.id)post('stop',{id:meta.id},{},{keepalive:true}).catch(()=>{});
        if(source===live)finishCall(source,'The TV could not confirm this call.',true);
        return;
      }
      clearTimeout(source.previewTimer);
      Object.assign(source,{id:meta.id,callToken:meta.call_token,fit:1,frames:0,work:0,since:performance.now()});
      delete meta.call_token;
      pending=null;
      room.classList.add('onAir');
      $('callInvite').hidden=startCall.hidden=true;
      callEnd.textContent='End call';
      bind(meta);
      if(source!==live)return;
      waitForTV(source);
      source.pulse=setInterval(()=>pulse(source),100);
      frame(source);
      exchange(source);
    } catch(e) {
      finishCall(source,'Couldn’t start the call. Check your connection and audio permissions.',true);
    }
  };
  mic.onclick=()=>{if(live?.call)microphone(live,!live.voice);};
  sound.onclick=()=>{
    if(!live?.call)return;
    live.listen=!live.listen;
    if(!live.listen)quiet(live);
    callControls(live);
  };
  resume.onclick=async()=>{
    const source=live;
    if(!source?.call || !source.audio)return;
    try {
      await source.audio.resume();
      if(source!==live)return;
      source.interrupted=source.audio.state!=='running';
      source.listen=!source.interrupted;
      callControls(source);
    } catch(e) {interrupted(source);}
  };
  callEnd.onclick=()=>{if(live?.call)finishCall(live,live.id?'Call ended.':'Camera preview closed.');};
  room.oncancel=event=>{event.preventDefault();callEnd.click();};
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden && live?.call)finishCall(live,'Call closed when you left Companion.');
  });
  function reset() {
    const id=live?.id;
    release();
    if(id)post('stop',{id},{},{keepalive:true}).catch(()=>{});
    pending?.abort?.();pending=null;
    clearPreview();bind(null);note('');
    duration.value='120';panel.open=album.open=false;first=true;
    boardStatus(null,performance.now());
  }
  function openSection(hash) {
    const target=hash==='#familyMedia'?album:hash==='#share-tv'?panel:null;
    if(!target || $('home').hidden)return;
    target.open=true;
    target.querySelector('summary').focus({preventScroll:true});
    target.scrollIntoView({block:'start'});
  }
  function draw(board,start) {
    if(first) {
      if(location.hash==='#share-tv' || location.hash==='#familyMedia')openSection(location.hash);
      else if(board.session.device==='desktop')panel.open=true;
      first=false;
    }
    boardStatus(board.boardState,start);
    sync(board.share,start);
  }
  window.familyShare={draw,reset,checkTransfer};
  window.addEventListener('pagehide',reset);
  window.addEventListener('pageshow',e=>{if(e.persisted)refresh();});
  window.addEventListener('hashchange',()=>openSection(location.hash));
  for(const link of document.querySelectorAll('#sharePrivacy a, #sendPhotos a[href="#share-tv"]')) {
    // Navigation to the same fragment won’t fire hashchange after manual collapse.
    link.onclick=()=>{if(location.hash===link.hash)openSection(link.hash);};
  }
  panel.addEventListener('toggle',()=>{
    if(!panel.open && live?.call)finishCall(live,'Call ended.');
    if(panel.open && !active)check();
  });
  setInterval(countdown,1000);
  setInterval(()=>{if((active || panel.open) && !live)check();},5000);
  if(data)draw(data,performance.now());
})();
