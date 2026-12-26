'use strict';
const $ = id => document.getElementById(id);
const tell = text => { $('notice').textContent=text; };
const node = (tag, text) => { const el=document.createElement(tag); el.textContent=text; return el; };
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
const labels = {queued:'Recipe email queued for Lisa.',accepted:'Gmail accepted Lisa’s recipe email.',
  unconfirmed:'Recipe email status unknown.',expired:'Recipe email expired.',unavailable:'Could not queue the recipe email.'};
let data, current, requestId, pending, capture, busy=false, session=0, menu, receivedAt;
let pantryDirty=false, checkingPantry=false, pantryPage=[], pantryFeedback='', pantryBatch=0;
const pantryAnswers=new Map(), weeklyAnswers=new Set();
let pickTimer, pickAttempts=0;
// Keep each native picker tied to the panel and pairing that opened it.
// The unrestricted file picker offers a route outside the OS photo library.
function mediaPicker(prefix, gallery, picker, consume) {
  const pairs = [[gallery,picker], ...[['TakePhoto','PhotoInput'],['RecordVideo','VideoInput'],['Browse','FilesInput']]
    .map(([button,input])=>[$(prefix+button), $(prefix+input)])];
  for(const [button,input] of pairs) {
    button.onclick=()=>{
      if(button.disabled || button.hidden || !data || $('home').hidden)return;
      const paired=session;
      input.value='';
      input.onchange=()=>{
        const files=Array.from(input.files);
        input.value='';
        if(files.length && paired===session && data && !$('home').hidden)consume(files);
      };
      input.click();
    };
  }
  return {
    disable(value){for(const [button] of pairs)button.disabled=value;},
    reset(){for(const [,input] of pairs){input.onchange=null;input.value='';}}
  };
}
function clearPage() {
  drawFlightReport(null);
  session++;
  window.familyMedia?.reset?.();
  window.familyShare?.reset();
  window.familyNotes?.reset();
  showWakeControls(null);
  shopping.reset();
  unpack.reset();
  data=null;menu=undefined;current=null;
  window.showInspirationNudge?.(null);
  $('expiry').hidden=true;$('pairing').open=false;$('renewCode').value='';
  $('renewStatus').textContent='';$('recipe').replaceChildren();
  $('home').hidden=true;
  $('pair').hidden=false;
  $('editor').close();
  $('disconnectPrompt').close();
  for(const id of ['route','flightDetails','ideas','meals','focus','zone','weekRows','favoriteRows','favoriteCount','planCount','favoriteStatus']) $(id).replaceChildren();
  $('favorites').open=$('planner').open=false;
  drawYesterday(null);
  $('pantry').open=false;$('pantry').hidden=true;pantryDirty=checkingPantry=false;
  pantryAnswers.clear();weeklyAnswers.clear();pantryPage=[];pantryFeedback='';pantryBatch=0;
  clearTimeout(pickTimer);pickAttempts=0;
  $('pickProgress').hidden=true;
  for(const id of ['pickCount','pickHeading','pickHint'])$(id).textContent='';
  $('pickMeter').value=0;
  for(const id of ['menuDate','pantryCount','pantryItems']) $(id).replaceChildren();
  $('heading').textContent=$('sub').textContent=$('preview').textContent='';
  $('words').value='';
  $('who').textContent='Family';
  endVoice(false);
}
async function api(path, payload={}, signal) {
  const seq=session, audio=path==='audio';
  const r=await fetch('/companion/'+path, {method:'POST', credentials:'same-origin', redirect:'error',signal,
    headers:{'Content-Type':audio?'application/octet-stream':'application/json','X-Flight-Wall':'family'},
    body:audio?payload:JSON.stringify(payload)});
  const result=await r.json();
  if(seq!==session) throw Error('Please refresh the page.');
  if(r.status===401 || r.status===403) clearPage();
  if(!r.ok || result.error) throw Error(result.error || 'Could not reach Flight Wall.');
  return result;
}
async function listRequest(path,payload) {
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),20000);
  try {return await api(path,payload,controller.signal);}
  catch(e) {if(controller.signal.aborted)throw Error('Flight Wall took too long to reply.');throw e;}
  finally {clearTimeout(timeout);}
}
function at(iso) {
  return new Date(iso).toLocaleString('en-US',{weekday:'short',hour:'numeric',minute:'2-digit',
      timeZone:data.timezone,timeZoneName:'short'});
}

// Monthly layout review. Only a fixed section name goes to this board.
function observeSections() {
  const sections={'shopping-list':'shopping',buzz:'flight','share-tv':'share','family-notes':'notes',
    requests:'requests',table:'dinner',pantry:'pantry',favorites:'favorites',planner:'planner',familyMedia:'album'};
  const selector=Object.keys(sections).map(id=>'#'+id).join(',');
  const last=new Map();
  document.addEventListener('click',event=>{
    if(!event.isTrusted || document.hidden || !data || $('home').hidden)return;
    const control=event.target.closest?.('summary,button,select,input[type=checkbox]');
    if(!control || control.disabled || (control.tagName==='SUMMARY' && control.parentElement.open))return;
    const section=sections[control.closest(selector)?.id];
    if(!section)return;
    const tick=performance.now(), previous=last.get(section);
    last.set(section,tick);
    if(previous!==undefined && tick-previous<30000)return;
    // Best effort, independent of the clicked control and of session refresh.
    fetch('/companion/usage',{method:'POST',credentials:'same-origin',redirect:'error',
      headers:{'Content-Type':'application/json','X-Flight-Wall':'family'},
      body:JSON.stringify({section})}).catch(()=>{});
  },true);
}
observeSections();

