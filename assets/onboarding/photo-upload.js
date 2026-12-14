'use strict';
(() => {
  const byId = id => document.getElementById(id);
  const picker = byId('photoFiles'), choose = byId('choosePhotos'), send = byId('uploadPhotos');
  const note = message => { byId('photoResult').textContent = message; };
  const clear = () => { picker.value = ''; send.disabled = true; };
  choose.addEventListener('click', () => picker.click());
  picker.addEventListener('change', () => {
    const n = picker.files.length;
    if (n < 1 || n > 8) { clear(); note('Choose between 1 and 8 photos.'); return; }
    send.disabled = false;
    note(n + (n === 1 ? ' photo ready.' : ' photos ready.'));
  });
  // Empty the native file input on logout, including a replaced browser session.
  new MutationObserver(() => {
    if (byId('home').hidden) { clear(); note(''); byId('sendPhotos').open = false; }
  }).observe(byId('home'), {attributes:true, attributeFilter:['hidden']});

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
  send.addEventListener('click', async () => {
    const batch = Array.from(picker.files), paired = session;
    if (send.disabled || !batch.length || batch.length > 8) return;
    clear(); choose.disabled = true;
    let n = 0;
    try {
      for (const file of batch) {
        note('Sending photo ' + (n+1) + ' of ' + batch.length + '…');
        const body = await jpeg(file);
        if (paired !== session || byId('home').hidden) return;
        const res = await fetch('/companion/photo', {method:'POST', credentials:'same-origin',
          redirect:'error', headers:{'Content-Type':'image/jpeg','X-Flight-Wall':'family'}, body});
        if (paired !== session) return;
        if (res.status === 401) { clearPage(); return; }
        if (!res.ok || !(await res.json()).saved) throw Error('Couldn’t save this photo.');
        n++;
      }
      if (paired === session) note(n === 1 ? 'Photo saved to the TV album.' : n+' photos saved to the TV album.');
    } catch (_) {
      if (paired === session) note(n + ' of ' + batch.length + ' saved. Check the connection and try a JPEG.');
    } finally { choose.disabled = false; }
  });
})();
