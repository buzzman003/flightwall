"use strict";
let csrf = "", settings = {}, profileStatus = {}, calendarChoices = {chris: [], lisa: []};
const $ = (selector, root=document) => root.querySelector(selector);
const $$ = (selector, root=document) => [...root.querySelectorAll(selector)];
const listFields = new Set(["delta_travel_owner_names","delta_travel_lisa_names","chris_lawyer_senders","chris_lawyer_domains","lisa_mail_senders","lisa_mail_domains","chris_notification_apps","lisa_notification_apps","inspiration_sources"]);
function notice(text, error=false) { const box=$("#notice"); box.textContent=text; box.classList.toggle("error",error); box.hidden=false; }
async function api(path, body) { const response=await fetch("/setup/"+path, {method:body===undefined?"GET":"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-Setup-CSRF":csrf},body:body===undefined?undefined:JSON.stringify(body)}); const result=await response.json(); if(!response.ok)throw new Error(result.error||"That step could not be completed.");return result; }
function consent(form,person) { return {consenting_person:person,owner_consent:$("[name='_consent']",form)?.checked===true}; }
const taskForm = $('#chris-tasks-form');
let pendingTask = null;
async function editTask(action, values = {}) {
  const list = $('#chris-task-list');
  const approval = consent(taskForm, 'chris');
  if (!approval.owner_consent) throw new Error('Confirm you are Chris before opening your tasks.');
  const result = await api('chris-tasks', {action, ...values, ...approval});
  list.replaceChildren();
  if (!consent(taskForm, 'chris').owner_consent) return;
  for (const task of result.tasks) {
    const row = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary';
    button.textContent = 'Complete';
    button.onclick = async () => {
      button.disabled = true;
      try { await editTask('complete', {id: task.id}); }
      catch (error) { notice(error.message, true); }
      finally { button.disabled = false; }
    };
    row.append(document.createTextNode(task.title + ' '), button);
    list.append(row);
  }
  if (!result.tasks.length) list.textContent = 'No unfinished tasks.';
}
$('#show-chris-tasks').onclick = () => editTask('list').catch(error => notice(error.message, true));
$("[name='_consent']", taskForm).onchange = () => $('#chris-task-list').replaceChildren();
taskForm.addEventListener('submit', async event => {
  event.preventDefault();
  event.stopPropagation();
  const input = $('[name=title]', taskForm);
  const button = $('button[type=submit]', taskForm);
  if (!pendingTask || pendingTask.title !== input.value) pendingTask = {id: crypto.randomUUID(), title: input.value};
  button.disabled = true;
  try {
    await editTask('add', pendingTask);
    input.value = '';
    pendingTask = null;
  } catch (error) { notice(error.message, true); }
  finally { button.disabled = false; }
});
function collect(form) { const result={}; for(const field of $$('[name]',form)){const name=field.name;if(name.startsWith('_')||field.type==='file'||field.disabled||field.value==='__keep__')continue;if(field.type==='checkbox')result[name]=field.checked;else if(field.type==='number')result[name]=field.value===''?null:Number(field.value);else if(listFields.has(name))result[name]=JSON.stringify(field.value.split(/[\n,]/).map(x=>x.trim()).filter(Boolean));else if((name==='health_query'||name==='inspiration_topics')&&!field.value.trim())continue;else result[name]=field.value.trim();}if($("[name='_clear_health']",form)?.checked)result.health_query="";return result; }
function populate() { for(const field of $$('[data-save] [name],#calendar-form [name]')){if(field.name.startsWith('_')||!(field.name in settings))continue;const value=settings[field.name];if(field.type==='checkbox')field.checked=value===true;else if(listFields.has(field.name)){try{field.value=JSON.parse(value||'[]').join('\n');}catch{field.value='';}}else field.value=value??'';} renderRoleSelects(); }
function page(name) { $$('[data-panel]').forEach(x=>x.hidden=x.dataset.panel!==name);$$('[data-page]').forEach(x=>x.classList.toggle('active',x.dataset.page===name)); }
function option(select,value,label){const item=document.createElement('option');item.value=value;item.textContent=label;select.append(item);}
function renderDinnerOptions(result) {
  const target = $('#dinner-option-recipes');
  target.replaceChildren();
  if (!result || !Array.isArray(result.options) || result.options.length > 4) {
    throw new Error('Saved dinner ideas are not available yet.');
  }
  const day = typeof result.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(result.date) ? result.date : '';
  const rows = result.options.filter(item => item && Number.isInteger(item.number) && item.number >= 1 && item.number <= 4 && typeof item.title === 'string' && item.title.length > 0 && item.title.length <= 160);
  if (rows.length !== result.options.length || new Set(rows.map(item => item.number)).size !== rows.length) {
    throw new Error('Saved dinner ideas are not available yet.');
  }
  $('#dinner-options-status').textContent = rows.length ? 'Saved ideas' + (day ? ' for ' + day : '') + '. Open a recipe below.' : 'No current dinner ideas are saved. Check the feature, API key and monthly allowance; your ordinary dinner menus still work.';
  for (const item of rows) {
    const card = document.createElement('article');
    card.className = 'card';
    const title = document.createElement('h3');
    title.textContent = 'Option ' + item.number + ' · ' + item.title;
    card.append(title);
    const facts = [];
    if (Number.isInteger(item.minutes) && item.minutes > 0 && item.minutes <= 120) facts.push(item.minutes + ' minutes');
    if (Number.isInteger(item.servings) && item.servings > 0 && item.servings <= 20) facts.push('Serves ' + item.servings);
    if (facts.length) {
      const line = document.createElement('p');
      line.className = 'muted';
      line.textContent = facts.join(' · ');
      card.append(line);
    }
    const details = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = 'View recipe';
    details.append(summary);
    const ingredients = item.ingredients, steps = item.steps;
    const valid = values => Array.isArray(values) && values.length > 0 && values.length <= 30 && values.every(value => typeof value === 'string' && value.length > 0 && value.length <= 2000);
    if (valid(ingredients) && valid(steps)) {
      for (const [label, values, tag] of [['Ingredients', ingredients, 'ul'], ['Method', steps, 'ol']]) {
        const heading = document.createElement('h4');
        heading.textContent = label;
        const list = document.createElement(tag);
        for (const value of values) {
          const line = document.createElement('li');
          line.textContent = value;
          list.append(line);
        }
        details.append(heading, list);
      }
    } else {
      const line = document.createElement('p');
      line.textContent = 'The full recipe is not available for this saved idea.';
      details.append(line);
    }
    card.append(details);
    target.append(card);
  }
}
async function loadDinnerOptions() {
  $('#dinner-option-recipes').replaceChildren();
  $('#dinner-options-status').textContent = 'Reading saved dinner ideas…';
  try { renderDinnerOptions(await api('dinner-options')); }
  catch (error) {
    $('#dinner-options-status').textContent = 'Saved dinner ideas could not be loaded. Refresh to try again.';
    throw error;
  }
}
function roleSelect(select,person,key) { const previous=select.value;select.replaceChildren();const current=settings[key]||'';option(select,'__keep__',current?'Current: '+(settings[key.replace('_id','_name')]||'selected calendar'):'No calendar selected');if(key!=='calendar_id')option(select,'','None / clear this optional calendar');for(const item of calendarChoices[person])option(select,item.id,item.name);if([...select.options].some(x=>x.value===previous))select.value=previous; }
function renderRoleSelects(){roleSelect($('#primary-calendar'),'chris','calendar_id');roleSelect($('#secondary-calendar'),'chris','secondary_calendar_id');roleSelect($('#family-calendar'),$('[name=family_calendar_profile]').value||'chris','family_calendar_id');}
function googlePanels(){const target=$('#google-accounts');for(const person of ['chris','lisa']){const card=document.createElement('div');card.className='card';const title=document.createElement('h3');title.textContent=person==='chris'?'Chris’s Google connections':'Lisa’s own Google connections';card.append(title);for(const service of (person==='chris'?['calendar','gmail','tasks']:['calendar','gmail'])){const row=document.createElement('div');row.className='google-row';row.dataset.person=person;row.dataset.service=service;row.innerHTML='<strong></strong><p class="status-tag"></p><label class="check consent"><input type="checkbox" name="_consent"><span></span></label><label>Google Web client JSON<input type="file" accept="application/json,.json"></label><div class="row"><button type="button" data-google-upload>Save client JSON</button><button type="button" data-google-connect class="secondary">Continue to Google</button></div>'; $('strong',row).textContent=service==='calendar'?'Read-only Calendar':service==='tasks'?'Read-only Google Tasks for my private agenda':'Read-only Gmail · optional, separate permission';$('.consent span',row).textContent='I’m '+person[0].toUpperCase()+person.slice(1)+', and I approve this '+service+' connection.';card.append(row);}target.append(card);}}
function phonePanels(){const target=$('#phone-panels');for(const person of ['chris','lisa']){const card=document.createElement('form');card.className='card';card.dataset.phone=person;card.innerHTML='<h3></h3><label>Phone type<select name="phone_type"><option value="unset">Choose a phone</option><option value="iphone">iPhone</option><option value="android">Android</option></select></label><label class="check consent"><input name="_consent" type="checkbox">I approve pairing my own phone for Home / Away reports.</label><button>Save phone choice & generate pairing credential</button><div class="phone-secret" hidden><strong>Copy this new credential to your own phone</strong><p>It clears here after one minute. Generating another invalidates the old one.</p><pre></pre><button type="button" data-copy-pair class="secondary">Copy pairing details</button><button type="button" data-clear-pair class="quiet">Clear now</button></div>'; $('h3',card).textContent=person[0].toUpperCase()+person.slice(1)+'’s phone';target.append(card);}}
function messagePanels(){for(const person of ['chris','lisa']){const form=document.createElement('form');form.className='card';form.dataset.save='';form.dataset.owner=person;form.innerHTML='<h3></h3><label class="check"><input type="checkbox" data-gmail>Show my opted-in Gmail previews</label><label>Approved sender email addresses, one per line<textarea rows="3" data-senders></textarea></label><label>Approved sender domains, one per line<textarea rows="3" data-domains></textarea></label><label class="check"><input type="checkbox" data-notifications>Enable my selected phone notification sources</label><label>Selected notification app names, one per line<textarea rows="2" data-apps></textarea></label><label class="check consent"><input name="_consent" type="checkbox">I approve my own selections above.</label><button>Save my message choices</button><button type="button" data-pair-notifications class="secondary">Generate my phone notification credential</button><pre data-notification-secret hidden></pre><small>Android can forward selected app notifications with compatible automation. iPhone does not expose general third-party app notifications; use explicitly provided Shortcut inputs or Gmail instead. This page does not access another person’s inbox.</small>';$('h3',form).textContent=person==='chris'?'Chris · rental updates & explicitly chosen lawyer senders':'Lisa · only the senders she chooses';$('[data-gmail]',form).name=person+'_gmail_enabled';$('[data-senders]',form).name=person==='chris'?'chris_lawyer_senders':'lisa_mail_senders';$('[data-domains]',form).name=person==='chris'?'chris_lawyer_domains':'lisa_mail_domains';$('[data-notifications]',form).name=person+'_notifications_enabled';$('[data-apps]',form).name=person+'_notification_apps';$('#message-panels').append(form);}}
function showRouteSummary(diagnostics) {
  const box = $('#route-summary');
  if (!box || !diagnostics) return;
  const sum = (...names) => names.reduce((n, k) => n + (Number.isInteger(diagnostics[k]) ? diagnostics[k] : 0), 0);
  const unmatched = sum('no_verified_match', 'ambiguous', 'incomplete_response', 'unsupported_identity',
    'invalid_position', 'stale_position');
  const failed = sum('http_400', 'http_auth', 'http_rate_limit', 'http_upstream', 'http_other',
    'transport_error', 'invalid_response');
  box.textContent = [
    sum('attempts') + ' lookups', sum('matched') + ' verified routes', sum('empty_response') + ' empty',
    unmatched + ' unverified', failed + ' errors'
  ].join(' · ');
  if (sum('budget_stop')) box.textContent += ' · Some lookups paused by app limits.';
  const through = diagnostics.pricing_valid_through;
  if (typeof through === 'string' && /^\d{4}-\d\d-\d\d$/.test(through)) {
    const paused = new Date().toISOString().slice(0, 10) > through;
    box.textContent += paused ? ' FlightAware requests paused pending a pricing review.' :
      ' Flight Wall’s FlightAware pricing check is valid through ' + through + ' UTC.';
  }
}
function showAirlineMailStatus(feed, selector='#airline-mail-status', prefix='') {
  const box = $(selector);
  if (!feed || !box) return;
  const labels = {disabled: 'Imports are off.', waiting: 'Waiting for the first check.',
    not_connected: 'Connect the matching Gmail account to check reservations.', error: 'Could not check reservations. Check the Gmail connection.'};
  if (labels[feed.status]) { box.textContent = prefix + labels[feed.status]; return; }
  if (feed.status === 'review_needed' && !feed.last_sync) {
    box.textContent = prefix + 'Check the exact passenger-name spellings.';
    return;
  }
  const checked = feed.last_sync ? new Date(feed.last_sync).toLocaleString() : '';
  box.textContent = prefix + 'Last batch: ' + (feed.matched_legs || 0) + ' matched flight legs, ' +
    (feed.review_needed || 0) + ' messages needing review.' + (checked ? ' Checked ' + checked + '.' : '');
}
function showChrisReservations(state) {
  const saved = state.settings;
  const label = saved.chris_airline_mail_enabled ? 'Across airlines' :
    (saved.chris_breeze_mail_enabled ? 'Breeze' : 'Airline reservations');
  showAirlineMailStatus(state.status?.breeze_mail, '#breeze-mail-status', label + ' · ');
  const managed = saved.lisa_airline_mail_enabled || saved.delta_travel_lisa_mail_enabled || saved.lisa_ticket_pdfs_enabled;
  $('#delta-travel-form [name=delta_travel_lisa_names]').disabled = !!managed;
  $('#lisa-names-managed').hidden = !managed;
}
function presenceStatusLine(person, item, attempt) {
  const label = person[0].toUpperCase() + person.slice(1);
  const lastReport = item?.last_seen ? ' · last report ' + new Date(item.last_seen).toLocaleString() : '';
  let state;
  if (!item || (item.stale && !lastReport)) state = 'Unknown · no phone observation received';
  else if (item.stale) state = 'Unknown · phone observation expired' + lastReport;
  else if (item.state === 'unknown') state = 'Unknown · phone observation was inconclusive' + lastReport;
  else state = (item.state === 'home' ? 'Home' : 'Away') + lastReport;
  const outcomes = {accepted: 'fresh observation saved', ambiguous: 'accuracy could not resolve Home or Away',
    cached: 'cached position ignored', duplicate: 'repeated observation ignored',
    conflict_ignored: 'conflicting report with the same fix time ignored',
    out_of_order: 'older than the latest observation', expired: 'observation already expired',
    unrelated_region: 'transition for another region ignored', rejected: 'report rejected'};
  const reasons = {invalid_coordinates: 'invalid GPS fix', invalid_accuracy: 'invalid GPS accuracy',
    invalid_observed_at: 'invalid observation time', clock_ahead: 'check the phone and Flight Wall clocks',
    invalid_transition: 'invalid region transition', conflicting_observation: 'conflicting observation at the same time',
    request_reused: 'observation identifier was reused', geofence_configuration: 'check the Home settings in Flight Wall',
    storage_unavailable: 'Flight Wall presence storage unavailable'};
  const received = new Date(attempt?.received_at);
  const outcome = outcomes[attempt?.outcome];
  const reason = attempt?.outcome === 'rejected' ? reasons[attempt.reason] : null;
  const receipt = outcome && Number.isFinite(received.getTime())
    ? '\n  OwnTracks received ' + received.toLocaleString() + ' · ' + outcome + (reason ? ' · ' + reason : '') : '';
  return label + ': ' + state + receipt;
}
async function refresh(){const state=await api('status');showRouteSummary(state.status?.nearby_route_diagnostics);showAirlineMailStatus(state.status?.airline_mail);showChrisReservations(state);csrf=state.csrf;settings=state.settings;profileStatus=state.profiles;const travel=state.status?.delta_travel;if(travel){$('#delta-travel-status').textContent=(travel.error||travel.message||'')+(travel.last_sync?' · Last checked '+new Date(travel.last_sync).toLocaleString():'');}$('#login').hidden=true;$('#wizard').hidden=false;$('#navigation').hidden=false;$('#logout').hidden=false;$('#redirect-uri').textContent=state.google_redirect_uri||'Configure public HTTPS using REMOTE.txt before browser Google sign-in.';$('#mcp-url').textContent=state.mcp_url||'Public HTTPS is not configured yet.';$('#key-status').textContent=state.openai_key_saved?'API key saved privately. Use the test button to verify access.':'No API key saved; the basic board works without it.';$('#health-saved').textContent=state.health_query_saved?'A private query is saved. Leave blank to keep it.':'No private research query saved.';$('#topics-saved').textContent=state.inspiration_topics_saved?'Private topics are saved. Leave blank to keep them.':'No inspiration topics saved.';$$('.google-row').forEach(row=>$('.status-tag',row).textContent=profileStatus[row.dataset.person][row.dataset.service+'_authorized']?'Authorization stored':'Not authorized');$('#presence-status').textContent=['chris','lisa'].map(person=>presenceStatusLine(person,state.status?.presence?.[person], state.status?.presence_attempts?.[person])).join('\n');$('#backchannel-status').textContent=state.mcp_url?'This board exposes its configured MCP address. ChatGPT is connected only after you complete its own OAuth setup.':'Configure Tailscale HTTPS and public_url before internet access.';populate();for(const form of $$('[data-phone]'))$('[name=phone_type]',form).value=settings[form.dataset.phone+'_phone_type']||'unset';return state;}
googlePanels();phonePanels();messagePanels();page('start');
$('#login-form').addEventListener('submit',async event=>{event.preventDefault();const input=$('#setup-token');try{await api('login',{token:input.value});input.value='';await refresh();notice('You’re signed in. Start with the connections you actually want.');}catch(error){input.value='';notice(error.message,true);}});
document.addEventListener('click',async event=>{const button=event.target.closest('button');if(!button)return;try{if(button.id==='focus-display'){await focusDisplay(button);return;}if(button.dataset.page){page(button.dataset.page);if(button.dataset.page==='dinner'){button.disabled=true;await loadDinnerOptions();}return;}if(button.id==='refresh-dinner-options'){button.disabled=true;await loadDinnerOptions();return;}if(button.dataset.list){const person=button.dataset.list;button.disabled=true;const result=await api('calendars',{person});calendarChoices[person]=result.calendars;renderRoleSelects();$('#calendar-proof').textContent=person[0].toUpperCase()+person.slice(1)+' · connected and verified with Google: '+result.calendars.slice(0,10).map(item=>item.name).join(', ')+(result.calendars.length>10?' · plus '+(result.calendars.length-10)+' more':'')+(result.calendars.length===0?'No readable calendars returned.':'');notice('Actual calendars loaded. Choose the roles that fit your household.');}if(button.hasAttribute('data-google-upload')){const row=button.closest('.google-row');const file=$('input[type=file]',row).files[0];if(!file||file.size>65536)throw new Error('Choose the small Google Web client JSON file first.');await api('google/client',{person:row.dataset.person,service:row.dataset.service,credentials:JSON.parse(await file.text()),...consent(row,row.dataset.person)});$('input[type=file]',row).value='';notice('Client JSON saved privately. Continue to Google to approve this account.');}if(button.hasAttribute('data-google-connect')){const row=button.closest('.google-row');const result=await api('google/start',{person:row.dataset.person,service:row.dataset.service,...consent(row,row.dataset.person)});window.location.assign(result.authorization_url);}if(button.id==='finish-setup'){await api('finish',{});notice('Your saved choices are ready. You can close this page and return to the board.');}if(button.id==='generate-inspiration'){const form=button.closest('form');const result=await api('content/generate',consent(form,'lisa'));if(result.generated!==true)throw new Error(result.message||'No inspiration card was generated.');notice('A new optional inspiration card was saved. Its privacy rules still apply.');}if(button.hasAttribute('data-pair-notifications')){const form=button.closest('form');const person=form.dataset.owner;const result=await api('notifications/pair',{person,...consent(form,person)});const box=$('[data-notification-secret]',form);box.textContent='Endpoint: '+result.endpoint+'\nAuthorization: Bearer '+result.token+'\n\nThis credential is only for selected notification apps. Clear this by leaving the page; it also clears after one minute.';box.hidden=false;setTimeout(()=>{box.textContent='';box.hidden=true;},60000);notice('New notification credential generated for this person only.');}if(button.id==='logout'){await api('logout',{});location.reload();}if(button.id==='refresh-status'){await refresh();notice('Connection status refreshed.');}if(button.id==='openai-test'){button.disabled=true;await api('openai/test',{});notice('The OpenAI API connection responded. The test sent no household content.');}if(button.id==='preview-kids'){const select=$('#family-calendar');const id=select.value==='__keep__'?settings.family_calendar_id:select.value;if(!id)throw new Error('Choose the actual custody calendar first.');const result=await api('kids-preview',{person:$('[name=family_calendar_profile]').value,calendar_id:id});if(typeof result.matching_events!=='number')throw new Error('A custody preview is not available yet.');const state=result.kids?.state;const current=state==='home'?'Kids with Mom · Home':state==='away'?'Kids with Dad · Away':'Current custody is unknown; private kids details stay hidden.';const upcoming=(result.intervals||[]).filter(item=>new Date(item.end)>new Date()).slice(0,6).map(item=>{const format=value=>new Date(value).toLocaleString(undefined,{timeZone:result.timezone,dateStyle:'medium',timeStyle:'short'});return (item.parent==='Mom'?'Mom’s House · Home':'Dad’s House · Away')+': '+format(item.start)+' → '+format(item.end);});$('#kids-preview').textContent='Verified '+result.matching_events+' recognized Mom / Dad events.\n'+current+'\nCalendar time zone: '+result.timezone+(upcoming.length?'\n\nUpcoming intervals:\n'+upcoming.join('\n'):'\nNo upcoming recognized intervals returned.');$('#kids-preview').hidden=false;}if(button.id==='use-location'){if(!navigator.geolocation)throw new Error('This browser cannot request your location. Enter coordinates yourself.');navigator.geolocation.getCurrentPosition(position=>{$('[name=home_latitude]').value=position.coords.latitude.toFixed(6);$('[name=home_longitude]').value=position.coords.longitude.toFixed(6);notice('Current coordinates filled in. Review them, then save the home pin.');},()=>notice('Location permission was unavailable. You can enter the coordinates yourself.',true),{enableHighAccuracy:true,timeout:15000,maximumAge:0});}}catch(error){notice(error.message,true);}finally{button.disabled=false;}});
document.addEventListener('submit',async event=>{const form=event.target;if(form.id==='login-form')return;event.preventDefault();const button=$('button[type=submit],button:not([type])',form);if(button)button.disabled=true;try{if(form.matches('[data-save]')){await api('settings',{settings:collect(form),...consent(form,form.dataset.owner)});if($('[name=health_query]',form))$('[name=health_query]',form).value='';if($('[name=inspiration_topics]',form))$('[name=inspiration_topics]',form).value='';await refresh();notice('Your choices are saved on the board.');}else if(form.id==='calendar-form'){await api('settings',{settings:collect(form)});await refresh();notice('Calendar roles saved. A refresh has been requested.');}else if(form.id==='openai-form'){const input=$('[name=value]',form);try{await api('openai/key',{value:input.value});}finally{input.value='';}await refresh();notice('API key saved privately. It was not returned to this page.');}else if(form.dataset.phone){const person=form.dataset.phone;if($('[name=phone_type]',form).value==='unset')throw new Error('Choose iPhone or Android before pairing this phone.');await api('settings',{settings:{[person+'_phone_type']:$('[name=phone_type]',form).value},...consent(form,person)});const result=await api('phone/pair',{person,...consent(form,person)});const box=$('.phone-secret',form);const text='OwnTracks HTTP mode\nURL: '+result.endpoint+'\nUsername: '+person+'\nPassword: '+result.token+'\n\nChoose HTTP mode (not MQTT). Create a region named Home with your home pin and chosen radius. Enable background location and publish a fresh report to test.\n\niPhone: allow Always location and Precise Location; keep background refresh enabled.\nAndroid: allow background location and the background operation permissions required by your phone.\n\nOwnTracks sends observation timestamps automatically. For other automation: Authorization: Bearer '+result.token+'; Content-Type: application/json; payload {"state":"home","observed_at":"CURRENT_ISO_TIME"}.\n\nFollow HOUSEHOLD-SETUP.txt for complete phone instructions. Check a real arrival and departure.';$('pre',box).textContent=text;box.hidden=false;const clear=()=>{$('pre',box).textContent='';box.hidden=true;};$('[data-clear-pair]',box).onclick=clear;$('[data-copy-pair]',box).onclick=async()=>{await navigator.clipboard.writeText($('pre',box).textContent);notice('Pairing details copied. Keep them on this person’s phone.');};setTimeout(clear,60000);notice('New phone credential generated. Finish the background phone setup before relying on presence.');}else if(form.id==='content-form'){await api('content/add',{item:{owner:'lisa',kind:'inspiration',title:$('[name=title]',form).value,body:$('[name=body]',form).value,source_url:$('[name=source_url]',form).value},...consent(form,'lisa')});form.reset();notice('Private source card saved. Its normal privacy rules still apply.');}else if(form.id==='artwork-form'){const file=$('[name=image]',form).files[0];if(!file||file.size>5000000)throw new Error('Choose a PNG or JPEG no larger than 5 MB.');const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file);});await api('content/add',{item:{owner:'lisa',kind:'artwork',title:$('[name=title]',form).value,image_data:data},...consent(form,'lisa')});form.reset();notice('Artwork saved privately with image metadata removed by the board.');}else if(form.id==='hotel-form'){await api('layover',{item:collect(form)});form.reset();notice('Manual layover details saved. Hotel display still follows your opt-in setting.');}}catch(error){notice(error.message,true);}finally{if(button)button.disabled=false;}});
$('[name=family_calendar_profile]').addEventListener('change',renderRoleSelects);
refresh().catch(()=>{});

