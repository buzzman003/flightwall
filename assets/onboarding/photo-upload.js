'use strict';
(() => {
  const picker = $('photoFiles'), choose = $('choosePhotos'), send = $('uploadPhotos');
  const length = $('videoLength'), sound = $('videoSound'), volume = $('videoVolume');
  const note = message => { $('photoResult').textContent = message; };
  const time = seconds => seconds ? (seconds < 60 ? seconds + ' sec' :
    Math.floor(seconds / 60) + ' min' + (seconds % 60 ? ' ' + seconds % 60 + ' sec' : '')) : 'Full video';
  let media, batch = [], working = false, request, dirty = false;

  function updateControls() {
    choose.disabled = $('clearPhotos').disabled = working;
    $('sendActions').hidden = !batch.length;
    send.disabled = working || !batch.length;
    for (const button of $('videoList').querySelectorAll('button')) button.disabled = working;
    length.disabled = sound.disabled = working;
    volume.disabled = working || !sound.checked;
    $('volumeLevel').textContent = sound.checked ? volume.value + '%' : 'Muted';
    $('saveVideo').disabled = working || !dirty;
  }

  function clearQueue() {
    batch = [];
    picker.value = '';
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
    if (media && (media.seconds !== next.seconds || media.muted !== next.muted || media.volume !== next.volume))
      $('playbackStatus').textContent = dirty ? 'TV settings changed elsewhere. Save to use your choices.' : '';
    media = next;
    const video = media.videoEnabled;
    $('sendPhotos').hidden = false;
    $('mediaUnavailable').hidden = true;
    $('playback').hidden = !video;
    picker.accept = video ? 'image/*,video/*' : 'image/*';
    $('chooseLabel').textContent = video ? 'Choose photos & videos' : 'Choose photos';
    $('mediaLimits').textContent = video ?
      'Up to 8 files at once. MP4 or MOV videos up to 10 min and 256 MiB each.' :
      'Up to 8 photos at once. Video uploads are unavailable on this TV.';
    $('storageHint').textContent = 'Copies stay on the Flight Wall computer through weekly album refreshes. ' +
      'It keeps the newest 28 device photos' + (video ? ' and ' + media.slots + ' videos' : '') +
      ' across all paired devices. New uploads replace the oldest in each group.';
    if (!dirty) {
      length.value = String(media.seconds);
      sound.checked = !media.muted;
      volume.value = media.volume;
    }
    $('playbackSummary').textContent = time(media.seconds) + ' · ' + (media.muted ? 'Muted' : media.volume + '%');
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

  for (let seconds = 0; seconds <= 600; seconds += 10) length.add(new Option(time(seconds),seconds));
  $('savePlayback').oninput = $('savePlayback').onchange = () => {
    dirty = true;
    $('playbackStatus').textContent = '';
    updateControls();
  };
  $('savePlayback').onsubmit = event => {
    event.preventDefault();
    if (dirty) change({action:'video_settings',seconds:Number(length.value),muted:!sound.checked,
      volume:Number(volume.value)}, $('playbackStatus'), 'Saved for the family TV.');
  };

  choose.onclick = () => picker.click();
  $('clearPhotos').onclick = clearQueue;
  picker.onchange = () => {
    if (working || !picker.files.length) return;
    const files = Array.from(picker.files);
    clearQueue();
    $('videoStatus').textContent = '';
    if (files.length > 8) { note('Choose up to 8 files at a time.'); return; }
    for (const file of files) {
      const video = file.type.startsWith('video/') || /\.(mov|mp4|m4v)$/i.test(file.name);
      const row = node('li',''), info = node('div',''), status = node('small','Ready');
      const label = node('strong',file.name || (video ? 'Video' : 'Photo'));
      const size = node('span', file.size < 1048576 ? Math.ceil(file.size / 1024) + ' KiB' :
        (file.size / 1048576).toFixed(1) + ' MiB');
      info.append(label,status); row.append(info,size);
      $('mediaQueue').append(row);
      batch.push({file, video, status});
    }
    send.textContent = 'Send to TV';
    if (media && media.count + batch.filter(item => item.video).length > media.slots)
      note('The TV keeps ' + media.slots + ' videos. New videos will replace the oldest.');
    updateControls();
  };

  async function jpeg(file) {
    if (file.size > 32000000 || !/^image\/(jpe?g|png|heic|heif|webp|avif)$/i.test(file.type))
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
      await image.decode();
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
      return blob;
    } finally {
      image.close?.(); canvas.width = canvas.height = 0;
    }
  }
  // A raw file body keeps the local filename out of requests. Wait for the
  // server's final save receipt even after every byte has reached the board.
  function upload(body, video, status) {
    return new Promise((resolve,reject) => {
      const xhr = request = new XMLHttpRequest();
      xhr.open('POST', video ? '/companion/video' : '/companion/photo');
      xhr.setRequestHeader('Content-Type', video ? 'application/octet-stream' : 'image/jpeg');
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
      note('Sending ' + (index + 1) + ' of ' + files.length + '. Keep this page open.');
      try {
        if (video && !media.videoEnabled) throw Error('Video uploads are unavailable.');
        if (video && !/\.(mov|mp4|m4v)$/i.test(file.name) &&
            !/^video\/(mp4|quicktime|x-m4v)$/i.test(file.type)) throw Error('Choose an MP4 or MOV.');
        if (video && file.size > 256 * 1048576) throw Error('Trim this video to 256 MiB or less.');
        const body = video ? file : await jpeg(file).catch(() => { throw Error('Try a smaller JPEG.'); });
        if (!active()) return;
        const result = await upload(body,video,status);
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
      note(files.length === 1 ? 'Saved to the TV album.' : files.length + ' files saved to the TV album.');
    }
    updateControls();
  };

  window.familyMedia = {draw, reset};
  if (data) draw(data.media);
})();
