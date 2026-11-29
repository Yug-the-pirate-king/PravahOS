/* Admin live operations: durable SSE, replay, polling fallback and persistent notification inbox. */
(() => {
const root=document.querySelector('[data-operations-live]');if(!root)return;
const $=id=>document.getElementById(id);
const stateEl=$('operations-live-state'),panel=$('notification-panel'),toggle=$('notification-toggle');
let cursor=0,unread=0,notices=[],source=null,fallback=null,refreshTimer=null,refreshing=false,pendingRefresh=false,stateLoading=false,stopped=false;
const seen=new Set();
const status=(label,live=false)=>{stateEl.classList.toggle('is-live',live);stateEl.querySelector('span').textContent=label;stateEl.title=live?'Shipment updates connected':'Reconnecting; checking for missed updates automatically';};
const csrf=()=>decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('csrftoken='))?.split('=')[1]||'');
const timeLabel=value=>new Date(value).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
function renderInbox(){
 const badge=$('notification-count');badge.hidden=unread===0;badge.textContent=unread>99?'99+':String(unread);
 toggle.setAttribute('aria-label',`Notifications, ${unread} unread`);
 const list=$('notification-list');list.replaceChildren();
 if(!notices.length){const empty=document.createElement('p');empty.className='notification-empty';empty.textContent='All quiet. Pickup and delivery confirmations will appear here.';list.append(empty);}
 for(const notice of notices){
  const link=document.createElement('a');link.href=notice.url;link.className='notification-item'+(notice.read?'':' is-unread');
  const title=document.createElement('strong');title.textContent=notice.title;
  const body=document.createElement('span');body.textContent=notice.body;
  const time=document.createElement('small');time.textContent=notice.reference+' · '+timeLabel(notice.created_at);
  link.append(title,body,time);list.append(link);
 }
 $('notifications-read').disabled=unread===0;
}
function toast(notice){
 const host=$('operations-toasts'),box=document.createElement('div');box.className='operations-toast';box.dataset.notificationId=notice.id;
 const link=document.createElement('a');link.href=notice.url;
 const title=document.createElement('strong');title.textContent=notice.title;
 const body=document.createElement('span');body.textContent=notice.body;link.append(title,body);
 const close=document.createElement('button');close.type='button';close.textContent='×';close.setAttribute('aria-label','Dismiss notification');close.onclick=()=>box.remove();
 box.append(link,close);host.prepend(box);while(host.children.length>3)host.lastElementChild.remove();setTimeout(()=>box.remove(),10000);
 try{if(document.hidden && window.isSecureContext && 'Notification' in window && Notification.permission==='granted' && localStorage.getItem('pravah-desktop-alerts')==='1'){
  const alert=new Notification(notice.title,{body:notice.body,tag:'pravah-'+notice.id});alert.onclick=()=>{window.focus();location.assign(notice.url);alert.close();};
 }}catch(_){/* In-app notifications remain available if the browser blocks desktop alerts. */}
}
function receive(notice,announce=true){
 if(!notice||seen.has(notice.id))return;
 seen.add(notice.id);notices.unshift(notice);notices=notices.slice(0,20);if(!notice.read)unread++;
 if(announce&&!notice.read)toast(notice);renderInbox();
}
// Refresh only read-only live regions. Inputs, upload controls and unsaved edits remain intact.
document.addEventListener('input',event=>{if(event.target.closest('form'))event.target.dataset.liveDirty='true';});
async function refreshRegions(){
 if(document.hidden){pendingRefresh=true;return;}
 if(refreshing){pendingRefresh=true;return;}
 if(!document.querySelector('[data-live-region]'))return;
 refreshing=true;pendingRefresh=false;
 try{
  const response=await fetch(location.href,{headers:{'X-Pravah-Live':'1'},cache:'no-store'});
  if(!response.ok||response.redirected)throw new Error('Live page unavailable');
  const incoming=new DOMParser().parseFromString(await response.text(),'text/html');
  for(const old of document.querySelectorAll('[data-live-region]')){
   const name=old.dataset.liveRegion;
   if(old.parentElement.closest('[data-live-region]'))continue;
   if(old.contains(document.activeElement)||old.querySelector('[data-live-dirty="true"]')||[...old.querySelectorAll('input[type=file]')].some(input=>input.files.length)){
    if(old.querySelector('form')&&!old.querySelector('.live-draft-note')){
     const hint=document.createElement('p');hint.className='live-draft-note';hint.textContent='Shipment updated. Your draft has been kept; review the current status before saving.';old.prepend(hint);
    }
    continue;
   }
   const updated=incoming.querySelector(`[data-live-region="${name}"]`);if(!updated)continue;
   const replacement=document.importNode(updated,true);if(old.tagName==='DETAILS')replacement.open=old.open;
   const scroll=old.scrollLeft;old.replaceWith(replacement);replacement.scrollLeft=scroll;
  }
  const note=document.querySelector('[data-refresh]');if(note)note.textContent='Updated live at '+new Date().toLocaleTimeString();
 }catch(_){pendingRefresh=true;}
 finally{refreshing=false;if(pendingRefresh&&!document.hidden){pendingRefresh=false;clearTimeout(refreshTimer);refreshTimer=setTimeout(refreshRegions,3000);}}
}
function queueRefresh(){clearTimeout(refreshTimer);refreshTimer=setTimeout(refreshRegions,120);}
function revoke(){stopped=true;source?.close();clearInterval(fallback);status('Sign in again');panel.hidden=true;notices=[];unread=0;renderInbox();}
async function syncState(announce=false){
 if(stateLoading||stopped)return;stateLoading=true;
 try{
  const response=await fetch('/api/v1/operations/state/',{cache:'no-store'});
  if(response.status===401||response.status===403){revoke();return;}
  if(!response.ok)throw new Error('Feed unavailable');
  const data=await response.json(),changed=data.cursor>cursor;
  for(const notice of [...data.notifications].reverse())receive(notice,announce);
  notices=data.notifications;unread=data.unread;cursor=Math.max(cursor,data.cursor);renderInbox();
  if(changed)queueRefresh();return true;
 }catch(_){status('Reconnecting');return false;}
 finally{stateLoading=false;}
}
function startFallback(){if(!fallback)fallback=setInterval(()=>syncState(true),3000);}
function connect(){
 if(stopped)return;
 if(!('EventSource' in window)){status('Live checks');startFallback();return;}
 source=new EventSource('/api/v1/operations/stream/?cursor='+cursor);
 source.addEventListener('connected',()=>{status('Live',true);clearInterval(fallback);fallback=null;syncState(true);});
 source.addEventListener('operations',event=>{
  const data=JSON.parse(event.data);cursor=Math.max(cursor,data.pk);receive(data.notification);queueRefresh();
  window.dispatchEvent(new CustomEvent('workspace-live-updated',{detail:data}));
 });
 source.addEventListener('access-revoked',revoke);
 source.onerror=()=>{status('Reconnecting');startFallback();};
}
toggle.addEventListener('click',()=>{panel.hidden=!panel.hidden;toggle.setAttribute('aria-expanded',String(!panel.hidden));if(!panel.hidden)syncState(false);});
document.addEventListener('click',event=>{if(!event.target.closest('.notification-centre')){panel.hidden=true;toggle.setAttribute('aria-expanded','false');}});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!panel.hidden){panel.hidden=true;toggle.setAttribute('aria-expanded','false');toggle.focus();}});
$('notifications-read').addEventListener('click',async()=>{
 try{const response=await fetch('/api/v1/operations/read/',{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf()},body:JSON.stringify({through:cursor})});
  if(!response.ok)throw new Error();notices.forEach(notice=>notice.read=true);unread=(await response.json()).unread;renderInbox();
  try{localStorage.setItem('pravah-notifications-read:'+root.dataset.liveUser,String(Date.now()));}catch(_){}
 }catch(_){$('notification-permission-note').textContent='Could not mark notifications read. Try again.';}
});
$('desktop-alerts').addEventListener('click',async()=>{
 const note=$('notification-permission-note');
 if(!('Notification' in window)||!window.isSecureContext){note.textContent='Desktop alerts need HTTPS or localhost. In-app notifications are already active.';return;}
 const permission=await Notification.requestPermission();
 localStorage.setItem('pravah-desktop-alerts',permission==='granted'?'1':'0');
 note.textContent=permission==='granted'?'Desktop alerts enabled while an admin tab stays open.':'Desktop alerts are off. In-app notifications remain active.';
});
document.addEventListener('visibilitychange',()=>{if(!document.hidden){syncState(true);if(pendingRefresh)queueRefresh();}});
window.addEventListener('online',()=>syncState(true));
window.addEventListener('storage',event=>{if(event.key==='pravah-notifications-read:'+root.dataset.liveUser)syncState(false);});
window.addEventListener('pagehide',()=>{source?.close();clearInterval(fallback);fallback=null;});
window.addEventListener('pageshow',event=>{if(event.persisted){source?.close();syncState(false).then(connect);}});
syncState(false).then(ok=>{connect();if(!ok)startFallback();});
})();
