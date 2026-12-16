'use strict';
// This recorder owns a new local stream. No call, TV, album or dictation
// media is used here. Only the Send button can upload a reviewed draft.
(() => {
  const panel=$('family-notes'), room=$('noteRoom'), stage=$('noteStage');
  const voice=$('noteVoice'), video=$('noteVideo'), camera=$('noteCamera');
  const record=$('noteRecord'), stop=$('noteStop'), again=$('noteAgain'), send=$('noteSend');
  const cancel=$('noteCancel'), expiry=$('noteExpiry'), playback=$('notePlayback');
  const list=$('notesList'), empty=$('notesEmpty'), refreshButton=$('notesRefresh');
  const limit=64*1024*1024, maxTime=120000;
  let draft=null, revision=0, removing=false, first=true;

  function message(text,problem=false) {
    const el=$(room.open?'noteInfo':'noteStatus');
    el.classList.toggle('problem',problem);
    el.textContent=text;
  }
  function rowFor(note) {
    const row=document.createElement('li');
    const title=node('span',note.kind==='voice'?'Voice message':'Video message');
    title.append(node('small','Sent '+at(note.created)),node('small',
      note.until?'Expires '+at(note.until):'Until acknowledged'));
    const remove=node('button','Remove'), keep=node('button','Keep');
    remove.type=keep.type='button';
    keep.hidden=true;
    function confirmRemoval(value) {
      row.classList.toggle('confirming',value);
      keep.hidden=!value;
      remove.textContent=value?'Remove now':'Remove';
      (value?keep:remove).focus();
    }
    keep.onclick=()=>confirmRemoval(false);
    remove.onclick=async()=>{
      if(removing || !row.isConnected)return;
      if(keep.hidden)return confirmRemoval(true);
      const paired=session;
      removing=refreshButton.disabled=true;
      revision++;
      remove.disabled=keep.disabled=true;
      message('Removing…');
      try {
        const result=await api('note-remove',{id:note.id});
        if(session!==paired)return;
        if(!result.ok)throw Error('Couldn’t remove the message.');
        row.remove();
        message('Message removed.');
      } catch(e) {
        if(session===paired)message('Couldn’t confirm removal. Refresh to check your messages.',true);
      } finally {
        if(session===paired) {
          removing=refreshButton.disabled=keep.disabled=remove.disabled=false;
          reload();
        }
      }
    };
    row.append(title,keep,remove);
    return row;
  }
  async function reload() {
    if(!panel.open || !data || document.hidden || draft || removing)return;
    const request=++revision;
    refreshButton.disabled=true;
    try {
      const result=await api('note-state');
      if(request!==revision || !data)return;
      const rows=result.notes.map(rowFor);
      list.replaceChildren(...rows);
      empty.hidden=!!rows.length;
      empty.textContent='No messages from you are in rotation.';
    } catch(e) {
      if(request===revision) {
        empty.hidden=false;
        empty.textContent='Couldn’t check your messages. Tap Refresh to try again.';
        list.replaceChildren();
      }
    } finally {
      if(request===revision)refreshButton.disabled=false;
    }
  }
  function draw() {
    if(!data)return;
    if(first && location.hash==='#family-notes' && !panel.open) {
      panel.open=true;
      panel.scrollIntoView({block:'start'});
    } else if(!refreshButton.disabled && !list.querySelector('.confirming'))reload();
    first=false;
  }
  function formatTime(ms) {
    const secs=Math.min(120,Math.floor(ms/1000));
    return Math.floor(secs/60)+':'+String(secs%60).padStart(2,'0');
  }
  function clock(ms) {
    $('noteClock').textContent=formatTime(ms)+' / 2:00';
  }
  function controls(phase) {
    draft.phase=phase;
    const ready=phase==='ready', recording=phase==='recording', sending=phase==='sending';
    const review=phase==='review' || sending;
    room.classList.toggle('recording',recording);
    stage.hidden=review;
    playback.hidden=$('noteDelivery').hidden=!review;
    record.hidden=recording || review;
    record.disabled=!ready;
    stop.hidden=!recording;
    again.hidden=send.hidden=!review;
    again.disabled=send.disabled=expiry.disabled=sending;
    send.textContent=sending?'Sending…':'Send to TV';
    cancel.textContent=sending?'Cancel send':review?'Discard':'Cancel';
    $('noteBadge').textContent=recording?'Recording':ready?'Ready':'Preview';
  }
  function stopCapture(job) {
    clearTimeout(job.timeout);
    clearInterval(job.tick);
    clearInterval(job.meter);
    if(job.recorder?.state==='recording')job.recorder.stop();
    job.stream?.getTracks().forEach(track=>track.stop());
    job.context?.close().catch(()=>{});
    job.context=job.stream=null;
    camera.srcObject=null;
  }
  function close(text='',problem=false) {
    if(!draft)return;
    const job=draft;
    draft=null;
    job.upload?.abort();
    stopCapture(job);
    job.player?.pause();
    playback.replaceChildren();
    if(job.url)URL.revokeObjectURL(job.url);
    job.blob=null;
    job.chunks.length=0;
    room.close();
    message(text,problem);
  }
  function discard() {
    if(!draft)return;
    const sending=draft.phase==='sending';
    close(sending?'Send interrupted. Check Your messages before trying again.':'Unsent recording discarded.',sending);
    if(sending)reload();
  }
  function waveform(samples) {
    const canvas=$('noteWave'), ctx=canvas.getContext('2d');
    const reduce=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    ctx.clearRect(0,0,canvas.width,canvas.height);
    for(let i=0;i<41;i++) {
      const x=36+i*16;
      const amount=samples && !reduce?Math.abs(samples[i*6]-128)/128:0;
      const base=12+Math.sin(i*Math.PI/40)**2*(24+18*Math.cos(i*1.8));
      const height=Math.min(164,base+amount*210);
      ctx.fillStyle=samples?'#ffb998':'#87d8ed';
      ctx.fillRect(x-4,100-height/2,8,height);
    }
  }
  function voiceMeter(job) {
    // Local, silent level display. Recording also works without Web Audio.
    try {
      const audio=job.context=new AudioContext();
      const analyser=audio.createAnalyser();
      analyser.fftSize=256;
      audio.createMediaStreamSource(job.stream).connect(analyser);
      const samples=new Uint8Array(analyser.fftSize);
      job.meter=setInterval(()=>{
        analyser.getByteTimeDomainData(samples);
        waveform(samples);
      },90);
    } catch(e) {waveform();}
  }
  function review(job) {
    if(job!==draft)return;
    clearTimeout(job.timeout);
    if(!job.bytes || job.duration<500)return close('Try a longer recording of at least one second.',true);
    const player=job.player=document.createElement(job.kind==='voice'?'audio':'video');
    job.blob=new Blob(job.chunks,{type:job.chunks[0].type||job.recorder.mimeType});
    job.chunks.length=0;
    job.recorder=null;
    player.controls=player.playsInline=player.disablePictureInPicture=true;
    player.setAttribute('controlslist','nodownload');
    player.setAttribute('aria-label','Play your message before sending');
    player.onerror=()=>{
      if(job===draft && job.phase==='review')close('Couldn’t play the preview. Try recording again.',true);
    };
    player.src=job.url=URL.createObjectURL(job.blob);
    playback.append(player);
    controls('review');
    message('Play it back before sending. Only you have this recording so far.');
    player.focus();
  }
  function finish(job) {
    if(!job || job!==draft || job.phase!=='recording')return;
    job.duration=Math.min(maxTime,performance.now()-job.started);
    clock(job.duration);
    controls('finishing');
    message('Preparing your preview…');
    stopCapture(job);
    job.timeout=setTimeout(()=>{if(job===draft)close('Couldn’t prepare your preview. Try again.',true);},10000);
  }
  function begin(job) {
    if(!job || job.phase!=='ready' || document.hidden)return;
    // The two-minute recording allowance starts here, not at the permission prompt.
    clearTimeout(job.timeout);
    const audioOnly=job.kind==='voice';
    const types=audioOnly?['audio/webm;codecs=opus','audio/mp4','audio/webm']:
      ['video/webm;codecs=vp8,opus','video/mp4','video/webm'];
    const mimeType=types.find(type=>MediaRecorder.isTypeSupported(type));
    if(!mimeType)return close('This browser can’t record WebM or MP4. Try an updated browser.',true);
    try {
      const mic=job.stream.getAudioTracks()[0];
      if(!mic || job.stream.getTracks().some(track=>track.readyState!=='live'||track.muted))throw Error();
      mic.enabled=true;
      const options={mimeType,audioBitsPerSecond:96000};
      if(!audioOnly)options.videoBitsPerSecond=1800000;
      const encoder=job.recorder=new MediaRecorder(job.stream,options);
      encoder.ondataavailable=event=>{
        if(job!==draft || !event.data.size)return;
        job.bytes+=event.data.size;
        if(job.bytes>limit)return close('This recording exceeded 64 MiB. Try a shorter message.',true);
        job.chunks.push(event.data);
      };
      encoder.onstop=()=>{
        if(job!==draft)return;
        if(job.phase==='finishing')review(job);
        else close('Recording interrupted. Nothing was sent.',true);
      };
      encoder.onerror=()=>{if(job===draft)close('Recording failed. Check your device and try again.',true);};
      encoder.start(1000);
      job.started=performance.now();
      controls('recording');
      message('Recording on this device. Tap Stop to review.');
      stop.focus();
      job.tick=setInterval(()=>clock(performance.now()-job.started),200);
      job.timeout=setTimeout(()=>finish(job),maxTime);
      if(audioOnly)voiceMeter(job);
    } catch(e) {close('Couldn’t start the recording. Please try again.',true);}
  }
  async function open(kind) {
    if(!data || draft || document.hidden || $('editor').open || $('callRoom').open)return;
    if(removing)return message('Wait for removal to finish before recording.');
    if(capture || $('mic').disabled)return message('Finish your voice request first.',true);
    if(!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder?.isTypeSupported || !room.showModal)
      return message('Use an updated browser with microphone and recording support.',true);
    const filming=kind==='video';
    const job=draft={kind,bytes:0,chunks:[]};
    message('');
    clock(0);
    $('noteTitle').textContent=filming?'Video message':'Voice message';
    camera.hidden=!filming;
    $('noteWave').hidden=filming;
    if(!filming)waveform();
    controls('opening');
    room.showModal();
    cancel.focus();
    const device=filming?'camera and microphone':'microphone';
    message('Allow '+device+' access. Recording starts when you tap Record.');
    job.timeout=setTimeout(()=>{if(job===draft)close('Preview timed out. Nothing was sent.');},120000);
    try {
      const stream=await navigator.mediaDevices.getUserMedia({
        video:filming && {facingMode:{ideal:'user'},width:{ideal:1280},height:{ideal:720},frameRate:{ideal:24}},
        audio:{echoCancellation:true,noiseSuppression:true,channelCount:{ideal:1}}
      });
      if(job!==draft) {stream.getTracks().forEach(track=>track.stop());return;}
      job.stream=stream;
      if(!stream.getAudioTracks().length || filming && !stream.getVideoTracks().length)throw Error();
      stream.getAudioTracks()[0].enabled=false;
      for(const track of stream.getTracks()) {
        track.onended=track.onmute=()=>{
          if(job===draft && job.stream && (job.phase==='recording'||track.readyState==='ended'))
            close('Recording interrupted. Nothing was sent.',true);
        };
      }
      if(filming) {
        camera.muted=true;
        camera.srcObject=stream;
        await camera.play();
      }
      if(job!==draft)return;
      if(document.hidden)return discard();
      controls('ready');
      message('Tap Record when ready. Keep the page visible until you send.');
      record.focus();
    } catch(e) {
      if(job===draft)close('Check '+device+' access for this browser, then try again.',true);
    }
  }
  send.onclick=async()=>{
    const job=draft;
    if(!job || job.phase!=='review' || !job.blob || document.hidden)return;
    job.player.pause();
    controls('sending');
    message('Sending to Flight Wall. Keep this page open.');
    const upload=job.upload=new AbortController();
    job.timeout=setTimeout(()=>upload.abort(),180000);
    try {
      const response=await fetch('/companion/note-send',{
        method:'POST',credentials:'same-origin',redirect:'error',signal:upload.signal,
        headers:{'X-Flight-Wall':'family','Content-Type':'application/octet-stream',
          'X-Note-Kind':job.kind,'X-Note-Expiry':expiry.value},
        body:job.blob
      });
      if(job!==draft)return;
      if(response.status===401 || response.status===403)return clearPage();
      const result=await response.json();
      if(job!==draft)return;
      if(!response.ok || !result.ok) {
        controls('review');
        return message(result.error||'Couldn’t send your message. Try again.',true);
      }
      close('Sent. Your message will play when its card comes up.');
      reload();
    } catch(e) {
      if(job===draft)discard();
    } finally {clearTimeout(job.timeout);}
  };
  function reset() {
    revision++;
    first=true;
    close();
    removing=refreshButton.disabled=panel.open=false;
    list.replaceChildren();
    message('');
    empty.hidden=false;
    empty.textContent='Checking for messages…';
    expiry.value='2h';
  }
  function newMessage(kind) {
    expiry.value='2h';
    open(kind);
  }
  voice.onclick=()=>newMessage('voice');
  video.onclick=()=>newMessage('video');
  record.onclick=()=>begin(draft);
  stop.onclick=()=>finish(draft);
  cancel.onclick=discard;
  again.onclick=()=>{
    if(!draft || draft.phase!=='review')return;
    const kind=draft.kind;
    close();
    open(kind);
  };
  room.oncancel=event=>{event.preventDefault();discard();};
  // Keep the Share to TV clipboard shortcut inactive inside the recorder.
  room.onpaste=event=>event.stopPropagation();
  room.onkeydown=event=>{
    if(event.ctrlKey && event.shiftKey && event.code==='KeyS')event.stopPropagation();
  };
  refreshButton.onclick=()=>{message('');reload();};
  panel.addEventListener('toggle',()=>{if(panel.open)reload();else discard();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)discard();});
  window.addEventListener('pagehide',reset);
  window.addEventListener('hashchange',()=>{if(location.hash==='#family-notes')panel.open=true;});
  window.familyNotes={draw,reset};
  if(data)draw();
})();