let lisaInviteId = "", lisaInviteClear;
let hideFamilyCode;
const familyOwner = $('#family-owner'), familyDevice = $('#family-device'), familyCode = $('#family-code');
for (const choice of [familyOwner, familyDevice]) {
  choice.onchange = () => { familyCode.textContent = ''; };
}
for (const [selector, action] of [['#family-pair', 'invite'], ['#family-revoke', 'revoke']]) {
  $(selector).onclick = async event => {
    const person = familyOwner.value, device = familyDevice.value;
    const owner = familyOwner.selectedOptions[0].textContent;
    if (action === 'revoke' && !confirm('Disconnect ' + owner + '’s ' + device + ' browser?')) return;
    const button = event.currentTarget;
    button.disabled = true;
    clearTimeout(hideFamilyCode);
    familyCode.textContent = '';
    try {
      const result = await api('companion', {person, device, action});
      if (familyOwner.value !== person || familyDevice.value !== device) return;
      familyCode.textContent = result.revoked ? 'Browser disconnected.' :
        'Open ' + result.url + ' on ' + owner + '’s ' + device + '. Enter ' + result.code.match(/.{4}/g).join(' ') +
        ' within ten minutes. This code will hide in one minute.';
      hideFamilyCode = setTimeout(() => { familyCode.textContent = ''; }, 60000);
    } catch (error) { familyCode.textContent = error.message; }
    finally { button.disabled = false; }
  };
}
$('#create-lisa-invite').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const invite = await api('phone/invite', {person:'lisa', phone_type:'iphone', expires_minutes:60});
    lisaInviteId = invite.id;
    $('#lisa-invite-url').value = invite.url;
    $('#lisa-invite-result').hidden = false;
    clearTimeout(lisaInviteClear);
    lisaInviteClear = setTimeout(() => {$('#lisa-invite-url').value='';$('#lisa-invite-result').hidden=true;}, 60000);
    notice('Copy the link and send it directly to Lisa. It clears from this screen in one minute.');
  } catch(error) { notice(error.message, true); }
  finally { button.disabled = false; }
});
$('#revoke-lisa-invite').addEventListener('click', async () => {
  try {
    await api('phone/invite/revoke', {id:lisaInviteId});
    clearTimeout(lisaInviteClear);
    $('#lisa-invite-url').value = '';
    $('#lisa-invite-result').hidden = true;
    lisaInviteId = '';
    notice('Invitation cancelled. An already paired phone keeps its own separate credential.');
  } catch(error) { notice(error.message, true); }
});

async function focusDisplay(button) {
  const status = $('#display-focus-status');
  button.disabled = true;
  status.textContent = 'Bringing Flight Wall forward…';
  try {
    const result = await api('display/focus', {});
    status.textContent = result.message;
    notice(result.message, result.focused !== true);
  } catch (error) {
    status.textContent = error.message;
    notice(error.message, true);
  } finally {
    button.disabled = false;
  }
}
