'use strict';
(() => {
  const picker = $('photoFiles'), choose = $('choosePhotos'), send = $('uploadPhotos');
  const picks = mediaPicker('album', choose, picker, queue);
  const subtitle = $('albumSubtitle').textContent;
  const length = $('videoLength'), sound = $('videoSound'), volume = $('videoVolume');
  const soundMode = prefs => prefs.muted ? 'muted' : prefs.first_only ? 'first' : 'always';
  const note = message => { $('photoResult').textContent = message; };
  const time = seconds => seconds ? (seconds < 60 ? seconds + ' sec' :
    Math.floor(seconds / 60) + ' min' + (seconds % 60 ? ' ' + seconds % 60 + ' sec' : '')) : 'Full video';
  let media, batch = [], working = false, request, dirty = false;
  const recent = [];
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

  function updateControls() {
    picks.disable(working);
    $('clearPhotos').disabled = working;
    $('albumSubtitle').textContent = working && batch.length ? 'Saving to the family album…' :
      batch.length ? 'Saved album · ' + batch.length + ' ready to save' : subtitle;
    window.familyShare?.checkTransfer?.();
    $('sendActions').hidden = !batch.length;
    send.disabled = working || !batch.length;
    for (const button of $('videoList').querySelectorAll('button')) button.disabled = working;
    length.disabled = sound.disabled = working;
    const muted = sound.value === 'muted';
    volume.disabled = working || muted;
    $('volumeLevel').textContent = muted ? 'Muted' : volume.value + '%';
    $('videoSoundHint').textContent = sound.value === 'first' ?
      'Each new video plays with sound on its first turn. Later turns are muted, even when the video resumes.' :
      muted ? 'All family album videos play silently.' : 'Family album videos play with sound every time.';
    $('saveVideo').disabled = working || !dirty;
  }

  function clearQueue() {
    batch = [];
    picks.reset();
    $('mediaQueue').replaceChildren();
    note('');
    updateControls();
  }

  function reset() {
    request?.abort();
    request = media = undefined;
    working = dirty = false;
    clearQueue();
    $('sendPhotos').hidden = $('mediaUnavailable').hidden = true;
    $('myVideos').open = $('playback').open = $('mediaStorage').open = false;
    $('videoList').replaceChildren();
    for (const id of ['videoCount','videoStatus','playbackSummary','playbackStatus']) $(id).textContent = '';
  }

  function draw(next) {
    if (!next?.enabled) {
      reset();
      $('mediaUnavailable').hidden = false;
      $('mediaUnavailable').textContent = 'Turn on family photos in Flight Wall setup to add to the album.';
      return;
    }
    if (media && (media.seconds !== next.seconds || soundMode(media) !== soundMode(next) || media.volume !== next.volume))
      $('playbackStatus').textContent = dirty ? 'TV settings changed elsewhere. Save to use your choices.' : '';
    media = next;
    const video = media.videoEnabled;
    $('sendPhotos').hidden = false;
    $('mediaUnavailable').hidden = true;
    $('playback').hidden = !video;
    picker.accept = video ? 'image/*,video/*' : 'image/*';
    $('albumRecordVideo').hidden = !video;
    $('mediaLimits').textContent = 'Select a whole batch. HEIC up to 64 MiB. ' + (video ?
      'MP4 or MOV up to 20 min and 2 GiB each.' : 'Video uploads are unavailable on this TV.');
    $('storageHint').textContent = 'The mini PC keeps TV copies and rotates older uploads back in. ' +
      'Weekly refreshes leave them in place. Keep your originals for full quality. ' +
      'If space runs low, new uploads stop and your existing copies stay safe.';
    if (!dirty) {
      length.value = String(media.seconds);
      sound.value = soundMode(media);
      volume.value = media.volume;
    }
    $('playbackSummary').textContent = time(media.seconds) + ' · ' + (media.muted ? 'Muted' :
      media.volume + (media.first_only ? '% first play' : '% every play'));
    const clips = media.uploads || [];
    $('myVideos').hidden = !clips.length;
    $('videoCount').textContent = String(clips.length);
    $('videoList').replaceChildren();
    for (const clip of clips) {
      const row = node('li',''), info = node('div','');
      const stamp = new Date(clip.added * 1000).toLocaleString('en-US', {
        month:'short', day:'numeric', hour:'numeric', minute:'2-digit', second:'2-digit', timeZone:data.timezone});
      const duration = time(Math.ceil(clip.duration));
      info.append(node('strong', stamp),node('small', duration + (clip.hasAudio ? ' · Audio track' : ' · Silent')));
      const remove = node('button','Remove');
      remove.setAttribute('aria-label', 'Remove video added ' + stamp);
      remove.onclick = () => {
        if (!working && confirm('Remove the ' + duration + ' video added ' + stamp +
            ' from Flight Wall for everyone? The original stays on your device.')) {
          change({action:'remove_video', key:clip.key}, $('videoStatus'), 'Video removed.');
        }
      };
      row.append(info,remove);
      $('videoList').append(row);
    }
    updateControls();
  }

  async function change(values, status, message) {
    if (working) return;
    const paired = session;
    working = true;
    updateControls();
    status.textContent = 'Saving…';
    try {
      const result = await api('apply',{...values,confirm:true,id:newId()});
      if (paired !== session) return;
      if (!result.saved || !result.media) throw Error('Refresh and check the TV settings.');
      if (values.action === 'video_settings') dirty = false;
      draw(result.media);
      status.textContent = message;
    } catch (error) {
      if (paired === session) status.textContent = error.message;
    } finally {
      if (paired === session) { working = false; updateControls(); }
    }
  }

  for (let seconds = 0; seconds <= 1200; seconds += 10) length.add(new Option(time(seconds),seconds));
  $('savePlayback').oninput = $('savePlayback').onchange = () => {
    dirty = true;
    $('playbackStatus').textContent = '';
    updateControls();
  };
  $('savePlayback').onsubmit = event => {
    event.preventDefault();
    if (dirty) change({action:'video_settings',seconds:Number(length.value),
      muted:sound.value === 'muted',first_only:sound.value === 'first',
      volume:Number(volume.value)}, $('playbackStatus'), 'Saved for the family TV.');
  };

  $('clearPhotos').onclick = clearQueue;
  function canQueue(kind) {
    return !!media?.enabled && !working && !$('home').hidden && (kind === 'photo' || !!media.videoEnabled);
  }
  function queue(files) {
    if (!canQueue('photo') || !files.length) return false;
    if (!batch.length) clearQueue();
    $('videoStatus').textContent = '';
    let skipped = 0;
    for (const file of files) {
      const video = file.type.startsWith('video/') || /\.(mov|mp4|m4v)$/i.test(file.name);
      if (video ? !media.videoEnabled : !file.type.startsWith('image/') &&
          !/\.(jpe?g|png|heic|heif|webp|avif)$/i.test(file.name)) {
        skipped++;
        continue;
      }
      const row = node('li',''), info = node('div',''), status = node('small','Ready');
      const label = node('strong',file.name || (video ? 'Video' : 'Photo'));
      const size = node('span', file.size < 1048576 ? Math.ceil(file.size / 1024) + ' KiB' :
        (file.size / 1048576).toFixed(1) + ' MiB');
      info.append(label,status); row.append(info,size);
      $('mediaQueue').append(row);
      batch.push({file, video, status});
    }
    send.textContent = 'Save to album';
    note(skipped ? skipped + ' skipped. ' + (media.videoEnabled ? 'Choose photos or MP4/MOV videos.' : 'Choose photos only.') :
      batch.length + (batch.length === 1 ? ' file ready.' : ' files ready. Keep this page open while they upload.'));
    if (media && media.count + batch.filter(item => item.video).length > media.slots)
      note('Only ' + (media.slots - media.count) + ' video slots left. Existing videos are kept.');
    $('mediaQueue').scrollTop = $('mediaQueue').scrollHeight;
    updateControls();
    return skipped < files.length;
  }

  async function photo(file) {
    // Some phone pickers send an empty MIME type, or deliver a JPEG under
    // the original HEIC name. Read the container before trusting the label.
    const header = new Uint8Array(await file.slice(0,12).arrayBuffer());
    const brand = String.fromCharCode(...header.slice(4));
    if (/^ftyp(heic|heix|hevc|hevx|heim|heis|mif1|msf1)$/.test(brand)) {
      if (file.size > 64 * 1048576) throw Error('This HEIC is over 64 MiB.');
      return {body:file, type:'image/heic'};
    }
    if (file.size > 64 * 1048576 || (!/^image\/(jpe?g|png|heic|heif|webp|avif)$/i.test(file.type)
        && !(header[0] === 255 && header[1] === 216)))
      throw Error('Choose a smaller still photo.');
    let image;
    if (typeof createImageBitmap === 'function') {
      try { image = await createImageBitmap(file, {imageOrientation:'from-image'}); } catch (_) {}
    }
    if (!image) {
      image = new Image();
      image.src = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(Error('Couldn’t open photo.'));
        reader.readAsDataURL(file);
      });
      try { await image.decode(); } catch (_) { throw Error('Couldn’t open this still image.'); }
    }
    const canvas = document.createElement('canvas');
    try {
      const w = image.width, h = image.height;
      if (!w || !h || w*h > 65000000) throw Error('Choose a smaller photo.');
      const scale = Math.min(1,3840/Math.max(w,h),2160/Math.min(w,h));
      canvas.width = Math.round(w*scale); canvas.height = Math.round(h*scale);
      const ctx = canvas.getContext('2d', {alpha:false});
      ctx.drawImage(image,0,0,canvas.width,canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve,'image/jpeg',.91));
      if (!blob || blob.size > 12*1024*1024) throw Error('Choose a smaller photo.');
      return {body:blob, type:'image/jpeg'};
    } finally {
      image.close?.(); canvas.width = canvas.height = 0;
    }
  }
  // A raw file body keeps the local filename out of requests. Wait for the
  // server's final save receipt even after every byte has reached the board.
  function upload(body, type, video, status) {
    return new Promise((resolve,reject) => {
      const xhr = request = new XMLHttpRequest();
      xhr.open('POST', video ? '/companion/video' : '/companion/photo');
      xhr.setRequestHeader('Content-Type', type);
      xhr.setRequestHeader('X-Flight-Wall','family');
      xhr.responseType = 'json';
      xhr.upload.onprogress = event => {
        if (event.lengthComputable) status.textContent = 'Sending ' + Math.floor(event.loaded * 100 / event.total) + '%';
      };
      xhr.upload.onload = () => { status.textContent = video ? 'Preparing video on TV…' : 'Saving…'; };
      xhr.onerror = xhr.onabort = () => reject(Error('Connection interrupted. Try again.'));
      xhr.onload = () => resolve(xhr);
      xhr.send(body);
    });
  }

  send.onclick = async () => {
    const files = batch, paired = session;
    const active = () => files === batch && paired === session && !$('home').hidden;
    if (working || !media?.enabled || !files.length || !active()) return;
    working = true;
    updateControls();
    const failed = [];
    for (const [index, item] of files.entries()) {
      const {file, video, status} = item;
      status.className = '';
      status.textContent = 'Preparing…';
      const list = $('mediaQueue');
      list.scrollTop += status.closest('li').getBoundingClientRect().top - list.getBoundingClientRect().top;
      note('Sending ' + (index + 1) + ' of ' + files.length + '. Keep this page open.');
      try {
        if (video && !media.videoEnabled) throw Error('Video uploads are unavailable.');
        if (video && !/\.(mov|mp4|m4v)$/i.test(file.name) &&
            !/^video\/(mp4|quicktime|x-m4v)$/i.test(file.type)) throw Error('Choose an MP4 or MOV.');
        if (video && file.size > 2 * 1024 ** 3) throw Error('Trim this video to 2 GiB or less.');
        const {body,type} = video ? {body:file,type:'application/octet-stream'} : await photo(file);
        let result;
        // Stay below the paired-browser limit even with very fast Wi-Fi.
        for (let attempt = 0; attempt < 2; ++attempt) {
          if (!active()) return;
          while (recent.length && performance.now() - recent[0] >= 61000) recent.shift();
          if (attempt || recent.length >= 55) {
            status.textContent = 'Queue paused briefly. Resuming automatically…';
            await wait(attempt ? 61000 : 61000 - (performance.now() - recent[0]));
            if (!active()) return;
          }
          recent.push(performance.now());
          result = await upload(body,type,video,status);
          if (result.status !== 429) break;
        }
        if (!active()) return;
        if (result.status === 401 || result.status === 403) {
          clearPage();
          tell('Family access changed. Refresh before sending more files.');
          return;
        }
        if (result.status !== 200 || !result.response?.saved)
          throw Error(result.response?.error || 'Couldn’t confirm this upload. Try again.');
        if (result.response.media) draw(result.response.media);
        status.textContent = 'Saved';
        status.className = 'saved';
      } catch (error) {
        if (!active()) return;
        status.textContent = error.message;
        status.className = 'failed';
        failed.push(item);
      }
    }
    request = undefined;
    working = false;
    batch = failed;
    if (failed.length) {
      send.textContent = failed.length === 1 ? 'Retry 1 file' : 'Retry ' + failed.length + ' files';
      note((files.length - failed.length) + ' of ' + files.length + ' saved. Check the marked files.');
    } else {
      clearQueue();
      note(files.length === 1 ? 'Saved to the family album.' : files.length + ' files saved to the family album.');
    }
    updateControls();
  };

  window.familyMedia = {draw, reset, canQueue, queue};
  if (data) draw(data.media);
})();
