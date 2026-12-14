'use strict';
const $ = id => document.getElementById(id);
const tell = text => { $('notice').textContent=text; };
const node = (tag, text) => { const el=document.createElement(tag); el.textContent=text; return el; };
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
const labels = {queued:'Recipe email queued.',accepted:'Gmail accepted the recipe email.',
  unconfirmed:'Recipe email status unknown.',expired:'Recipe email expired.',unavailable:'Could not queue the recipe email.'};
let data, current, requestId, pending, capture, busy=false, session=0, menu, receivedAt;
function clearPage() {
  session++;
  data=null;menu=undefined;current=null;
  window.showInspirationNudge?.(null);
  $('expiry').hidden=true;$('pairing').open=false;$('renewCode').value='';
  $('renewStatus').textContent='';$('recipe').replaceChildren();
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
function updateCountdown() {
  if(!data?.session)return;
  const seconds=data.session.remaining - Math.floor((performance.now()-receivedAt)/1000);
  $('expiry').hidden=seconds>60*86400;
  const days=Math.ceil(seconds/86400);
  $('expiry').textContent=seconds<=0?'Pair again':days<2?'Pairing ends in <24h':'Pairing · '+days+' days left';
  $('expiry').setAttribute('aria-label','Browser pairing · '+$('expiry').textContent);
}
$('expiry').onclick=()=>{
  $('pairing').open=true;$('pairing').scrollIntoView({block:'center'});
};
$('renew').onsubmit=async e=>{
  e.preventDefault();
  if(busy)return;
  busy=true;
  try {
    await api('renew',{code:$('renewCode').value});
    $('renewCode').value='';$('renewStatus').textContent='Renewed for 365 days.';
  } catch(err) { $('renewStatus').textContent=err.message; return; }
  finally { busy=false; }
  await refresh();
};
function draw(next) {
  const previous=data;
  data=next;
  $('pair').hidden=true; $('home').hidden=false;
  const device=next.session.device==='tablet'?'Tablet / iPad':'Phone';
  const name=next.person==='lisa'?'Lisa':'Chris';
  $('who').textContent=name+' · '+(next.session.device==='tablet'?'Tablet':'Phone');
  window.showInspirationNudge?.(next.person, next.inspirationOffer);
  receivedAt=performance.now();
  $('sessionInfo').textContent='Paired until '+new Date(next.session.expires*1000).toLocaleDateString('en-US',{dateStyle:'long'});
  $('renewHelp').textContent='In Setup → Helpful connections → Family phone companion, choose '+name+' and '+device+', then Create pairing code.';
  updateCountdown();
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
    line('meals',name,m ? [m.title,m.sides,m.ready_at && at(m.ready_at)].filter(Boolean).join(' · ') : 'No meal selected');
  }
  const today=next.menuDate===next.today;
  $('todayMenu').setAttribute('aria-pressed',String(today));
  $('tomorrowMenu').setAttribute('aria-pressed',String(!today));
  if(next.recipe && labels[next.recipe]) $('meals').append(node('p',(today?'Today':'Tomorrow')+' · '+labels[next.recipe]));
  $('ideas').replaceChildren();
  for(const meal of next.options) {
    if(!meal.image && previous?.generation===next.generation)
      meal.image=previous.options.find(m=>m.number===meal.number)?.image;
    const card=node('button',''); card.className='meal';
    if(meal.image?.startsWith('data:image/png;base64,')) {
      const img=new Image(); img.alt='';img.src=meal.image;card.append(img);
    }
    const chosen=next.meals[next.menuDate];
    const selected=chosen?.title===meal.title && (chosen.sides||'')===(meal.sides||'');
    card.append(node('small',(selected?'✓ Selected':'Option '+meal.number)+' · '+meal.minutes+' min'),
      node('span',meal.title));
    if(meal.sides)card.append(node('em',meal.sides));
    card.append(node('b','View recipe →'));
    if(selected)card.classList.add('selected');
    card.onclick=()=>edit('option',{number:meal.number});
    $('ideas').append(card);
  }
  $('choices').textContent=next.options.length?
    (next.menuSource==='generated'?'From Flight Wall':'Family cookbook')+' · Serves '+next.options[0].servings+
    (today&&next.todayClosed?' · Dinner closed. Recipes only.':next.menuSource==='local'?' · Fixed recipes. Check ingredients.':' · Preview before you choose.'):
    'Meal ideas are off. You can still set your own dinner.';
  $('focus').textContent=next.photos ? (next.photos.mode==='only'?'Photos only':'Extra photos')+' until '+at(next.photos.until):'Usual rotation';
}
async function refresh(images=false, day=menu) {
  if(busy) return;
  busy=true;
  $('todayMenu').disabled=$('tomorrowMenu').disabled=true;
  try {
    let s=await api('state',{images,menu:day});
    if(data && data.today!==s.today && day!==undefined) {
      day=undefined;s=await api('state',{images:true});
    } else if(!images && s.options.length && s.generation!==data?.generation)
      s=await api('state',{images:true,menu:day});
    menu=day;
    draw(s);
  } catch(e) {
    if(data && data.session.remaining*1000<=performance.now()-receivedAt)clearPage();
    tell(e.message);
  }
  finally { busy=false;$('todayMenu').disabled=$('tomorrowMenu').disabled=false; }
}
$('todayMenu').onclick=()=>refresh(true,'today');
$('tomorrowMenu').onclick=()=>refresh(true,'tomorrow');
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
async function edit(action, values={}) {
  if(!data || $('editor').open)return;
  if(action==='option' && values.day) {
    if(![data.today,data.tomorrow].includes(values.day))return tell('Choose today or tomorrow.');
    if(values.day!==data.menuDate)await refresh(true,values.day===data.today?'today':'tomorrow');
    if(!data || data.menuDate!==values.day)return tell('Check the selected menu day.');
  }
  const names={appointment:'Add an appointment',timer:'Start a TV timer',shopping:'Add to shopping list',
    dinner:'Set dinner',option:'Choose dinner',only:'Photos only',more:'More family photos',normal:'Resume usual rotation'};
  if(action==='buzz') { $('buzz').scrollIntoView();return refresh(); }
  if(!Object.hasOwn(names,action)) return tell('Try one family request at a time, or use a quick control.');
  const chosen=data.options.find(m=>m.number===values.number);
  if(action==='option' && !chosen) return tell('That dinner option is unavailable. Check today’s choices.');
  const date=action==='appointment'||action==='dinner', moreToday=action==='more'&&!values.minutes;
  const menuLabel=data.menuDate===data.today?'Today':'Tomorrow';
  const closed=action==='option' && data.todayClosed && data.menuDate===data.today;
  current={action, date:data.menuDate,generation:data.generation,option:values.number,moreToday};
  requestId=newId();
  pending=null;
  const visible={title:date||action==='timer'||action==='shopping',sides:action==='dinner',
    date,clock:date,minutes:['appointment','timer','only','more'].includes(action)&&!moreToday};
  for(const [field,show] of Object.entries(visible)) {
    const label=$(field+'Label'); label.hidden=!show; label.querySelector('input').disabled=!show;
  }
  $('preview').textContent=action==='option'?menuLabel+' · Option '+chosen.number:'Review change';
  $('heading').textContent=action==='option'?chosen.title:names[action];
  $('sub').textContent=action==='option'?[chosen.sides,chosen.minutes+' min','Serves '+chosen.servings].filter(Boolean).join(' · '):
    moreToday?'Increase photo frequency until midnight.':'';
  $('what').textContent=({dinner:'Main dish',shopping:'Item',timer:'Timer name'})[action]||'Name and activity';
  $('when').textContent=action==='dinner'?'Ready time (optional)':'Start time';
  $('title').required=visible.title;
  $('title').value=values.title||(action==='timer'?'Timer':'');
  $('sides').value=values.sides||'';
  $('day').min=data.today; $('day').max=action==='dinner'?data.tomorrow:'';
  $('day').value=values.day||(action==='dinner'?(data.todayClosed?data.tomorrow:data.menuDate):data.today); $('day').required=date;
  $('clock').value=values.clock||''; $('clock').required=action==='appointment';
  $('minutes').max=['only','more'].includes(action)?240:1440;
  $('minutes').required=visible.minutes;
  $('minutes').value=values.minutes||({timer:5,appointment:60,only:120,more:120})[action]||'';
  $('issue').textContent='';
  $('explain').textContent=({appointment:'Board time · '+data.timezone+'. This creates a TV card only.',
    option:closed?'Today’s dinner window has ended.':menuLabel+' · Confirm to set this meal and queue the recipe email for Lisa.',
    dinner:'Replaces dinner for this date. A photo is requested when the kids are home and generation is available.',
    timer:'Runs on Flight Wall.',shopping:'Uses the shared Flight Wall shopping list.',
    only:'The usual rotation returns automatically. Timers stay visible.',
    normal:'End the temporary photo request.'})[action]||'The normal photo privacy rules still apply.';
  $('apply').textContent=action==='option'?'Choose & email':'Send to TV';
  $('apply').hidden=closed;
  $('apply').disabled=action==='option';
  $('close').textContent=action==='option'?'Back':'Cancel';
  $('recipe').hidden=action!=='option';$('recipe').replaceChildren();
  $('editor').showModal();
  $('editor').scrollTop=0;
  if(action!=='option')return;
  const selection=current;
  $('recipe').textContent='Opening recipe…';
  try {
    const {option,date,generation}=selection;
    const recipe=await api('recipe',{option,date,generation});
    if(current!==selection || !$('editor').open)return;
    $('recipe').replaceChildren();
    showIngredients(selection,recipe);
    const directions=node('ol','');
    for(const text of recipe.steps)directions.append(node('li',text));
    $('recipe').append(node('h3','Directions'),directions);
    $('apply').disabled=closed;
  } catch(e) { if(current===selection)$('recipe').textContent=e.message; }
}
function showIngredients(selection,recipe) {
  const {option,date,generation}=selection, menuKey={option,date,generation};
  const panel=node('section',''), note=node('p',''), list=node('ul',''), tools=node('div','');
  panel.className='groceries';note.className='hint';note.setAttribute('role','status');
  const rows=recipe.ingredients.map(text=>{
    const row=node('li',''),control=node('div','');
    row.append(node('span',text),control);list.append(row);
    return control;
  });
  panel.append(node('h3','Ingredients'),tools,note,list);
  $('recipe').append(panel);
  const active=()=>current===selection && $('editor').open && panel.isConnected;
  const states={added:'✓ Added',existing:'✓ Already on list',pending:'Adding…',unconfirmed:'Check Alexa'};
  let state=recipe.shopping, timer, revision=0, writing=false;
  function button(title,action,index) {
    const el=node('button',title);
    el.type='button';
    if(index!==undefined)el.setAttribute('aria-label',title+' · '+recipe.ingredients[index]);
    el.onclick=()=>update(action,index);
    return el;
  }
  function render() {
    clearTimeout(timer);
    if(!active())return;
    if(!state) {note.textContent='Shopping controls unavailable. Reopen this recipe to try again.';return;}
    const pending=state.items.includes('pending'), added=state.items.includes('added');
    panel.classList.toggle('gathered',state.gathered);
    tools.replaceChildren();
    const done=state.items.some(Boolean)?'Everything gathered':'Have everything';
    if(state.gathered)tools.append(node('strong','✓ Everything gathered'),button('Edit checklist','reopen'));
    else tools.append(node('strong','Alexa shopping list'),button(done,'gathered'));
    const notes=[];
    if(state.items.includes('unconfirmed'))notes.push('Check Alexa for unconfirmed items before adding them by hand.');
    if(!state.gathered && !state.ready)notes.push('Alexa is offline. Keep Flight Wall open on the TV and try again shortly.');
    if(state.items.includes('unavailable'))notes.push('An item couldn’t be added. Retry it or check Alexa.');
    if(state.mailUnavailable)notes.push('List email unavailable. Check the Alexa app.');
    else if(added||pending||!state.gathered && state.ready)
      notes.push('List email for Lisa · 15 min after the last new ingredient. Keep Flight Wall open on the TV.');
    note.textContent=notes.join(' ');
    rows.forEach((control,i)=>{
      const status=state.items[i];
      control.replaceChildren();
      if(status && states[status]) {
        const badge=node('span',states[status]);badge.className=status;
        control.append(badge);
      } else if(!state.gathered && state.ready) {
        control.append(button(status==='unavailable'?'Retry add':'+ Add to shopping list','ingredient',i));
      }
    });
    if(!state.gathered && rows.length>5)list.after(bottom);
    bottom.hidden=state.gathered;
    bottom.disabled=false;
    bottom.textContent=done;
    if(pending || !state.ready && !state.gathered)timer=setTimeout(()=>update(),pending?3500:15000);
  }
  async function update(action,index) {
    if(!active() || writing)return;
    if(!action && document.hidden) {timer=setTimeout(()=>update(),5000);return;}
    const seq=++revision;
    if(action) {
      writing=true;
      for(const el of panel.querySelectorAll('button'))el.disabled=true;
    }
    try {
      const result=action?await api('apply',{action,...menuKey,index,confirm:true,id:newId()}):await api('recipe',menuKey);
      if(!active() || seq!==revision)return;
      state=result.shopping;
      render();
    } catch(e) {
      if(!active() || seq!==revision)return;
      note.textContent=e.message+' Reopen the recipe to check your list.';
      for(const el of panel.querySelectorAll('button'))el.disabled=true;
    } finally {if(action)writing=false;}
  }
  const bottom=button('Have everything','gathered');
  bottom.className='wide';
  render();
}
for(const button of document.querySelectorAll('[data-act]')) button.onclick=()=>edit(button.dataset.act);
$('close').onclick=()=>$('editor').close();
$('confirm').onsubmit=async event=>{
  event.preventDefault();
  if($('apply').disabled || $('apply').hidden) return;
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
    await refresh(false,action==='dinner'?(args.date===data.today?'today':'tomorrow'):menu);
  } catch(e) { $('issue').textContent=e.message; if(e.message.startsWith('Check your')) pending=null; }
  finally { $('apply').disabled=false; }
};
$('understand').onclick=async()=>{
  const text=$('words').value.trim().replace(/\s+/g,' ');
  if(!text) return tell('Type a request or tap the microphone.');
  $('understand').disabled=true;tell('Preparing an editable preview…');
  try { const {draft}=await api('interpret',{text});tell('');await edit(draft.action,draft); }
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
    const start=performance.now();
    const tick=()=>{ $('record').textContent='Listening · '+Math.max(0,20-Math.floor((performance.now()-start)/1000))+'s left'; };
    tick();rec.countdown=setInterval(tick,500);$('understand').disabled=true;
    tell('Tap the microphone to stop and transcribe.');
  } catch(e) {
    stream?.getTracks().forEach(track=>track.stop());context?.close();
    tell('Microphone unavailable. Allow it in browser settings or use keyboard dictation.');
  } finally { $('mic').disabled=false; }
}
async function endVoice(send) {
  const rec=capture;if(!rec)return;capture=null;
  clearTimeout(rec.timeout);clearInterval(rec.countdown);rec.stream.getTracks().forEach(track=>track.stop());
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
setInterval(updateCountdown,60000);
refresh(true);
