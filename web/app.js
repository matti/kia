"use strict";

const $ = id => document.getElementById(id);
const all = selector => [...document.querySelectorAll(selector)];
const paths = {
  refresh:"M20 5v6h-6 M4 19v-6h6 M20 11a8 8 0 0 0-14-4 M4 13a8 8 0 0 0 14 4",
  lock:"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
  unlock:"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0 M12 14v3",
  lights:"M10 5C6 5 3 8 3 12s3 7 7 7h3V5z M17 7h4 M17 12h5 M17 17h4",
  window:"M3 19V5h10l8 9v5z M3 14h18",
  more:"M5 12h.2 M12 12h.2 M19 12h.2",
  fan:"M12 12C3 10 5 2 10 3c4 1-1 6 2 9 2-9 10-7 9-2-1 4-6-1-9 2 9 2 7 10 2 9-4-1 1-6-2-9-2 9-10 7-9 2 1-4 6 1 9-2z",
  wind:"M7 17 2 8q10-6 20 0l-5 9 M9 19q-2-2 0-4t0-4 M12 19q-2-2 0-4t0-4 M15 19q-2-2 0-4t0-4",
  rear:"M6 17H3V6h18v11h-3 M9 20q-2-2 0-5t0-5 M12 20q-2-2 0-5t0-5 M15 20q-2-2 0-5t0-5",
  wheel:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M3 11q9-4 18 0 M4 13q6 0 6 7 M20 13q-6 0-6 7 M11 13h2",
  clock:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2",
  power:"M12 3v9 M7 6a8 8 0 1 0 10 0",
  bolt:"M14 2 4 14h7l-1 8 10-12h-7z",
  car:"M3 11l3-6h12l3 6v8h-3v-2H6v2H3z M3 11h18 M6 14h2 M16 14h2",
  pin:"M12 22S4 14 4 10a8 8 0 0 1 16 0c0 4-8 12-8 12z M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  route:"M8 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0 M8 6h9a3 3 0 0 1 0 6H7a3 3 0 0 0 0 6h9 M21 18a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  plug:"M8 3v5 M16 3v5 M5 8h14v3a7 7 0 0 1-14 0z M12 18v4",
  minus:"M5 12h14",plus:"M5 12h14 M12 5v14",close:"M6 6l12 12 M18 6 6 18",
  copy:"M9 9h11v12H9z M15 6V3H4v12h2"
};
function icon(el,name) {
  el.querySelector("svg")?.remove();
  el.insertAdjacentHTML("afterbegin",'<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="'+(name==="more"?3.6:1.75)+'" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[name]+'"/></svg>');
}
all("[data-icon]").forEach(el=>icon(el,el.dataset.icon));

let car={}, temp=22, view="home", busy=false, fix=null, zoom=1, alertTimer;
let pendingView=null;
const value=(n,unit="")=>n==null?"Unknown":n+unit;
const state=(v,on="On",off="Off")=>v==null?"Unknown":v?on:off;
const localDay=()=>new Date().toLocaleDateString("sv-SE",{timeZone:"Europe/Helsinki"});
const actions={lock:"Lock doors",unlock:"Unlock doors",lights:"Flash lights",horn:"Sound horn and flash lights",
  "heat stop":"Stop climate","charge start":"Start charging","charge stop":"Stop charging",
  "windows open":"Open all windows","windows close":"Close all windows","windows vent":"Vent all windows",
  "valet on":"Enable valet mode","valet off":"Disable valet mode","port open":"Open charge port","port close":"Close charge port"};
function timeText(stamp) {
  if (!stamp) return "Time unknown";
  const delta=Math.floor((Date.now()-Date.parse(stamp))/60000);
  if (delta<0 || delta>=1440) return new Date(stamp).toLocaleString([], {dateStyle:"short",timeStyle:"short"});
  return delta===0?"just now":delta<60?delta+" min ago":Math.floor(delta/60)+" h "+delta%60+" min ago";
}
function node(tag,text,cls=""){
  const el=document.createElement(tag);
  el.textContent=text; el.className=cls; return el;
}
function list(el,rows){
  el.replaceChildren();
  for (const [label,val] of rows){
    const row=node("div","");
    row.append(node("span",label),node("span",val)); el.append(row);
  }
}
function message(text){
  clearTimeout(alertTimer);
  $("alert").textContent=text; $("alert").hidden=false;
  alertTimer=setTimeout(()=>$("alert").hidden=true,6500);
}
function options(el,items,selected){
  el.replaceChildren();
  for(const [v,label] of items) el.add(new Option(label,v,false,v===selected));
}
options($("duration"),[5,10,15,20,25,30].map(n=>[n,n+" min"]),10);
$("day").value=localDay();
$("day").max=localDay();
const modal=$("sheet"), body=$("body");
function sheet(title,text=""){
  $("heading").textContent=title;
  body.replaceChildren();
  if(text) body.append(node("p",text));
  if(!modal.open) modal.showModal();
  modal.scrollTop=0;
}
function addButton(label,fn,cls=""){
  const el=node("button",label,"wide "+cls);
  el.onclick=fn;
  body.append(el);
  return el;
}
$("close").onclick=()=>modal.close();
function choose(title,commands){
  sheet(title);
  commands.forEach(cmd=>addButton(actions[cmd],()=>confirmCommand(cmd.split(" "))));
}

async function api(argv){
  if (busy) throw Error("Another request is still in progress.");
  busy=true;
  $("refresh").disabled=true;
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),135000);
  try{
    const r=await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Kia-Client":"1"},
      body:JSON.stringify(argv),signal:controller.signal,cache:"no-store"});
    if(r.status===409) throw Error("Another request is running. Nothing sent.");
    if(r.status===403) throw Error("Check your Tailscale account. Access denied.");
    if(!r.ok) throw Error("No reply from kiad. Check the car before retrying.");
    const reply=await r.json();
    if(reply.code!==0) throw Error(reply.error || (reply.code===3?"Outcome unknown. Check the car before retrying.":"Kia rejected the request."));
    if(reply.warning) message(reply.warning);
    return reply.data;
  }catch(e){
    if(e.name==="AbortError" || e instanceof TypeError) throw Error("Connection interrupted. Check the car before retrying.");
    throw e;
  }finally{
    busy=false;clearTimeout(timer);$("refresh").disabled=false;
    if(pendingView) setTimeout(loadPendingView,0);
  }
}
function confirmCommand(argv,title=actions[argv.join(" ")],text="Send this command to your e-Soul?"){
  if(busy) return message("Please wait for the current request.");
  sheet(title+"?",text);
  addButton(title,async()=>{
    sheet("Sending…",title+". Waiting for Kia to confirm.");
    $("close").disabled=true;
    try{
      const data=await api(argv);
      let result=title+". Kia confirmed the request.";
      if(data.command==="heat") result+=" Requested "+data.celsius+" °C. "+
          (data.reported_celsius==null?"Car target unavailable.":"Car target "+data.reported_celsius+" °C.");
      sheet("Confirmed",result);
      addButton("Done",()=>{modal.close();refresh(false);},"primary");
    }catch(e){
      sheet("Command not confirmed",e.message);
      addButton("Close",()=>modal.close());
    }finally{$("close").disabled=false;}
  },"primary");
  addButton("Cancel",()=>modal.close());
}
modal.oncancel=e=>{if($("close").disabled)e.preventDefault();};
all("[data-command]").forEach(el=>el.onclick=()=>confirmCommand(el.dataset.command.split(" ")));
function stamp(){
  if(!car.updated) return;
  const stale=Date.now()-Date.parse(car.updated)>900000;
  $("age").className=stale?"old":"ok";
  $("age").textContent="Updated "+timeText(car.updated);
}
setInterval(stamp,30000);
function showStatus(s){
  car=s;
  stamp();
  if(!car.updated) $("age").textContent="Update time unknown";
  $("soc").textContent=s.battery_percent??"?";
  $("level").textContent=value(s.battery_percent,"%");
  $("range").textContent=s.range_km==null?"?":Math.round(s.range_km);
  all("meter").forEach(m=>{m.value=s.battery_percent??0;});
  $("charge-state").textContent=state(s.charging,"Charging","Not charging");
  $("doors").textContent=state(s.is_locked,"Locked","Unlocked");
  icon($("doors"),s.is_locked===false?"unlock":"lock");
  const open=key=>["front_left","front_right","back_left","back_right"].map(side=>s[side+"_"+key+"_is_open"]);
  function count(key){
    const flags=open(key);
    return flags.some(Boolean)?flags.filter(Boolean).length+" open":flags.includes(null)?"Unknown":"Closed";
  }
  const warnings=["smart_key_battery","washer_fluid","tire_pressure_all","brake_fluid"].filter(k=>s[k+"_warning_is_on"]);
  list($("details"),[
    ...warnings.map(k=>["Warning",k.replaceAll("_"," ")]),
    ["Odometer",value(s.km?.toLocaleString()," km")],["Cabin target",value(s.target_celsius," °C")],
    ["Blower",state(s.blower_on)],["12 V battery",value(s.car_battery_percentage,"%")],
    ["Doors",count("door")],["Windows",count("window")],["Hood",state(s.hood_is_open,"Open","Closed")],
    ["Trunk",state(s.trunk_is_open,"Open","Closed")]]);
  list($("plug"),[["Cable",state(s.plugged_in,"Connected","Disconnected")],
    ["Charging",state(s.charging)],["Estimated range",value(s.range_km," km")]]);
  for(const id of ["ac","dc"]){
    const n=s["ev_charge_limits_"+id];
    options($(id),[["","Select"],...[50,60,70,80,90,100].map(v=>[v,v+"%"])],n??"");
  }
}
async function refresh(force){
  if(busy) return;
  $("age").textContent=force?"Contacting car…":"Checking status…";
  try{showStatus(await api(force?["status","--refresh"]:["status"]));}
  catch(e){$("age").textContent="Update failed";$("age").className="old";message(e.message);}
}
$("refresh").onclick=()=>{
  sheet("Update vehicle","A live request may wake the car.");
  addButton("Request live status",()=>{modal.close();refresh(true);},"primary");
  addButton("Check cached status",()=>{modal.close();refresh(false);});
};
$("doors").onclick=()=>choose("Door locks",car.is_locked?["unlock","lock"]:["lock","unlock"]);
all("[data-extra]").forEach(b=>b.onclick=()=>b.setAttribute("aria-pressed",b.getAttribute("aria-pressed")!=="true"));
function adjust(change){
  temp=Math.max(14,Math.min(31.5,temp+change));
  $("temp").textContent=temp+"°";
  $("minus").disabled=temp===14; $("plus").disabled=temp===31.5;
}
$("minus").onclick=()=>adjust(-.5);
$("plus").onclick=()=>adjust(.5);
$("heat").onclick=()=>{
  const flags=all("[data-extra][aria-pressed=true]");
  const mins=$("duration").value;
  confirmCommand(["heat",String(temp),"--minutes",mins,...flags.map(el=>el.dataset.extra)],
    "Start climate",temp+" °C for "+mins+" minutes"+(flags.length?" with "+flags.map(b=>({"--defrost":"windshield defrost","--rear":"rear defogger","--wheel":"wheel heat"}[b.dataset.extra])).join(", "):"")+".");
};
$("limits").onclick=()=>{
  const ac=$("ac").value, dc=$("dc").value;
  if(!ac||!dc) return message("Choose both AC and DC limits.");
  confirmCommand(["charge","limit",ac,dc],"Set charge limits","AC "+ac+"% and DC "+dc+"%.");
};

