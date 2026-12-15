'use strict';
// Temporary TV handoff only. The separate album uploader owns saved media.
(() => {
  const panel=$('share-tv'), file=$('shareFile'), duration=$('shareDuration');
  const choose=$('shareChoose'), paste=$('sharePaste'), screen=$('shareScreen');
  const send=$('shareSend'), stop=$('shareStop'), clear=$('shareClear');
  const visual=$('shareVisual'), caption=$('shareCaption'), status=$('shareStatus');
  const liveCapable=!!navigator.mediaDevices?.getDisplayMedia;
  const MiB=1024*1024;
  let active=null, live=null, pending=null, preview=null, previewURL=null;
  let changed=0, checking=false, first=true;
  const retry='Can’t check TV status. Retrying…';

  screen.hidden=!liveCapable;
  paste.hidden=!navigator.clipboard?.read;
  $('shareSupport').textContent=liveCapable?
    'Choose a tab, window or screen and keep this page open. For just one area, use Live share area in the Windows tray. Sound stays off.':
    'The TV plays videos without sound. For live sharing, open this page in a supported desktop browser.';

  function note(text,problem=false) {
    status.classList.toggle('problem',problem);
    status.textContent=text;
  }
  function controls() {
    for(const el of [choose,paste,screen,send,clear,duration])el.disabled=!!pending;
    $('shareOptions').hidden=!!active;
    $('shareActive').hidden=!active;
    $('sharePreview').hidden=!preview;
    $('shareSources').hidden=$('shareSupport').hidden=$('shareLimits').hidden=!!preview;
    panel.classList.toggle('sharing',!!active);
    stop.disabled=!!pending;
  }
  function clearPreview() {
    if(previewURL)URL.revokeObjectURL(previewURL);
    preview=previewURL=null;
    visual.replaceChildren();
    caption.textContent='';
    file.value='';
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
    $('shareSubtitle').textContent=active?'Sharing now':'Temporary · Separate from the album';
    $('sharePlaying').textContent=active?{photo:'Photo on TV',video:'Video on TV · Muted loop',
      live:'Screen on TV · Muted'}[active.kind]:'';
    controls();
    countdown();
  }
  function countdown() {
    if(!active)return;
    const seconds=active.until?Math.ceil((Date.parse(active.until)-Date.now())/1000):null;
    $('shareTime').textContent=seconds===null?'Until dismissed':
      Math.floor(Math.max(0,seconds)/60)+':'+String(Math.max(0,seconds)%60).padStart(2,'0');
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
      if(path==='frame' && response.status===429)return {slow:true};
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
    try { sync((await post('state',{})).share,start); }
    catch(e) { if(data && active && start>=changed)note(retry,true); }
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
  choose.onclick=()=>file.click();
  file.onchange=()=>{ const item=file.files[0];if(item)prepare(()=>item); };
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
       event.code!=='KeyS' || event.repeat || !data || $('home').hidden || $('editor').open ||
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
    source.stream.getTracks().forEach(t=>t.stop());
    source.video.srcObject=null;
  }
  async function end(message='Sharing stopped.') {
    if(!active || pending)return;
    const job=pending={}, id=active.id;
    release();
    controls();
    note('Stopping…');
    try {
      await post('stop',{id});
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
      const scale=Math.min(1,1920*source.fit/Math.max(w,h),1080*source.fit/Math.min(w,h));
      const width=Math.max(1,Math.round(w*scale)),height=Math.max(1,Math.round(h*scale));
      if(canvas.width!==width || canvas.height!==height) {canvas.width=width;canvas.height=height;}
      context.drawImage(video,0,0,width,height);
      const encode=q=>new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',q));
      let blob=await encode(.82);
      if(blob?.size>MiB)blob=await encode(.62);
      if(blob?.size>MiB)blob=await encode(.44);
      if(source!==live)return;
      if(!blob || blob.size>MiB)throw Error();
      const timeout=setTimeout(()=>source.abort.abort(),5000);
      try {
        const result=await post('frame',blob,{'X-Share-ID':source.id},{signal:source.abort.signal});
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
        if(cost>42)source.fit=Math.max(2/3,source.fit-1/6);
        else if(cost<20)source.fit=Math.min(1,source.fit+1/6);
        $('sharePlaying').textContent='Live · '+width+' × '+height+' · Sending '+fps+' fps';
        source.since=finished;source.work=source.frames=0;
      }
      source.timer=setTimeout(()=>frame(source),Math.max(0,1000/30-spent));
    } catch(e) {
      if(source===live)end('The screen connection ended. Select Share screen to start again.');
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
  function reset() {
    const id=live?.id;
    release();
    if(id)post('stop',{id},{},{keepalive:true}).catch(()=>{});
    pending?.abort?.();pending=null;
    clearPreview();bind(null);note('');
    duration.value='120';panel.open=false;first=true;
  }
  function draw(board,start) {
    if(first) {
      panel.open=location.hash==='#share-tv' || board.session.device==='desktop';
      if(location.hash==='#share-tv')panel.scrollIntoView({block:'start'});
      first=false;
    }
    sync(board.share,start);
  }
  window.familyShare={draw,reset};
  window.addEventListener('pagehide',reset);
  window.addEventListener('pageshow',e=>{if(e.persisted)refresh();});
  window.addEventListener('hashchange',()=>{if(location.hash==='#share-tv')panel.open=true;});
  document.querySelector('#sendPhotos a[href="#share-tv"]').onclick=()=>{panel.open=true;};
  panel.addEventListener('toggle',()=>{if(panel.open && !active)check();});
  setInterval(countdown,1000);
  setInterval(()=>{if(active && !live)check();},5000);
  if(data)draw(data,performance.now());
})();
