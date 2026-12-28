"use strict";
const $=id=>document.getElementById(id), el=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n};
let state={entries:[],feeds:[],counts:{},imports:[]}, page=0, itemPage=0, current=null, tab="entries", requestId=0, selected=new Set(), filteredRows=[], batchPage=0;
const size=75;
function status(message,error=false){$("status").textContent=message;$("status").className=message?"status"+(error?" error":""):""}
async function api(url,options={}){const r=await fetch(url,options),j=await r.json();if(!r.ok)throw Error(j.error||"Request failed");return j}
async function send(url,body){return api(url,{method:"POST",headers:{"X-Organizer-Token":state.token,"Content-Type":"application/json"},body:JSON.stringify(body)})}
function td(row,value){const c=el("td",value);row.append(c);return c}
function link(url,label){const a=el("a",label);a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a}
function button(label,fn){const b=el("button",label);b.type="button";b.addEventListener("click",fn);return b}
function empty(body,n,msg){const tr=el("tr"),c=td(tr,msg);c.colSpan=n;body.replaceChildren(tr)}
function metric(label,count){const d=el("div");d.className="metric";d.append(el("strong",Number(count).toLocaleString()),el("span",label));return d}
function pages(target,count,p,limit,fn){const max=Math.max(1,Math.ceil(count/limit));const prev=button("Previous",()=>fn(p-1)),next=button("Next",()=>fn(p+1));prev.disabled=p===0;next.disabled=p+1>=max;target.replaceChildren(prev,el("span",count.toLocaleString()+" results · Page "+(p+1)+" of "+max),next)}
const allSources=["post votes","comment votes","your posts","your comments","saved posts","saved comments"];
function completeEvidence(){return allSources.every(k=>state.engagement_sources?.some(s=>s.source===k))}
function flagged(r){return ["private","restricted","banned","unavailable"].includes(r.availability)|| (r.availability==="unknown"&&!!r.sidebar_flag)}
function inactive(r,days){return r.last_post_date && (Date.now()-Date.parse(r.last_post_date))/86400000>=days}
function matchesEvidence(r,e){switch(e){case "flagged":return flagged(r);case "no-interactions":return completeEvidence()&&r.recorded_interactions===0;case "hidden":return !!r.engagement["hidden posts"];case "suggestion":return !r.category&&!!r.suggested_category;case "unknown-date":return !r.last_post_date;case "observed":return !!r.observation;case "unobserved":return !r.observation;case "idle90":return inactive(r,90);case "idle365":return inactive(r,365);default:return true}}
function queue(label,n,e){const b=button(n===null?label+" · reimport ZIP":label+" · "+n.toLocaleString(),()=>{clearFilters();$("decision").value="review";$("evidence").value=e;renderEntries()});b.disabled=n===null;return b}
function clearFilters(){["search","type","nsfw","decision","feed","category","evidence"].forEach(id=>$(id).value="");$("scope").value="subscribed";page=0;selected.clear()}
async function load(){state=await api("/api/state");const subs=state.entries.filter(r=>r.subscribed);$("metrics").replaceChildren(metric("Subreddits",subs.filter(r=>r.kind==="subreddit").length),metric("Followed accounts",subs.filter(r=>r.kind==="user").length),metric("Awaiting review",subs.filter(r=>r.decision==="review").length),metric("Custom Feeds",state.feeds.length),metric("Saved items",(state.counts["saved post"]||0)+(state.counts["saved comment"]||0)),metric("Hidden posts",state.counts["hidden post"]||0));
const old=$("feed").value;$("feed").replaceChildren(new Option("Any feed",""),new Option("No feed","__none"),...state.feeds.map(f=>new Option(f.name,f.name)));if([...$("feed").options].some(o=>o.value===old))$("feed").value=old;
const cat=$("category").value;const categories=[...new Set(state.entries.map(r=>r.category).filter(Boolean))].sort();$("category").replaceChildren(new Option("Any category",""),new Option("Uncategorized","__none"),...categories.map(c=>new Option(c,c)));if([...$("category").options].some(o=>o.value===cat))$("category").value=cat;
const rev=subs.filter(r=>r.decision==="review");
$("cleanup").replaceChildren(queue("Availability flags",rev.filter(flagged).length,"flagged"),queue("No recorded interaction",completeEvidence()?rev.filter(r=>r.recorded_interactions===0).length:null,"no-interactions"),queue("Category suggestions",rev.filter(r=>!r.category&&r.suggested_category).length,"suggestion"),queue("Last recorded post 90+ days",rev.filter(r=>inactive(r,90)).length,"idle90"),button("Reset filters",()=>{clearFilters();renderEntries()}));
$("evidenceCoverage").textContent=completeEvidence()?"Archive interaction records are not live community activity; hidden content is counted separately. No records does not mean inactive.":"Reimport your Reddit ZIP to enable archive interaction evidence. Last community post and availability remain manually verified.";
renderEntries();renderFeeds();renderHistory();renderActivity();if(tab==="items")await renderItems()}
function updateSelection(){const visible=filteredRows.slice(page*size,(page+1)*size);$("selectionCount").textContent=selected.size.toLocaleString()+" selected";$("selectPage").checked=visible.length>0&&visible.every(r=>selected.has(r.key));$("selectPage").indeterminate=visible.some(r=>selected.has(r.key))&&!$("selectPage").checked;$("applyBulk").disabled=!selected.size;$("applySuggestions").disabled=!selected.size}
function renderEntries(){
const q=$("search").value.trim().toLowerCase(),scope=$("scope").value,kind=$("type").value,nsfw=$("nsfw").value,decision=$("decision").value,feed=$("feed").value,category=$("category").value,evidence=$("evidence").value;
let rows=state.entries.filter(r=>(scope==="all"||(scope==="subscribed"?r.subscribed:!r.subscribed))&&(!kind||kind===r.kind)&&(!nsfw||nsfw===r.nsfw)&&(!decision||decision===r.decision)&&(!feed||(feed==="__none"?!r.feeds.length:r.feeds.includes(feed)))&&(!category||(category==="__none"?!r.category:category===r.category))&&matchesEvidence(r,evidence)&&(!q||[r.name,r.category,r.suggested_category,r.notes,...r.feeds].join(" ").toLowerCase().includes(q)));
const sort=$("sort").value;if(sort==="date")rows.sort((a,b)=>(a.last_post_date||"9999").localeCompare(b.last_post_date||"9999"));if(sort==="unknown")rows.sort((a,b)=>Number(!!a.last_post_date)-Number(!!b.last_post_date));if(sort==="interaction")rows.sort((a,b)=>a.recorded_interactions-b.recorded_interactions);if(sort==="hidden")rows.sort((a,b)=>(b.engagement["hidden posts"]||0)-(a.engagement["hidden posts"]||0));if(sort==="own")rows.sort((a,b)=>(a.last_interaction||"9999").localeCompare(b.last_interaction||"9999"));if(sort==="observed")rows.sort((a,b)=>(a.observation?.post_at||"9999").localeCompare(b.observation?.post_at||"9999"));
filteredRows=rows;const keys=new Set(rows.map(r=>r.key));selected=new Set([...selected].filter(k=>keys.has(k)));page=Math.min(page,Math.max(0,Math.ceil(rows.length/size)-1));const body=$("entryRows");body.replaceChildren();
for(const r of rows.slice(page*size,(page+1)*size)){const tr=el("tr"),check=el("input");check.type="checkbox";check.setAttribute("aria-label","Select "+r.name);check.checked=selected.has(r.key);check.addEventListener("change",()=>{if(check.checked)selected.add(r.key);else selected.delete(r.key);updateSelection()});td(tr).append(check);
const name=td(tr);name.append(link(r.url,(r.kind==="user"?"u/":"r/")+r.name));td(tr,r.nsfw).className=r.nsfw==="yes"?"warn":"tag";const categoryCell=td(tr,r.category||r.suggested_category||"—");if(!r.category&&r.suggested_category){categoryCell.className="suggestion";categoryCell.title=r.category_reason;categoryCell.append(el("small","Suggested"))}
td(tr,r.feeds.join(", ")||"—");const postCell=td(tr,r.last_post_date||"Unknown");
if(r.observation){postCell.append(el("small","Visible: "+formatTime(r.observation.post_at)));postCell.title=r.observation.source+" · imported "+formatTime(r.observation.imported_at)+" · "+r.observation.visible_count+" visible posts"}
const records=td(tr,completeEvidence()?String(r.recorded_interactions):r.recorded_interactions?String(r.recorded_interactions)+" (partial)":"Unknown");if(r.engagement["hidden posts"])records.append(el("small",r.engagement["hidden posts"]+" hidden"));if(r.last_interaction)records.append(el("small","Own: "+r.last_interaction));
const availability=td(tr,r.availability+(r.subscribed?"":" · not subscribed"));if(r.sidebar_flag)availability.append(el("small","Sidebar: "+r.sidebar_flag));td(tr,r.decision).className=r.decision;td(tr).append(button("Review",()=>edit(r,"entry")));body.append(tr)}
if(!rows.length)empty(body,10,"No matching entries.");pages($("entryPages"),rows.length,page,size,p=>{page=p;renderEntries()});updateSelection()}
$("selectPage").addEventListener("change",()=>{for(const r of filteredRows.slice(page*size,(page+1)*size)){if($("selectPage").checked)selected.add(r.key);else selected.delete(r.key)}renderEntries()});
$("selectAll").addEventListener("click",()=>{selected=new Set(filteredRows.map(r=>r.key));renderEntries()});
$("clearSelection").addEventListener("click",()=>{selected.clear();renderEntries()});
async function applyBulk(suggestions){if(!selected.size)return;const payload={keys:[...selected]};if(suggestions)payload.suggestions=true;else{if($("bulkDecision").value)payload.decision=$("bulkDecision").value;if($("bulkCategory").value.trim())payload.category=$("bulkCategory").value.trim();if(!payload.decision&&!payload.category){status("Choose a decision or category first.",true);return}}
if(!confirm((suggestions?"Apply suggested categories to blank fields in ":"Update ")+selected.size+" selected entries locally? No Reddit action is performed."))return;
try{const result=await send("/api/bulk",payload);selected.clear();await load();status("Updated "+result.updated+" entries locally.")}catch(e){status(e.message,true)}}
$("applyBulk").addEventListener("click",()=>applyBulk(false));$("applySuggestions").addEventListener("click",()=>applyBulk(true));
function renderFeeds(){const root=$("feedCards");root.replaceChildren();for(const f of state.feeds){const card=el("article");card.className="feedcard";card.append(el("h3",f.name),el("p",f.count+" memberships · "+f.privacy),button("View members",()=>{$("feed").value=f.name;$("scope").value="all";$("search").value="";["type","decision","nsfw","category","evidence"].forEach(id=>$(id).value="");selected.clear();page=0;show("entries")}));root.append(card)}if(!state.feeds.length)root.append(el("p","Import a Reddit ZIP with Custom Feeds to see memberships."))}
function renderHistory(){const body=$("historyRows");body.replaceChildren();for(const r of state.imports){const tr=el("tr");[r.time,r.source,r.records,r.added,r.missing].forEach(v=>td(tr,v));body.append(tr)}if(!state.imports.length)empty(body,5,"No imports yet.")}
async function renderItems(){const request=++requestId;const query=new URLSearchParams({kind:$("itemKind").value,decision:$("itemDecision").value,q:$("itemSearch").value,page:itemPage});try{const d=await api("/api/items?"+query);if(request!==requestId)return;if(itemPage>0&&!d.rows.length){itemPage--;return renderItems()}const body=$("itemRows");body.replaceChildren();for(const r of d.rows){const tr=el("tr"),c=td(tr);if(r.url)c.append(link(r.url,r.url));else c.textContent=r.id;td(tr,r.category||"—");td(tr,r.decision).className=r.decision;td(tr).append(button("Review",()=>edit(r,"item")));body.append(tr)}if(!d.rows.length)empty(body,4,"No matching items.");pages($("itemPages"),d.count,itemPage,100,p=>{itemPage=p;renderItems()})}catch(e){status(e.message,true)}}
function show(name){tab=name;for(const id of ["entries","activity","feeds","items","history"])$(id).hidden=id!==name;document.querySelectorAll("[data-tab]").forEach(b=>b.classList.toggle("active",b.dataset.tab===name));if(name==="entries")renderEntries();if(name==="activity"){renderActivity();pollInbox()}if(name==="items")renderItems()}
function edit(r,type){current={r,type};$("editTitle").textContent=type==="entry"?r.name:"Review "+r.kind;$("editDecision").value=r.decision;$("editCategory").value=r.category;$("editNotes").value=r.notes;$("entryFields").hidden=type!=="entry";if(type==="entry"){$("editNsfw").value=r.nsfw;$("editAvailability").value=r.availability;$("editDate").value=r.last_post_date;const ev=$("editEvidence");ev.replaceChildren(el("strong","Archive evidence"),el("p",Object.entries(r.engagement).map(([k,v])=>k+": "+v).join(" · ")||"No records in imported sources"),el("p","Last own post/comment: "+(r.last_interaction||"Unknown")),el("p","Sidebar flag: "+(r.sidebar_flag||"None recorded")),link(r.url+(r.kind==="subreddit"?"new/":""),"Open Reddit to verify manually"));if(r.observation)ev.append(el("p","Latest visible: "+formatTime(r.observation.post_at)+" · "+r.observation.source+" · imported "+formatTime(r.observation.imported_at)));if(r.suggested_category&&!r.category)ev.append(button("Use suggested category: "+r.suggested_category,()=>{$("editCategory").value=r.suggested_category}))}$("editor").showModal()}
$("editForm").addEventListener("submit",async e=>{e.preventDefault();const {r,type}=current;const payload={key:r.key,kind:r.kind,id:r.id,decision:$("editDecision").value,category:$("editCategory").value,notes:$("editNotes").value};if(type==="entry")Object.assign(payload,{nsfw:$("editNsfw").value,availability:$("editAvailability").value,last_post_date:$("editDate").value});try{await send("/api/"+type,payload);$("editor").close();await load();status("Review saved locally.")}catch(e){status(e.message,true)}});
$("cancel").addEventListener("click",()=>$("editor").close());document.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>show(b.dataset.tab)));for(const id of ["scope","type","nsfw","decision","feed","sort","search","category","evidence"])$(id).addEventListener(id==="search"?"input":"change",()=>{page=0;selected.clear();renderEntries()});for(const id of ["itemKind","itemDecision","itemSearch"])$(id).addEventListener(id==="itemSearch"?"input":"change",()=>{itemPage=0;renderItems()});
$("file").addEventListener("change",async()=>{const file=$("file").files[0];if(!file)return;const ext=file.name.split(".").pop().toLowerCase(),source=ext==="htm"?"html":ext;try{if(!["zip","csv","html"].includes(source))throw Error("Select a ZIP, CSV, or saved HTML file.");if(source==="zip"&&!confirm("Use the ZIP as the latest subscription snapshot? Missing subscriptions will be marked absent, not deleted. Local review decisions are preserved."))return;status("Importing locally…");const result=await api("/api/import?source="+source,{method:"POST",headers:{"X-Organizer-Token":state.token,"Content-Type":"application/octet-stream"},body:file});page=0;await load();status(result.duplicate?"This activity page was already imported.":result.activity?"Observed "+result.records+" communities; "+result.not_visible+" requested but not visible. No subscriptions changed.":"Imported "+result.records.toLocaleString()+" entries; "+result.added+" new, "+result.missing+" absent from ZIP. No Reddit changes made.")}catch(e){status(e.message,true)}finally{$("file").value=""}});
function formatTime(value){if(!value)return "Unknown";const d=new Date(value);return Number.isNaN(d.getTime())?"Unknown":d.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"})}
function renderActivity(){
const subs=state.entries.filter(r=>r.subscribed&&r.kind==="subreddit"),observed=subs.filter(r=>r.observation).length;
const isUnattempted=r=>!r.observation&&!r.activity_attempt;
const isMissing=r=>!r.observation&&!!r.activity_attempt;
$("activityMetrics").replaceChildren(metric("Subscribed communities",subs.length),metric("Visible post evidence",observed),metric("Unattempted",subs.filter(isUnattempted).length),metric("Attempted, not visible",subs.filter(isMissing).length),metric("Manually recorded dates",subs.filter(r=>r.last_post_date).length));
const mode=$("activityScope").value,q=$("activitySearch").value.trim().toLowerCase(),batch=Number($("batchSize").value);
const candidates=subs.filter(r=>(mode==="all"||(mode==="unattempted"?isUnattempted(r):mode==="missing"?isMissing(r):!r.observation))&&(mode!=="no-interactions"||(completeEvidence()&&r.recorded_interactions===0))&&(!q||[r.name,r.category,r.suggested_category].join(" ").toLowerCase().includes(q)));
candidates.sort((a,b)=>a.recorded_interactions-b.recorded_interactions||a.name.localeCompare(b.name));
const groups=[];
if(mode==="missing"){
 const singles=candidates.filter(r=>(r.activity_attempt?.misses||0)>=2), others=candidates.filter(r=>(r.activity_attempt?.misses||0)<2);
 for(let i=0;i<others.length;i+=Math.min(batch,3))groups.push(others.slice(i,i+Math.min(batch,3)));
 for(const r of singles)groups.push([r]);
}else{for(let i=0;i<candidates.length;i+=batch)groups.push(candidates.slice(i,i+batch))}
const limit=20;batchPage=Math.min(batchPage,Math.max(0,Math.ceil(groups.length/limit)-1));const root=$("batchRows");root.replaceChildren();
for(const group of groups.slice(batchPage*limit,(batchPage+1)*limit)){const item=el("article");item.className="batch";const desc=el("div");desc.append(el("strong",group.map(r=>"r/"+r.name).join(" · ")),el("p",group.filter(r=>r.observation).length+" / "+group.length+" observed · "+group.filter(r=>r.activity_attempt).length+" attempted"));const a=link("https://old.reddit.com/r/"+group.map(r=>encodeURIComponent(r.name)).join("+")+"/new/","Open New feed ↗");a.className="button";item.append(desc,a);root.append(item)}
if(!groups.length)root.append(el("p","No matching communities."));
pages($("batchPages"),groups.length,batchPage,limit,p=>{batchPage=p;renderActivity()});
}
let inboxCount=-1,inboxBusy=false;
async function pollInbox(){
 if(inboxBusy||tab!=="activity")return;
 inboxBusy=true;
 try{
  const info=await api("/api/inbox");
  $("inboxStatus").textContent=info.enabled?"Local inbox active · "+info.count+" file(s) processed":"Local inbox not configured · use manual import";
  const list=$("inboxResults");list.replaceChildren();
  for(const r of info.recent.slice(0,4)){const line=el("p",r.filename+" · "+r.detail);line.className=r.outcome==="skipped"?"warn":"muted";list.append(line)}
  if(info.count!==inboxCount){
   if(inboxCount!==-1||info.count>0)await load();
   inboxCount=info.count;
  }
 }catch(e){$("inboxStatus").textContent="Inbox status unavailable"}finally{inboxBusy=false}
}
setInterval(pollInbox,5000);
for(const id of ["activityScope","batchSize","activitySearch"])$(id).addEventListener(id==="activitySearch"?"input":"change",()=>{batchPage=0;renderActivity()});
$("activityFiles").addEventListener("change",async()=>{
const input=$("activityFiles"), files=[...input.files];if(!files.length)return;
input.disabled=true;let total=0,missing=0,success=0,failed=0,duplicates=0;
try{for(const file of files){status("Importing saved activity page "+(success+failed+1)+" of "+files.length+"…");try{const result=await api("/api/import?source=activity",{method:"POST",headers:{"X-Organizer-Token":state.token,"Content-Type":"application/octet-stream"},body:file});total+=result.records;missing+=result.not_visible;success++;if(result.duplicate)duplicates++}catch(e){failed++}}
await load();status("Imported "+success+" saved pages; "+total+" community observations, "+missing+" requested communities not visible"+(duplicates?"; "+duplicates+" duplicate files ignored":"")+(failed?"; "+failed+" files failed":"")+". No subscriptions changed.",failed>0)
}catch(e){status(e.message,true)}finally{input.disabled=false;input.value=""}});
load().catch(e=>status(e.message,true));
