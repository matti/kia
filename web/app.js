"use strict";

const $ = id => document.getElementById(id);
const all = selector => [...document.querySelectorAll(selector)];
const paths = {
  refresh:"M20 5v6h-6 M4 19v-6h6 M20 11a8 8 0 0 0-14-4 M4 13a8 8 0 0 0 14 4",
  lock:"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
  unlock:"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0 M12 14v3",
  lights:"M10 5C6 5 3 8 3 12s3 7 7 7h3V5z M17 7h4 M17 12h5 M17 17h4",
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
  minus:"M5 12h14",plus:"M5 12h14 M12 5v14",close:"M6 6l12 12 M18 6 6 18",
  copy:"M9 9h11v12H9z M15 6V3H4v12h2"
};
function icon(el,name) {
  el.querySelector("svg")?.remove();
  el.insertAdjacentHTML("afterbegin",'<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="'+(name==="more"?3.6:1.75)+'" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[name]+'"/></svg>');
}
all("[data-icon]").forEach(el=>icon(el,el.dataset.icon));

let car={}, temp=22, view="home", busy=false, fix=null, zoom=1, alertTimer, spotData=null, autoData=null;
let pendingView=null;
const value=(n,unit="")=>n==null?"Unknown":n+unit;
const state=(v,on="On",off="Off")=>v==null?"Unknown":v?on:off;
const localDay=()=>new Date().toLocaleDateString("sv-SE",{timeZone:"Europe/Helsinki"});
const actions={lock:"Lock doors",unlock:"Unlock doors",lights:"Flash lights",horn:"Sound horn and flash lights",
  "heat stop":"Stop climate","charge start":"Start charging","charge stop":"Stop charging",
  "valet on":"Enable valet mode","valet off":"Disable valet mode"};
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
options($("spot-hours"),[["","Auto (3.6 kW)"],...[1,2,3,4,5,6,8,10,12].map(n=>[String(n),n+" h"])],"");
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
      if(argv[0]==="auto") showAuto(data);
      let result=title+". Kia confirmed the request.";
      if(argv[0]==="auto") result=title+" updated.";
      if(data.command==="heat") result+=" Requested "+data.celsius+" °C. "+
          (data.reported_celsius==null?"Car target unavailable.":"Car target "+data.reported_celsius+" °C.");
      sheet("Confirmed",result);
      addButton("Done",()=>{modal.close();if(argv[0]!=="auto")refresh();},"primary");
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
function fmtDuration(min){
  if(min==null || min<=0) return "";
  const h=Math.floor(min/60), m=min%60;
  if(h && m) return h+"h "+String(m).padStart(2,"0")+"m";
  return h?h+"h":m+"m";
}
function fmtPower(kw,src,verbose=false){
  if(kw==null) return "";
  const base=(src==="car"?"":"~")+Number(kw).toFixed(1)+" kW";
  if(verbose && (src==="rate" || src==="eta")) return base+" (from "+(src==="rate"?"rate":"ETA")+")";
  return base;
}
function autoHint(a){
  if(a.next_start?.hhmm) return "next "+a.next_start.hhmm;
  if(a.need_max_snt!=null) return "need <="+a.need_max_snt+" snt";
  return "";
}
function autoChargeState(s){
  const a=s.auto;
  let base;
  if(!a?.enabled || a.state==="away" || a.state==="unplugged" || a.state==="unavailable")
    base=state(s.charging,"Charging","Not charging");
  else if(a.state==="stopping") base="Charging · auto stopping";
  else if(a.state==="starting") base="Auto starting";
  else if(a.state==="charging") base=a.target_percent!=null?"Auto charging to "+a.target_percent+"%":"Auto charging";
  else if(a.state==="manual_charging") base="Charging · manual override";
  else if(a.state==="manual_stopped") base="Stopped · manual override";
  else if(a.state==="paused" || a.state==="waiting"){
    const h=autoHint(a), prefix=a.state==="paused"?"Paused by auto":"Waiting";
    base=h?prefix+" · "+h:prefix;
  }
  else if(a.state==="at_cap") base=a.max_target_percent!=null?"At auto cap ("+a.max_target_percent+"%)":"At auto cap";
  else if(a.state==="cooldown") base="Auto cooldown";
  else base=state(s.charging,"Charging","Not charging");
  if(s.charging && a?.state!=="stopping"){
    const extra=[fmtPower(s.power_kw,s.power_source),fmtDuration(s.charge_remain_min)].filter(Boolean);
    if(extra.length) return base+" · "+extra.join(" · ");
  }
  return base;
}
function autoDetailText(a){
  const price=a.price_snt!=null?" at "+a.price_snt.toFixed(2)+" snt":"";
  const tgt=a.target_percent!=null?"target "+a.target_percent+"%"+price:price.trim();
  const h=autoHint(a);
  if(a.state==="stopping") return "Stopping ("+(tgt||"high price")+(h?", "+h:"")+")";
  if(a.state==="starting" || a.state==="charging") return (a.state==="starting"?"Starting":"Charging")+" toward "+a.target_percent+"%"+price;
  if(a.state==="manual_charging") return "Manual override"+(tgt?" ("+tgt+")":"");
  if(a.state==="manual_stopped") return "Manual stop"+(tgt?" ("+tgt+")":"");
  if(a.state==="paused" || a.state==="waiting"){
    const parts=[tgt,h].filter(Boolean).join(" · ");
    return (a.state==="paused"?"Paused":"Waiting")+(parts?" ("+parts+")":"");
  }
  if(a.state==="away") return "Away from home";
  if(a.state==="unplugged") return "Unplugged"+(tgt?" ("+tgt+")":"");
  if(a.state==="at_cap") return "At max target ("+a.max_target_percent+"%)";
  if(a.state==="cooldown") return "Cooldown"+(tgt?" ("+tgt+")":"");
  return a.reason||"Unavailable";
}
function showStatus(s){
  car=s;
  stamp();
  if(!car.updated) $("age").textContent="Update time unknown";
  $("soc").textContent=s.battery_percent??"?";
  $("level").textContent=value(s.battery_percent,"%");
  $("range").textContent=s.range_km==null?"?":Math.round(s.range_km);
  all("meter").forEach(m=>{m.value=s.battery_percent??0;});
  $("charge-state").textContent=autoChargeState(s);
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
  const plugRows=[["Cable",state(s.plugged_in,"Connected","Disconnected")],["Charging",state(s.charging)]];
  if(s.charging){
    const pwr=fmtPower(s.power_kw,s.power_source,true), dur=fmtDuration(s.charge_remain_min);
    if(pwr) plugRows.push(["Charging power",pwr]);
    if(dur) plugRows.push(["Time remaining",dur+(s.charge_target_percent!=null?" to "+s.charge_target_percent+"%":"")]);
  }
  if(s.auto?.enabled) plugRows.push(["Auto charge",autoDetailText(s.auto)]);
  plugRows.push(["Estimated range",value(s.range_km," km")]);
  list($("plug"),plugRows);
  for(const id of ["ac","dc"]){
    const n=s["ev_charge_limits_"+id];
    options($(id),[["","Select"],...[50,60,70,80,90,100].map(v=>[v,v+"%"])],n??"");
  }
  renderSpot();
}
async function refresh(){
  if(busy) return;
  $("age").textContent="Contacting car…";
  try{showStatus(await api(["status"]));}
  catch(e){$("age").textContent="Update failed";$("age").className="old";message(e.message);}
}
$("refresh").onclick=()=>refresh();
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
function spotHours(){
  const manual=$("spot-hours").value;
  if(manual) return +manual;
  if(car.battery_percent==null || car.ev_charge_limits_ac==null) return 4;
  if(car.battery_percent>=car.ev_charge_limits_ac) return 0;
  const kwh=64*(car.ev_charge_limits_ac-car.battery_percent)/100/0.9;
  return Math.min(95,Math.max(1,Math.ceil(kwh/3.6*4)))/4;
}
function findSpotWindow(hours){
  if(!spotData?.slots?.length || hours<=0) return null;
  const by=$("spot-by").value||"07:00", curDate=localDay();
  const curHHMM=new Date().toLocaleTimeString("en-GB",{timeZone:"Europe/Helsinki",hour:"2-digit",minute:"2-digit",hour12:false});
  const [y,m,d]=curDate.split("-").map(Number);
  const nextDate=new Date(Date.UTC(y,m-1,d+1)).toISOString().slice(0,10);
  const cutoff=(by>curHHMM?curDate:nextDate)+"T"+by;
  const now=Date.now();
  const cand=spotData.slots.filter(s=>Date.parse(s.end)>now && s.end.slice(0,16)<=cutoff);
  const n=Math.min(95,Math.max(1,Math.ceil(hours*4)));
  let best=null, bestSum=Infinity;
  for(let i=0;i<=cand.length-n;i++){
    if(Math.round((Date.parse(cand[i+n-1].start)-Date.parse(cand[i].start))/900000)!==n-1) continue;
    let sum=0; for(let j=0;j<n;j++) sum+=cand[i+j].snt;
    if(sum<bestSum){bestSum=sum; best=cand.slice(i,i+n);}
  }
  if(!best) return null;
  const avg=bestSum/n, gridKwh=(+$("spot-hours").value || car.battery_percent==null || car.ev_charge_limits_ac==null)?hours*3.6:64*(car.ev_charge_limits_ac-car.battery_percent)/100/0.9;
  return {start:best[0].start.slice(11,16),end:best[n-1].end.slice(11,16),startIso:best[0].start,endIso:best[n-1].end,
    hours:n/4,avg,eur:gridKwh*avg/100};
}
function drawSpot(win){
  const c=$("spot-chart").getContext("2d");
  c.clearRect(0,0,600,170);
  const hours=spotData?.hourly||[];
  if(!hours.length) return;
  const prices=hours.map(h=>h.snt), lo=Math.min(...prices), hi=Math.max(...prices), span=hi-lo||1;
  const step=600/hours.length, barW=Math.max(6,step-5);
  const ws=win?Date.parse(win.startIso):0, we=win?Date.parse(win.endIso):0;
  c.font="19px sans-serif";c.textAlign="center";
  hours.forEach((h,i)=>{
    const hs=Date.parse(h.start), selected=win && hs<we && hs+3600000>ws;
    const x=i*step+(step-barW)/2, frac=(h.snt-lo)/span, bh=Math.max(12,Math.round(frac*98)+14), y=132-bh;
    c.fillStyle=selected?"#65f0c4":h.current?"#67dcf8":h.snt>=20?"#ff6579":h.snt>=10?"#ffbc61":"#3e4d65";
    c.fillRect(x,y,barW,bh);
    if(i%3===0){c.fillStyle="#a7b3c9";c.fillText(h.label,x+barW/2,160);}
  });
}
function renderSpot(){
  if(!spotData) return;
  $("spot-now").textContent=spotData.now_snt==null?"Price unknown":spotData.now_snt.toFixed(2)+" snt/kWh";
  const hours=spotHours();
  if(hours===0){
    drawSpot(null);
    $("spot-summary").textContent="Battery is already at the AC limit ("+car.ev_charge_limits_ac+"%). Pick manual hours to schedule.";
    return;
  }
  const win=findSpotWindow(hours);
  drawSpot(win);
  $("spot-summary").textContent=win
    ?win.start+" - "+win.end+" ("+win.hours+" h) · avg "+win.avg.toFixed(2)+" snt/kWh · ~"+win.eur.toFixed(2)+" €"
    :"Not enough spot prices before "+($("spot-by").value||"07:00")+".";
}
async function loadSpot(){
  if(busy) return;
  $("spot-summary").textContent="Loading spot prices…";
  try{spotData=await api(["spot"]);renderSpot();}
  catch(e){$("spot-summary").textContent=e.message;}
}
$("spot-by").onchange=renderSpot;
$("spot-hours").onchange=renderSpot;
$("spot-schedule").onclick=()=>{
  const by=$("spot-by").value||"07:00", manual=$("spot-hours").value;
  const argv=["charge","cheap","--by",by];
  if(manual) argv.push("--hours",manual);
  const win=findSpotWindow(spotHours());
  confirmCommand(argv,"Schedule spot charging",win?win.start+" to "+win.end+" · avg "+win.avg.toFixed(2)+" snt/kWh (~"+win.eur.toFixed(2)+" €).":"Schedule cheapest charging window before "+by+"?");
};
function showAuto(a){
  autoData=a;
  $("auto-badge").textContent=a.enabled?"Active":"Off";
  $("auto-toggle").textContent=a.enabled?"Disable":"Enable";
  $("auto-toggle").className=a.enabled?"":"primary";
  const brackets=a.brackets.map(b=>"<="+b.max_snt+" snt: "+b.target_percent+"%").join(", ");
  const rows=[
    ["Status",a.decision||"off"],
    ["Home",a.home_configured?"Set ("+a.radius_m+" m)":"Not set"],
    ["Target",a.target_percent==null?"Unknown":a.target_percent+"%"],
    ["Brackets",brackets],
  ];
  if(a.manual_override) rows.push(["Override","Manual "+a.manual_override]);
  list($("auto-info"),rows);
}
async function loadAuto(){
  if(busy) return;
  try{showAuto(await api(["auto"]));}
  catch(e){list($("auto-info"),[["Status",e.message]]);}
}
$("auto-toggle").onclick=()=>{
  const on=!autoData?.enabled;
  confirmCommand(["auto",on?"on":"off"],on?"Enable auto charging":"Disable auto charging",
    on?"Let kiad start and stop home charging automatically by spot price?":"Stop automatic spot-price charging?");
};
$("auto-home").onclick=()=>confirmCommand(["auto","home"],"Set home location",
  "Save the car's current GPS position as home (200 m radius)?");
$("auto-edit").onclick=()=>{
  sheet("Price brackets","Enter PRICE:PERCENT pairs separated by spaces (max 80%).");
  const cur=(autoData?.brackets||[]).map(b=>b.max_snt+":"+b.target_percent).join(" ")||"3:80 6:70 10:50 15:30";
  const input=field("Brackets (snt:%)","text",cur);
  addButton("Save brackets",()=>{
    const items=input.value.trim().split(/\s+/).filter(Boolean);
    if(!items.length) return;
    confirmCommand(["auto","brackets",...items],"Save brackets",items.join(" "));
  },"primary");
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
    for(const [title,action] of [["Schedules","schedule"],["Send destination","navigate"],["Valet mode","valet"]])
      addButton(title,()=>panel(action));
    addButton(actions.horn,()=>confirmCommand(["horn"]));
  } else if(key==="schedule") schedule();
  else if(key==="navigate") navigation();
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
  if(key==="charge"){
    if(!spotData) loadSpot().then(()=>{if(!autoData) loadAuto();});
    else if(!autoData) loadAuto();
  }
  if(key==="map"&&!fix)locate(true);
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
refresh();