function field(label,type,val="",parent=body){
  const wrapper=node("label",label), el=node("input","");
  el.type=type; el.value=val;
  wrapper.append(el); parent.append(wrapper); return el;
}
function navigation(){
  sheet("Send destination","Enter decimal coordinates.");
  const name=field("Name","text","Destination");
  const pair=node("div","","pair");body.append(pair);
  const lat=field("Latitude","number","",pair),lon=field("Longitude","number","",pair);
  lat.step=lon.step="any";
  addButton("Review destination",()=>{
    if(!name.value.trim()||!lat.value||!lon.value||Math.abs(+lat.value)>90||Math.abs(+lon.value)>180) {
      body.querySelector("p").textContent="Enter a name and valid coordinates."; return;
    }
    confirmCommand(["navigate",lat.value,lon.value,name.value.trim()],"Send destination",name.value+" · "+lat.value+", "+lon.value);
  },"primary");
}
function editSchedule(s,id){
  const charging=id===0, key="departure_"+id+"_";
  sheet(charging?"Off-peak charging":"Departure "+id,"Times follow the vehicle clock. Changes save both departures and charging settings.");
  const start=field(charging?"From":"Departure","time",charging?s.off_peak_start:s[key+"time"]);
  const end=charging?field("Until","time",s.off_peak_end):field("Cabin target (°C)","number",s[key+"climate_temperature"]??22);
  const days=charging?null:field("Days (daily or mon,tue,wed…)","text",s[key+"days"]?.join(",")||"daily");
  const extra=field(charging?"Allow charging outside window":"Defrost windshield","checkbox");
  extra.checked=charging?s.off_peak_only===false:!!s[key+"climate_defrost"];
  addButton("Review schedule",()=>{
    if(!start.value||!end.value||(!charging && (+end.value<17||+end.value>27||(+end.value*2)%1 || !/^(daily|(mon|tue|wed|thu|fri|sat|sun)(,(mon|tue|wed|thu|fri|sat|sun))*)$/.test(days.value))) || (charging && start.value===end.value)){
      body.querySelector("p").textContent=charging?"Choose different start and end times.":"Check the days and use 17 to 27 °C in half-degree steps.";return;
    }
    const argv=["schedule",charging?"charge":"heat",start.value,end.value];
    if(!charging) argv.push("--slot",String(id),"--days",days.value);
    if(extra.checked) argv.push(charging?"--prefer":"--defrost");
    confirmCommand(argv,"Save schedule",charging?start.value+" to "+end.value+(extra.checked?" preferred":" only"):
      "Departure "+id+" · "+start.value+" · "+end.value+" °C · "+days.value+(extra.checked?" · Defrost":""));
  },"primary");
  addButton("Disable schedule",()=>confirmCommand(charging?["schedule","charge","off"]:["schedule","heat","off","--slot",String(id)],
    charging?"Disable off-peak charging":"Disable departure "+id));
}
async function schedule(){
  sheet("Schedules","Checking current settings…");
  try{
    const s=await api(["schedule"]);
    if(!modal.open)return;
    sheet("Schedules","A remote PIN is required to save changes.");
    addButton("Charging · "+(s.charge_schedule?s.off_peak_start+" to "+s.off_peak_end:state(s.charge_schedule)),()=>editSchedule(s,0));
    for(const id of [1,2]){
      const key="departure_"+id+"_";
      addButton("Departure "+id+" · "+(s[key+"enabled"]?s[key+"time"]:state(s[key+"enabled"])),()=>editSchedule(s,id));
    }
  }catch(e){if(modal.open)sheet("Schedules",e.message);}
}
function panel(key){
  if(key==="more"){
    sheet("More controls");
    for(const [title,action] of [["Schedules","schedule"],["Charge port","port"],["Send destination","navigate"],["Valet mode","valet"]])
      addButton(title,()=>panel(action));
    addButton(actions.horn,()=>confirmCommand(["horn"]));
  } else if(key==="schedule") schedule();
  else if(key==="navigate") navigation();
  else if(key==="windows") choose("Windows",["windows vent","windows close","windows open"]);
  else if(key==="port") choose("Charge port",["port open","port close"]);
  else if(key==="valet") choose("Valet mode",["valet on","valet off"]);
}
all("[data-panel]").forEach(b=>b.onclick=()=>panel(b.dataset.panel));
function drawMap(){
  const c=$("streets").getContext("2d");
  c.clearRect(0,0,900,900);
  const map=fix?.streets;
  if(!map) return;
  const scale=900*zoom/800, px=n=>450+(n-400)*scale;
  c.lineCap=c.lineJoin="round";
  for(const [rank,path] of map.paths){
    c.beginPath();
    for(const [x,y] of path)c.lineTo(px(x),px(y));
    if(rank<0){
      c.fillStyle=rank===-2?"#1d4943":"#165782";c.fill();
    }else{
      c.strokeStyle=["","#3a4d64","#52657a","#72889d","#c38e63","#e2a76e"][rank];
      c.lineWidth=(rank*2+2)*Math.sqrt(zoom);c.stroke();
    }
  }
  c.textAlign="center";c.textBaseline="middle";
  const taken=[[450,450,60,65]];
  for(const [rank,x0,y0,name] of map.labels){
    const x=px(x0), y=px(y0);
    c.font=rank===6?"bold 32px sans-serif":"500 27px sans-serif";
    const w=c.measureText(name).width/2+12;
    if(x<w||x>900-w||y<28||y>872||taken.some(([a,b,r,h])=>Math.abs(a-x)<w+r&&Math.abs(b-y)<h+26))continue;
    taken.push([x,y,w,26]);
    c.strokeStyle="#142033";c.lineWidth=8;c.strokeText(name,x,y);
    c.fillStyle=rank===6?"#95ffda":"#eef4ff";c.fillText(name,x,y);
  }
  for(const [r,color] of [[58,"#65f0c431"],[30,"#10151f"],[22,"#65f0c4"]]){
    c.fillStyle=color;c.beginPath();c.arc(450,450,r,0,2*Math.PI);c.fill();
  }
  c.fillStyle="#10151fee";c.fillRect(22,820,136,56);
  c.fillStyle="#fff";c.font="24px sans-serif";c.fillText(100/zoom+" m",90,842);
  c.fillRect(34,860,112,4);
}
async function locate(live){
  if(busy)return;
  $("map-msg").hidden=false;
  $("map-msg").textContent=live?"Requesting live GPS…":"Checking cached position…";
  try{
    fix=await api(live?["location"]:["location","--cached"]);
    $("coords").textContent=fix.latitude.toFixed(6)+", "+fix.longitude.toFixed(6);
    $("fix").textContent=fix.source+" · "+timeText(fix.position_updated);
    $("map-msg").textContent="Outside local map coverage";
    $("map-msg").hidden=!!fix.streets;
    $("zoom").hidden=!fix.streets;
    drawMap();
  }catch(e){$("map-msg").hidden=!!fix;$("map-msg").textContent="Location unavailable";message(e.message);}
}
$("locate").onclick=()=>locate(true);
$("copy").onclick=async()=>{
  if(!fix)return;
  try{await navigator.clipboard.writeText($("coords").textContent);message("Coordinates copied.");}
  catch{message("Select the coordinates to copy them.");}
};
all("#zoom button").forEach((el,i)=>el.onclick=()=>{
  zoom=Math.max(1,Math.min(4,zoom*(i ? 0.5 : 2)));drawMap();
});
async function trips(){
  if(!$("day").value||busy)return;
  const area=$("journeys");
  area.replaceChildren(node("p","Checking trips…"));
  try{
    const result=await api(["trips",$("day").value]);
    const sum=result.summary;
    if(!sum){area.replaceChildren(node("p","No trips reported for this day."));return;}
    const summary=node("article","");
    summary.append(node("strong",sum.distance+" km"),node("p",sum.drive_time+" min · "+sum.avg_speed+" km/h average"));
    area.replaceChildren(summary);
    const point=p=>p?p.latitude.toFixed(5)+", "+p.longitude.toFixed(5):"Unknown";
    for(const t of result.trip_list){
      const row=node("div","","list");
      const data=[[t.hhmmss.slice(0,2)+":"+t.hhmmss.slice(2,4),t.distance+" km · "+t.drive_time+" min"]];
      if(t.start_position||t.end_position)data.push(["Est. start",point(t.start_position)],["Est. end",point(t.end_position)]);
      list(row,data);area.append(row);
    }
    area.append(node("p","Trip times use Kia’s regional clock. Positions are estimated from parking records."));
  }catch(e){area.replaceChildren(node("p",e.message));}
}
// Only passive reads can wait behind a request. Discard abandoned tabs.
function loadPendingView(){
  if(busy)return;
  const key=pendingView;
  pendingView=null;
  if(key!==view)return;
  if(key==="map"&&!fix)locate(false);
  if(key==="trips")trips();
}
$("day").onchange=()=>{pendingView="trips";loadPendingView();};
function tab(key){
  view=key;
  for(const section of all("main > section"))section.hidden=section.id!==key;
  for(const b of all("[data-tab]")){
    if(b.dataset.tab===key)b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  }
  window.scrollTo(0,0);
  pendingView=key;
  if(key==="trips"&&busy)$("journeys").replaceChildren(node("p","Waiting for the previous request…"));
  loadPendingView();
}
all("[data-tab]").forEach(b=>b.onclick=()=>tab(b.dataset.tab));
document.addEventListener("visibilitychange",()=>{
  if(!document.hidden){stamp();if(fix)$("fix").textContent=fix.source+" · "+timeText(fix.position_updated);}
});
refresh(false);
