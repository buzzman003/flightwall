'use strict';
const $ = id => document.getElementById(id);
const tell = text => { $('notice').textContent=text; };
const node = (tag, text) => { const el=document.createElement(tag); el.textContent=text; return el; };
const labels = {queued:'Recipe email queued.',accepted:'Gmail accepted the recipe email.',
  unconfirmed:'Recipe email status unknown.',expired:'Recipe email expired.',unavailable:'Could not queue the recipe email.'};
let data, current, requestId, pending, capture, busy=false, session=0;
function clearPage() {
  session++;
  data=null;
  $('home').hidden=true;
  $('pair').hidden=false;
  $('editor').close();
  for(const id of ['route','flightDetails','ideas','meals','focus','zone']) $(id).replaceChildren();
  $('words').value='';
  $('who').textContent='Family';
  endVoice(false);
}
async function api(path, payload={}) {
  const seq=session, audio=path==='audio';
  const r=await fetch('/companion/'+path, {method:'POST', credentials:'same-origin', redirect:'error',
    headers:{'Content-Type':audio?'application/octet-stream':'application/json','X-Flight-Wall':'family'},
    body:audio?payload:JSON.stringify(payload)});
  const result=await r.json();
  if(seq!==session) throw Error('Please refresh the page.');
  if(r.status===401 || r.status===403) clearPage();
  if(!r.ok || result.error) throw Error(result.error || 'Could not reach Flight Wall.');
  return result;
}
function at(iso) {
  return new Date(iso).toLocaleString('en-US',{weekday:'short',hour:'numeric',minute:'2-digit',
      timeZone:data.timezone,timeZoneName:'short'});
}
function line(parent, title, value, important=false) {
  const el=node('div',''); el.className='metric'+(important?' important':'');
  el.append(node('span',title), node('strong',value));
  $(parent).append(el);
}
function draw(next) {
  const previous=data;
  data=next;
  $('pair').hidden=true; $('home').hidden=false;
  $('who').textContent=next.person;
  $('zone').textContent='Board time · '+next.timezone.replaceAll('_',' ');
  const b=next.buzz;
  $('route').textContent=b ? b.origin+' → '+b.destination : 'No trip to show';
  $('flightDetails').replaceChildren();
  if(b) {
    const event={scheduled_departure:'Departs · planned',scheduled_arrival:'Arrives · planned',
      gate_out:'Left gate',takeoff:'Took off',landing:'Landed',gate_in:'At gate'};
    line('flightDetails',b.number, b.phase.replaceAll('_',' '));
    if(b.event_at) line('flightDetails',event[b.event_kind]||'Flight update',at(b.event_at));
    if(b.tonight) line('flightDetails','Tonight',b.tonight);
    if(b.leave_conflict) line('flightDetails','VPS','Check conflicting leave times',true);
    else if(b.leave_at) line('flightDetails',b.leave_source==='brief'?'Leave home':'Leave plan',
      at(b.leave_at)+(b.leave_until?' – '+at(b.leave_until):''),true);
    if(b.report_at) line('flightDetails','Report · '+b.report_airport,at(b.report_at));
    if(b.next_at) line('flightDetails',b.next_number+' → '+b.next_destination,at(b.next_at));
  } else $('flightDetails').append(node('span','A current flight schedule is needed for this view.'));
  $('meals').replaceChildren();
  for(const [name,date] of [['Today',next.today],['Tomorrow',next.tomorrow]]) {
    const m=next.meals[date];
    line('meals',name,m ? [m.title,m.sides,m.ready_at && at(m.ready_at)].filter(Boolean).join(' · ') : 'Open');
  }
  if(next.recipe && labels[next.recipe]) $('meals').append(node('p',labels[next.recipe]));
  $('ideas').replaceChildren();
  for(const meal of next.options) {
    if(!meal.image && previous?.generation===next.generation)
      meal.image=previous.options.find(m=>m.number===meal.number)?.image;
    const card=node('button',''); card.className='meal';
    if(meal.image?.startsWith('data:image/png;base64,')) {
      const img=new Image(); img.alt='';img.src=meal.image;card.append(img);
    }
    card.append(node('span',meal.number+' · '+meal.title),node('small',meal.minutes+' min'));
    card.onclick=()=>edit('option',{number:meal.number});
    $('ideas').append(card);
  }
  $('choices').textContent=next.options.length?'Choosing a number queues the full recipe for Lisa.':
    'No numbered choices right now. You can still set your own dinner.';
  $('focus').textContent=next.photos ? (next.photos.mode==='only'?'Photos only':'Extra photos')+' until '+at(next.photos.until):'Usual rotation';
}
async function refresh(images=false) {
  if(busy) return;
  busy=true;
  try {
    let s=await api('state',{images});
    if(!images && s.options.length && s.generation!==data?.generation) s=await api('state',{images:true});
    draw(s);
  } catch(e) { if(data) clearPage(); tell(e.message); }
  finally { busy=false; }
}
$('connect').onsubmit=async e=>{
  e.preventDefault();
  try { await api('pair',{code:$('code').value}); $('code').value='';tell('');await refresh(true); }
  catch(err) {tell(err.message);}
};
$('logout').onclick=async()=>{
  try { await api('logout');clearPage();tell('This browser has been disconnected.'); }
  catch(e) {tell(e.message);}
};
$('refresh').onclick=()=>{tell('');refresh();};
function edit(action, values={}) {
  const names={appointment:'Add an appointment',timer:'Start a TV timer',shopping:'Add to shopping list',
    dinner:'Set dinner',option:'Choose dinner',only:'Photos only',more:'More family photos',normal:'Resume usual rotation'};
  if(action==='buzz') { $('buzz').scrollIntoView();return refresh(); }
  if(!Object.hasOwn(names,action)) return tell('Try one family request at a time, or use a quick control.');
  const chosen=data.options.find(m=>m.number===values.number);
  if(action==='option' && !chosen) return tell('That dinner option is unavailable. Check today’s choices.');
  const date=action==='appointment'||action==='dinner', moreToday=action==='more'&&!values.minutes;
  current={action, date:data.today,generation:data.generation,option:values.number,moreToday};
  requestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
  pending=null;
  const visible={title:date||action==='timer'||action==='shopping',sides:action==='dinner',
    date,clock:date,minutes:['appointment','timer','only','more'].includes(action)&&!moreToday};
  for(const [field,show] of Object.entries(visible)) {
    const label=$(field+'Label'); label.hidden=!show; label.querySelector('input').disabled=!show;
  }
  $('heading').textContent=names[action];
  $('sub').textContent=action==='option'?[chosen.title,chosen.sides].filter(Boolean).join(' · '):
    moreToday?'Increase photo frequency until midnight.':'';
  $('what').textContent=({dinner:'Main dish',shopping:'Item',timer:'Timer name'})[action]||'Name and activity';
  $('when').textContent=action==='dinner'?'Ready time (optional)':'Start time';
  $('title').required=visible.title;
  $('title').value=values.title||(action==='timer'?'Timer':'');
  $('sides').value=values.sides||'';
  $('day').min=data.today; $('day').max=action==='dinner'?data.tomorrow:'';
  $('day').value=values.day||data.today; $('day').required=date;
  $('clock').value=values.clock||''; $('clock').required=action==='appointment';
  $('minutes').max=['only','more'].includes(action)?240:1440;
  $('minutes').required=visible.minutes;
  $('minutes').value=values.minutes||({timer:5,appointment:60,only:120,more:120})[action]||'';
  $('issue').textContent='';
  $('explain').textContent=({appointment:'Board time · '+data.timezone+'. This creates a TV card only.',
    option:'Replaces today’s meal and queues its recipe for Lisa.',
    dinner:'Replaces dinner for this date. A photo is requested when the kids are home and generation is available.',
    timer:'Runs on Flight Wall.',shopping:'Uses the shared Flight Wall shopping list.',
    only:'The usual rotation returns automatically. Timers stay visible.',
    normal:'End the temporary photo request.'})[action]||'The normal photo privacy rules still apply.';
  $('apply').textContent=action==='option'?'Choose & email':'Send to TV';
  $('editor').showModal();
}
for(const button of document.querySelectorAll('[data-act]')) button.onclick=()=>edit(button.dataset.act);
$('close').onclick=()=>$('editor').close();
$('confirm').onsubmit=async event=>{
  event.preventDefault();
  if($('apply').disabled) return;
  const {action,option,date,generation,moreToday}=current;
  const title=$('title').value.trim(), minutes=Number($('minutes').value);
  let args={minutes:moreToday||action==='normal'?0:minutes};
  if(action==='appointment') args={title,time:$('clock').value,date:$('day').value,duration_minutes:minutes};
  if(action==='dinner') {
    args={title,date:$('day').value};
    if($('sides').value.trim()) args.sides=$('sides').value.trim();
    if($('clock').value) args.ready_time=$('clock').value;
  }
  if(action==='option') args={option,date,generation};
  if(action==='timer') args={title,minutes};
  if(action==='shopping') args={title};
  const signature=JSON.stringify(args);
  if(pending&&pending!==signature) return $('issue').textContent='Reopen the form to change a submitted request.';
  pending=signature;
  $('apply').disabled=true;
  try {
    const result=await api('apply',{action,...args,id:requestId,confirm:true});
    $('editor').close();$('words').value='';
    tell([result.display===false?'Saved. This card is hidden in settings.':'Saved on Flight Wall.',labels[result.recipe]].filter(Boolean).join(' '));
    await refresh();
  } catch(e) { $('issue').textContent=e.message; if(e.message.startsWith('Check your')) pending=null; }
  finally { $('apply').disabled=false; }
};
$('understand').onclick=async()=>{
  const text=$('words').value.trim().replace(/\s+/g,' ');
  if(!text) return tell('Type a request or tap the microphone.');
  $('understand').disabled=true;tell('Preparing an editable preview…');
  try { const {draft}=await api('interpret',{text});tell('');edit(draft.action,draft); }
  catch(e) {tell(e.message);}
  finally {$('understand').disabled=false;}
};
async function beginVoice() {
  $('mic').disabled=true;
  let stream,context;
  try {
    context=new AudioContext();
    await context.resume();
    stream=await navigator.mediaDevices.getUserMedia({audio:true,video:false});
    await context.audioWorklet.addModule('/companion/recorder.js');
    if(document.hidden||!data) throw Error();
    const source=context.createMediaStreamSource(stream), recorder=new AudioWorkletNode(context,'family-recorder');
    const buffer=new Float32Array(context.sampleRate*20);
    const rec=capture={context,stream,source,recorder,buffer,used:0};
    recorder.port.onmessage=e=>{
      if(capture!==rec)return;
      const chunk=e.data.subarray(0,buffer.length-rec.used);
      buffer.set(chunk,rec.used);rec.used+=chunk.length;
      if(rec.used>=buffer.length) endVoice(true);
    };
    source.connect(recorder);recorder.connect(context.destination);
    rec.timeout=setTimeout(()=>endVoice(true),20000);
    $('mic').classList.add('live');$('mic').setAttribute('aria-label','Stop and transcribe');
    $('record').textContent='Listening · tap to stop'; $('understand').disabled=true;
    tell('Tap the microphone to stop and transcribe.');
  } catch(e) {
    stream?.getTracks().forEach(track=>track.stop());context?.close();
    tell('Microphone unavailable. Allow it in browser settings or use keyboard dictation.');
  } finally { $('mic').disabled=false; }
}
async function endVoice(send) {
  const rec=capture;if(!rec)return;capture=null;
  clearTimeout(rec.timeout);rec.stream.getTracks().forEach(track=>track.stop());
  rec.source.disconnect();rec.recorder.disconnect();rec.context.close();
  $('mic').classList.remove('live');$('mic').setAttribute('aria-label','Start microphone');
  $('record').textContent='Tap to speak · 20 s max';$('understand').disabled=false;
  if(!send)return;
  const ratio=rec.context.sampleRate/16000;
  const samples=new Int16Array(Math.min(320000,Math.floor(rec.used/ratio)));
  if(samples.length<4000)return tell('Please hold the recording a little longer.');
  for(let i=0;i<samples.length;i++) {
    let sum=0, from=Math.floor(i*ratio), to=Math.max(from+1,Math.floor((i+1)*ratio));
    for(let j=from;j<to;j++) sum+=rec.buffer[j];
    samples[i]=Math.round(Math.max(-1,Math.min(1,sum/(to-from)))*32767);
  }
  $('mic').disabled=true;$('understand').disabled=true;tell('Transcribing…');
  try { const answer=await api('audio',samples.buffer);$('words').value=answer.text;tell('Check the text, then tap Preview request.'); }
  catch(e){tell(e.message);}
  finally {$('mic').disabled=false;$('understand').disabled=false;}
}
$('mic').onclick=()=>capture?endVoice(true):beginVoice();
document.addEventListener('visibilitychange',()=>{
  if(document.hidden) endVoice(false);else if(data&&!$('editor').open) refresh();
});
window.addEventListener('pagehide',()=>endVoice(false));
setInterval(()=>{if(!document.hidden && data && !capture && !$('editor').open)refresh();},90000);
refresh(true);