let wakeTimer, wakeUntil=0;
function showWakeControls(options) {
  const mini=$('wakeMini'), button=$('wakeDesktop');
  clearTimeout(wakeTimer);
  $('wakeControls').hidden=!options;
  mini.hidden=$('wakeHelp').hidden=!options?.miniUrl;
  if(options?.miniUrl)mini.href=options.miniUrl;
  else mini.removeAttribute('href');
  if(!options) {
    wakeUntil=0;
    $('wakeStatus').textContent='';
    return;
  }
  wakeUntil=Math.max(wakeUntil,Date.now()+options.retryAfter*1000);
  function tick() {
    const left=Math.ceil((wakeUntil-Date.now())/1000);
    button.disabled=left>0;
    button.textContent=left>0?'Wait '+left+'s':'Wake desktop';
    if(left>0)wakeTimer=setTimeout(tick,1000);
  }
  tick();
}
$('wakeDesktop').onclick=async()=>{
  if(data?.person!=='chris'||!data.desktopWake||$('wakeDesktop').disabled)return;
  const seq=session;
  showWakeControls({...data.desktopWake,retryAfter:30});
  $('wakeStatus').textContent='Sending wake signal…';
  try {
    await listRequest('wake-desktop',{id:newId(),confirm:true});
    if(seq===session)$('wakeStatus').textContent='Signal sent. Give the desktop a moment to wake.';
  } catch(error) {
    if(seq===session)$('wakeStatus').textContent=error.message;
  }
};
function line(parent, title, value, important=false, dessert='') {
  const el=node('div',''); el.className='metric'+(important?' important':'');
  const text=node('strong',value);
  if(dessert)text.append(node('small','Dessert · '+dessert));
  el.append(node('span',title),text);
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
function dayName(day) {
  if(day===data.today)return 'Today';
  if(day===data.tomorrow)return 'Tomorrow';
  return new Date(day+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric'});
}
function menuDate(day) {
  const when=new Date(day+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'long',month:'short',day:'numeric'});
  return (day===data.today?'Today · ':day===data.tomorrow?'Tomorrow · ':'')+when;
}
function recipeRef(selection) {
  const {option,date,generation,saved}=selection;
  return saved?{saved,date}:{option,date,generation};
}
function menuChoices(board) {
  return [...board.options,board.favoritePick,board.leftoverPick].filter(Boolean);
}
function currentPick() {
  // An existing dinner can move the next pick to tomorrow before the daily cutoff.
  if(!data)return null;
  const target=data.todayClosed||data.meals[data.today]?data.tomorrow:data.today;
  return target===data.menuDate?data.pantryPick:null;
}
function choiceLabel(meal) {
  const role=meal.number===3 && data.pantryPick?.active?' · Pantry pick':
    meal.number===5?' · Favorite':meal.number===6?' · Leftover idea':'';
  return 'Option '+meal.number+role+(meal.dessert===true?' · Dessert':'');
}
function pickStatus(pick) {
  return pick.pending?'Updating option 3…':Math.min(10,Math.max(0,pick.progress))+'/10 pantry updates';
}
function schedulePickCheck(delay) {
  if(!currentPick())return;
  clearTimeout(pickTimer);
  pickTimer=setTimeout(async()=>{
    if(!currentPick() || document.hidden)return;
    if(busy || capture || checkingPantry || document.querySelector('dialog[open]')) {
      schedulePickCheck(10000);
      return;
    }
    pickAttempts++;
    await refresh();
  },delay);
}
function drawPickProgress() {
  clearTimeout(pickTimer);
  const pick=currentPick();
  $('pickProgress').hidden=!pick;
  if(!pick) {pickAttempts=0;return;}
  $('pickHeading').textContent=pick.active?'Option 3 · Pantry pick':'Option 3';
  $('pickCount').textContent=pickStatus(pick);
  $('pickMeter').value=pick.pending?10:pick.progress;
  $('pickHint').textContent=pick.pending?'We’ll check for the new recipe automatically.':
    'Confirm 10 foods you have to refresh option 3. Check amounts before cooking.';
  if(!pick.pending)pickAttempts=0;
  // Briefly check for the replacement, then return to ordinary page refreshes.
  else if(pickAttempts<8)schedulePickCheck(6000);
}
$('pickRefresh').onclick=async()=>{
  if(busy)return;
  pickAttempts=0;
  $('pickCount').textContent='Checking option 3…';
  const paired=session;
  if(!await refresh(true) && paired===session)$('pickCount').textContent='Couldn’t update. Try again.';
};
function photo(meal) {
  const src=meal.image?.startsWith('data:image/png;base64,')?meal.image:meal.cover;
  if(!src || !(src.startsWith('data:image/png;base64,') || /^\/companion\/cookbook\/(?:\d{2}|d(?:0[1-9]|1\d|2[0-4]))\.png$/.test(src)))return null;
  const img=new Image();img.alt='';img.src=src;
  return img;
}
function control(label,click,style='') {
  const el=node('button',label);el.type='button';el.className=style;el.onclick=click;
  return el;
}
const shopping=(()=>{
  const panel=$('shopping-list'), summary=$('shopSummary'), original=summary.textContent;
  const sections=$('shopSections'), status=$('shopStatus'), hint=$('shopNotice');
  const storeHelp=$('shopStoreHelp'), help=storeHelp.textContent;
  const stores=[...$('stores').querySelectorAll('button')];
  let view=null, timer, countTimer, revision=0, writing=false, first=true, subtitle=original;
  function updateCount(count) {
    clearTimeout(countTimer);
    const known=Number.isSafeInteger(count) && count>=0;
    subtitle=known?count+(count===1?' item on Alexa':' items on Alexa'):original;
    if(!panel.open)summary.textContent=subtitle;
    if(known)countTimer=setTimeout(()=>updateCount(null),120000);
  }
  function feedback(text,problem=false) {
    status.classList.toggle('problem',problem);
    status.textContent=text;
  }
  function reset() {
    revision++;
    clearTimeout(timer);
    panel.open=writing=false;
    first=true;
    view=null;
    sections.replaceChildren();
    updateCount(null);
    storeHelp.textContent=help;
    hint.textContent='';
    feedback('');
    lock(false);
    for(const button of stores)button.removeAttribute('aria-pressed');
  }
  function lock(value) {
    for(const button of panel.querySelectorAll('button'))button.disabled=value;
    panel.setAttribute('aria-busy',String(value));
  }
  function draw(result) {
    const store=stores.find(el=>el.dataset.store===result.store);
    if(!store||!Array.isArray(result.sections))throw Error('Refresh the shopping list.');
    const items=result.sections.flatMap(section=>section.items);
    const changed=view?.store!==result.store || JSON.stringify(view.sections)!==JSON.stringify(result.sections);
    if(changed) {
      const next=document.createDocumentFragment();
      for(const group of result.sections) {
        if(!group.items.length)continue;
        const heading=node('h3',group.name), list=node('ul','');
        heading.append(node('small',String(group.items.length)));
        next.append(heading,list);
        for(const item of group.items) {
          const row=node('li',''), name=node('span',item.name);
          const source={alexa:'Alexa',local:'Flight Wall',both:'Both lists'}[item.source]||'';
          const clickable=!!item.id && !item.pending;
          const line=clickable?control('',()=>load({store:result.store,check:item.id},item.name)):node('div','');
          line.className='shopItem';
          if(clickable) {
            line.setAttribute('role','checkbox');
            line.setAttribute('aria-checked','false');
            line.setAttribute('aria-label','Check off '+item.name+' · '+source);
          } else line.classList.add(item.pending?'pending':'readOnly');
          line.append(name,node('small',item.pending?'Syncing…':clickable?source:'View only'));
          row.append(line);list.append(row);
        }
      }
      if(!items.length)next.append(node('p',result.complete?'Nothing left on the list.':'No items available yet.'));
      sections.replaceChildren(next);
    }
    view=result;
    for(const button of stores)button.setAttribute('aria-pressed',String(button===store));
    const alexa=items.filter(row=>row.source==='alexa'||row.source==='both').length;
    updateCount(result.connected && result.complete?alexa:null);
    if(panel.open)summary.textContent=items.length+(items.length===1?' item':' items')+' total · '+store.textContent;
    storeHelp.textContent=(result.store==='sams'?'Fort Walton Beach':'Destin')+
      ' · Shared store preference. Sections are approximate.';
    hint.textContent=result.message||(!result.connected?'Alexa is offline. Showing available items.':
      !result.complete?'Still syncing. Some items may be missing.':'');
  }
  async function load(args={},name='',quiet=false) {
    if(writing || !panel.open || !data || document.hidden)return;
    clearTimeout(timer);
    const seq=++revision, changing=!!(args.check||args.save);
    if(changing) {writing=true;lock(true);}
    if(!quiet)feedback(args.check?'Checking off '+name+'…':args.save?'Saving your store…':'Checking the list…');
    try {
      const result=await listRequest('groceries',args);
      if(seq!==revision)return;
      const hadPending=view?.sections.some(group=>group.items.some(item=>item.pending));
      draw(result);
      if(args.check || (hadPending && !result.sections.some(group=>group.items.some(item=>item.pending))))
        schedulePickCheck(2500);
      if(!quiet || status.classList.contains('problem') || status.textContent.startsWith('Syncing ')) {
        if(args.check) {
          const item=result.sections.flatMap(group=>group.items).find(item=>item.id===args.check);
          feedback(item?.pending?'Syncing '+name+'…':item?'Check the status of '+name+'.':
            result.complete?name+' checked off.':'List updated. Check Alexa for any remaining items.');
        } else feedback(args.save?'Preferred store updated.':'');
      }
    } catch(e) {
      if(seq===revision) {
        updateCount(null);
        feedback(e.message+(view?' Showing the last list.':'')+' Refresh to check.',true);
      }
    } finally {
      if(seq===revision) {
        writing=false;
        if(changing)lock(false);
        schedule();
      }
    }
  }
  function schedule() {
    clearTimeout(timer);
    if(!panel.open || !data || document.hidden)return;
    const pending=view?.sections.some(group=>group.items.some(item=>item.pending));
    timer=setTimeout(()=>{
      if(document.querySelector('dialog[open]'))schedule();
      // The other paired device may have changed the preferred store.
      else load({},'',true);
    },pending?5000:15000);
  }
  function reload() {load(view?{store:view.store}:{});}
  function start() {
    // Reuse the normal paired page refresh. The closed list never polls.
    if(!panel.open)updateCount(data.alexaShoppingCount);
    if(first && location.hash==='#shopping-list') {
      panel.open=true;panel.scrollIntoView({block:'start'});
    }
    first=false;
  }
  for(const button of stores)button.onclick=()=>load({store:button.dataset.store,save:true});
  $('shopRefresh').onclick=reload;
  panel.addEventListener('toggle',()=>{
    if(panel.open)load();
    else {clearTimeout(timer);summary.textContent=subtitle;}
  });
  document.addEventListener('visibilitychange',()=>document.hidden?clearTimeout(timer):load());
  window.addEventListener('pagehide',reset);
  window.addEventListener('hashchange',()=>{
    if(data && location.hash==='#shopping-list') {
      panel.open=true;panel.scrollIntoView({block:'start'});
    }
  });
  return {reset,start,reload};
})();
function isFavorite(key) {
  return data.library.favorites.some(row=>row.key===key);
}
function labelStar(button,key,title,expanded=false) {
  const saved=isFavorite(key);
  const icon=node('span',saved?'★':'☆');
  icon.setAttribute('aria-hidden','true');
  button.replaceChildren(icon);
  if(expanded)button.append(saved?'Saved favorite':'Save favorite');
  button.title=(saved?'Remove from':'Save to')+' shared favorites';
  button.setAttribute('aria-label','Favorite · '+title);
  button.setAttribute('aria-pressed',String(saved));
}
function updateLibrary(result) {
  data.library=result.library;
  drawLibrary();
  if(Object.hasOwn(result,'favoritePick')) {
    data.favoritePick=result.favoritePick;
    data.leftoverPick=result.leftoverPick;
    drawIdeas();
    $('favoriteStatus').textContent='';
  }
}
async function toggleFavorite(meal,event) {
  if(busy || !data?.library || $('editor').open)return;
  const value=!isFavorite(meal.key), board=data;
  const slot=String(meal.number);
  const ref=recipeRef({date:data.menuDate,option:meal.number,generation:meal.generation||data.generation});
  busy=true;
  $('favoriteStatus').textContent='';
  $('ideas').setAttribute('aria-busy','true');
  for(const el of $('ideas').querySelectorAll('button'))el.disabled=true;
  try {
    const result=await api('apply',{action:'favorite',...ref,value,id:newId(),confirm:true});
    if(data!==board)return;
    updateLibrary(result);
    $('favoriteStatus').textContent=meal.title+(value?' saved to shared favorites.':' removed from shared favorites.');
  } catch(e) {
    if(data===board)$('favoriteStatus').textContent=e.message;
  } finally {
    busy=false;
    $('ideas').removeAttribute('aria-busy');
    for(const el of $('ideas').querySelectorAll('button'))el.disabled=false;
    if(!event.detail && data===board && !$('editor').open)
      ($('ideas').querySelector('[data-slot="'+slot+'"]')||$('favorites').querySelector('summary')).focus({preventScroll:true});
  }
}
function isSelected(recipe,date) {
  if(recipe.dessert===true)return data.desserts?.[date]?.key===recipe.key;
  const main=data.meals[date];
  return main?.title===recipe.title && (main.sides||'')===(recipe.sides||'');
}
function drawIdeas() {
  const ideas=$('ideas');
  ideas.replaceChildren();
  const kinds=data.options.some(row=>row.dessert===true)?'3 mains + dessert':
    data.menuSource==='generated'?'From Flight Wall':'Family cookbook';
  const hint=data.menuDate===data.today && data.todayClosed?'Dinner closed. Recipes only.':
    data.menuSource==='local'?'Check ingredients.':'Preview before you choose.';
  const sizes=new Set(menuChoices(data).map(row=>row.servings));
  $('choices').textContent=data.options.length?
    [dayName(data.menuDate),kinds,data.favoritePick && 'Favorite',data.leftoverPick && 'Leftover idea',
      sizes.size===1 && 'Serves '+data.options[0].servings,hint].filter(Boolean).join(' · '):
    'Meal ideas are off. You can still set your own dinner.';
  function appendMeal(meal) {
    const tile=node('article','');
    tile.className=meal.number>4?'mealTile featured':'mealTile';
    if(meal.number===6)tile.classList.add('leftover');
    if(meal.number===3 && data.pantryPick?.active)tile.classList.add('fromPantry');
    const card=control('',()=>edit('option',{number:meal.number}),'meal');
    const img=photo(meal);
    if(img)card.append(img);
    else tile.classList.add('noPhoto');
    const selected=isSelected(meal,data.menuDate), dessert=meal.dessert===true;
    if(dessert)tile.classList.add('dessert');
    card.append(node('small',choiceLabel(meal)+' · '+meal.minutes+' min'+(selected?' · ✓ Selected':'')),node('span',meal.title));
    if(meal.sides)card.append(node('em',meal.sides));
    const match=data.pantry?.matches.find(m=>m.key===meal.key);
    if(match)card.append(node('small',match.hits+' of '+match.total+' likely on hand'));
    card.append(node('b','View recipe →'));
    if(selected)card.classList.add('selected');
    tile.append(card);
    if(data.library) {
      const star=control('',event=>toggleFavorite(meal,event),'ideaStar');
      star.dataset.slot=String(meal.number);
      labelStar(star,meal.key,meal.title);
      tile.append(star);
    }
    ideas.append(tile);
  }
  for(const meal of data.options)appendMeal(meal);
  if(!data.options.length)return;
  if(data.favoritePick)appendMeal(data.favoritePick);
  else if(data.library) {
    const empty=node('div',''), icon=node('span','☆'), text=node('div','');
    empty.className='favoriteSlot';icon.setAttribute('aria-hidden','true');
    text.append(node('strong','Option 5 · Favorite'),node('p',data.library.favorites.length?
      'Find all your saved recipes in Shared favorites below.':'Tap a star above to save a recipe for both of you.'));
    empty.append(icon,text);ideas.append(empty);
  }
  if(data.leftoverPick)appendMeal(data.leftoverPick);
  else if(data.pantry) {
    const empty=node('div','');
    empty.className='favoriteSlot leftover';
    const text=node('div','');
    text.append(node('strong','Option 6 · Leftover idea'),
      node('p','Open a main dish for today and tap “We made this” to tell us about leftovers.'));
    empty.append(text);ideas.append(empty);
  }
}
function drawLibrary() {
  const library=data.library;
  $('library').hidden=!library;
  if(!library)return;
  const {week,sweets={},favorites}=library;
  $('favoriteCount').textContent=favorites.length+' saved';
  $('planCount').textContent=data.dates.filter(day=>week[day]||sweets[day]||data.meals[day]||data.desserts?.[day]).length+' / 7';
  const saved=$('favoriteRows'), days=$('weekRows');
  saved.replaceChildren();days.replaceChildren();
  const hint=node('p',favorites.length?'Choose a favorite for '+dayName(data.menuDate)+'.':'Tap a recipe’s star to save it here for both of you.');
  hint.className='hint';saved.append(hint);
  for(const recipe of favorites) {
    const open=control('',()=>edit('option',{saved:recipe}),'savedDish');
    const image=photo(recipe);if(image)open.append(image);
    const text=node('span',recipe.title);
    text.append(node('small',[recipe.dessert===true?'Dessert':'',recipe.minutes+' min',recipe.sides].filter(Boolean).join(' · ')));
    open.append(text);
    saved.append(open);
  }
  for(const date of data.dates) {
    const meal=data.meals[date], dessert=data.desserts?.[date], day=node('div','');
    day.className='planDay';
    const stamp=new Date(date+'T12:00:00Z');
    const weekday=stamp.toLocaleDateString('en-US',{timeZone:'UTC',weekday:'long'});
    const choose=control(date===data.today||date===data.tomorrow?dayName(date):weekday,async()=>{
      await refresh(true,date);
      if(data?.menuDate===date)$('menuDate').scrollIntoView({block:'start'});
    },'pickDay');
    choose.setAttribute('aria-pressed',String(date===data.menuDate));
    choose.append(node('small',stamp.toLocaleDateString('en-US',{timeZone:'UTC',month:'short',day:'numeric'})));
    day.append(choose);
    const content=node('div','');
    function course(selected,planned,sweet) {
      const group=node('div','');
      group.className=sweet?'course dessert':'course';
      if(selected)group.append(node('strong','✓ '+(sweet?'Dessert · ':'')+selected.title));
      if(sweet && selected && selected.key!==planned?.key)
        group.append(control('View dessert →',()=>edit('option',{saved:selected,day:date}),'openPlan'));
      if(planned) {
        const label=isSelected(planned,date)?(sweet?'View dessert':'View recipe'):
          (sweet?'Dessert plan · ':'Plan · ')+planned.title;
        group.append(control(label+' →',()=>edit('option',{saved:planned,day:date}),'openPlan'));
      }
      content.append(group);
    }
    if(meal||week[date])course(meal,week[date],false);
    else content.append(control(dessert||sweets[date]?'See main dishes →':'See ideas →',choose.onclick,'openPlan'));
    if(dessert||sweets[date])course(dessert,sweets[date],true);
    day.append(content);days.append(day);
  }
}
function drawBuzz(b,highlightsReady) {
  $('route').textContent=b ? b.origin+' → '+b.destination : highlightsReady?'Today’s highlights':'No trip to show';
  $('watchFlight').hidden=!b&&!highlightsReady;
  $('watchHint').textContent=(highlightsReady?'Replay ready. Live flights play first. ':'')+
    'On the TV keyboard, press F to find Buzz. Press Space to stay on the card or resume rotation.';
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
    if(b.origin==='ATL' || b.destination==='ATL') {
      const help=node('p','When a receiver is online, try ground, tower or ramp. You may hear other flights too.');
      help.className='hint';
      // Keep even the external navigation URL out of the DOM until a tap.
      const listen=control('Listen at ATL · Airframes ↗',()=>{
        window.open('https://atc.airframes.io/airports/katl/', '_blank', 'noopener,noreferrer');
      },'wide');
      $('flightDetails').append(listen,help);
    }
    const stations=new Map([['ATL','KATL'],['GRR','KGRR'],['NAS','MYNN'],['CHS','KCHS'],['VPS','KVPS']]);
    const choices=[...new Set([b.origin,b.destination])].filter(code=>stations.has(code));
    if(choices.length){
      const guide=node('p','Manual listening opens LiveATC in your browser. Choose a feed there. It may include other flights.');
      guide.className='hint';
      $('flightDetails').append(guide);
      for(const code of choices){
        $('flightDetails').append(control('LiveATC · '+code+' ↗',()=>{
          window.open('https://www.liveatc.net/search/?icao='+stations.get(code),'_blank','noopener,noreferrer');
        },'wide'));
      }
    }
    const flight=/^(?:DL|DAL)\s*0*([1-9][0-9]{0,3})$/.exec(b.number);
    if(flight) {
      const call='DAL'+flight[1];
      const details=node('p','For paid Airframes Follow, enter '+call+
        ' on their site. Coverage varies. You may hear other aircraft on the same frequency. Data from ');
      const credit=node('a','Airframes.io and its community of feeders');
      credit.href='https://airframes.io/';
      credit.target='_blank';
      credit.rel='noopener noreferrer';
      details.append(credit);
      details.className='hint';
      const radio=control('Open Airframes ATC · '+call+' ↗',()=>{
        window.open('https://atc.airframes.io/', '_blank', 'noopener,noreferrer');
      },'wide');
      $('flightDetails').append(radio,details);
    }
  } else if(!highlightsReady) $('flightDetails').append(node('span','A current flight schedule is needed for this view.'));
}
function drawYesterday(meal) {
  const panel=$('yesterdayDinner');
  // Preserve an open question through periodic refreshes and date-tab changes.
  const ref=meal ? meal.date+'/'+meal.id : '';
  if(ref && panel.dataset.ref===ref)return;
  panel.dataset.ref=ref;
  panel.open=false;
  panel.hidden=!meal;
  panel.replaceChildren();
  if(!meal)return;

  const heading=node('summary','');
  const label=node('span','Did you make this yesterday?');
  label.append(node('strong',meal.title));
  heading.append(label);
  const question=node('div',''), status=node('p','');
  status.setAttribute('role','status');
  panel.append(heading,question,status);
  function ask(leftoverStep) {
    const buttons=node('div','');
    buttons.className='grid';
    status.textContent='';
    if(leftoverStep) {
      buttons.append(control('Yes, save leftovers',()=>save(true,true),'primary'),
                     control('No leftovers',()=>save(true,false)));
      question.replaceChildren(node('strong','Any leftovers?'),buttons,
        control('Back',()=>ask(false),'link'));
    } else {
      buttons.append(control('Yes, we made it',()=>ask(true),'primary'),
                     control('No, we didn’t',()=>save(false,false)));
      question.replaceChildren(buttons);
    }
    if(panel.open)buttons.firstChild.focus({preventScroll:true});
  }
  async function save(made,leftovers) {
    if(busy || !question.isConnected)return;
    busy=true;
    for(const button of question.querySelectorAll('button'))button.disabled=true;
    status.textContent='Saving…';
    try {
      const result=await listRequest('apply',{action:'yesterday_dinner',date:meal.date,dinner:meal.id,
        made,leftovers,confirm:true,id:newId()});
      if(!result.saved)throw Error('Flight Wall didn’t confirm your answer. Please try again.');
    } catch(e) {
      if(question.isConnected) {
        status.textContent=e.message;
        for(const button of question.querySelectorAll('button'))button.disabled=false;
      }
      return;
    } finally {busy=false;}
    if(!question.isConnected)return;
    drawYesterday(null);
    tell(!made?'Skipped yesterday’s meal.':leftovers?'Saved yesterday’s leftovers.':'Made yesterday · No leftovers.');
    await refresh();
  }
  ask(false);
}
function routeDiagram(plan) {
  // One scale for both revisions. Fit the short way across the antimeridian.
  const paths=[plan.previous,plan.points].map(points=>Array.isArray(points)?points:[]);
  if(paths[1].length<2)return null;
  const [lat,lon]=paths[1][0], factor=Math.max(.1,Math.cos(lat*Math.PI/180));
  const traces=paths.map(points=>points.map(([y,x])=>[(((x-lon+540)%360)-180)*factor,lat-y]));
  const xs=traces.flat().map(p=>p[0]), ys=traces.flat().map(p=>p[1]);
  const dx=Math.max(...xs)-Math.min(...xs),dy=Math.max(...ys)-Math.min(...ys);
  const scale=Math.min(264/(dx||.001),94/(dy||.001));
  const project=([x,y])=>[150+scale*(x-Math.min(...xs)-dx/2),61+scale*(y-Math.min(...ys)-dy/2)];
  const svg=(tag,attributes)=>{
    const el=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [k,v] of Object.entries(attributes))el.setAttribute(k,v);
    return el;
  };
  const diagram=svg('svg',{class:'chart',viewBox:'0 0 300 122',role:'img','aria-label':'Reported plan schematic. '+plan.summary});
  for(let x=30;x<300;x+=30) diagram.append(svg('path',{d:'M'+x+' 0v122',stroke:'#183652'}));
  for(let y=30;y<122;y+=30) diagram.append(svg('path',{d:'M0 '+y+'h300',stroke:'#183652'}));
  const north=svg('text',{x:9,y:17,fill:'#b9cee4'});north.textContent='N ↑';diagram.append(north);
  traces.forEach((trace,i)=>{
    if(trace.length<2)return;
    const coords=trace.map(project);
    diagram.append(svg('polyline',{points:coords.map(p=>p.join(',')).join(' '),fill:'none',
      stroke:i?'#6be2ef':'#f0b762','stroke-width':i?3:2,'stroke-linejoin':'round','stroke-dasharray':i?'none':'5 4'}));
    if(i)coords.forEach(([cx,cy],index)=>{
      const end=index===0||index===coords.length-1;
      diagram.append(svg('circle',{cx,cy,r:end?4.3:2.4,fill:end?'#fff':'#6be2ef',stroke:'#0d2540'}));
    });
  });
  return diagram;
}
function drawFlightReport(report) {
  const shell=$('flightReport'),body=$('reportBody');
  if(!shell||!body)return;
  body.replaceChildren();
  shell.hidden=!report;
  $('radioHeadline').textContent='';
  if(!report){shell.open=false;return;}
  const {current,past}=report;
  function add(parent,tag,text,style=''){
    const el=node(tag,text);el.className=style;parent.append(el);return el;
  }
  const airports=current?.airports||[];
  const off=airports.filter(a=>a.radio?.status==='none').map(a=>a.code);
  const partial=airports.some(a=>a.radio?.status==='partial');
  const full=airports.every(a=>a.radio?.status==='live');
  shell.classList.toggle('needsCheck',!!current&&!full);
  const headline=!current?'Recent flights · '+past.length:
    off.length?'No ground or tower feeds · '+off.join(' & '):
    full?'Ground and tower live · '+airports.map(a=>a.code).join(' & '):
    partial?'Partial radio coverage':airports.some(a=>a.state==='pending')?'Checking airport coverage…':'Radio coverage uncertain';
  $('radioHeadline').textContent=(current?'Airframes · ':'')+headline;
  if(current){
    const route=airports.map(a=>a.code).join(' → ');
    add(body,'p',current.number+'  ·  '+route+'  ·  '+at(current.start),'currentLeg');
    const email=['Airframes airport radio coverage',headline,''];
    for(const airport of airports){
      const card=add(body,'article','');
      add(card,'h3',airport.code+'  ·  '+(airport.role==='departure'?'Departure':'Arrival'));
      const radio=airport.radio;
      const pills=add(card,'div','','feeds');
      const labels=[];
      for(const [label,count] of [['Ground',radio?.ground],['Tower',radio?.tower]]){
        const text=label+' '+(count==null?'unknown':count===0?'offline':count+' live');
        add(pills,'span',text,count==null?'':count?'on':'off');labels.push(text);
      }
      const stamp=radio?'Checked '+at(radio.checked_at):airport.state==='pending'?'Checking feeds…':
        airport.state==='stale'?'Last check expired':'Check unavailable';
      const history=radio?.calls_24h!=null?' · '+radio.calls_24h+' calls in 24h':'';
      add(card,'p',stamp+history,'hint');
      email.push(airport.code+' · '+labels.join(' · '),stamp+history,'');
      const a=airport.atis;
      if(a&&!a.unverified){
        add(card,'p','D-ATIS'+(a.letter?' '+a.letter:'')+' · '+at(a.issued_at));
        add(card,'p',a.weather||'No verified weather details in this bulletin.','hint');
      }else{
        add(card,'p',a?.unverified?'D-ATIS couldn’t be verified.':current.atis_status==='pending'?
          'Checking D-ATIS…':current.atis_status==='ready'?'No recent D-ATIS received.':'D-ATIS check unavailable.','hint');
      }
    }
    const section=add(body,'article',''),p=current.plan;
    add(section,'h3',p?(p.changed?'Route changed':'Reported route')+' · v'+p.version:'Route plan');
    if(p){
      add(section,'p',p.summary);
      const chart=routeDiagram(p);
      if(chart)section.append(chart);
      add(section,'p',p.kind+' · '+at(p.at)+(chart?' · Planned path in blue'+
        (p.previous?.length?', previous in dashed gold':'')+'.':''),'hint');
    }else add(section,'p',({later:'Checks begin two hours before departure.',pending:'Checking for a plan…',
      ready:'No verified plan for this leg yet.'})[current.plan_status]||'Route check unavailable.','hint');
    email.push('Coverage can change. Approach and center may differ.','Airframes.io and its community of feeders · https://airframes.io/');
    body.append(control('Email coverage report ↗',()=>{
      window.location.href='mailto:?subject='+encodeURIComponent('Flight Wall · '+route+' radio coverage')+
        '&body='+encodeURIComponent(email.join('\r\n'));
    },'wide'));
    add(body,'p','Opens your email app. Choose the recipient before sending.','hint');
  }
  if(past.length)add(body,'p','Recent flights','tag');
  for(const leg of past){
    const card=add(body,'article','');
    add(card,'h3',leg.number+' · '+leg.origin+' → '+leg.destination);
    for(const [label,value] of [['Left gate',leg.out_at],['Landed',leg.landed_at],['At gate',leg.in_at]])
      if(value)add(card,'p',label+' · '+at(value));
    if(!leg.in_at)add(card,'p','Gate arrival unconfirmed.');
    const duration=leg.block_minutes;
    const items=[duration!=null?Math.floor(duration/60)+'h '+duration%60+'m gate to gate':'',
      leg.radio_matches==null?'Airframes count unavailable':'Airframes · '+leg.radio_matches+' matched captions',
      leg.broadcastify_bookmarks?'Broadcastify · '+leg.broadcastify_bookmarks+
        (leg.broadcastify_bookmarks===1?' saved match':' saved matches'):'',
      leg.tracking_gaps?'Tracking gaps':''];
    add(card,'p',items.filter(Boolean).join(' · '),'hint');
  }
  if(past.length)add(body,'p','Broadcastify calls are separate. On the TV, press S then P, choose a flight and press R. Enter plays one call. V plays from that call in 3D.','hint');
  add(body,'p','Airport receivers can change. Approach and center coverage may differ. Family display only.','hint');
  const credit=add(body,'a','Airframes.io and its community of feeders','hint');
  credit.href='https://airframes.io/';credit.target='_blank';credit.rel='noopener noreferrer';
}
function draw(next) {
  if(data && (data.person!==next.person || data.session.device!==next.session.device)) clearPage();
  const previous=data;
  data=next;
  showWakeControls(next.person==='chris'?next.desktopWake:null);
  $('pair').hidden=true; $('home').hidden=false;
  shopping.start();
  const device=next.session.device==='tablet'?'Tablet / iPad':next.session.device==='desktop'?'Desktop browser':'Phone';
  const name=next.person==='lisa'?'Lisa':'Chris';
  $('who').textContent=name+' · '+(next.session.device==='tablet'?'Tablet':next.session.device==='desktop'?'Desktop':'Phone');
  window.showInspirationNudge?.(next.person, next.inspirationOffer);
  receivedAt=performance.now();
  $('sessionInfo').textContent='Paired until '+new Date(next.session.expires*1000).toLocaleDateString('en-US',{dateStyle:'long'});
  $('renewHelp').textContent='In Setup → Helpful connections → Family phone companion, choose '+name+' and '+device+', then Create pairing code.';
  updateCountdown();
  $('zone').textContent='Board time · '+next.timezone.replaceAll('_',' ');
  drawBuzz(next.buzz,next.highlightsReady);
  drawFlightReport(next.flightReport);
  drawYesterday(next.yesterdayDinner);
  $('meals').replaceChildren();
  const summaryDates=[next.today,next.tomorrow];
  if(!summaryDates.includes(next.menuDate))summaryDates.push(next.menuDate);
  for(const date of summaryDates) {
    const m=next.meals[date], dessert=next.desserts?.[date];
    const main=m?[m.title,m.sides,m.ready_at && at(m.ready_at)].filter(Boolean).join(' · '):
      dessert?'Main dish open':'No meal selected';
    line('meals',dayName(date),main,date!==next.today && date!==next.tomorrow,dessert?.title);
  }
  const today=next.menuDate===next.today;
  $('todayMenu').setAttribute('aria-pressed',String(today));
  $('tomorrowMenu').setAttribute('aria-pressed',String(next.menuDate===next.tomorrow));
  if(next.recipe && labels[next.recipe]) $('meals').append(node('p',dayName(next.menuDate)+' · Dinner · '+labels[next.recipe]));
  drawLibrary();
  for(const meal of next.options) {
    if(!meal.image && previous && previous.menuDate===next.menuDate)
      meal.image=previous.options.find(m=>sameMealVersion(m,previous,meal,next))?.image;
  }
  for(const field of ['favoritePick','leftoverPick']) {
    const pick=next[field];
    if(pick && !pick.image && pick.key===previous?.[field]?.key)pick.image=previous[field].image;
  }
  $('favoriteStatus').textContent='';
  $('menuDate').textContent=menuDate(next.menuDate);
  if(next.pantry && next.pantry.week!==previous?.pantry?.week && !checkingPantry) {
    pantryPage=[];pantryBatch=0;pantryFeedback='';
  }
  drawPantry();
  drawPickProgress();
  drawIdeas();
  drawCameras(next.cameraRotation,previous?.today!==next.today);
  $('fireplace').hidden=!next.fireplace;
  $('focus').textContent=next.photos ? (next.photos.mode==='only'?'Album only':'Extra album time')+' until '+at(next.photos.until):'Usual rotation';
  window.familyMedia?.draw?.(next.media);
}
function sameMealVersion(a,first,b,second) {
  return a.number===b.number && a.key===b.key &&
    (a.generation||first.generation)===(b.generation||second.generation);
}
// A background update may finish after the older recipe dialog opened.
// Never silently replace the recipe under an existing confirmation button.
function stalePick(selection,error='') {
  if(!selection || selection!==current || selection.option!==3 || !$('editor').open)return false;
  const meal=data?.options.find(row=>row.number===3);
  if(meal && selection.date===data.menuDate && selection.key===meal.key &&
      selection.generation===(meal.generation||data.generation) &&
      !/menu changed|recipe changed|current (?:date|menu)|displayed dinner option/i.test(error))return false;
  selection.stale=true;
  $('apply').disabled=true;
  const reload=control('Refresh dinner choices',async()=>{
    if(busy)return;
    $('editor').close();
    if(await refresh(true))$('menuDate').scrollIntoView({block:'start'});
  },'wide');
  $('issue').replaceChildren('The menu changed. Review the current option 3 before choosing.',reload);
  return true;
}
async function refresh(images=false, day=menu) {
  if(busy) return;
  busy=true;
  const started=performance.now();
  $('pickRefresh').disabled=$('todayMenu').disabled=$('tomorrowMenu').disabled=true;
  try {
    let s;
    try {s=await listRequest('state',{images,menu:day});}
    catch(e) {
      if(!data?.dates?.includes(day))throw e;
      // A pinned weekday may have rolled out of the board's local week.
      day=undefined;s=await listRequest('state',{images:true});
    }
    if(data && data.today!==s.today && day!==undefined) {
      day=undefined;s=await listRequest('state',{images:true});
    } else if(!images && s.options.length && (s.generation!==data?.generation ||
        s.options.some(row=>!row.image && !row.cover &&
          !data?.options.some(old=>sameMealVersion(old,data,row,s))) ||
        ['favoritePick','leftoverPick'].some(field=>{
          const pick=s[field];
          return pick && !pick.cover && !pick.image && pick.key!==data?.[field]?.key;
        })))
      s=await listRequest('state',{images:true,menu:day});
    menu=day;
    draw(s);
    window.familyShare?.draw(s,started);
    window.familyNotes?.draw();
    return true;
  } catch(e) {
    drawFlightReport(null);
    if(data && data.session.remaining*1000<=performance.now()-receivedAt)clearPage();
    tell(e.message);
  }
  finally { busy=false;$('pickRefresh').disabled=$('todayMenu').disabled=$('tomorrowMenu').disabled=false; }
}
$('todayMenu').onclick=()=>refresh(true,'today');
$('tomorrowMenu').onclick=()=>refresh(true,'tomorrow');
$('connect').onsubmit=async e=>{
  e.preventDefault();
  try { await api('pair',{code:$('code').value}); $('code').value='';tell('');await refresh(true); }
  catch(err) {tell(err.message);}
};
$('logout').onclick=()=>{
  if(!$('logout').disabled) $('disconnectPrompt').showModal();
};
$('stayConnected').onclick=()=>$('disconnectPrompt').close();
$('disconnectNow').onclick=async()=>{
  if(!$('disconnectPrompt').open || $('logout').disabled)return;
  $('disconnectPrompt').close();
  $('logout').disabled=true;
  try { await api('logout');clearPage();tell('This browser has been disconnected.'); }
  catch(e) {tell(e.message);}
  finally { $('logout').disabled=false; }
};
$('refresh').onclick=()=>{tell('');refresh();};
async function edit(action, values={}) {
  if(!data || $('editor').open)return;
  if(action==='option' && values.day) {
    if(!data.dates.includes(values.day))return tell('Choose a day this week.');
    if(values.day!==data.menuDate)await refresh(true,values.day);
    if(!data || data.menuDate!==values.day)return tell('Check the selected menu day.');
  }
  const names={appointment:'Add an appointment',timer:'Start a TV timer',shopping:'Add to shopping list',
    dinner:'Set dinner',option:'Choose dinner',only:'Album only',more:'More album time',normal:'Resume usual rotation'};
  if(action==='buzz') { $('buzz').scrollIntoView();return refresh(); }
  if(!Object.hasOwn(names,action)) return tell('Try one family request at a time, or use a quick control.');
  const chosen=values.saved || menuChoices(data).find(m=>m.number===values.number);
  if(action==='option' && !chosen) return tell('That dinner option is unavailable. Check the choices for '+dayName(data.menuDate)+'.');
  const date=action==='appointment'||action==='dinner', moreToday=action==='more'&&!values.minutes;
  const menuLabel=menuDate(data.menuDate);
  const closed=action==='option' && data.todayClosed && data.menuDate===data.today;
  const dessert=action==='option' && chosen.dessert===true;
  current={action,date:data.menuDate,generation:chosen?.generation||data.generation,
    option:values.number,key:chosen?.key,saved:values.saved?.key,moreToday,dessert};
  requestId=newId();
  pending=null;
  const visible={title:date||action==='timer'||action==='shopping',sides:action==='dinner',
    date,clock:date,minutes:['appointment','timer','only','more'].includes(action)&&!moreToday};
  for(const [field,show] of Object.entries(visible)) {
    const label=$(field+'Label'); label.hidden=!show; label.querySelector('input').disabled=!show;
  }
  $('preview').textContent=action==='option'?menuLabel+' · '+
    (values.saved?(dessert?'Saved dessert':'Saved recipe'):choiceLabel(chosen)):'Review change';
  $('heading').textContent=action==='option'?chosen.title:names[action];
  $('sub').textContent=action==='option'?[chosen.sides,chosen.minutes+' min','Serves '+chosen.servings].filter(Boolean).join(' · '):
    moreToday?'Show family photos and videos more often until midnight.':'';
  $('what').textContent=({dinner:'Main dish',shopping:'Item',timer:'Timer name'})[action]||'Name and activity';
  $('when').textContent=action==='dinner'?'Ready time (optional)':'Start time';
  $('title').required=visible.title;
  $('title').value=values.title||(action==='timer'?'Timer':'');
  $('sides').value=values.sides||'';
  $('day').min=data.today; $('day').max=action==='dinner'?data.tomorrow:'';
  $('day').value=values.day||(action==='dinner'?(data.todayClosed||data.menuDate!==data.today?data.tomorrow:data.today):data.today); $('day').required=date;
  $('clock').value=values.clock||''; $('clock').required=action==='appointment';
  $('minutes').max=['only','more'].includes(action)?240:1440;
  $('minutes').required=visible.minutes;
  $('minutes').value=values.minutes||({timer:5,appointment:60,only:120,more:120})[action]||'';
  $('issue').textContent='';
  $('reviewActions').replaceChildren();$('reviewActions').hidden=true;$('mealActions').hidden=false;
  const hasMain=!!data.meals[data.menuDate], hasDessert=!!data.desserts?.[data.menuDate];
  const selectionNote=dessert?
    (hasDessert?'Replace dessert':'Add dessert')+' and email Lisa its recipe. '+(hasMain?'Your main dish stays the same.':'You can choose a main dish later.'):
    (hasMain?'Replace the main dish':'Set dinner')+' and email Lisa the full recipe.'+(hasDessert?' Your dessert stays the same.':'');
  $('explain').textContent=({appointment:'Board time · '+data.timezone+'. This creates a TV card only.',
    option:closed?'Today’s dinner window has ended.':menuLabel+' · '+selectionNote,
    dinner:'Replaces dinner for this date. A photo is requested when the kids are home and generation is available.',
    timer:'Runs on Flight Wall.',shopping:'Uses the shared Flight Wall shopping list.',
    only:'The usual rotation returns automatically. Timers stay visible.',
    normal:'End the temporary album request.'})[action]||'The usual family album privacy settings still apply.';
  $('apply').textContent=action==='option'?'Send to TV & email':'Send to TV';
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
    const recipe=await api('recipe',recipeRef(selection));
    if(current!==selection || !$('editor').open)return;
    $('recipe').replaceChildren();
    if(stalePick(selection))return;
    const img=photo({...chosen,image:recipe.image||chosen.image});
    if(img){img.className='dishPhoto';$('recipe').append(img);}
    if(data.library)showPlanner(selection,recipe);
    showIngredients(selection,recipe);
    const directions=node('ol','');
    for(const text of recipe.steps)directions.append(node('li',text));
    $('recipe').append(node('h3','Directions'),directions);
    if(!dessert && selection.date===data.today && data.pantry)showCooked(selection,recipe);
    $('apply').disabled=closed;
  } catch(e) {
    if(current===selection)$('recipe').textContent=stalePick(selection,e.message)?'':e.message;
  }
}
function showPlanner(selection,recipe) {
  const tools=node('div',''), select=node('select',''), note=node('p',''), line=node('div','');
  tools.className='recipeTools';line.className='schedule';note.className='hint';
  const dessert=selection.dessert===true;
  const plans=()=>dessert?(data.library.sweets||{}):data.library.week;
  note.setAttribute('role','status');select.setAttribute('aria-label',dessert?'Plan dessert for':'Plan dinner for');
  for(const day of data.dates) {
    if(day===data.today && data.todayClosed)continue;
    const option=node('option',menuDate(day));
    option.value=day;option.selected=day===selection.date;
    select.append(option);
  }
  const ref=recipeRef(selection);
  const star=control('',()=>change('favorite',{...ref,value:!isFavorite(recipe.key)}),'favoriteAction');
  const pin=control('',()=>{
    const target=select.value, expected=plans()[target]?.key||null;
    if(expected===recipe.key)return change('unplan',{saved:expected,date:target});
    return change('plan',{...ref,target,expected});
  });
  function labels() {
    const old=plans()[select.value];
    labelStar(star,recipe.key,$('heading').textContent,true);
    pin.textContent=old?.key===recipe.key?'Remove plan':old?'Replace plan':'Save plan';
    note.textContent=old?(dessert?'Dessert planned for ':'Planned for ')+dayName(select.value)+' · '+old.title:
      'Save a shared '+(dessert?'dessert':'dinner')+' plan for '+menuDate(select.value)+'.';
    if(select.value!==selection.date)note.textContent+=' Send to TV & email still applies to '+menuDate(selection.date)+'.';
  }
  async function change(action,args) {
    star.disabled=pin.disabled=select.disabled=true;
    try {
      const result=await api('apply',{action,...args,id:newId(),confirm:true});
      if(!data||current!==selection)return;
      updateLibrary(result);labels();
      if(selection.option>4 && !menuChoices(data).some(row=>row.number===selection.option &&
          row.generation===selection.generation)) {
        $('editor').close();
        tell('Your favorites changed. Check the new dinner choices.');
        return;
      }
      if(action==='favorite')note.textContent=args.value?'Saved to shared favorites.':'Removed from shared favorites.';
      if(action==='plan')note.textContent=(dessert?'Dessert planned for ':'Planned for ')+menuDate(args.target)+'. Open that day in the planner to choose it.';
      if(action==='unplan')note.textContent='Plan removed. Your selections are unchanged.';
      if(selection.saved && !isFavorite(recipe.key) && !Object.values(plans()).some(row=>row.key===recipe.key)
          && !Object.values(data.desserts||{}).some(row=>row.key===recipe.key)) {
        $('editor').close();tell('Removed the last saved copy of this recipe.');
      }
    } catch(e){note.textContent=e.message;stalePick(selection,e.message);}
    finally {star.disabled=pin.disabled=select.disabled=false;}
  }
  select.onchange=labels;
  line.append(select,pin);tools.append(star,line,note);$('recipe').append(tools);
  labels();
}
function drawPantry() {
  const pantry=data.pantry, host=$('pantryItems');
  if(!pantry) {
    // A stale menu or temporary outage must not erase checks in progress.
    if(!host.childElementCount) {$('pantry').hidden=true;return;}
    $('pantryCount').textContent='Last update · unavailable';
    $('retryPantry').hidden=false;
    for(const el of host.querySelectorAll('button'))el.disabled=true;
    const notice=$('pantryNotice');
    if(notice)notice.textContent='Showing the last estimates. Your checks are kept here. Refresh to try again.';
    return;
  }
  const root=document.createDocumentFragment(), controls=new Map();
  const stock=Object.entries(pantry.items).sort(([a],[b])=>a.localeCompare(b,'en',{sensitivity:'base'}));
  const likely=stock.filter(([,state])=>['have','skip'].includes(state));
  const left=Math.max(0,10-pantry.checked);
  const intro=node('p','Checking off a known food marks it as likely at home. Adding it to Alexa again overrides that estimate. Verify amounts and freshness before cooking.');
  intro.className='hint';
  const available=node('details',''), bullets=node('ul','');
  available.id='likelyAtHome';available.open=!!$('likelyAtHome')?.open;
  available.append(node('summary','Likely at home ('+likely.length+')'));
  for(const [name] of likely)bullets.append(node('li',name));
  available.append(likely.length?bullets:node('p','Mark items as Have to start your list.'));
  root.append(intro,available);
  if(pantry.idea) {
    const leftovers=node('div','');
    leftovers.className='leftovers';leftovers.append(node('strong','If you still have leftovers'),node('p',pantry.idea));
    leftovers.append(control('All gone',async()=>{
      if(busy)return;
      busy=true;
      try {await listRequest('apply',{action:'clear_idea',revision:pantry.revision,confirm:true,id:newId()});}
      catch(e){tell(e.message);}
      finally {busy=false;}
      if(data)await refresh();
    },'link'));
    root.append(leftovers);
  }
  const matches=node('div','');
  for(const match of pantry.matches||[]) {
    const meal=menuChoices(data).find(m=>m.key===match.key);
    const saved=data.library?.favorites.find(m=>m.key===match.key);
    if(!meal && !saved)continue;
    const button=control('',()=>edit('option',meal?{number:meal.number}:{saved}),'pantryPick');
    const names=match.check.slice(0,3).join(', '), count=match.check.length+match.unknown;
    const check=names?'Check '+names+(count>Math.min(3,match.check.length)?' + '+(count-Math.min(3,match.check.length))+' more':''):
      count?'Check '+count+' more in the recipe':'Check the recipe for amounts';
    button.append(node('small',match.hits+' of '+match.total+' likely on hand'),
      node('strong',(meal||saved).title+' →'),node('span',check));
    matches.append(button);
  }
  if(matches.childElementCount)root.append(node('h4','Closest matches · '+dayName(data.menuDate)),matches);
  else root.append(node('p','Check a few staples to find matches among the day’s mains and saved favorites.'));
  const inventory=node('details',''), editList=node('div','');
  inventory.id='estimates';inventory.open=!!$('estimates')?.open;
  const labels={have:'Have',need:'Don’t have',unknown:'Unknown',skip:'Likely',list:'On list · check',removed:'Off list · bought?',used:'Used · check',recheck:'Check again'};
  inventory.append(node('summary','Review all estimates ('+stock.length+')'),editList);
  if(stock.length)root.append(inventory);
  const heading=node('h4','Weekly check · '+pantry.checked+(left?' of 10':' checked'));
  heading.id='weeklyCheck';
  const progress=currentPick();
  if(progress) {
    const subtitle=node('small',progress.pending?pickStatus(progress):'Option 3 · '+pickStatus(progress));
    subtitle.className='weeklyPick';heading.append(subtitle);
  }
  const hint=node('p','Next or Save checks marks unanswered foods on this page Unknown. They return at the end after two days. Your shopping list stays unchanged.');
  hint.className='hint';
  const list=node('div',''), note=node('p',pantryFeedback), bar=node('div',''), pager=node('div','');
  note.id='pantryNotice';note.setAttribute('role','status');bar.className='pantryActions';
  list.id='pantryDue';pager.className='pantryPager';
  function report(text) {
    pantryFeedback=text;
    note.textContent=text;
  }
  const save=control('Save checks',()=>submitPage(0),'primary');
  const inventoryOnly=()=>pantryAnswers.size>0 && !weeklyAnswers.size;
  async function submitPage(next) {
    if(!data || !host.contains(save))return;
    if(busy)return report('Flight Wall is refreshing. Try Save checks again in a moment.');
    // Saving edits from Review all estimates alone leaves the weekly page untouched.
    const advance=!inventoryOnly();
    if(!advance && next)return report('Save your estimate edits first. This page will stay here.');
    const skipped=advance?pantryPage.filter(name=>!pantryAnswers.has(name)):[];
    if(!skipped.length && !pantryAnswers.size) {
      if(!next)return;
      pantryBatch=next;
      report('');drawPantry();
      $('weeklyCheck').scrollIntoView({block:'start'});
      return;
    }
    busy=true;
    const checked=[...pantryAnswers], paired=session;
    let saved=false;
    for(const el of host.querySelectorAll('button'))el.disabled=true;
    report('Saving…');
    try {
      const result=await listRequest('apply',{action:'pantry',revision:pantry.revision,checks:checked,skipped,id:newId(),confirm:true});
      if(session!==paired)return;
      if(!result.saved)throw Error('Flight Wall did not confirm the update.');
      saved=true;
      pantryAnswers.clear();weeklyAnswers.clear();checkingPantry=false;
      if(advance) {
        pantryPage=[];
        pantryBatch=next || pantryBatch || 5;
      }
      report([checked.length?checked.length+' '+(checked.length===1?'check':'checks')+' saved.':'',
        skipped.length?skipped.length+' marked Unknown.':''].filter(Boolean).join(' '));
    } catch(e) {
      if(session===paired)report(e.message+' Review this page before trying again.');
    } finally {busy=false;}
    if(session!==paired || !data)return;
    const updated=await refresh();
    if(saved && advance && updated && session===paired && $('pantry').open)
      $('weeklyCheck')?.scrollIntoView({block:'start'});
    if(!updated && session===paired && data && host.contains(save)) {
      $('retryPantry').hidden=false;
      if(!saved)for(const el of host.querySelectorAll('button'))el.disabled=false;
      else {
        // Do not let a confirmed write be repeated against the old revision.
        for(const el of host.querySelectorAll('[aria-pressed=true]'))el.setAttribute('aria-pressed','false');
        save.disabled=true;
        note.textContent=pantryFeedback+' Refresh for the latest estimates.';
      }
    }
  }
  function updateControls() {
    const count=pantryAnswers.size;
    checkingPantry=count>0;
    save.hidden=!count && !pantryPage.length;
    save.textContent=inventoryOnly()?'Save estimate edits ('+count+')':
      count?'Save checks ('+count+')':'Save checks · Skip page';
  }
  function checkRow(name,parent) {
    const row=node('div',''),label=node('span',name);
    if(pantry.items[name])label.append(node('small',labels[pantry.items[name]]||'Check again'));
    row.className='pantryCheck';row.append(label);
    for(const present of [true,false]) {
      const text=present?'Have':'Don’t have';
      const button=control(text,()=>{
        if(pantryAnswers.get(name)===present)pantryAnswers.delete(name);
        else if(pantryAnswers.has(name)||pantryAnswers.size<10)pantryAnswers.set(name,present);
        else return report('Save these ten checks before adding more.');
        if(parent===list && pantryAnswers.has(name))weeklyAnswers.add(name);
        else weeklyAnswers.delete(name);
        report('');
        for(const [key,btn] of controls.get(name))btn.setAttribute('aria-pressed',String(pantryAnswers.get(name)===key));
        updateControls();
      });
      button.setAttribute('aria-label',text+' · '+name);
      button.setAttribute('aria-pressed',String(pantryAnswers.get(name)===present));
      if(!controls.has(name))controls.set(name,[]);
      controls.get(name).push([present,button]);
      row.append(button);
    }
    parent.append(row);
  }
  for(const [name] of stock)checkRow(name,editList);
  // Keep pending rows visible if another phone verified them between refreshes.
  pantryPage=pantryPage.filter(name=>pantry.due.includes(name)||pantryAnswers.has(name));
  if(!pantryPage.length)pantryPage=pantry.due.slice(0,pantryBatch||left);
  for(const name of pantryAnswers.keys())if(!pantryPage.includes(name)&&!controls.has(name))checkRow(name,editList);
  for(const name of pantryPage)checkRow(name,list);
  if(!pantryPage.length)list.append(node('p',pantry.due.length?'Weekly goal reached. Check a few more if you like.':'No more items to check right now.'));
  if(pantry.due.some(name=>!pantryPage.includes(name)))for(const n of [5,10])
    pager.append(control('Next '+n,()=>submitPage(n)));
  updateControls();
  bar.append(note,save);
  root.append(heading,hint,list,pager,bar);
  $('retryPantry').hidden=true;
  $('pantry').hidden=false;
  $('pantryCount').textContent=likely.length+' likely · '+(left?left+' to check':'Week done');
  host.replaceChildren(root);
}
$('retryPantry').onclick=()=>refresh();
function showCooked(selection,recipe) {
  const panel=node('div','');
  panel.className='cooked';
  $('recipe').append(panel);
  if(data.pantry.made.includes(recipe.key)) {
    panel.textContent='✓ Made today · Pantry updated';
    return;
  }
  const start=control('We made this',()=>{
    panel.replaceChildren(node('strong','Any leftovers?'),node('p','This flags fresh items to check again. It won’t change your shopping list.'));
    const buttons=node('div','');
    buttons.className='grid';
    buttons.append(control('Yes · suggest a meal',()=>record(true)),control('No leftovers',()=>record(false)));
    panel.append(buttons,control('Cancel',()=>panel.replaceChildren(start),'link'));
  },'wide');
  async function record(leftovers) {
    for(const el of panel.querySelectorAll('button'))el.disabled=true;
    try {
      await api('apply',{action:'made',...recipeRef(selection),leftovers,confirm:true,id:newId()});
      pantryDirty=true;
      if(current===selection && $('editor').open)
        panel.textContent='✓ Made today · Pantry updated.'+(leftovers?' Go back to see the leftover idea in option 6.':'');
    } catch(e) {panel.replaceChildren(node('p',e.message),start);}
  }
  panel.append(start);
}
function showIngredients(selection,recipe) {
  const menuKey=recipeRef(selection);
  const panel=node('section',''), note=node('p',''), list=node('ul',''), tools=node('div','');
  panel.className='groceries';note.className='hint';note.setAttribute('role','status');
  const rows=recipe.ingredients.map((text,index)=>{
    const row=node('li',''),control=node('div','');
    const food=node('span',text);
    if(recipe.likely?.[index]&&!recipe.shopping?.items[index])food.append(node('small','Likely on hand · check'));
    row.append(food,control);list.append(row);
    return control;
  });
  const batch=node('div','');
  batch.className='batch';
  panel.append(node('h3','Ingredients'),tools,note,batch,list);
  $('recipe').append(panel);
  const active=()=>current===selection && $('editor').open && panel.isConnected;
  const states={added:'✓ Added',existing:'✓ Already on list',pending:'Adding…',unconfirmed:'Check Alexa'};
  let state=recipe.shopping, timer, revision=0, writing=false;
  let review=null;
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
    const available=rows.map((_,i)=>i).filter(i=>!state.items[i]||state.items[i]==='unavailable');
    const reviewActions=$('reviewActions');
    batch.replaceChildren();reviewActions.replaceChildren();
    if(state.gathered||!state.ready||pending||!available.length)review=null;
    else if(!review) {
      batch.append(control('＋ Add recipe to shopping list',()=>{
        review=new Set();render();
      },'review'));
    } else {
      const cancel=control(review.size?'Discard picks':'Cancel',()=>{review=null;render();});
      const submit=control('Add '+review.size+' to Alexa',()=>{
        update('ingredients',[...review]);
      },'primary');
      submit.disabled=!review.size;
      reviewActions.append(cancel,submit);
      batch.append(node('p','Check only missing items. Tap Add to send them to Alexa before sending the meal to the TV. Skipped staples count as likely on hand.'),
        control(review.size===available.length?'Clear selection':'Select all',()=>{
          review=review.size===available.length?new Set():new Set(available);render();
        },'review'));
    }
    reviewActions.hidden=!review;$('mealActions').hidden=!!review;
    panel.classList.toggle('gathered',state.gathered);
    tools.replaceChildren();
    const done=state.items.some(Boolean)?'Everything gathered':'Have everything';
    if(state.gathered)tools.append(node('strong','✓ Everything gathered'),button('Edit checklist','reopen'));
    else if(!review)tools.append(node('strong','Alexa shopping list'),button(done,'gathered'));
    const notes=[];
    if(state.pantryUnavailable)notes.push('Shopping saved. Pantry estimates could not update.');
    if(state.items.includes('unconfirmed'))notes.push('Check Alexa for unconfirmed items before adding them by hand.');
    if(!state.gathered && !state.ready)notes.push('Alexa is offline. Keep Flight Wall open on the TV and try again shortly.');
    if(state.items.includes('unavailable'))notes.push('An item couldn’t be added. Retry it or check Alexa.');
    if(state.mailUnavailable)notes.push('List email unavailable. Check the Alexa app.');
    else if(added||pending||!state.gathered && state.ready)
      notes.push('New additions can trigger a list email to Lisa about 15 minutes later. Keep Flight Wall open on the TV.');
    if(!review && (added||pending))notes.push('Send to TV & email includes your selected items with Lisa’s recipe.');
    note.textContent=notes.join(' ');
    rows.forEach((control,i)=>{
      const status=state.items[i];
      const estimate=control.previousElementSibling.querySelector('small');
      if(estimate)estimate.hidden=!!status;
      control.replaceChildren();
      if(status && states[status]) {
        const badge=node('span',states[status]);badge.className=status;
        control.append(badge);
      } else if(review) {
        const label=node('label',''), check=node('input','');
        check.type='checkbox';check.checked=review.has(i);
        check.setAttribute('aria-label','Include '+recipe.ingredients[i]);
        check.onchange=()=>{
          if(check.checked)review.add(i);else review.delete(i);
          const submit=reviewActions.querySelector('.primary');
          reviewActions.firstChild.textContent=review.size?'Discard picks':'Cancel';
          submit.disabled=!review.size;submit.textContent='Add '+review.size+' to Alexa';
          label.lastChild.textContent=check.checked?'Add':'Skip';
          batch.querySelector('button').textContent=review.size===available.length?'Clear selection':'Select all';
        };
        label.append(check,node('span',check.checked?'Add':'Skip'));control.append(label);
      } else if(!state.gathered && state.ready) {
        control.append(button(status==='unavailable'?'Retry add':'+ Add to shopping list','ingredient',i));
      }
    });
    if(!state.gathered && rows.length>5)list.after(bottom);
    bottom.hidden=state.gathered||!!review;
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
      $('apply').disabled=true;
      for(const el of $('reviewActions').querySelectorAll('button'))el.disabled=true;
      for(const el of panel.querySelectorAll('button,input'))el.disabled=true;
    }
    try {
      const result=action?await listRequest('apply',{action,...menuKey,index,confirm:true,id:newId()}):await listRequest('recipe',menuKey);
      if(action && action!=='reopen')pantryDirty=true;
      if(!active() || seq!==revision)return;
      if(!result.shopping)throw Error('Shopping controls unavailable.');
      if(action==='ingredients' && !result.shopping.ready && !result.shopping.gathered)
        throw Error('Alexa is offline. Your choices are still selected.');
      state=result.shopping;
      if(action==='ingredients')review=null;
      render();
    } catch(e) {
      if(!active() || seq!==revision)return;
      render();
      note.textContent=e.message+' Check your list before retrying.';
      stalePick(selection,e.message);
    } finally {
      if(action) {
        writing=false;
        if(active())$('apply').disabled=$('apply').hidden||!!selection.stale;
      }
    }
  }
  const bottom=button('Have everything','gathered');
  bottom.className='wide';
  render();
}
for(const button of document.querySelectorAll('[data-act]')) button.onclick=()=>edit(button.dataset.act);
$('close').onclick=()=>$('editor').close();
$('editor').addEventListener('close',()=>{
  if(pantryDirty && data){pantryDirty=false;refresh();shopping.reload();}
});
function drawCameras(schedule,reset=false) {
  $('cameraPanel').hidden=!schedule;
  if(!schedule)return;
  const input=$('cameraResume');
  input.min=data.tomorrow;
  input.max=schedule.latest;
  if(reset || !input.value || input.value<input.min) {
    input.value=schedule.resume||data.tomorrow;
    $('familyScope').value=schedule.scope||'all';
  }
  const included=schedule.scope==='all'?'All cards':'Cameras only';
  $('cameraSchedule').textContent=schedule.resume?
    included+' · Normal schedule resumes '+dayName(schedule.resume):
    '2:30–7 p.m. · Show cards while the kids are away';
  $('cameraReset').hidden=!schedule.resume;
  if(reset)$('cameraFeedback').textContent=$('cameraVisit').textContent='';
}
const cameraButtons=['cameraShow','cameraSave','cameraReset'];
for(const id of cameraButtons) $(id).onclick=async()=>{
  const input=$('cameraResume'),status=$(id==='cameraShow'?'cameraVisit':'cameraFeedback');
  if(id==='cameraSave' && !input.reportValidity())return;
  const show=id==='cameraShow',generation=session;
  const args=show?{action:'watch_camera'}:
    {action:$('familyScope').value==='camera'?'camera_rotation':'family_hours',resume:id==='cameraReset'?null:input.value};
  cameraButtons.forEach(k=>$(k).disabled=true);
  status.textContent='Contacting Flight Wall…';
  try {
    const result=await api('apply',{...args,id:newId(),confirm:true});
    if(session!==generation||!data)return;
    if(show)status.textContent='Request sent. Highlights open when the camera feed is ready.';
    else {
      data.cameraRotation=result;
      drawCameras(result,true);
      status.textContent=result.resume?'Saved for this TV.':'Family hours restored.';
    }
  } catch(e) { if(session===generation)status.textContent=e.message; }
  finally {cameraButtons.forEach(k=>$(k).disabled=false);}
};
let buzzNotice;
$('findBuzz').onclick=async()=>{
  const button=$('findBuzz'),status=$('watchStatus');
  clearTimeout(buzzNotice);
  button.disabled=true;
  status.hidden=false;
  status.textContent='Contacting Flight Wall…';
  try {
    await api('apply',{action:'watch_buzz',id:newId(),confirm:true});
    status.textContent='Request sent. Look for the flight, replay or schedule on TV.';
  } catch(e) { status.textContent=e.message; }
  finally {
    button.disabled=false;
    buzzNotice=setTimeout(()=>{status.hidden=true;},8000);
  }
};
for(const start of [true,false]) $(start?'fireStart':'fireStop').onclick=async()=>{
  $('fireStart').disabled=$('fireStop').disabled=true;
  try {
    await api('apply',{action:'fireplace',start,id:newId(),confirm:true});
    $('fireStatus').textContent=start?'Fireplace on the TV.':'Fireplace stopped.';
  } catch(e) { $('fireStatus').textContent=e.message; }
  finally { $('fireStart').disabled=$('fireStop').disabled=false; }
};
$('confirm').onsubmit=async event=>{
  event.preventDefault();
  if($('apply').disabled || $('apply').hidden || $('mealActions').hidden) return;
  const {action,option,date,generation,moreToday}=current;
  const selection=current;
  if(action==='option' && stalePick(selection))return;
  const title=$('title').value.trim(), minutes=Number($('minutes').value);
  let args={minutes:moreToday||action==='normal'?0:minutes};
  if(action==='appointment') args={title,time:$('clock').value,date:$('day').value,duration_minutes:minutes};
  if(action==='dinner') {
    args={title,date:$('day').value};
    if($('sides').value.trim()) args.sides=$('sides').value.trim();
    if($('clock').value) args.ready_time=$('clock').value;
  }
  if(action==='option') args=recipeRef(current);
  if(action==='timer') args={title,minutes};
  if(action==='shopping') args={title};
  const signature=JSON.stringify(args);
  if(pending&&pending!==signature) return $('issue').textContent='Reopen the form to change a submitted request.';
  pending=signature;
  $('apply').disabled=true;
  try {
    const result=await api('apply',{action,...args,id:requestId,confirm:true});
    $('editor').close();$('words').value='';
    if(action==='shopping')shopping.reload();
    tell([result.display===false?'Saved. This card is hidden in settings.':'Saved on Flight Wall.',labels[result.recipe]].filter(Boolean).join(' '));
    await refresh(false,action==='dinner'?(args.date===data.today?'today':'tomorrow'):menu);
  } catch(e) {
    if(current===selection && !stalePick(selection,e.message))$('issue').textContent=e.message;
    if(e.message.startsWith('Check your')) pending=null;
  }
  finally { if(current===selection)$('apply').disabled=!!selection.stale; }
};
const unpack=(()=>{
  const room=$('unpackReview'), rows=$('unpackRows'), button=$('unpackConfirm');
  const mode=$('unpackMode'), preview=$('understand'), words=$('words');
  const back=$('unpackBack'), result=$('unpackResult'), placeholder=words.placeholder;
  let intake=false, saving=false, draft=null;
  function activate(value) {
    intake=value;
    mode.setAttribute('aria-pressed',String(value));
    mode.textContent=value?'Unpack groceries · Exit':'Unpack groceries';
    $('unpackPrompt').hidden=!value;
    preview.textContent=value?'Review pantry':'Preview request';
    words.placeholder=value?'Steak, chicken, grapes, mushrooms':placeholder;
    words.maxLength=value?500:600;
  }
  function close() {
    room.close();
    draft=null;
    rows.replaceChildren();
    for(const el of [result,$('unpackOriginal'),$('unpackUnknown')])el.textContent='';
    back.disabled=saving=false;
  }
  function reset() {
    close();
    activate(false);
  }
  function focusInput() {
    $('requests').scrollIntoView({block:'start'});
    words.focus({preventScroll:true});
  }
  function update() {
    const selected=draft.rows.filter(row=>row.include.checked);
    button.disabled=saving || !selected.length;
    button.textContent=saving?'Saving…':'Save '+selected.length+' to pantry';
    const count=selected.filter(row=>row.remove?.checked).length;
    result.textContent=count?'Also check off '+count+(count===1?' matching item.':' matching items.'):'No shopping list changes.';
  }
  function choice(li,label) {
    const line=node('label',''), check=node('input','');
    check.type='checkbox';check.checked=true;
    line.append(check,node('span',label));li.append(line);
    return check;
  }
  async function review(text) {
    if(!data||capture||$('mic').disabled||room.open||$('editor').open)return;
    activate(true);
    if(text.length>500)return tell('Use up to 500 characters and ten items per batch.');
    const job=draft={text,rows:[]};
    tell('');
    $('unpackOriginal').textContent=text;
    $('unpackHelp').hidden=button.disabled=true;
    button.textContent='Save to pantry';
    result.textContent='Looking for pantry and shopping list matches…';
    room.showModal();room.scrollTop=0;
    try {
      const response=await listRequest('unpack',{text});
      if(draft!==job)return;
      if(!Array.isArray(response.items)||response.items.length>10)throw Error('Try up to ten foods at a time.');
      const unknown=response.unknown||[];
      $('unpackUnknown').textContent=unknown.length?'Skipped · '+unknown.join(', ')+'. Edit to clarify.':'';
      if(!response.items.length) {
        result.textContent=response.message||'No food matched. Edit the list to try again.';
        return;
      }
      const hasCheck=response.items.some(item=>item.check);
      $('unpackHelp').hidden=false;
      $('unpackHelp').textContent='Keep only the food you bought. '+(hasCheck?
        'Uncheck a list match to leave that item on your shopping list.':'Only clear matches can be checked off.')+
        (response.message?' '+response.message:'');
      for(const item of response.items) {
        const li=node('li',''), include=choice(li,item.name);
        const row={name:item.name,check:item.check,include};
        if(item.check) {
          const source={local:'Flight Wall',alexa:'Alexa',both:'both lists'}[item.source]||'the list';
          row.remove=choice(li,'Check off on '+source+' · '+(item.label||item.name));
          row.remove.onchange=update;
        }
        include.onchange=()=>{
          if(row.remove)row.remove.disabled=!include.checked;
          update();
        };
        job.rows.push(row);rows.append(li);
      }
      update();
    } catch(e) {if(draft===job)result.textContent=e.message;}
  }
  button.onclick=async()=>{
    const job=draft;
    if(!job||saving||button.disabled)return;
    const selected=job.rows.filter(row=>row.include.checked);
    if(!selected.length)return;
    const items=selected.map(row=>row.name);
    const checks=selected.filter(row=>row.remove?.checked).map(row=>row.check);
    saving=back.disabled=true;
    for(const input of rows.querySelectorAll('input'))input.disabled=true;
    update();
    try {
      const response=await listRequest('unpack',{text:job.text,save:true,items,checks});
      if(draft!==job)return;
      if(!response.saved)throw Error(response.message||'Couldn’t confirm the pantry update.');
      const summary=response.message||[items.length+' saved to the pantry.',
        response.queued?response.queued+' sent to Alexa.':'',response.local?response.local+' checked off on Flight Wall.':'',
        response.missed?response.missed+' list matches changed. Check the list.':''].filter(Boolean).join(' ');
      // Explicit purchases supersede conflicting draft answers for those foods only.
      for(const name of items){pantryAnswers.delete(name);weeklyAnswers.delete(name);}
      checkingPantry=pantryAnswers.size>0;
      pantryFeedback='';
      reset();words.value='';tell(summary);
      shopping.reload();await refresh();
    } catch(e) {
      if(draft!==job)return;
      back.disabled=saving=false;
      button.textContent='Review again';
      result.textContent=e.message+' Check your shopping list, then tap Edit to review again.';
    }
  };
  function editDraft(){if(!saving){close();focusInput();}}
  back.onclick=editDraft;
  room.oncancel=event=>{event.preventDefault();editDraft();};
  mode.onclick=()=>{activate(!intake);if(intake)focusInput();};
  $('unpackFromPantry').onclick=()=>{activate(true);focusInput();};
  window.addEventListener('pagehide',reset);
  function matches(question) {
    return intake || /\b(?:pantry|fridge|freezer|unpack(?:ing)?|bought|purchased|picked up|brought home|stocked up|got)\b/.test(question);
  }
  return {matches,review,reset};
})();
function questionText(text) {
  return text.toLowerCase().replace(/[’']/g,'').replace(/[?!.]+$/,'').replace(/^(hey )?flight ?wall[, ]+/, '');
}
const pantryQuery=/^(?:(?:show|open)(?: me)? (?:our |the )?pantry|what(?:s| is) (?:on hand|in (?:our |the )?(?:pantry|fridge))|what do we (?:currently )?have(?: available| at home| on hand)?|what can we (?:make|cook)(?: with what we have)?)$/;
$('understand').onclick=async()=>{
  const input=$('words').value.trim(), text=input.replace(/\s+/g,' ');
  if(!text) return tell('Type a request or tap the microphone.');
  const question=questionText(text);
  if(/^(?:(?:show|open)(?: me)? )?(?:our |the |my )?(?:shopping|grocery) list$/.test(question)) {
    $('shopping-list').open=true;$('shopping-list').scrollIntoView({block:'start'});tell('');
    return;
  }
  if(pantryQuery.test(question)) {
    if(!data?.pantry)return tell('Enable dinner ideas to see pantry estimates.');
    $('pantry').open=true;$('pantry').scrollIntoView({block:'start'});tell('');
    return;
  }
  if(unpack.matches(question))return unpack.review(input);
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
  let autoReview='';
  try {
    const answer=await api('audio',samples.buffer);
    $('words').value=answer.text;
    const text=answer.text.trim(), question=questionText(text);
    if(text && !pantryQuery.test(question) && unpack.matches(question))autoReview=text;
    tell('Check the text, then tap '+$('understand').textContent+'.');
  }
  catch(e){tell(e.message);}
  finally {$('mic').disabled=false;$('understand').disabled=false;}
  if(autoReview && !document.hidden && !document.querySelector('dialog[open]'))await unpack.review(autoReview);
}
$('mic').onclick=()=>capture?endVoice(true):beginVoice();
document.addEventListener('visibilitychange',()=>{
  if(document.hidden) endVoice(false);else if(data&&!$('editor').open&&!checkingPantry) refresh();
});
window.addEventListener('pagehide',()=>endVoice(false));
setInterval(()=>{if(!document.hidden && data && !capture && !$('editor').open && !checkingPantry)refresh();},90000);
setInterval(updateCountdown,60000);
refresh(true);
