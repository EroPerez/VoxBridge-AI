"use strict";
const $ = id => document.getElementById(id);
const token = location.hash.slice(1) || sessionStorage.getItem("voxbridge-token") || "";
if (location.hash) { sessionStorage.setItem("voxbridge-token", token); history.replaceState(null, "", "/"); }
const names = {models:["Model Studio","Perfiles de voz y traducción"],live:["Conversación en vivo","Habla con naturalidad, sin barreras de idioma."],practice:["Practicar pronunciación","Escucha una voz local y practica tus frases."],files:["Archivos de audio","Traduce y sintetiza audio desde tu equipo."],history:["Historial de reuniones","Relee, busca y exporta tus reuniones cifradas."],hex:["Integración Hex","Conecta tu motor de reconocimiento local."],settings:["Configuración","Controla los modelos y la privacidad."]};
let info = null, lastEvents = [], lastState = null, polling = false, sessionBusy=false, activeEndpoints={}, announcedCaption=null;
function showError(message) { document.querySelector(".diagnostics").classList.toggle("has-error",!!message); $("error").textContent=message; $("error").hidden=!message; $("diag-error").textContent=message; $("diag-error").hidden=!message; }
async function api(path, body) {
 const opts = {headers:{"X-VoxBridge-Token":token}};
 if(body!==undefined){opts.method="POST";opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body);}
 const response=await fetch("/api/"+path,opts);const result=await response.json();
 if(!response.ok)throw Error(result.error||"Error de conexión");return result;
}
// A Studio process started before an update keeps serving the on-disk UI with an
// older /api/info shape; fail with actionable guidance instead of a TypeError.
function requireInfoFields(data){
 const absent=["platform","models","configs","practiceVoices","bundle","preferences"].filter(key=>data[key]===undefined);
 if(absent.length){const error=Error("El proceso de Studio es más antiguo que esta interfaz ("+absent.join(", ")+"). Ciérralo y reinícialo desde el terminal.");error.stale=true;throw error;}
 return data;
}
document.querySelectorAll(".nav").forEach(button=>button.addEventListener("click",()=>{
 document.querySelectorAll(".nav").forEach(b=>{
  b.classList.toggle("active",b===button);
  if(b===button)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");
 });
 document.querySelectorAll(".page").forEach(p=>p.hidden=p.id!==button.dataset.tab);
 if(button.dataset.tab==="settings"){document.querySelector(".diagnostics").open=false;refreshServer();}
  if(button.dataset.tab==="hex"){ $("hex-use").value=value("session-mode");checkHexCommand(); }
  if(button.dataset.tab==="history"){
   api("history-location").then(data=>{$("history-location").textContent=data.path;})
    .catch(()=>{$("history-location").textContent="No se pudo consultar la ubicación. Vuelve a abrir esta sección.";});
   if(!value("history-profile-input"))$("history-profile-input").value=value("history-profile");
  }
 const [title,description]=names[button.dataset.tab];$("page-title").textContent=title;$("page-description").textContent=description;
}));
function value(id){return $(id).value;}
function stagesFor(use){
 const config=prefs[use]||value("config");
 return {config,translation:prefs[use+"Translation"]||config,voice:prefs[use+"Voice"]||config,
  asrEs:prefs[use+"AsrEs"]||"",asrEn:prefs[use+"AsrEn"]||""};
}
function settings(use=value("session-mode")){return {...stagesFor(use),preset:prefs[use+"Preset"]||"balanced",mine:value("mine"),theirs:value("theirs"),cloud:$("cloud").checked,strict:$("strict").checked};}
function wholeFlow(data){return info.models.find(m=>m.id===data.config&&m.s2st);}
function usesCloud(data){const whole=wholeFlow(data);if(whole)return !!whole.remoteVoice;return info.models.some(m=>(data.config===m.id&&m.remoteAsr)||(data.translation===m.id&&m.remoteTranslation)||(data.voice===m.id&&m.remoteVoice));}
function cloudAllowed(data){
 if(usesCloud(data)&&!data.cloud){showError("Autoriza explícitamente el perfil híbrido en Configuración antes de continuar.");return false;}
 return true;
}
let confirmationPending=false;
function askConfirmation({title,description,summary=[],privacyTitle="",privacyText="",requirements=[],accept="Confirmar",cloud=false}){
 const dialog=$("consent-dialog");
 if(confirmationPending||dialog.open)return Promise.resolve(false);
 confirmationPending=true;
 const opener=document.activeElement,form=$("consent-form"),approve=$("consent-accept");
 $("consent-title").textContent=title;$("consent-description").textContent=description;
 $("consent-privacy-title").textContent=privacyTitle;$("consent-privacy-text").textContent=privacyText;
 $("consent-privacy").hidden=!privacyText;$("consent-privacy").classList.toggle("external-consent",cloud);
 $("consent-summary").hidden=!summary.length;
 $("consent-summary").replaceChildren(...summary.map(([label,detail])=>{const row=document.createElement("div");const dt=document.createElement("dt");dt.textContent=label;const dd=document.createElement("dd");dd.textContent=detail;row.append(dt,dd);return row;}));
 const checks=requirements.map((requirement,i)=>{
  const label=document.createElement("label");label.className="consent-check";
  const input=document.createElement("input");input.type="checkbox";input.required=true;input.id="consent-check-"+i;
  const text=document.createElement("span");text.textContent=requirement;label.append(input,text);$("consent-requirements").append(label);return input;
 });
 approve.textContent=accept;
 const update=()=>{approve.disabled=checks.some(check=>!check.checked);};
 for(const check of checks)check.onchange=update;
 update();dialog.returnValue="";
 return new Promise(resolve=>{
  function cancel(){dialog.close("cancel");}
  function submit(e){
   e.preventDefault();
   if(checks.some(check=>!check.checked))return;
   dialog.close("accept");
  }
  function onClose(){
   form.removeEventListener("submit",submit);$("consent-cancel").removeEventListener("click",cancel);$("consent-close").removeEventListener("click",cancel);
   confirmationPending=false;$("consent-requirements").replaceChildren();
   if(opener?.isConnected&&!opener.disabled)opener.focus();
   resolve(dialog.returnValue==="accept");
  }
  form.addEventListener("submit",submit);$("consent-cancel").addEventListener("click",cancel);$("consent-close").addEventListener("click",cancel);
  dialog.addEventListener("close",onClose,{once:true});
  dialog.showModal();$("consent-cancel").focus();
 });
}
function selectedLabel(id){const el=$(id);return el.selectedOptions?.[0]?.textContent?.trim()||el.value;}
function engineRows(data){
 const find=id=>info.models.find(m=>m.id===id);
 const whole=wholeFlow(data);
 if(whole)return [["Voz a voz",profileName(whole.id),whole.remoteVoice]];
 const asr=find(data.config),mt=find(data.translation),tts=find(data.voice);
 const picked=!asr?.remoteAsr&&(data.asrEs||data.asrEn);
 const recogniser=id=>find(id||data.config)?.engine||id||data.config;
 return [["Transcripción",picked?"ES: "+recogniser(data.asrEs)+" / EN: "+recogniser(data.asrEn):
          asr?.remoteAsr&&prefs.cloud?.asr_model||asr?.engine||data.config,asr?.remoteAsr],
         ["Traducción",mt?.remoteTranslation&&prefs.cloud?.translation_model||mt?.translation||data.translation,mt?.remoteTranslation],
         ["Voz",tts?.voice==="remote"?profileName(tts.id):(tts?.voice||data.voice).toUpperCase(),!!tts?.remoteVoice]];
}
function engineSummary(data){
 return engineRows(data).map(([label,name,remote])=>[label,name+(remote?" · Nube":" · Local")]);
}
function confirmSession(data){
 const media=data.sessionMode==="listen",cloud=usesCloud(data);
 const summary=media?[["Modo","Escuchar contenido · sin micrófono"],["Idioma",selectedLabel("theirs")+" → "+selectedLabel("mine")],["Salida",selectedLabel("headphones")],["Modo de escucha",selectedLabel("inMode")]]:
  [["Modo","Conversación bidireccional"],["Idiomas",selectedLabel("mine")+" ↔ "+selectedLabel("theirs")],["Micrófono",selectedLabel("mic")],["Auriculares",selectedLabel("headphones")],["Tu voz",selectedLabel("outMode")],["Interlocutor",selectedLabel("inMode")]];
 summary.push(...engineSummary(data));
 if(data.record)summary.push(["Grabación","Transcripción cifrada local · "+data.recordRetention+" días"]);
 const requirements=[media?"Autorizo procesar el audio de la aplicación que conecte a VoxBridge.":"Autorizo la captura de los dispositivos seleccionados y he informado a los demás participantes del procesamiento de voz."];
 if(data.record)requirements.push("Autorizo grabar y cifrar la transcripción de esta reunión durante "+data.recordRetention+" días.");
 if(cloud)requirements.push("Autorizo enviar voz o texto al servicio externo del perfil seleccionado.");
 return askConfirmation({title:media?"Autorizar contenido multimedia":"Autorizar sesión de voz",
  description:media?"Revisa la ruta de audio antes de iniciar. El micrófono permanecerá desactivado.":"Revisa los dispositivos y autoriza el procesamiento para esta sesión.",
  summary,privacyTitle:cloud?"Procesamiento híbrido":"Procesamiento local",
  privacyText:(cloud?"El perfil seleccionado puede enviar voz o texto a un servicio externo. ":"Los modelos se ejecutan en tu equipo. ")+(data.record?"La transcripción se graba cifrada localmente con retención de "+data.recordRetention+" días; el audio nunca se graba. ":"No hay grabación automática. ")+(data.captions?"Los subtítulos se conservan en memoria durante la sesión.":"Los subtítulos en memoria están desactivados."),
  requirements,accept:"Autorizar e iniciar",cloud});
}
async function confirmCloud(data){
 if(!cloudAllowed(data))return false;
 if(!usesCloud(data))return true;
 return askConfirmation({title:"Autorizar procesamiento externo",description:"El perfil híbrido puede procesar voz o texto fuera de tu equipo.",
  summary:[["Archivo",selectedFile.name],["Idiomas",selectedLabel("file-source")+" → "+selectedLabel("file-target")],...engineSummary(data)],privacyTitle:"Servicio externo",privacyText:"No se enviará información hasta que confirmes esta operación.",requirements:["Autorizo al servicio externo configurado a procesar voz o texto para esta operación."],accept:"Autorizar procesamiento",cloud:true});
}
async function act(action, data={}){try{showError("");render(await api(action,data));if(["start","file","hex"].includes(action))document.querySelector(".diagnostics").open=true;}catch(e){showError(e.message);}}
function listening(){return value("session-mode")==="listen";}
function rawRoute(){return ["original","captions"].some(mode=>(listening()?[value("inMode")]:[value("outMode"),value("inMode")]).includes(mode));}
function syncModeCards(){
 for(const button of document.querySelectorAll(".mode-card[data-mode]")){
  button.setAttribute("aria-pressed",String(button.dataset.mode===value("session-mode")));
  button.disabled=$("session-mode").disabled||Array.from($("session-mode").options).find(o=>o.value===button.dataset.mode)?.disabled===true;
 }
}
document.querySelectorAll(".mode-card[data-mode]").forEach(button=>button.onclick=()=>{
 if(button.disabled)return;$("session-mode").value=button.dataset.mode;modeUI();
});
function modeUI(){
 if(info) syncProfile();
 const media=listening();syncModeCards();
 $("hero-title").textContent=media?"Escucha contenido en tu idioma.":"Tu voz, en otro idioma.";
 $("listen-help").hidden=!media;$("outgoing-mode").hidden=media;$("mic-controls").hidden=media;
 $("mine-title").textContent=media?"Tu idioma":"Tu voz";$("mine-subtitle").textContent=media?"Escuchar en":"Salida a la llamada";
 $("theirs-title").textContent=media?"Contenido":"Interlocutor";$("theirs-subtitle").textContent=media?"Audio de la aplicación":"Entrada de la llamada";
 $("theirs-label").textContent=media?"Idioma del contenido":"Su idioma";
 $("remote-level-label").textContent=media?"Señal del contenido":"Señal del interlocutor";$("mic-meter-group").hidden=media;
 $("echo-controls").hidden=!$("echo-enabled").checked;
 routeOptions();
}
$("session-mode").onchange=modeUI;
$("echo-enabled").onchange=()=>{$("echo-controls").hidden=!$("echo-enabled").checked;};
$("record").onchange=()=>{$("record-fields").hidden=!$("record").checked;if($("record").checked)$("captions").checked=true;};
function routeConsent(){refreshChecks(); $("route-consent").hidden=!rawRoute()||$("original").checked; }
$("outMode").onchange=$("inMode").onchange=$("original").onchange=routeConsent;
function routeOptions(){
 const same=value("mine")===value("theirs");
 for(const id of ["outMode","inMode"]){const select=$(id);for(const option of select.options){option.disabled=(same&&option.value==="translate")||(!same&&option.value==="normalize")||(id==="inMode"&&listening()&&["original","mute"].includes(option.value));}if(select.selectedOptions[0].disabled)select.value=same?"normalize":"translate";}
 routeConsent();
}
$("mine").onchange=$("theirs").onchange=routeOptions;
$("swap").onclick=()=>{const mine=value("mine");$("mine").value=value("theirs");$("theirs").value=mine;routeOptions();};
let discovering=false;
let available={sources:[],sinks:[]};
const pickerGroups={mic:"sources",headphones:"sinks"};
const pickerActive={mic:0,headphones:0};
const PLACEHOLDER_DEVICE_NAME=/^\(?(null|n\/?a)\)?$/i;
function deviceLabel(d){
 const raw=String(d.name??"").trim();
 return !raw||PLACEHOLDER_DEVICE_NAME.test(raw)?String(d.id??""):raw;
}
function deviceBase(d,id){
 const raw=deviceLabel(d);
 const label=/^(alsa_|bluez_|pulse_|voxbridge_)/i.test(raw)
  ? (id==="mic"?"Micrófono":"Salida")+(/bluez/i.test(raw)?" Bluetooth":/hdmi/i.test(raw)?" HDMI":" del sistema")
  : raw;
 return label;
}
function deviceName(d,devices,id){
 const label=deviceBase(d,id);
 const duplicates=devices.filter(item=>deviceBase(item,id)===label);
 return duplicates.length>1?label+" · "+(duplicates.indexOf(d)+1):label;
}
function deviceMeta(d){
 return [d.kind==="bluetooth"?"Bluetooth":null,d.default?"Predeterminado":null,d.muted?"Silenciado":null,({RUNNING:"En uso",IDLE:"Disponible",SUSPENDED:"En reposo · disponible"})[d.state]||null].filter(Boolean).join(" · ")||"Dispositivo disponible";
}
function closePicker(id,focus=false){
 const list=$(id+"-options"),trigger=$(id+"-trigger");
 list.hidden=true;trigger.setAttribute("aria-expanded","false");
 if(focus&&!trigger.disabled)trigger.focus();
}
function setPickerActive(id,index){
 const list=$(id+"-options"),options=Array.from(list.querySelectorAll('[role="option"]'));
 if(!options.length){list.removeAttribute("aria-activedescendant");return;}
 pickerActive[id]=Math.max(0,Math.min(index,options.length-1));
 options.forEach((option,i)=>option.classList.toggle("highlighted",i===pickerActive[id]));
 const active=options[pickerActive[id]];list.setAttribute("aria-activedescendant",active.id);
 active.scrollIntoView({block:"nearest"});
}
function chooseDevice(id,index){
 const d=available[pickerGroups[id]][index];
 if(!d)return;
 $(id).value=String(d.id);deviceDetails();refreshPicker(id);closePicker(id,true);
}
function refreshPicker(id){
 const list=$(id+"-options"),devices=available[pickerGroups[id]],selected=value(id);
 const items=devices.map((d,i)=>{
  const option=document.createElement("div");option.id=id+"-option-"+i;option.className="picker-option";option.setAttribute("role","option");option.setAttribute("aria-selected",String(String(d.id)===selected));
  const copy=document.createElement("div");copy.className="device-copy";const title=document.createElement("strong");title.textContent=deviceName(d,devices,id);option.title=String(d.id);const meta=document.createElement("small");meta.textContent=deviceMeta(d);copy.append(title,meta);
  const mark=document.createElement("span");mark.className="option-mark";mark.textContent=String(d.id)===selected?"✓":"";
  option.append(copy,mark);option.onclick=()=>chooseDevice(id,i);return option;
 });
 if(!items.length){const empty=document.createElement("p");empty.className="picker-empty";empty.textContent="No hay dispositivos disponibles. Pulsa Detectar.";items.push(empty);}
 list.replaceChildren(...items);
 if(!list.hidden)setPickerActive(id,Math.max(0,devices.findIndex(d=>String(d.id)===selected)));
}
function openPicker(id){
 const trigger=$(id+"-trigger"),list=$(id+"-options");if(trigger.disabled)return;
 for(const other of Object.keys(pickerGroups))if(other!==id)closePicker(other);
 if(!list.hidden){closePicker(id,true);return;}
 refreshPicker(id);list.hidden=false;trigger.setAttribute("aria-expanded","true");
 setPickerActive(id,Math.max(0,available[pickerGroups[id]].findIndex(d=>String(d.id)===value(id))));list.focus();
}
for(const id of Object.keys(pickerGroups)){
 $(id+"-trigger").onclick=()=>openPicker(id);
 $(id+"-trigger").onkeydown=e=>{if(e.key==="ArrowDown"||e.key==="ArrowUp"){e.preventDefault();openPicker(id);}};
 $(id+"-options").onkeydown=e=>{
  const count=available[pickerGroups[id]].length;
  if(["ArrowDown","ArrowUp","Home","End"].includes(e.key)){e.preventDefault();setPickerActive(id,e.key==="Home"?0:e.key==="End"?count-1:pickerActive[id]+(e.key==="ArrowDown"?1:-1));}
  else if(e.key==="Enter"||e.key===" "){e.preventDefault();chooseDevice(id,pickerActive[id]);}
  else if(e.key==="Escape"){e.preventDefault();closePicker(id,true);}
  else if(e.key==="Tab"){closePicker(id,true);}
 };
}
document.addEventListener("click",event=>{for(const id of Object.keys(pickerGroups))if(!$(id+"-picker").contains(event.target))closePicker(id);});
document.addEventListener("focusin",event=>{for(const id of Object.keys(pickerGroups))if(!$(id+"-picker").contains(event.target))closePicker(id);});
function syncDevicePickers(){
 for(const id of Object.keys(pickerGroups)){
  const trigger=$(id+"-trigger");trigger.disabled=$(id).disabled;
  if(trigger.disabled)closePicker(id);
 }
}
function deviceDetails(){
 for(const [id,group] of [["mic","sources"],["headphones","sinks"]]){
  const d=available[group].find(x=>String(x.id)===value(id));const target=$(id+"-detail");
  $(id+"-current").textContent=d?deviceName(d,available[group],id):(id==="mic"?"Selecciona un micrófono":"Selecciona una salida");
  target.textContent=d?deviceMeta(d):"Selecciona un dispositivo disponible";target.classList.toggle("muted-device",!!d?.muted);
  target.title=d?String(d.id):"";
 }
}
function populate(id,devices,auto=false){
 const select=$(id),previous=activeEndpoints[id]||select.value;
 const first=new Option(id==="mic"?"Selecciona un micrófono":id==="headphones"?"Selecciona una salida":"Selecciona una ruta virtual","");
 first.disabled=true;
 const names=devices.map(d=>id in pickerGroups?deviceName(d,devices,id):deviceLabel(d));
 const options=devices.map((d,i)=>new Option(names[i]+(d.kind==="bluetooth"?" · Bluetooth":"")+(d.default?" · Predeterminado":"")+(d.muted?" · Silenciado":"")+(names.filter(n=>n===names[i]).length>1?" · "+d.id:""),String(d.id)));
 select.replaceChildren(first,...options);
 const next=devices.find(d=>String(d.id)===previous)||(!previous&&!sessionBusy&&auto?(devices.find(d=>d.default)||(devices.length===1?devices[0]:null)):null);
 select.value=next?String(next.id):"";
}
async function refreshDevices(){
 if(discovering)return;discovering=true;$("refresh").disabled=true;$("device-status").textContent="Detectando dispositivos de audio…";
 try{
  const devices=await api("devices");available=devices;
  const cable=$("meeting-output"),selected=cable.value;
  cable.replaceChildren(new Option("Selecciona un cable instalado",""));
  for(const d of devices.sinks)if(/blackhole|vb.audio|cable input|voicemeeter|loopback|virtual cable/i.test(d.name)){
   const opt=new Option(d.name,String(d.id));opt.selected=String(d.id)===selected;cable.add(opt);
  }
  populate("mic",devices.sources,true);populate("headphones",devices.sinks,true);
  populate("call-speaker",info?.platform==="darwin"?devices.sources:devices.sinks);populate("send",devices.sinks);
  $("device-status").textContent=devices.sources.length+" entradas · "+devices.sinks.length+" salidas disponibles";
  deviceDetails();for(const id of Object.keys(pickerGroups))refreshPicker(id);
 }catch(e){$("device-status").textContent="No se pudieron detectar los dispositivos: "+e.message;}
 finally{discovering=false;$("refresh").disabled=sessionBusy;}
}
$("refresh").onclick=refreshDevices;
$("mic").onchange=$("headphones").onchange=()=>{deviceDetails();for(const id of Object.keys(pickerGroups))refreshPicker(id);};
$("start").onclick=async()=>{const data={...settings(),sessionMode:value("session-mode"),mic:listening()?"":value("mic"),headphones:value("headphones"),"call-speaker":value("call-speaker"),send:value("send"),echoDelay:!listening()&&$("echo-enabled").checked?Number(value("echo-delay")):null,outMode:value("outMode"),inMode:value("inMode"),original:$("original").checked,captions:$("captions").checked,streamCaptions:true};if(rawRoute()&&!data.original){routeConsent();$("original").focus();showError("Autoriza el audio original o selecciona «Traducir y sintetizar» en las dos rutas.");return;}if((!listening()&&!data.mic.trim())||!data.headphones.trim()){showError("Selecciona el micrófono y los auriculares antes de iniciar.");return;}if(data.strict&&info.models.find(m=>m.id===data.config)?.hex){showError("Hex necesita acceso local y el aislamiento de red estricto lo bloquea. Desactiva el aislamiento en Configuración o elige un modelo Faster Whisper.");return;}if(!cloudAllowed(data)||!voiceReady(value("session-mode")))return;if($("record").checked){const profile=value("history-profile").trim();const days=Number(value("record-retention"));if(!/^[A-Za-z0-9_-]{1,128}$/.test(profile)){showError("Indica un nombre de perfil válido y pulsa «Crear perfil de historial» junto al campo.");return;}if(!(Number.isInteger(days)&&days>=1&&days<=365)){showError("La retención debe ser un entero entre 1 y 365 días.");return;}data.record=true;data.historyProfile=profile;data.recordRetention=days;}if(!await confirmSession(data))return;data.consent=true;if(data.record)data.record_consent=true;await act("start",data);};
$("stop").onclick=$("global-stop").onclick=()=>act("stop");$("clear").onclick=()=>act("clear");
// Emergency stop: Escape ends a live session when no dialog, device list or text field claims it first.
document.addEventListener("keydown",event=>{
 if(event.key!=="Escape"||event.ctrlKey||event.metaKey||event.altKey)return;
 if(!sessionBusy||$("global-stop").hidden||$("global-stop").disabled)return;
 if(document.querySelector("dialog[open]"))return;
 const target=event.target;
 if(target instanceof HTMLElement&&(target.isContentEditable||["INPUT","TEXTAREA","SELECT"].includes(target.tagName)))return;
 if(Object.keys(pickerGroups).some(id=>!$(id+"-options").hidden))return;
 event.preventDefault();act("stop");
});
let selectedFile=null,filePending=false,fileTooLong=false,fileSignature="";
const fileMessage=(text,error=false)=>{
 $("file-message").textContent=text;
 $("file-message").classList.toggle("file-error",error);
};
function resetAudio(id){
 const player=$(id);
 if(player.hasAttribute("src")){
  player.pause();
  URL.revokeObjectURL(player.src);
  player.removeAttribute("src");
  player.load();
 }
 player.hidden=true;
}
function resetResult(){
 resetAudio("file-result");
 $("file-download").removeAttribute("href");
 $("file-download").hidden=true;
 $("file-empty").hidden=false;
}
function syncFileButtons(){
 const locked=filePending||sessionBusy||!info;
 for(const button of document.querySelectorAll("[data-file-stage]"))button.disabled=locked;
 for(const id of ["file-clear","file-drop","file-input","file-source","file-target"])$(id).disabled=locked;
 $("file-run").disabled=locked||!selectedFile||fileTooLong||!info;
 $("file-progress").hidden=!filePending;
 $("file-run").textContent=filePending?"Procesando…":value("file-source")===value("file-target")?"Normalizar voz":"Traducir audio";
}
function fileSettings(){
 return {...settings("file"),mine:value("file-source"),theirs:value("file-target")};
}
function refreshFile(){
 const data=fileSettings();
 const signature=JSON.stringify([data.mine,data.theirs,data.config,data.translation,data.voice,data.preset,data.asrEs,data.asrEn]);
 if(signature!==fileSignature&&!filePending){
  fileSignature=signature;
  resetResult();
  if(selectedFile&&!fileTooLong)fileMessage("Audio listo para procesar.");
 }
 const direction=selectedLabel("file-source")+" → "+selectedLabel("file-target");
 $("file-direction").textContent=direction+" · "+(usesCloud(data)?"Híbrido":"Local");
 const labels=engineSummary(data);
 ["engine","translation","voice"].forEach((part,i)=>$("file-"+part).textContent=labels[i]?.[1]??"Incluida en voz a voz · "+(usesCloud(data)?"Nube":"Local"));
 syncFileButtons();
}
$("file-source").onchange=$("file-target").onchange=refreshFile;
document.querySelectorAll("[data-file-stage]").forEach(b=>b.onclick=()=>openStage("file",b.dataset.fileStage));
function selectAudio(file){
 if(filePending||sessionBusy)return;
 resetAudio("file-preview");
 resetResult();
 selectedFile=null;
 fileTooLong=false;
 $("file-input").value="";
 $("file-clear").hidden=true;
 $("file-name").textContent="Arrastra un audio o elige un archivo";
 $("file-size").textContent="Sin archivo seleccionado";
 syncFileButtons();
 if(!file)return fileMessage("Selecciona un audio para comenzar.");
 if(!file.size||file.size>64*1024**2)return fileMessage("Elige un audio no vacío de hasta 64 MiB.",true);
 if(!file.type.startsWith("audio/")&&!/\.(wav|mp3|ogg|flac|m4a|webm|aac|opus)$/i.test(file.name))
  return fileMessage("Selecciona un archivo de audio.",true);
 selectedFile=file;
 $("file-clear").hidden=false;
 $("file-name").textContent=file.name;
 const size=file.size<1048576?Math.ceil(file.size/1024)+" KiB":(file.size/1048576).toLocaleString(I18N.locale(),{maximumFractionDigits:2})+" MiB";
 $("file-size").textContent=size;
 const player=$("file-preview"),url=URL.createObjectURL(file);
 player.onloadedmetadata=()=>{
  if(player.src!==url||!Number.isFinite(player.duration))return;
  $("file-size").textContent=size+" · "+player.duration.toFixed(1)+" s";
  fileTooLong=player.duration>60;
  if(fileTooLong)fileMessage("Recorta el audio a 60 segundos o menos.",true);
  syncFileButtons();
 };
 player.onerror=()=>{
  if(player.src!==url)return;
  player.hidden=true;
  $("file-size").textContent=size+" · Vista previa no disponible";
 };
 player.src=url;
 player.hidden=false;
 fileMessage("Audio listo para procesar.");
 syncFileButtons();
}
const pathPickers=typeof attachPathPickers==="function"?attachPathPickers({
 request:api,onAudio:selectAudio,onError:message=>fileMessage(message,true)
}):null;
if(!pathPickers){
 showError("Reinicia Studio desde el terminal para habilitar el selector de rutas.");
 $("file-drop").onclick=()=>$("file-input").click();
 $("file-input").onchange=e=>selectAudio(e.target.files[0]);
}
$("file-clear").onclick=()=>selectAudio(null);
$("file-run").onclick=async()=>{
 if(!selectedFile||fileTooLong||sessionBusy||filePending||!voiceReady("file"))return;
 const data=fileSettings();
 data.cloud=data.cloud&&usesCloud(data);
 if(!await confirmCloud(data))return;
 filePending=true;
 syncFileButtons();
 resetResult();
 showError("");
 fileMessage("Procesando el audio…");
 $("file-preview").pause();
 try{
  const response=await fetch("/api/translate-file",{method:"POST",headers:{
   "Content-Type":"application/octet-stream","X-VoxBridge-Token":token,
   "X-VoxBridge-Options":encodeURIComponent(JSON.stringify(data))
  },body:selectedFile});
  if(!response.ok)throw Error((await response.json()).error);
  const wav=await response.blob();
  if(wav.type!=="audio/wav"||wav.size<=44)throw Error("No se recibió un WAV válido.");
  const url=URL.createObjectURL(wav);
  $("file-result").src=url;
  $("file-result").hidden=false;
  $("file-empty").hidden=true;
  $("file-download").download=selectedFile.name.replace(/\.[^.]*$/,"")+"-"+data.theirs+".wav";
  $("file-download").href=url;
  $("file-download").hidden=false;
  fileMessage("Audio listo para escuchar o descargar.");
 }catch(e){
  fileMessage(e.message,true);
  document.querySelector(".diagnostics").open=true;
 }finally{
  filePending=false;
  syncFileButtons();
 }
};
$("hex-run").onclick=()=>{
 if(!value("hex-input").trim())return pathPickers?.choose("hex-input");
 return act("hex",{input:value("hex-input"),strict:$("strict").checked});
};
$("phone-run").onclick=async()=>{
 const missing=["phone-model","phone-reference","phone-attempt"].find(id=>!value(id).trim());
 if(missing)return pathPickers?.choose(missing);
 const button=$("phone-run");button.disabled=true;showError("");$("phone-result").replaceChildren();
 try{
  const result=await api("assess",{model:value("phone-model"),reference:value("phone-reference"),attempt:value("phone-attempt"),strict:$("strict").checked});
  const summary=document.createElement("p");summary.textContent="Diferencias fonéticas detectadas: "+result.edit_count+" · Fonemas de referencia: "+result.reference_phones;$("phone-result").append(summary);
  const list=document.createElement("ul");
  for(const entry of result.alignment.filter(x=>x.kind!=="match")){
   const item=document.createElement("li");const expected=entry.expected?.token??"—";const actual=entry.actual?.token??"—";
   const position=entry.actual?(" · "+(entry.actual.start_ms/1000).toFixed(2)+" s"):"";
   item.textContent="Esperado /"+expected+"/ · Detectado /"+actual+"/"+position;list.append(item);
  }
  $("phone-result").append(list);const note=document.createElement("p");note.textContent="Resultado orientativo: el ruido, el dialecto y la confianza del reconocimiento pueden afectar la comparación.";$("phone-result").append(note);
 }catch(e){showError(e.message);}finally{button.disabled=false;}
};
let speechUrl;
$("practice-run").onclick=async()=>{
 speaking=true;checkPractice();showError("");
 try{
  const response=await fetch("/api/speak",{method:"POST",headers:{"X-VoxBridge-Token":token,"Content-Type":"application/json"},body:JSON.stringify({config:value("practice-config"),language:value("practice-language"),text:value("practice-text"),strict:$("strict").checked})});
  if(!response.ok)throw Error((await response.json()).error);
  if(speechUrl)URL.revokeObjectURL(speechUrl);
  speechUrl=URL.createObjectURL(await response.blob());$("practice-audio").src=speechUrl;$("practice-audio").hidden=false;
 }catch(e){showError(e.message);}finally{speaking=false;checkPractice();}
};
$("export").onclick=async()=>{const captions=lastEvents.filter(e=>e.kind==="caption");if(!captions.length)return;if(!await askConfirmation({title:"Guardar transcripción",description:"Se descargará una copia de la conversación visible en un archivo de texto.",summary:[["Frases",String(captions.length)],["Archivo","voxbridge-transcripcion.txt"]],privacyTitle:"Archivo local",privacyText:"La copia permanecerá en tu equipo hasta que decidas eliminarla o compartirla.",accept:"Guardar archivo"}))return;const text=captions.map(e=>`[${e.time}] ${I18N.translate(e.channel===0?"Tú":"Interlocutor")}: ${e.original}\n${e.translated}`).join("\n\n");const url=URL.createObjectURL(new Blob([text],{type:"text/plain;charset=utf-8"}));const link=document.createElement("a");link.href=url;link.download="voxbridge-transcripcion.txt";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
const logLevels={success:"Correcto",info:"Información",warning:"Advertencia",error:"Error"};
const logComponents={session:"Sesión",engine:"Motor IA",audio:"Audio",routing:"Rutas",runtime:"Sistema",result:"Resultado"};
const logMessages={
 session_start:"Operación iniciada",engine_loading:"Cargando los modelos de IA…",engine_ready:"Modelos de IA inicializados", capture_active:"Captura de audio activa · sin grabación automática",stop_requested:"Deteniendo la sesión", invalid_event:"Evento interno inválido descartado",
  phrase_dropped:"La cola está llena. Se omitieron frases para mantener la sesión activa. Prueba un modelo más rápido.",
  phrase_expired:"Se descartó una frase con más de 20 s de retraso. La sesión continúa.",
  provider_unavailable:"El proveedor externo no está disponible. Se omitió una frase y se volverá a probar con audio nuevo.",
  watchdog:"Studio desconectado durante 30 s; deteniendo captura"
};
function logMessage(e){
 if(e.code==="route_microphone")return "Micrófono virtual: "+e.text.slice("Call microphone:".length).trim();
 if(e.code==="route_speaker")return "Salida virtual: "+e.text.slice("Call speaker:".length).trim();
 if(e.code==="engine_ready"){
  const mode=e.audio_streaming?"Modelos de IA inicializados · voz en streaming (el audio sale por fragmentos)":"Modelos de IA inicializados · voz de bloque completo (el audio espera a la frase entera)";
  const r=e.extra&&e.extra.route;
  const parts=r&&typeof r==="object"?[r.asr&&("ASR "+r.asr),r.translator&&r.translator!=="none"&&("TR "+r.translator),r.tts&&r.tts!=="none"&&("TTS "+r.tts+(r.tts_streaming?" streaming":" bloque"))].filter(Boolean):[];
  return parts.length?mode+" ["+parts.join(" · ")+"]":mode;
 }
 if(e.code==="session_finished")return (e.exit_code===0?"Operación finalizada":"Operación terminada con error")+" (código "+e.exit_code+"). Captura apagada.";
 return logMessages[e.code]||e.text||"";
}
function logLevel(e){return Object.hasOwn(logLevels,e.level)?e.level:"info";}
function logComponent(e){return logComponents[e.component]||"Sistema";}
function logTime(e){return new Date(e.time).toLocaleTimeString(I18N.locale(),{hour:"2-digit",minute:"2-digit",second:"2-digit"});}
function visibleLogs(){
 const filter=value("log-filter"),query=value("log-search").trim().toLocaleLowerCase("es");
 return lastEvents.filter(e=>e.kind==="log"&&(filter==="all"||logLevel(e)===filter)&&(!query||
 [logMessage(e),e.text,logComponent(e),logLevels[logLevel(e)]].flatMap(x=>[x,I18N.translate(x)]).join(" ").toLocaleLowerCase("es").includes(query)));
}
function renderLogs(){
 const all=lastEvents.filter(e=>e.kind==="log"),filtered=visibleLogs();
 const warnings=all.filter(e=>logLevel(e)==="warning").length,errors=all.filter(e=>logLevel(e)==="error").length;
 $("diag-summary").textContent=all.length?all.length+" eventos · "+errors+" errores · "+warnings+" avisos":"Sin actividad";
 $("log-count").textContent=filtered.length+" de "+all.length+" eventos · recientes primero";
 $("log-copy").disabled=!filtered.some(e=>!e.sensitive);
 $("log-clear").disabled=!lastEvents.some(e=>e.kind==="log"||e.kind==="metrics");
 const rows=filtered.slice().reverse().map(e=>{
  const row=document.createElement("div");row.className="diag-log-row";row.dataset.level=logLevel(e);
  const time=document.createElement("time");time.dateTime=e.time;time.textContent=logTime(e);
  const level=document.createElement("span");level.className="diag-level";level.textContent=logLevels[logLevel(e)];
  const component=document.createElement("span");component.className="diag-component";component.textContent=logComponent(e);
  const message=document.createElement("span");message.className="diag-message";message.textContent=logMessage(e);if(e.sensitive)message.dataset.noI18n="";
  if(e.sensitive){const note=document.createElement("small");note.textContent=I18N.translate("Resultado privado · excluido de la copia");message.append(note);}
  row.append(time,level,component,message);return row;
 });
 if(!rows.length){const empty=document.createElement("p");empty.className="diag-empty";empty.textContent=all.length?"Ningún evento coincide con el filtro.":"Aún no hay eventos. Inicia una sesión para ver los motores y las rutas de audio.";rows.push(empty);}
 $("logs").replaceChildren(...rows);
}
function displayMetrics(state){
 const metrics=state.events.filter(e=>e.kind==="metrics"),latest=metrics.at(-1);
 const fields={"metric-latency":"latency_ms","metric-first-audio":"first_audio_ms","metric-asr":"asr_ms","metric-translation":"translation_ms","metric-tts":"tts_ms","metric-queue":"queue_ms"};
 for(const [id,key] of Object.entries(fields)){
  const amount=latest?.[key];$(id).textContent=Number.isFinite(amount)?Math.round(amount).toLocaleString(I18N.locale())+" ms":"—";
 }
 $("metric-summary").textContent=latest?metrics.length+" segmentos medidos · "+(latest.channel===0?"Tu voz":listening()?"Contenido":"Interlocutor"):"Sin mediciones de inferencia";
}
function displayDiagnosticStatus(state,states){
 $("diag-state").textContent=states[state.status]||state.status;$("diag-state").dataset.status=state.status;
 const active=state.status==="active",peaks=state.levels;
 $("diag-signal").hidden=!active;
 const waiting=active&&!state.events.some(e=>e.kind==="caption"||e.kind==="partial"||e.kind==="metrics");
 $("input-hint").hidden=!waiting;
 if(waiting){
  const silent=Array.isArray(peaks)&&(listening()?peaks[1]===0:peaks.every(p=>p===0));
  const hint=silent?(listening()?"Sin señal. Conecta el reproductor a la salida indicada en Control de sesión.":"Sin señal. Revisa el micrófono y el altavoz virtual de la llamada."):
    Array.isArray(peaks)?"Señal recibida. Esperando una frase completa.":"Comprobando las entradas de audio…";
  if($("input-hint").textContent!==hint)$("input-hint").textContent=hint;
 }
 if(active){
  if(!Array.isArray(peaks))$("diag-signal").textContent="Captura activa · esperando primera medición de señal.";
  else if(peaks.every(p=>p===0))$("diag-signal").textContent="Sin señal en las entradas · comprueba el dispositivo y la ruta virtual.";
  else $("diag-signal").textContent=(listening()?"Contenido":"Micrófono e interlocutor")+" · señal de entrada detectada (no implica reconocimiento).";
 }
}
$("log-filter").onchange=$("log-search").oninput=renderLogs;
$("log-clear").onclick=()=>{ $("copy-status").hidden=true;$("log-copy-fallback").hidden=true;act("clear-diagnostics"); };
$("log-copy").onclick=async()=>{
 const entries=visibleLogs().filter(e=>!e.sensitive);
 if(!entries.length)return;
 const body=entries.map(e=>logTime(e)+" | "+[logLevels[logLevel(e)],logComponent(e),logMessage(e)].map(I18N.translate).join(" | ")).join("\n");
 const latest=lastEvents.filter(e=>e.kind==="metrics").at(-1);
 const timing=latest?["latency_ms","first_audio_ms","endpoint_ms","asr_ms","translation_ms","s2st_ms","tts_ms","tts_first_ms","queue_ms"].filter(key=>Number.isFinite(latest[key])).map(key=>key+": "+latest[key]+" ms").join(" | "):I18N.translate("Sin mediciones");
 const report=I18N.translate("VoxBridge Studio · diagnóstico local")+"\n"+timing+"\n"+body;
 const fallback=$("log-copy-fallback");fallback.hidden=true;
 try{await navigator.clipboard.writeText(report);$("copy-status").textContent="Diagnóstico copiado. Revisa los identificadores y rutas locales antes de compartirlo.";}
 catch(e){fallback.value=report;fallback.hidden=false;fallback.focus();fallback.select();$("copy-status").textContent="No se pudo acceder al portapapeles. Copia manualmente el texto seleccionado.";}
 $("copy-status").hidden=false;
};
let outputTarget="",outputMic="",outputPending=false,outputTemporary=false,appPending=false;
let appRequest=0,appLoading=false;
function syncAppControls(){
 $("output-switch").disabled=outputPending||appPending||!!currentRouted;
 const busy=appPending||outputPending||outputTemporary;
 $("app-select").disabled=busy||appLoading||!!currentRouted;
 $("app-refresh").disabled=busy||appLoading||!!currentRouted;
 $("app-apply").disabled=busy||(!currentRouted&&(appLoading||!value("app-select")));
}
async function loadApps(){
 const request=++appRequest;
 appLoading=true;syncAppControls();
 const select=$("app-select"),previous=select.value;
 try{
  const {apps}=await api("audio-apps");
  if(request!==appRequest||currentRouted)return;
  select.replaceChildren(...apps.map(a=>{const o=document.createElement("option");o.value=a.name;o.textContent=a.name+" · "+[a.playback?"audio":"",a.capture?"micrófono":""].filter(Boolean).join(" + ");return o;}));
  if(apps.some(a=>a.name===previous))select.value=previous;
  $("app-result").textContent=apps.length?"":"No hay aplicaciones con audio abierto. Inicia la llamada y pulsa ↻.";
 }catch(e){
  if(request!==appRequest||currentRouted)return;
  select.replaceChildren();
  $("app-result").textContent="No se pudieron leer las aplicaciones. "+e.message;
 }finally{if(request===appRequest){appLoading=false;syncAppControls();}}
}
$("app-refresh").onclick=loadApps;
$("app-apply").onclick=async()=>{
 if(!outputTarget||!outputMic||appPending||outputPending||outputTemporary)return;
 const speaker=outputTarget,microphone=outputMic;
 const routed=currentRouted,app=routed||$("app-select").value;
 if(!app)return;
 const enable=!routed;
 if(enable&&!await askConfirmation({
  title:"¿Enrutar «"+app+"» por VoxBridge?",
  description:"Solo el audio de esa aplicación (lo que oyes de la llamada y tu voz) pasará por VoxBridge. El resto del sistema no cambia. Si la aplicación abre nuevos flujos de audio más tarde, vuelve a pulsar Enrutar.",
  summary:[["Aplicación",app],["Escucharás por",$("headphones-current").textContent]],
  privacyTitle:"Durante esta sesión",
  privacyText:"El audio de esa aplicación podrá transcribirse o traducirse con el perfil activo, incluso en la nube si la autorizaste. Al detener la sesión se devuelve a sus dispositivos.",
  accept:"Enrutar aplicación"
 }))return;
 if(speaker!==outputTarget||microphone!==outputMic||routed!==currentRouted||outputTemporary)return;
 appPending=true;syncAppControls();$("app-result").textContent="Aplicando…";
 try{
  render(await api("session-apps",{speaker:outputTarget,microphone:outputMic,app,enable,consent:enable}));
  $("app-result").textContent=enable?"«"+app+"» usa ahora VoxBridge.":"La aplicación volvió a sus dispositivos.";
 }catch(e){$("app-result").textContent="No se pudo enrutar. "+e.message;}
 finally{appPending=false;syncAppControls();await poll();}
};
let currentRouted="",routeKey="";
function renderOutput(state){
 const route=state.call_routes;
 const so=info?.system_output;
 const active=state.status==="active"&&!!route;
 const listen=active&&so?.available&&state.session_mode==="listen"&&route.listen_only===true;
 // Calls also need the default microphone, which not every platform can steer.
 const call=active&&so?.available&&so?.input===true&&state.session_mode==="call"&&route.listen_only===false&&!!route.microphone;
 const target=listen||call?route.speaker:"";
 const mic=call?route.microphone:"";
 const changed=target!==outputTarget;
 if(changed){
  ++appRequest;appLoading=false;
  $("app-select").replaceChildren();
  $("app-result").textContent="";$("output-result").textContent="";
 }
 outputTarget=target;outputMic=mic;
 outputTemporary=!!state.temporary_output&&!state.routed_app;
 $("system-output").hidden=!target;
 const appsOn=call&&so.apps===true;
 const routed=state.routed_app||"",returned=currentRouted&&!routed;currentRouted=routed;
 if(appsOn&&(changed||returned||$("app-route").hidden)&&!routed)loadApps();
 $("app-route").hidden=!appsOn;
 $("app-apply").textContent=routed?"Devolver":"Enrutar";
 if(routed){
  const select=$("app-select");
  if(!Array.from(select.options).some(o=>o.value===routed))select.add(new Option(routed,routed));
  select.value=routed;
 }
 syncAppControls();
 $("output-switch-label").textContent=mic?"Micrófono y altavoz predeterminados":"Salida predeterminada del sistema";
 $("output-switch").checked=outputTemporary;
 $("output-pill").hidden=!outputTemporary;
 $("output-note").textContent=outputTemporary?
  "Desactiva para recuperar la configuración anterior.":
  routed?"Devuelve primero la aplicación enrutada.":"Solo durante esta sesión.";
}
$("output-switch").onchange=async()=>{
 if(!outputTarget||outputPending){$("output-switch").checked=outputTemporary;return;}
 const speaker=outputTarget,microphone=outputMic,enable=$("output-switch").checked;
 $("output-switch").checked=outputTemporary;
 if(enable&&!await askConfirmation(microphone?{
  title:"¿Usar VoxBridge como micrófono y altavoz predeterminados?",
  description:"El sistema enviará a esta sesión el sonido de las aplicaciones que usen la salida predeterminada, incluidas las notificaciones, y tu app de llamadas oirá la voz procesada de VoxBridge en lugar del micrófono físico.",
  summary:[["Dispositivos temporales","VoxBridge · Llamada"],["Escucharás por",$("headphones-current").textContent]],
  privacyTitle:"Durante esta sesión",
  privacyText:"Todo ese audio podrá transcribirse o traducirse con el perfil activo, incluso en la nube si la autorizaste. Al detener la sesión se intentará recuperar la salida y el micrófono anteriores, salvo que elijas otros en el sistema.",
  accept:"Cambiar dispositivos"
 }:{
  title:"¿Usar VoxBridge como salida predeterminada?",
  description:"El sistema enviará a esta sesión el sonido de las aplicaciones que usen la salida predeterminada, incluidas las notificaciones. El micrófono seguirá apagado.",
  summary:[["Salida temporal","VoxBridge · Escuchar contenido"],["Escucharás por",$("headphones-current").textContent]],
  privacyTitle:"Durante esta sesión",
  privacyText:"Todo ese audio podrá transcribirse o traducirse con el perfil activo, incluso en la nube si la autorizaste. Al detener la sesión se intentará recuperar la salida anterior, salvo que elijas otra en el sistema.",
  accept:"Cambiar salida"
 })){$("output-switch").checked=outputTemporary;return;}
 if(speaker!==outputTarget||microphone!==outputMic||currentRouted||enable===outputTemporary)return;
 outputPending=true;syncAppControls();
 $("output-result").textContent="Aplicando cambio…";
 try{
  const result=await api("session-output",{speaker,...(microphone?{microphone}:{}),enable,consent:enable});
  render(result);
  $("output-result").textContent="";
 }catch(e){$("output-switch").checked=outputTemporary;$("output-result").textContent="No se pudo cambiar. "+e.message;}
 finally{outputPending=false;syncAppControls();await poll();}
};
let microphoneRequest=false,microphoneState=null;
$("microphone-toggle").onclick=async()=>{
 if(microphoneRequest||!microphoneState?.session_id)return;
 const session=microphoneState.session_id,muted=!microphoneState.microphone_muted;
 microphoneRequest=true;$("microphone-toggle").disabled=true;
 $("microphone-error").hidden=true;$("microphone-status").textContent="Aplicando cambio…";
 try{
  render(await api("session-microphone",{session_id:session,muted}));
 }catch(e){$("microphone-error").textContent=e.message;$("microphone-error").hidden=false;}
 finally{microphoneRequest=false;await poll();}
};
function render(state){
 microphoneState=state;
 const states={idle:"Sin sesión",starting:"Iniciando motores",active:"Sesión activa",working:"Procesando archivo",stopping:"Deteniendo",error:"Error · captura apagada"};
 $("status-text").textContent=states[state.status]||state.status;$("status-dot").className=state.status==="active"?"online":state.status==="error"?"failed":state.status==="idle"?"":"busy";$("rec-dot").hidden=!state.recording;
 const elapsed=state.elapsed;$("elapsed").textContent=String(Math.floor(elapsed/60)).padStart(2,"0")+":"+String(elapsed%60).padStart(2,"0");
 const busy=["starting","active","working","stopping"].includes(state.status);sessionBusy=busy;lockBundle();
 document.querySelector(".hero .timer").hidden=!busy;
 for(const el of document.querySelectorAll("[data-preset], #model-cards button"))el.disabled=busy||jobActive;
 activeEndpoints=state.endpoints||{};
 if(busy&&state.operation==="start"&&state.session_mode&&value("session-mode")!==state.session_mode){$("session-mode").value=state.session_mode;modeUI();}
 if(busy&&state.operation==="start"){for(const [id,selected] of Object.entries(activeEndpoints)){if(selected&&$(id)&&Array.from($(id).options).some(o=>o.value===selected))$(id).value=selected;}deviceDetails();}
 for(const id of ["start","refresh","session-mode","mine","theirs","swap","outMode","inMode","mic","headphones","echo-enabled","echo-delay","call-speaker","send","original","captions","record","history-profile","record-retention","config","cloud","strict"])$(id).disabled=busy||(id==="cloud"&&$("strict").checked)||(id==="refresh"&&discovering)||(id==="start"&&info&&!info.live)||(id==="strict"&&info&&!info.platform.startsWith("linux"));
 syncFileButtons();syncModeCards();syncDevicePickers();
 $("stop").disabled=!busy||state.status==="stopping";$("global-stop").hidden=!busy;$("global-stop").disabled=state.status==="stopping";
  const active=state.status==="active";
  const canMute=active&&state.operation==="start"&&state.session_mode==="call"&&!!state.session_id;
  $("microphone-control").hidden=!canMute;
  const muted=!!state.microphone_muted;
  const routeSilent=value("outMode")==="mute";
  const microphoneLabel=muted?"Activar mi micrófono":"Silenciar mi micrófono";
  $("microphone-toggle").setAttribute("aria-pressed",String(muted));
  $("microphone-toggle").title=routeSilent?"Tu ruta está en Silencio":microphoneLabel;
  $("microphone-toggle").disabled=!canMute||routeSilent||microphoneRequest||!!state.microphone_pending;
  $("mic-chip").hidden=!(canMute&&muted);
  $("microphone-status").textContent=routeSilent?"Tu ruta está en Silencio · no se envía tu voz":state.microphone_pending||microphoneRequest?"Aplicando cambio…":muted?"Tu micrófono está silenciado · sigues escuchando":"Tu micrófono está activo";
  if(!canMute)$("microphone-error").hidden=true;
 $("live-badge").hidden=!active;
 $("call-routes").hidden=!active||!state.call_routes;
 renderOutput(state);
 const media=!!state.call_routes?.listen_only;
 $("call-route-mic-group").hidden=media;
 $("call-route-title").textContent=media?"Audio multimedia":"Audio de la llamada";
 $("call-route-help").hidden=outputTemporary||!!state.routed_app;
 $("call-route-help").textContent=media?"Elige VoxBridge en tu reproductor o navegador.":"Elige los dispositivos de VoxBridge en tu app de llamadas.";
 const nextRoute=state.call_routes?.speaker||"";
 if(nextRoute!==routeKey){
  routeKey=nextRoute;
  $("route-ids").open=false;
 }
 $("call-route-speaker-label").textContent=media?"Salida del reproductor":"Altavoz de la llamada";
 $("call-route-mic").textContent=state.call_routes?.microphone||"";
 $("call-route-speaker").textContent=state.call_routes?.speaker||"";
 $("live-levels").hidden=!active;
 for(const [index,id] of ["mic-level","remote-level"].entries()){
  const peak=state.levels?.[index]??0;$(id).value=peak;$(id+"-text").textContent=peak>0?"Señal · "+Math.round(100*peak/32768)+" %":"Sin señal";
 }
 displayDiagnosticStatus(state,states);
 const fingerprint=state.status+":"+state.events.map(e=>e.id).join(",");
 if(lastState===fingerprint)return;lastState=fingerprint;lastEvents=state.events;
 $("hex-progress").textContent=state.operation!=="hex"?"":({
  working:"Transcribiendo el archivo…",stopping:"Deteniendo Hex…",
  idle:"Transcripción finalizada. Consulta Actividad y diagnóstico.",
  error:"No se completó la transcripción. Consulta Actividad y diagnóstico."
 })[state.status]||"";
 const captions=state.events.filter(e=>e.kind==="caption");$("export").disabled=!captions.length;
 // In-progress phrases: the newest partial per channel that no final caption has superseded.
 const partials=[];
 for(const ch of [0,1]){const last=state.events.filter(e=>e.kind==="partial"&&e.channel===ch).at(-1);const lastFinal=captions.filter(e=>e.channel===ch).at(-1);if(last&&(!lastFinal||last.id>lastFinal.id))partials.push(last);}
 const rows=captions.map(e=>{const row=document.createElement("div");row.className="utterance";const title=document.createElement("strong");title.textContent=e.channel===0?"TÚ":listening()?"CONTENIDO":"INTERLOCUTOR";const time=document.createElement("time");time.textContent=new Date(e.time).toLocaleTimeString();const original=document.createElement("p");original.dataset.noI18n="";original.textContent=e.original;const translated=document.createElement("small");translated.dataset.noI18n="";translated.textContent=e.original===e.translated? "":e.translated;row.append(title,time,original,translated);return row;});
 for(const e of partials){const row=document.createElement("div");row.className="utterance provisional";const title=document.createElement("strong");title.textContent=e.channel===0?"TÚ":listening()?"CONTENIDO":"INTERLOCUTOR";const text=document.createElement("p");text.dataset.noI18n="";text.textContent=e.text;const hint=document.createElement("small");hint.textContent="en curso…";row.append(title,text,hint);rows.push(row);}
 if(rows.length){$("transcript").replaceChildren(...rows);$("transcript").scrollTop=$("transcript").scrollHeight;}
 else {const empty=document.createElement("div");empty.className="empty";const icon=document.createElement("div");icon.className="empty-icon";icon.textContent="≋";const title=document.createElement("strong");title.textContent=state.status==="starting"?"Preparando motores…":active?"Esperando voz":state.status==="error"?"No se pudo mantener la sesión":"La conversación aparecerá aquí";const p=document.createElement("p");p.textContent=state.status==="starting"?"El primer inicio puede tardar unos segundos.":active?($("captions").checked?(listening()?"Reproduce contenido y conéctalo a la salida virtual. Los subtítulos aparecen por frases.":"Habla y haz una pausa breve. Para oír la traducción en la llamada, conecta los dispositivos virtuales."):"Los subtítulos están desactivados en esta sesión."):state.status==="error"?"Consulta Actividad y diagnóstico para corregir el problema.":"Inicia una sesión para ver los subtítulos bilingües.";empty.append(icon,title,p);$("transcript").replaceChildren(empty);}
 displayMetrics(state);renderLogs();
 // Final captions are announced to screen readers through a dedicated status
 // region; the per-second partial previews stay visual-only on purpose.
 if(state.status==="starting"||!captions.length){announcedCaption=null;$("transcript-live").textContent="";}
 else{const newest=captions.at(-1);
 if(newest&&newest.id!==announcedCaption){announcedCaption=newest.id;
 $("transcript-live").textContent=I18N.translate(newest.channel===0?"Tú":listening()?"Contenido":"Interlocutor")+": "+newest.original+(newest.original!==newest.translated?" → "+newest.translated:"");}}
}
async function poll(){if(polling)return;polling=true;try{render(await api("status"));}catch(e){showError("Conexión local no disponible: "+e.message);}finally{polling=false;}}
const systemTheme=matchMedia("(prefers-color-scheme: light)");
let prefs={}, stage="engine", saving=Promise.resolve();
function applyTheme(){
 const theme=prefs.theme||"dark";
 document.documentElement.dataset.theme=theme==="system"?(systemTheme.matches?"light":"dark"):theme;
}
function syncTheme(){
 document.documentElement.dataset.density=prefs.density||"compact";
 for(const button of document.querySelectorAll("button[data-density]"))button.setAttribute("aria-pressed",String(button.dataset.density===document.documentElement.dataset.density));
 for(const button of document.querySelectorAll(".theme-switch button,.look-options button[data-theme]"))button.setAttribute("aria-pressed",String(button.dataset.theme===prefs.theme));}
document.querySelectorAll("button[data-density]").forEach(button=>button.onclick=()=>{prefs.density=button.dataset.density;syncTheme();savePreferences();});
systemTheme.addEventListener("change",applyTheme);
function syncLanguage(){const choice=prefs.language||"auto";$("language").value=choice;I18N.setLanguage(choice);}
$("language").onchange=()=>{prefs.language=value("language");syncLanguage();savePreferences();};
function savePreferences(){
 const data={...prefs};
 $("model-save").textContent="Guardando…";
 return saving=saving.then(()=>api("preferences",data)).then(()=>{
  $("model-save").textContent="Preferencias guardadas en este equipo";return true;
 }).catch(e=>{showError("No se pudieron guardar las preferencias. "+e.message);return false;});
}
function syncProfile(){
 const use=value("session-mode");
 $("config").value=prefs[use]||prefs.call;
 $("model-use").value=use;
 renderModels();
}
const whisperOptions={
 "whisper-tiny.example":["whisper-tiny","Tiny · Menor consumo"],
 "installed.example":["whisper-base","Base · Uso general"],
 "whisper-small.example":["whisper-small","Small · Mayor consumo"]
};
let lastTest=null;
function currentTest(){
 const use=value("model-use");
 return {...stagesFor(use),preset:prefs[use+"Preset"]||"balanced"};
}
function testMatches(){
 return lastTest&&Object.entries(currentTest()).every(([k,v])=>lastTest[k]===v);
}
function benchmarkState(){
 if(!info.profileBenchmark)return "Reinicia Studio desde el terminal para probar el perfil seleccionado.";
 const data=currentTest();
 const find=id=>info.models.find(m=>m.id===id);
 const asr=find(data.config),mt=find(data.translation),tts=find(data.voice);
 if(!asr||!mt||!tts||asr.hex||usesCloud(data)||tts.voice!=="piper")
  return "Solo para Whisper, OPUS-MT y Piper locales. No se probará otro perfil.";
 if($("strict").checked)return "Prueba no disponible con aislamiento de red estricto.";
 if([data.asrEs,data.asrEn].some(id=>id&&(find(id)?.engine||"").indexOf("Faster Whisper")!==0))
  return "Solo para Whisper, OPUS-MT y Piper locales. No se probará otro perfil.";
 if(recogniserMissing(data).length||missingFor(mt,"translation").length||missingFor(tts,"voice").length)
  return "Completa las descargas indicadas antes de probar.";
 return "";
}
function refreshTest(){
 if(!info)return;
 const reason=benchmarkState();
 const benchmark=document.querySelector('[data-operation="benchmark"]');
 benchmark.disabled=!!reason||sessionBusy||jobActive;
 const message=reason||(testMatches()?lastTest.message.replace("Benchmark · ",""):"Usa una frase sintética local, sin micrófono.");
 if($("benchmark-result").textContent!==message)$("benchmark-result").textContent=message;
}
function iconFor(part,remote,hex){
 const paths={cloud:"M6 19a5 5 0 0 1-1-10 7 7 0 0 1 14 2 4 4 0 0 1 0 8Z",
  hex:"M12 2 21 7v10l-9 5-9-5V7Z M9 8v8m6-8v8m-6-4h6",
  engine:"M4 10v4m4-8v12m4-15v18m4-13v8m4-6v4",
  translation:"M3 5h12M9 2v3M5 8q2 5 8 8M13 5Q11 14 3 17m10 4 4-11 4 11m-6-4h5",
  voice:"M3 9h4l5-5v16l-5-5H3Z M16 8q4 4 0 8m3-11q7 7 0 14",
  clone:"M12 3a4 4 0 0 0-4 4v5a4 4 0 0 0 8 0V7a4 4 0 0 0-4-4M5 11v1a7 7 0 0 0 14 0v-1m-7 8v3",
  phoneme:"M4 12h3l2-7 3 14 2-7h3M17 5v14"};
 return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[remote?"cloud":hex?"hex":part]+'"/></svg>';
}
function renderRecognisers(use,chain){
 const engine=info.models.find(m=>m.id===chain.config);
 $("asr-languages").hidden=stage!=="engine"||!engine?.localAsr;
 for(const [id,key,suffix,language] of [["asr-es","asrEs","AsrEs","es"],["asr-en","asrEn","AsrEn","en"]]){
  const select=$(id);
  // One entry per recogniser: many profiles share one. The saved pick always stays.
  const options=new Map();
  for(const m of info.models)if(m.localAsr&&(m.id===chain[key]||!options.has(m.engine)))options.set(m.engine,m);
  const label=m=>m.engine+(m.asr?.[language]?.missing||m.asr?.[language]?.manifest?" (sin instalar)":"");
  select.replaceChildren(new Option("El del perfil elegido",""),...[...options.values()].map(m=>new Option(label(m),m.id)));
  select.value=chain[key];
  select.disabled=sessionBusy;
  select.onchange=()=>{
   if(select.value)prefs[use+suffix]=select.value;else delete prefs[use+suffix];
   renderModels();savePreferences();
  };
 }
}
function renderModels(){
 refreshChecks();
 if(lastTest&&I18N.source($("job-message"))==="Prueba superada"&&!testMatches())$("job-message").textContent="";
 const use=value("model-use"), preset=prefs[use+"Preset"]||"balanced";
 const chain=stagesFor(use);
 const chosen=id=>info.models.find(m=>m.id===id);
 const selected=chosen(chain.config);
 const key=stage==="engine"?"config":stage==="translation"?"translation":"voice";
 $("file-return").hidden=use!=="file";
 $("model-privacy").textContent=usesCloud(chain)?"Híbrido":"Local";
 $("model-chain").textContent=selected?engineRows(chain).map(row=>row[1]).join(" → "):prefs[use];
 document.querySelectorAll("[data-preset]").forEach(b=>{
  b.setAttribute("aria-pressed",b.dataset.preset===preset);
  b.disabled=sessionBusy;
 });
 $("preset-details").textContent=({fast:"1 candidato por etapa para reducir la demora.",balanced:"1 candidato en Whisper y 2 en OPUS-MT.",quality:"4 candidatos por etapa. Puede aumentar la latencia."})[preset]+" Solo afecta a Whisper local y OPUS-MT.";
 document.querySelectorAll("[data-stage]").forEach(b=>b.setAttribute("aria-pressed",stage===b.dataset.stage));
 $("stage-heading").textContent=({engine:"Reconocimiento de voz",translation:"Traducción",voice:"Síntesis de voz",clone:"Clonación de voz",phoneme:"Modelo fonético",server:"Modelos en servidor"})[stage];
 $("hex-tools").hidden=stage!=="engine";
 renderRecognisers(use,chain);
 $("clone-tools").hidden=stage!=="clone";
 if(stage==="clone") refreshClone();
 $("remote-tools").hidden=stage!=="server";
 $("model-count").hidden=stage==="server";
 if(stage==="server") renderServers();
 refreshTest();
 const entries=info.models.filter(m=>{
  if(stage==="phoneme")return m.voice==="phoneme";
  if(m.voice==="phoneme"||stage==="server")return false;
  if(m.s2st&&stage!=="engine")return false;
  if(m.id.startsWith("parakeet")&&m.id.endsWith(".example")&&stage!=="engine"&&m.id!==chain[key])return false;
  if(stage!=="engine"&&m.id.startsWith("whisper-")&&m.id!==chain[key])return false;
  if(m.id===chain[key] && key!=="voice")return true;
  if(stage==="clone")return (m.voice==="neutts"||m.voice==="xtts");
  if(stage==="voice")return m.voice!=="neutts"&&m.voice!=="xtts"&&(!m.id.endsWith(".example")||m.id==="installed.example"||m.id===chain.voice);
  if(["voice-clone.example","voice-vault.example","local.example"].includes(m.id))return false;
  return stage==="engine"||m.id!=="hex.example";
 });
 $("model-count").textContent=entries.length+(entries.length===1?" opción":" opciones");
 entries.sort((a,b)=>Number(b.id===chain[key])-Number(a.id===chain[key]));
 const cards=$("model-cards");
 cards.replaceChildren();
 for(const m of entries){
  const button=document.createElement("button"),active=m.id===chain[key];
  button.dataset.profile=m.id;
  button.type="button";button.className="mode-card";button.disabled=sessionBusy;
  button.setAttribute("aria-pressed",active);
  button.innerHTML='<span class="picker-icon" aria-hidden="true">◈</span><span class="mode-copy"><strong></strong><small></small><small></small></span><span class="mode-check" aria-hidden="true">✓</span>';
  const configured=stage==="engine"&&m.remoteAsr?prefs.cloud?.asr_model:
   stage==="translation"&&m.remoteTranslation?prefs.cloud?.translation_model:null;
  button.querySelector("strong").textContent=stage==="phoneme"?m.engine:stage==="clone"?"NeuTTS · "+profileName(m.id):stage==="voice"?(m.voice==="remote"?"Servidor de voz":m.voice.toUpperCase()):configured||m[stage];
  const [detail,status]=button.querySelectorAll("small");
  const remote=stage==="engine"?(m.s2st?m.remoteVoice:m.remoteAsr):stage==="voice"?m.remoteVoice:stage==="translation"&&m.remoteTranslation;
  const hex=stage==="engine"&&m.hex;
  button.querySelector(".picker-icon").innerHTML=iconFor(stage,remote,hex);
  button.title=m.id;
  detail.textContent=stage==="phoneme"?"ONNX · wav2vec2 · espeak":stage==="clone"?"Clonación local":profileName(m.id)+" · "+(remote?"Nube":m.s2st||(stage==="voice"&&m.voice==="remote")?"Servidor":hex?"API local":stage==="voice"?"ONNX":"CPU · INT8");
  const option=stage==="engine"&&Object.hasOwn(whisperOptions,m.id)&&whisperOptions[m.id];
  const component=option&&info.bundle.items.find(item=>item.id===option[0]);
  if(option)detail.textContent=option[1]+" · ES / EN · CPU INT8"+(component?.complete?" · "+(component.bytes/1048576).toFixed(1)+" MiB":"");
  const missing=missingFor(m,stage);
  const download=component&&!component.installed&&missing.includes("Whisper");
  button.classList.toggle("incomplete",missing.length>0);
  status.textContent=stage==="phoneme"
   ?(m.missing.length?"Incompleto · revisa la carpeta del modelo":"Verificado · listo para comparar")
   :(active?"Seleccionado · ":"")+(download?"Sin instalar · Ver descarga":missing.length?"Requiere · "+missing.join(", "):remote?"Requiere permiso al iniciar":hex?"Se utiliza el modelo activo de Hex":active&&testMatches()?"Prueba superada":"Pendiente de prueba");
  button.onclick=()=>{
   if(stage==="phoneme"){
    document.querySelector('[data-tab="practice"]').click();
    if(m.path)$("phone-model").value=m.path;
    return;
   }
   if(download){
    const target=document.querySelector('[data-operation="add"][data-component="'+component.id+'"]');
    if(target?.disabled)$("job-message").textContent="Descarga no disponible. Revisa el aislamiento y las operaciones en curso.";
    else target?.focus();
    return;
   }
   if(key==="config"){
    // A speech-to-speech profile is only an engine: do not keep it in the other stages.
    const keep=id=>info.models.find(x=>x.id===id)?.s2st?m.id:id;
    prefs[use+"Translation"]=keep(chain.translation);
    prefs[use+"Voice"]=keep(chain.voice);
    prefs[use]=m.id;
    if(m.s2st){delete prefs[use+"AsrEs"];delete prefs[use+"AsrEn"];}
    if(use===value("session-mode"))$("config").value=m.id;
   }else prefs[use+(key==="translation"?"Translation":"Voice")]=m.id;
   renderModels();savePreferences();
   Array.from(cards.children).find(card=>card.dataset.profile===m.id)?.focus({preventScroll:true});
  };
  cards.append(button);
 }
}
document.querySelectorAll(".theme-switch button,.look-options button[data-theme]").forEach(button=>button.onclick=()=>{prefs.theme=button.dataset.theme;applyTheme();syncTheme();savePreferences();});
$("model-use").onchange=renderModels;
$("config").onchange=()=>{const use=value("session-mode");prefs[use]=value("config");
 for(const suffix of ["Translation","Voice","AsrEs","AsrEn"])delete prefs[use+suffix];syncProfile();savePreferences();};
document.querySelectorAll("[data-stage]").forEach(b=>b.onclick=()=>{stage=b.dataset.stage;renderModels();});
document.querySelectorAll("[data-preset]").forEach(b=>b.onclick=()=>{
 prefs[value("model-use")+"Preset"]=b.dataset.preset;renderModels();savePreferences();
});
let clonePending=false,cloneState=null,cloneRequest=0;
function syncCloneButtons(){
 const busy=clonePending||jobActive||sessionBusy;
 const offline=$("strict").checked;
 const bundled=!!info?.cloneRuntime;
 const missing=!!info?.frozen&&!bundled;
 const reason="El paquete instalado no incluye el runtime de clonación (NeuTTS); sigue la instalación desde código fuente en docs/user-guide.md.";
 $("clone-install-engine").disabled=busy||offline||missing||bundled;
 $("clone-install-model").disabled=busy||offline||missing||!cloneState?.engine||cloneState.model;
 $("clone-install-engine").title=missing?reason:(bundled?"El instalador ya incluye el motor de clonación; solo falta descargar el modelo NeuTTS.":"");
 $("clone-install-model").title=missing?reason:"";
 $("clone-create").disabled=busy;
 $("clone-rec-start").disabled=busy;
 for(const button of document.querySelectorAll(".clone-delete"))button.disabled=busy;
}
async function refreshClone(){
  if(stage!=="clone") { const t=$("clone-tools"); if(t) t.hidden=true; if(typeof stopRecording==="function")stopRecording(); return; }
  $("clone-tools").hidden=false;
  const request=++cloneRequest;
  try{
    const state=await api("clone-status");
    if(request!==cloneRequest)return;
    cloneState=state;
    const packages=cloneState.missing_packages||[];
    const eng = cloneState.engine ? "Dependencias detectadas" : packages.length?"Falta instalar "+packages.join(", "):"Motor de clonación no instalado";
    const model = cloneState.model ? "modelo NeuTTS listo" : "modelo NeuTTS no descargado";
    $("clone-status").textContent = eng + " · " + model + ".";
    $("clone-license").textContent = "Modelo: " + (cloneState.repo||"NeuTTS") + " · Licencia: " + (cloneState.license||"revisa la licencia antes de usar") + ". La descarga es explícita y se guarda solo en este equipo.";
    $("clone-install-engine").textContent=cloneState.engine||cloneState.model||cloneState.partial?"Reparar motor NeuTTS":"Instalar motor de clonación";
    $("clone-install-model").title = cloneState.engine ? "" : "Instala primero el motor de clonación";
    if(!cloneState.engine) $("clone-status").textContent += " Instala las dependencias para usar esta voz.";
    else if(!cloneState.model) $("clone-status").textContent += " Ahora descarga el modelo (puede pesar varios GB).";

  }catch(e){
    if(request!==cloneRequest)return;
    cloneState=null;
    $("clone-status").textContent = "No se pudo consultar el estado de clonación.";
  }
  syncCloneButtons();
  refreshCloneProfiles();
}
function populateProfiles(){
  $("config").replaceChildren(...info.configs.filter(x=>info.models.some(m=>m.id===x)).map(x=>{const o=document.createElement("option");o.value=x;o.title=x;o.textContent=profileName(x);return o;}));
}
async function reloadProfiles(removed){
  const fresh=requireInfoFields(await api("info"));
  info=fresh;
  populateProfiles();
  if(removed){
    const fallback=info.configs.includes("installed.example")?"installed.example":value("config");
    for(const use of ["call","listen","file"]){
      if(prefs[use]===removed)prefs[use]=fallback;
      for(const suffix of ["Translation","Voice","AsrEs","AsrEn"]){
        const key=use+suffix;
        if(prefs[key]===removed)delete prefs[key];
      }
    }
    lastTest=null;
  }
  $("config").value=prefs[value("session-mode")]||prefs.call;
  refreshPractice();
  renderBundle();
  renderModels();
  refreshCloneProfiles();
}
let serverEditing="";
const S2ST_URLS={"gufo-s2st":"http://127.0.0.1:8095","seamless-driver":"http://127.0.0.1:8766","openai-realtime":"http://127.0.0.1:8765"};
const SERVER_DEFAULTS={s2st:{url:S2ST_URLS["gufo-s2st"],model:""},
 "tts-gufo":{url:"http://127.0.0.1:8084/v1",model:"gufo/qwen3-tts-tts"},"tts-openai":{url:"",model:""}};
function serverFields(){
 const kind=value("remote-kind");
 document.querySelectorAll("#remote-tools [data-kind]").forEach(node=>node.hidden=!node.dataset.kind.split(" ").includes(kind));
}
function fillServer(profile){
 serverEditing=profile?.id||"";
 const kind=profile?.kind||value("remote-kind"),defaults=SERVER_DEFAULTS[kind];
 $("remote-kind").value=kind;$("remote-kind").disabled=!!profile;
 $("remote-name").value=profile?.name||"";$("remote-name").disabled=!!profile;
 $("remote-url").value=profile?.base_url??defaults.url;
 $("remote-model").value=profile?.model??defaults.model;
 for(const [field,key] of [["voice","voice"],["reference","reference"],["reference-text","reference_text"],["env","api_key_env"]])$("remote-"+field).value=profile?.[key]||"";
 $("remote-speaker").value=profile?.speaker??0;
 $("remote-format").value=profile?.format||"gufo-s2st";
 $("remote-transcripts").checked=profile?profile.transcripts:true;
 $("remote-consent").checked=!!profile?.consent;
 $("remote-off-device").checked=!!profile?.send_off_device;
 $("remote-lan").checked=!!profile?.allow_lan;
 $("remote-form-title").textContent=profile?"Editar "+profile.name:"Nuevo perfil de servidor";
 $("remote-result").textContent="";
 serverFields();
}
function useServer(profile){
 const use=value("model-use");
 if(profile.kind==="s2st"){
  prefs[use]=profile.id;for(const suffix of ["Translation","Voice","AsrEs","AsrEn"])delete prefs[use+suffix];
  if(use===value("session-mode"))$("config").value=profile.id;
 }else{
  if(info.models.find(m=>m.id===prefs[use])?.s2st){
   prefs[use]=profile.id;if(use===value("session-mode"))$("config").value=profile.id;
  }
  prefs[use+"Voice"]=profile.id;
 }
 renderModels();savePreferences();
}
function renderServers(){
 $("remote-samples").replaceChildren(...(info.voiceSamples||[]).map(path=>{const o=document.createElement("option");o.value=path;return o;}));
 const chain=stagesFor(value("model-use"));
 const rows=(info.serverProfiles||[]).map(profile=>{
  const row=document.createElement("div");row.className="clone-profile-row";row.setAttribute("role","listitem");
  const copy=document.createElement("div");copy.className="clone-profile-copy";
  const title=document.createElement("strong");title.textContent=profile.name;
  const detail=document.createElement("small");
  const active=profile.kind==="s2st"?chain.config===profile.id:!wholeFlow(chain)&&chain.voice===profile.id;
  detail.textContent=(active?"En uso · ":"")+(profile.kind==="s2st"?"Voz a voz":"Voz remota")+" · "+profile.base_url;
  copy.append(title,detail);
  const button=(label,action)=>{const b=document.createElement("button");b.type="button";b.className="secondary";b.textContent=label;b.disabled=sessionBusy||jobActive;b.onclick=action;return b;};
  const actions=document.createElement("div");actions.className="clone-actions";
  row.append(copy,actions);
  actions.append(button("Usar",()=>useServer(profile)),button("Editar",()=>fillServer(profile)),button("Eliminar",async()=>{
   const ok=await askConfirmation({title:"Eliminar perfil de servidor",description:"Se eliminará este perfil. Tu muestra de voz y el servidor no se tocan.",summary:[["Perfil",profile.name]],privacyTitle:"Antes de continuar",privacyText:"Si está seleccionado, se usará la configuración base.",accept:"Eliminar"});
   if(!ok||sessionBusy)return;
   try{await saving;await api("server-profile-delete",{profile:profile.id});if(serverEditing===profile.id)fillServer();await reloadProfiles(profile.id);}
   catch(e){$("remote-result").textContent=e.message;}
  }));
  return row;
 });
 $("remote-profiles").replaceChildren(...rows);
}
$("remote-kind").onchange=()=>fillServer();
$("remote-format").onchange=()=>{
 // Replace only a suggested address, never one the user typed.
 if(Object.values(S2ST_URLS).includes(value("remote-url"))||!value("remote-url"))$("remote-url").value=S2ST_URLS[value("remote-format")];
};
$("remote-reset").onclick=()=>{$("remote-kind").disabled=false;fillServer();};
$("remote-save").onclick=async()=>{
 if(sessionBusy||jobActive){$("remote-result").textContent="Detén la sesión antes de cambiar perfiles.";return;}
 const data={kind:value("remote-kind"),id:serverEditing,name:value("remote-name"),base_url:value("remote-url"),
  model:value("remote-model"),voice:value("remote-voice"),format:value("remote-format"),speaker:Number(value("remote-speaker")),
  reference:value("remote-reference"),reference_text:value("remote-reference-text"),api_key_env:value("remote-env"),
  consent:$("remote-consent").checked,send_off_device:$("remote-off-device").checked,
  allow_lan:$("remote-lan").checked,transcripts:$("remote-transcripts").checked};
 $("remote-save").disabled=true;
 try{
  const saved=await api("server-profile",data);
  await reloadProfiles();
  fillServer(info.serverProfiles.find(p=>p.id===saved.config));
  $("remote-result").textContent="Perfil guardado. Pulsa «Usar» para seleccionarlo.";
 }catch(e){$("remote-result").textContent="No se pudo guardar: "+e.message;}
 finally{$("remote-save").disabled=false;}
};
fillServer();
function refreshCloneProfiles(){
  const box=$("clone-profiles");
  if(!box)return;
  box.replaceChildren();
  const profiles=Array.isArray(info&&info.cloneProfiles)?info.cloneProfiles:[];
  $("clone-profiles-status").textContent=profiles.length
    ?"Al eliminar un perfil se conserva la muestra WAV."
    :"No hay perfiles creados todavía.";
  for(const p of profiles){
    const row=document.createElement("div");row.className="clone-profile-row";row.setAttribute("role","listitem");
    const copy=document.createElement("div");copy.className="clone-profile-copy";
    const strong=document.createElement("strong");strong.textContent=profileName(p.id);
    const small=document.createElement("small");small.textContent=p.reference||"";
    copy.append(strong,small);
    const del=document.createElement("button");
    del.type="button";del.className="clone-delete";
    del.title="Eliminar perfil "+p.id;
    del.setAttribute("aria-label",del.title);
    del.innerHTML=actionIcon("remove");
    del.disabled=clonePending||jobActive||sessionBusy;
    del.onclick=async()=>{
      if(clonePending||jobActive||sessionBusy)return;
      const ok=await askConfirmation({
        title:"Eliminar perfil de clonación",
        description:"Se eliminará este perfil del equipo. Si está seleccionado, se usará la configuración base.",
        summary:[["Perfil",p.id]],
        privacyTitle:"Antes de continuar",
        privacyText:"Se borrará también la muestra WAV guardada por VoxBridge (si ningún otro perfil la usa). Se conservan el modelo NeuTTS y los demás perfiles.",
        accept:"Eliminar"
      });
      if(!ok||clonePending||jobActive||sessionBusy)return;
      clonePending=true;
      lockBundle();
      let removed=false;
      try{
        await saving;
        const gone=await api("clone-profile-delete",{profile:p.id,consent:true});
        removed=true;
        await reloadProfiles(p.id);
        const saved=await savePreferences();
        $("clone-result").textContent="";
        $("clone-feedback").textContent="Perfil "+p.id+" eliminado. "+(gone&&gone.sample_removed?"Se borró su muestra WAV.":"Se conservó la muestra WAV.")+
          (saved?"":" No se pudieron guardar las preferencias.");
      }catch(e){
        $("clone-feedback").textContent=(removed?"Perfil eliminado. Recarga para actualizar la lista. ":"No se pudo eliminar el perfil. ")+e.message;
      }finally{
        clonePending=false;
        lockBundle();
        $("clone-feedback").focus({preventScroll:true});
      }
    };
    row.append(copy,del);box.append(row);
  }
}
let phonePending=false;
function refreshPhoneButtons(){
  const noConv=!!info?.frozen;
  const reason="El paquete instalado no incluye las herramientas de conversión (torch, transformers, onnx); usa la instalación desde código fuente (docs/user-guide.md).";
  for(const id of ["phone-install-engine","phone-create-model"]){
    $(id).disabled = noConv || phonePending || jobActive || sessionBusy || clonePending;
    $(id).title = noConv ? reason : "";
  }
}
function renderPhonemeJob(result){
  const label=result.operation==="phoneme-engine"?"Herramientas de conversión":"Modelo fonético";
  const box=$("phone-job");
  box.hidden=result.state==="idle";
  box.textContent=result.state==="error"?label+": "+(result.message||"falló la operación."):result.state==="running"?label+": "+(result.message||"Preparando…"):label+": listo.";
  box.classList.toggle("path-error",result.state==="error");
  if(result.state==="done"&&result.operation==="phoneme-model"&&result.target){$("phone-model").value=result.target;}
}
async function runPhonemeJob(operation,title,description,privacyText){
  if(phonePending||jobActive||sessionBusy||clonePending){
    $("phone-job").hidden=false;
    $("phone-job").textContent="Espera a que termine la operación en curso.";
    refreshPhoneButtons();
    return;
  }
  if($("strict").checked){showError("La creación del modelo requiere salir del aislamiento de red estricto.");return;}
  phonePending=true; refreshPhoneButtons();
  try{
    const ok=await askConfirmation({title,description,
      summary:[["Acción","Descarga/instalación local explícita"],["Destino","Solo este equipo"]],
      privacyTitle:"Antes de continuar",privacyText,accept:"Continuar"});
    if(!ok)return;
    showError("");
    jobActive=true;lockBundle();
    renderPhonemeJob({operation,state:"running",message:"Preparando…"});
    try{await api("manage-models",{operation,consent:true,strict:false});await trackJob();}
    catch(e){
      jobActive=false;lockBundle();
      renderPhonemeJob({operation,state:"error",message:e.message});
      showError(e.message);
    }
  }finally{
    phonePending=false; refreshPhoneButtons();
  }
}
function renderCloneJob(result){
  if(["phoneme-engine","phoneme-model"].includes(result.operation)){renderPhonemeJob(result);return;}
  const isClone=["clone-engine","clone-model","clone-remove"].includes(result.operation);
  const box=$("clone-job");
  box.hidden=!isClone||result.state==="idle";
  if(box.hidden){ if(stage==="clone")refreshClone(); return; }
  const running=result.state==="running";
  $("clone-job-bar").hidden=!running;
  const label=result.operation==="clone-remove"?"Eliminar NeuTTS":result.operation==="clone-model"?"Modelo NeuTTS":"Motor de clonación";
  $("clone-job-text").textContent=
    result.state==="error"?label+": "+(result.message||"falló la operación. Inténtalo de nuevo.")
    :running?label+": "+(result.message||"Preparando…")
    :result.operation==="clone-remove"?"Modelo NeuTTS eliminado. Se conservaron los perfiles.":label+": listo.";
  $("clone-job-text").classList.toggle("path-error",result.state==="error");
  if(stage==="clone")refreshClone();
}
// ---- Grabación de la muestra de voz (WAV mono 16-bit, solo en este equipo) ----
const CLONE_MIN_SECONDS=6,CLONE_MAX_SECONDS=30,CLONE_RATE=24000;
const rec={stream:null,recorder:null,chunks:[],started:0,timer:0,audio:null,ctx:null,raf:0,wav:null,url:""};
function fmtClock(sec){return Math.floor(sec/60)+":"+String(Math.floor(sec%60)).padStart(2,"0");}
function encodeWav(samples,rate){
  const view=new DataView(new ArrayBuffer(44+samples.length*2));
  const text=(o,t)=>{for(let i=0;i<t.length;i++)view.setUint8(o+i,t.charCodeAt(i));};
  text(0,"RIFF");view.setUint32(4,36+samples.length*2,true);text(8,"WAVEfmt ");
  view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
  view.setUint32(24,rate,true);view.setUint32(28,rate*2,true);view.setUint16(32,2,true);view.setUint16(34,16,true);
  text(36,"data");view.setUint32(40,samples.length*2,true);
  for(let i=0;i<samples.length;i++){const v=Math.max(-1,Math.min(1,samples[i]));view.setInt16(44+i*2,v<0?v*0x8000:v*0x7fff,true);}
  return new Blob([view],{type:"audio/wav"});
}
async function blobToMonoWav(blob){
  const decoder=new (window.AudioContext||window.webkitAudioContext)();
  try{
    const decoded=await decoder.decodeAudioData(await blob.arrayBuffer());
    const frames=Math.max(1,Math.ceil(decoded.duration*CLONE_RATE));
    const offline=new OfflineAudioContext(1,frames,CLONE_RATE);
    const source=offline.createBufferSource();source.buffer=decoded;source.connect(offline.destination);source.start();
    const rendered=await offline.startRendering();
    return {wav:encodeWav(rendered.getChannelData(0),CLONE_RATE),seconds:decoded.duration};
  }finally{decoder.close();}
}
function setRecStatus(text,error){const el=$("clone-rec-status");el.textContent=text;el.classList.toggle("path-error",!!error);}
function recCleanup(){
  clearInterval(rec.timer);cancelAnimationFrame(rec.raf);
  rec.stream?.getTracks().forEach(t=>t.stop());rec.stream=null;
  if(rec.ctx){rec.ctx.close().catch(()=>{});rec.ctx=null;}
  $("clone-recorder").classList.remove("recording");
  $("clone-rec-start").hidden=false;$("clone-rec-stop").hidden=true;$("clone-rec-meter").hidden=true;$("clone-rec-meter").value=0;
}
async function startRecording(){
  if(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==="undefined"){
    setRecStatus("Este navegador no permite grabar. Usa un archivo WAV.",true);return;}
  setRecStatus("Esperando el permiso del micrófono…");
  try{
    rec.stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:false,noiseSuppression:true,autoGainControl:false}});
  }catch(e){
    setRecStatus(e.name==="NotAllowedError"?"Permiso denegado. Permite el micrófono para este sitio y vuelve a intentarlo, o usa un WAV.":"No se pudo abrir el micrófono: "+e.message,true);return;}
  rec.chunks=[];
  rec.recorder=new MediaRecorder(rec.stream);
  rec.recorder.ondataavailable=e=>{if(e.data.size)rec.chunks.push(e.data);};
  rec.recorder.onstop=finishRecording;
  rec.ctx=new (window.AudioContext||window.webkitAudioContext)();
  const analyser=rec.ctx.createAnalyser();analyser.fftSize=512;
  rec.ctx.createMediaStreamSource(rec.stream).connect(analyser);
  const buf=new Float32Array(analyser.fftSize),meter=$("clone-rec-meter");
  const tick=()=>{analyser.getFloatTimeDomainData(buf);let peak=0;for(const v of buf)peak=Math.max(peak,Math.abs(v));meter.value=peak;rec.raf=requestAnimationFrame(tick);};
  tick();
  $("clone-rec-result").hidden=true;
  rec.started=Date.now();
  rec.recorder.start();
  $("clone-recorder").classList.add("recording");
  $("clone-rec-start").hidden=true;$("clone-rec-stop").hidden=false;meter.hidden=false;
  $("clone-rec-stop").focus();
  setRecStatus("Grabando… habla con naturalidad.");
  rec.timer=setInterval(()=>{
    const sec=(Date.now()-rec.started)/1000;$("clone-rec-timer").textContent=fmtClock(sec);
    if(sec>=CLONE_MAX_SECONDS)stopRecording();
  },200);
}
function stopRecording(){if(rec.recorder&&rec.recorder.state!=="inactive")rec.recorder.stop();}
async function finishRecording(){
  const blob=new Blob(rec.chunks,{type:rec.recorder.mimeType||"audio/webm"});
  recCleanup();
  setRecStatus("Procesando la grabación…");
  try{
    const {wav,seconds}=await blobToMonoWav(blob);
    if(seconds<3){setRecStatus("La grabación es demasiado corta. Graba al menos "+CLONE_MIN_SECONDS+" segundos.",true);return;}
    rec.wav=wav;
    if(rec.url)URL.revokeObjectURL(rec.url);
    rec.url=URL.createObjectURL(wav);
    $("clone-rec-audio").src=rec.url;
    $("clone-rec-result").hidden=false;
    setRecStatus(seconds<CLONE_MIN_SECONDS
      ?"Duración "+fmtClock(seconds)+". Funciona, pero con "+CLONE_MIN_SECONDS+" s o más la voz sale mejor. Escúchala antes de usarla."
      :"Duración "+fmtClock(seconds)+". Escúchala y, si suena bien, úsala.");
    $("clone-rec-use").focus();
  }catch{
    setRecStatus("No se pudo procesar la grabación. Inténtalo de nuevo o usa un WAV.",true);
  }
}
async function useRecording(){
  if(!rec.wav)return;
  const button=$("clone-rec-use");button.disabled=true;setRecStatus("Guardando en este equipo…");
  try{
    const response=await fetch("/api/clone-sample",{method:"POST",headers:{"X-VoxBridge-Token":token,"Content-Type":"application/octet-stream"},body:rec.wav});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||"No se pudo guardar la grabación");
    $("clone-ref").value=result.path;
    $("clone-ref").dispatchEvent(new Event("input",{bubbles:true}));
    $("clone-rec-result").hidden=true;
    setRecStatus("Grabación guardada ("+fmtClock(result.seconds)+"). Revisa el nombre, confirma la autorización y crea el perfil.");
    $("clone-name").focus();
  }catch(e){setRecStatus(e.message,true);}
  finally{button.disabled=false;}
}
$("clone-rec-start").onclick=startRecording;
$("clone-rec-stop").onclick=stopRecording;
$("clone-rec-retry").onclick=()=>{$("clone-rec-result").hidden=true;$("clone-rec-timer").textContent="0:00";rec.wav=null;startRecording();};
$("clone-rec-use").onclick=useRecording;
async function runCloneJob(operation,title,description){
  if(clonePending||jobActive||sessionBusy) return;
  const ok = await askConfirmation({
    title,
    description,
    summary:[["Acción","Descarga/instalación local explícita"],["Destino","Solo este equipo"]],
    privacyTitle:"Antes de continuar",
    privacyText: operation==="clone-model"
      ? "Se descargará el modelo NeuTTS Mini 1 desde Hugging Face. Acepta antes los términos del repo gated y configura HF_TOKEN. No se sube tu muestra de voz."
      : "Se instalará el paquete de clonación (NeuTTS, ~130 MB) en el entorno de VoxBridge. No se sube tu muestra de voz.",
    accept:"Continuar"
  });
  if(!ok||sessionBusy||jobActive||clonePending)return;
  clonePending=true; syncCloneButtons();
  $("clone-result").textContent = "Iniciando…";
  try{
    await api("manage-models",{operation, consent:true, strict:$("strict").checked});
    await trackJob();
    $("clone-result").textContent = "";
  }catch(e){
    $("clone-result").textContent = "No se pudo iniciar: "+e.message;
  }finally{ clonePending=false; refreshClone(); }
}

let hexPending=false,hexInstalled=false;
function refreshHex(){
 const strict=$("strict").checked;
 $("hex-strict").hidden=!strict;
 $("hex-run").disabled=!hexInstalled||strict||sessionBusy||jobActive||!value("hex-input").trim();
 $("hex-check").disabled=hexPending||strict||!info;
 $("discover-hex").disabled=hexPending||strict;
 $("hex-models").disabled=!info||sessionBusy||jobActive;
 if(!info)return;
 $("hex-use").options[1].disabled=!info.platform.startsWith("linux");
 const engine=info.models.find(m=>m.id===stagesFor(value("hex-use")).config);
 const message=engine?.hex?"Hex seleccionado. Elige el modelo en Hex.":"Motor actual · "+(engine?.engine||"Sin configurar");
 if($("hex-current").textContent!==message)$("hex-current").textContent=message;
}
async function checkHexCommand(){
 const button=$("hex-recheck"),status=$("hex-cli");
 if(button.disabled)return;
 button.disabled=true;
 hexInstalled=false;
 refreshHex();
 status.textContent="Comprobando instalación…";
 try{
  hexInstalled=(await api("hex-status")).cli===true;
  status.textContent=hexInstalled?"Comando de Hex disponible":"Studio no encuentra el comando hex en el PATH.";
 }catch{
  status.textContent="No se pudo consultar la instalación. Reinicia Studio.";
 }finally{
  status.classList.toggle("hex-ready",hexInstalled);
  button.disabled=false;
  refreshHex();
 }
}
$("hex-recheck").onclick=checkHexCommand;
$("hex-input").addEventListener("input",refreshHex);
$("hex-use").onchange=refreshHex;
$("phone-install-engine").onclick=()=>runPhonemeJob("phoneme-engine","Instalar herramientas de conversión","Se instalarán torch, transformers y onnx en el entorno de VoxBridge para convertir el modelo.","Se descargarán paquetes de Python (pesados). No se envía ninguna grabación.");
$("phone-create-model").onclick=()=>runPhonemeJob("phoneme-model","Crear modelo fonético","Se descargará el modelo de fonemas wav2vec2 (espeak) desde Hugging Face y se convertirá a ONNX en este equipo.","Revisa la licencia del modelo antes de usarlo. El modelo pesa más de 1 GB y la conversión puede tardar varios minutos. No se envía ninguna grabación.");
$("clone-install-engine").onclick=()=>runCloneJob("clone-engine",$("clone-install-engine").textContent,"Se instalarán las dependencias de NeuTTS que falten y se comprobará que el motor carga. Se conservan tus modelos y perfiles.");
$("clone-install-model").onclick=()=>runCloneJob("clone-model","Descargar modelo NeuTTS","Se descargará el modelo NeuTTS Mini 1 en este equipo. Revisa la licencia antes de usarlo.");
$("clone-create").onclick=async()=>{
  if(clonePending||jobActive||sessionBusy) return;
  const name=value("clone-name").trim()||"Mi voz";
  const reference=value("clone-ref").trim();
  const transcript=value("clone-transcript").trim()||$("clone-script").textContent.split("«")[1]?.split("»")[0]?.trim()||"";
  const consent=$("clone-consent").checked;
  if(!reference){ $("clone-result").textContent="Selecciona un archivo WAV de muestra."; return; }
  if(!transcript){ $("clone-result").textContent="Escribe la transcripción exacta de la muestra."; return; }
  if(!consent){ $("clone-result").textContent="Debes confirmar la autorización de la muestra."; return; }
  clonePending=true; refreshClone();
  $("clone-result").textContent="Creando perfil…";
  try{
    const r=await api("clone-profile",{name,reference,reference_transcript:transcript,consent});
    $("clone-result").textContent="Perfil creado: "+r.config+". Ya puedes seleccionarlo en Clonación de voz.";
    $("clone-feedback").textContent="";
    await reloadProfiles();
  }catch(e){
    $("clone-result").textContent="No se pudo crear: "+e.message;
  }finally{ clonePending=false; refreshClone(); }
};
function hexModelCard(m){
 const card=document.createElement("div");
 card.className="mode-card hex-model"+(m.installed?" installed":"");
 card.setAttribute("role","listitem");
 card.innerHTML='<span class="picker-icon" aria-hidden="true">'+iconFor("engine",false,true)+'</span><span class="mode-copy"><strong></strong><small></small><small></small></span><span class="mode-check" aria-hidden="true">✓</span>';
 card.querySelector("strong").textContent=m.name;
 const [detail,state]=card.querySelectorAll("small");
 detail.textContent="Hex · modelo de voz";
 state.textContent=m.installed?"Instalado en Hex":"Disponible en Hex";
 return card;
}
async function consultHex(){
 if(hexPending||$("strict").checked)return;
 hexPending=true;
 refreshHex();
 const status=$("hex-api"), list=$("hex-live-catalog"), output=$("hex-catalog"), catalogStatus=$("hex-catalog-status");
 status.classList.remove("hex-ready","hex-error");
 status.textContent="Consultando Hex…";
 catalogStatus.classList.remove("hex-error");
 catalogStatus.textContent="Consultando Hex…";
 output.hidden=list.hidden=true;
 output.replaceChildren();
 list.replaceChildren();
 try{
  const {models}=await api("hex-models");
  status.classList.add("hex-ready");
  status.textContent="API disponible · "+models.length+" modelos";
  catalogStatus.textContent=models.length?(models.length===1?"1 modelo en Hex":models.length+" modelos en Hex"):"Hex no devolvió modelos.";
  output.replaceChildren(...models.map(hexModelCard));
  list.replaceChildren(...models.map(hexModelCard));
  output.hidden=list.hidden=!models.length;
 }catch(e){
  status.classList.add("hex-error");
  status.textContent=e.message;
  catalogStatus.classList.add("hex-error");
  catalogStatus.textContent=e.message;
 }
 finally{hexPending=false;refreshHex();}
}
$("discover-hex").onclick=$("hex-check").onclick=consultHex;
const packageLabels={"whisper-tiny":"Whisper Tiny","whisper-small":"Whisper Small","whisper-base":"Whisper Base","en-es":"OPUS-MT · EN → ES","es-en":"OPUS-MT · ES → EN",
 "xtts":"NeuTTS Mini 1 · Clonación de voz","en_US-lessac-medium":"Piper · Lessac (EN)","es_ES-sharvard-medium":"Piper · Sharvard (ES)"};
let jobActive=false;
const actionPaths={
 "clone-model":"M12 3v12m-5-5 5 5 5-5M4 20h16",
 "clone-remove":"M4 7h16M9 7V4h6v3m-9 0 1 13h8l1-13M10 11v5m4-5v5",
 add:"M12 3v12m-5-5 5 5 5-5M4 20h16",
 remove:"M4 7h16M9 7V4h6v3m-9 0 1 13h8l1-13M10 11v5m4-5v5",
 import:"M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM12 10v6m-3-3 3 3 3-3",
 "history-open":"M5 11h14a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2z|M7 11V7a5 5 0 0 1 9.9-1",
 "history-search":"M19 11a8 8 0 1 1-16 0 8 8 0 1 1 16 0z|M21 21l-4.35-4.35",
 "history-close":"M18 6 6 18|M6 6l12 12",
 "history-download":"M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4|M7 10l5 5 5-5|M12 15V3",
 "history-view":"M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z|M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0z"};
function actionIcon(operation){
 return '<svg viewBox="0 0 24 24" aria-hidden="true">'+actionPaths[operation].split("|").map(d=>'<path d="'+d+'"/>').join("")+'</svg>';
}
function renderBundle(){
 const bundle=info.bundle;
 const gib=n=>(n/1073741824).toFixed(1)+" GiB";
 $("hardware").textContent=bundle.error||[bundle.cpu+" CPU lógicas",bundle.ram&&gib(bundle.ram)+" RAM total",bundle.free&&gib(bundle.free)+" libres en disco"].filter(Boolean).join(" · ");
 const total=bundle.items.reduce((sum,item)=>sum+item.bytes,0);
 $("installed-size").textContent=bundle.items.filter(item=>item.complete).length+" instalados · "+(total/1048576).toFixed(1)+" MiB";
 const container=$("bundle-items");
 container.replaceChildren();
 for(const item of bundle.items){
  const row=document.createElement("div"),name=document.createElement("strong"),size=document.createElement("small");
  row.className="studio-row";
  name.textContent=packageLabels[item.id];
  size.textContent=item.installed?(item.complete?(item.bytes/1048576).toFixed(1)+" MiB":"Incompleto"):"Sin instalar";
  row.append(name,size);
  const operations=item.external?(info.frozen&&!info.cloneRuntime?(item.installed?["clone-remove"]:[]):(item.complete?["clone-remove"]:item.installed?["clone-model","clone-remove"]:["clone-model"])):item.installed?["remove"]:["add","import"];
  for(const operation of operations){
   const b=document.createElement("button");
   b.className="secondary";b.dataset.operation=operation;b.dataset.component=item.id;
   const label=({add:"Descargar","clone-model":"Descargar",remove:"Eliminar","clone-remove":"Eliminar",import:"Importar"})[operation];
   b.classList.add("icon-btn");b.innerHTML=actionIcon(operation);
   b.title=label+" "+name.textContent;
   b.setAttribute("aria-label",b.title);
   row.append(b);
  }
  container.append(row);
 }
 document.querySelector('[data-operation="upgrade"]').hidden=!bundle.legacy;
 lockBundle();
}
function lockBundle(){
 syncCloneButtons();
 refreshHex();
 refreshPhoneButtons();
 for(const b of document.querySelectorAll("[data-operation]"))b.disabled=sessionBusy||jobActive||($("strict").checked&&["add","clone-model"].includes(b.dataset.operation));
 refreshTest();
}
async function trackJob(){
 try{
  const result=await api("model-job");
  jobActive=result.state==="running";lockBundle();
  if(result.operation==="benchmark"&&result.state==="done"){
   lastTest=result;
   $("job-message").textContent=testMatches()?"Prueba superada":"Se probó otra configuración.";
  }else{
   if(["add","remove","upgrade","import","benchmark"].includes(result.operation)||result.state==="error")lastTest=null;
   $("job-message").textContent=result.message;
  }
  renderCloneJob(result);
  if(jobActive){setTimeout(trackJob,900);return;}
  if(result.state!=="idle"){
   const fresh=requireInfoFields(await api("info"));
    info.models=fresh.models;info.practiceVoices=fresh.practiceVoices;info.phoneme=fresh.phoneme;refreshPractice();info.bundle=fresh.bundle;renderBundle();renderModels();
   if(stage==="clone") refreshClone();
  }
 }catch(e){jobActive=false;lockBundle();$("job-message").textContent=e.message;if(e.stale)showError(e.message);}
}
$("models").addEventListener("click",async event=>{
 const button=event.target.closest("[data-operation]");
 if(!button||sessionBusy||jobActive)return;
 const {operation,component}=button.dataset;
 if(operation==="clone-model"){
  try{cloneState=await api("clone-status");}catch{cloneState=null;}
  if(!cloneState?.engine){$("job-message").textContent="Instala primero el motor de clonación (Model Studio › Clonación).";return;}
  return runCloneJob("clone-model","Descargar modelo NeuTTS","Se descargará el modelo NeuTTS Mini 1 en la carpeta de modelos de este equipo. Revisa la licencia antes de usarlo.");
 }
 if(operation==="clone-remove"){
  if(!await askConfirmation({title:"Eliminar modelo NeuTTS",description:"Se eliminará la carpeta models/xtts. Los perfiles de clonación necesitarán descargarlo de nuevo.",accept:"Eliminar"}))return;
  jobActive=true;lockBundle();
  try{await api("manage-models",{operation,consent:true,strict:false});await trackJob();}
  catch(e){jobActive=false;lockBundle();$("job-message").textContent=e.message;}
  return;
 }
 if(operation==="remove"&&!await askConfirmation({title:"Eliminar modelo",description:"Se eliminarán los archivos registrados de "+packageLabels[component]+". Los perfiles que los usen necesitarán reinstalarlos.",accept:"Eliminar"}))return;
 if(operation==="import"&&!value("bundle-path").trim()){
  $("import-settings").open=true;
  await pathPickers?.choose("bundle-path");
  if(value("bundle-path").trim())$("job-message").textContent="Carpeta seleccionada. Pulsa Importar para confirmar "+packageLabels[component]+".";
  return;
 }
 jobActive=true;lockBundle();
 try{
  await api("manage-models",{operation,component,strict:$("strict").checked,...currentTest(),source:operation==="import"?value("bundle-path"):""});
  await trackJob();
 }catch(e){jobActive=false;lockBundle();$("job-message").textContent=e.message;}
});
$("strict").addEventListener("change",lockBundle);
let savedCloud=null,cloudBusy=false;
const keyNames={openai:"OPENAI_API_KEY","openai-compatible":"VOXBRIDGE_CLOUD_API_KEY",gemini:"GEMINI_API_KEY",anthropic:"ANTHROPIC_API_KEY"};
function providerForm(){
 const provider=value("cloud-provider");
 return {provider,base_url:$("cloud-base-group").hidden?"":value("cloud-base").trim(),
  asr_model:value("cloud-asr").trim(),translation_model:value("cloud-translation").trim(),
  api_key_env:provider===savedCloud?.provider?savedCloud.api_key_env:keyNames[provider]};
}
function cloudControls(){
 const strict=$("strict").checked,allowed=$("cloud").checked&&!strict;
 const remote=info&&usesCloud(stagesFor(value("session-mode")));
 $("privacy-state").textContent=strict?"Aislamiento de red estricto · Red bloqueada; archivos y dispositivos accesibles":
  remote?(allowed?"Perfil híbrido · Requiere confirmación":"Perfil híbrido · Falta autorización externa"):
  allowed?"Perfil local · Permiso externo habilitado":"Perfil local · Procesamiento externo desactivado";
 if(!savedCloud)return;
 const dirty=Object.entries(providerForm()).some(([k,v])=>savedCloud[k]!==v);
 const source=savedCloud.key_source;
 $("cloud-fields").disabled=cloudBusy;
 $("cloud-save").disabled=!dirty;
 $("cloud-key-save").disabled=dirty||!value("cloud-key").trim();
 $("cloud-key-remove").disabled=dirty||source!=="keyring";
 $("cloud-test").disabled=dirty||!allowed||!source||!!value("cloud-key");
 $("provider-summary").textContent=remote?(!source?"Falta la clave del perfil híbrido":"Perfil híbrido"):"Opcional · Perfil local";
 $("cloud-status").textContent=dirty?"Guarda el proveedor antes de gestionar la clave o probar la conexión.":
  source==="keyring"?"Clave guardada en el almacén del sistema.":source==="env"?"Clave del entorno · "+savedCloud.api_key_env:
  remote?"Añade la clave o define "+savedCloud.api_key_env+" para usar la nube.":"";
}
function cloudUi(state){
 savedCloud=state;
 $("cloud-provider").value=state.provider;
 $("cloud-base").value=state.base_url;
 $("cloud-asr").value=state.asr_model;
 $("cloud-translation").value=state.translation_model;
 $("cloud-base-group").hidden=state.provider!=="openai-compatible"&&!state.base_url;
 $("cloud-key").value="";
 cloudControls();
}
async function refreshCloud(){
 try{cloudUi(await api("cloud-config"));}
 catch(e){$("cloud-status").textContent="Proveedor no disponible. "+e.message;}
}
$("cloud-provider").onchange=()=>{
 const provider=value("cloud-provider");
 $("cloud-base").value=savedCloud.provider===provider?savedCloud.base_url:"";
 $("cloud-base-group").hidden=provider!=="openai-compatible"&&!value("cloud-base");
 $("cloud-key").value="";
 cloudControls();
};
$("cloud-fields").addEventListener("input",cloudControls);
$("cloud").onchange=cloudControls;
$("strict").addEventListener("change",()=>{
 if($("strict").checked)$("cloud").checked=false;
 $("cloud").disabled=sessionBusy||$("strict").checked;
 cloudControls();
});
$("settings-models").onclick=()=>openStage(value("session-mode"),"engine");
async function providerAction(action){
 if(cloudBusy||!savedCloud)return;
 cloudBusy=true;
 cloudControls();
 let message="";
 try{
  if(action==="save"){
   const config=providerForm();
   if(config.provider==="openai-compatible"&&!config.base_url)throw Error("Introduce la URL del proveedor.");
   if(!config.asr_model||!config.translation_model)throw Error("Completa los modelos de transcripción y traducción.");
   const previous=prefs.cloud;
   prefs.cloud=config;
   if(!await savePreferences()){
    if(previous)prefs.cloud=previous;else delete prefs.cloud;
    throw Error("No se pudo guardar el proveedor. Revisa los campos.");
   }
   cloudUi(await api("cloud-config"));
   renderModels();
   message="Proveedor guardado.";
  }else if(action==="cloud-test"){
   $("cloud-status").textContent="Comprobando conexión…";
   await api(action,{cloud:$("cloud").checked,strict:$("strict").checked});
   message="Conexión correcta. El catálogo del proveedor está disponible.";
  }else{
   cloudUi(await api(action,action==="cloud-key"?{key:value("cloud-key").trim()}:{}));
   message=action==="cloud-key"?"Clave guardada.":"Clave eliminada.";
  }
 }catch(e){message=e.message;}
 finally{
  cloudBusy=false;cloudControls();
  if(message)$("cloud-status").textContent=message;
 }
}
$("cloud-save").onclick=()=>providerAction("save");
$("cloud-key-save").onclick=()=>providerAction("cloud-key");
$("cloud-key-remove").onclick=()=>providerAction("cloud-key-remove");
$("cloud-test").onclick=()=>providerAction("cloud-test");
function showSignalingError(message){
 const box=$("signaling-error");
 box.textContent=message||"";
 box.hidden=!message;
}
let passTimer, passBusy=false;
function clearPass(){
 clearTimeout(passTimer);
 $("mobile-secret").textContent="";
 $("mobile-ticket").hidden=true;
}
$("mobile-hide").onclick=clearPass;
document.addEventListener("visibilitychange",()=>{if(document.hidden)clearPass();});
$("mobile-copy").onclick=async()=>{
 try{
  await navigator.clipboard.writeText($("mobile-secret").textContent);
  clearPass();
  $("mobile-feedback").textContent="Pase copiado. Compártelo solo con tu dispositivo.";
 }catch{$("mobile-feedback").textContent="Selecciona el pase y cópialo manualmente.";}
};
// Dispositivos autorizados
let pairUrl="",pairUntil=0,pairBusy=false,pairEnabled=false,pairMic=false,pairVersion="";
const permissions={listener:"Traducir con el perfil y las voces del PC",mic:"Enviar voz al micrófono virtual",captions:"Ver nuevos subtítulos de esta sesión",stop:"Detener esta sesión"};
function hideInvite(){
 pairUrl="";pairUntil=0;
 $("pair-card").hidden=true;
 $("pair-qr").removeAttribute("src");
}
const SIG_SVG={
 phone:'<rect width="14" height="20" x="5" y="2" rx="2"/><path d="M12 18h.01"/>',
 clock:'<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
 mic:'<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/>',
 captions:'<rect width="18" height="14" x="3" y="5" rx="2"/><path d="M7 15h4M15 15h2M7 11h2M13 11h4"/>',
 globe:'<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>',
 stop:'<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>',
 headphones:'<path d="M3 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a9 9 0 0 1 18 0v7a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3"/>',
 refresh:'<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>'};
function remainingText(device){
 if(device.seconds==null)return "Hasta revocar";
 return device.scopes.length?Math.ceil(device.seconds/60)+" min restantes":device.seconds+" s";
}
const SCOPE_ICON={listener:"globe",mic:"mic",captions:"captions",stop:"stop"};
function sigIco(key){
 const s=document.createElement("span");
 s.className="chip-ico";
 s.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+(SIG_SVG[key]||"")+"</svg>";
 return s;
}
function drawDevices({devices,active,invited,canCaption}){
 if(pairUntil&&!invited&&devices.some(d=>!d.scopes.length))hideInvite();
 const version=JSON.stringify([active,canCaption,pairMic,devices.map(d=>[d.id,d.scopes])]);
 for(const entry of devices){
  const remaining=document.getElementById("remaining-"+entry.id);
  if(remaining)remaining.lastChild.textContent=remainingText(entry);
 }
 if(version===pairVersion)return;
 pairVersion=version;
 const list=$("pair-list");
 list.replaceChildren();
 for(const device of devices){
  const card=document.createElement("section"),title=document.createElement("strong");
  const pending=!device.scopes.length;
  card.className=pending?"paired-device":"paired-device linked";
  title.textContent=(pending?"¿Coincide el código? ":"Móvil · ")+device.code;
  const remaining=document.createElement("small");
  remaining.id="remaining-"+device.id;
  remaining.className="dev-time";
  remaining.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+SIG_SVG.clock+'</svg><span></span>';
  remaining.lastChild.textContent=remainingText(device);
  const head=document.createElement("div");
  head.className="device-head";
  head.append(sigIco("phone"),title,remaining);
  card.append(head);
  if(pending&&active&&!canCaption){
   const note=document.createElement("small");
   note.textContent="Los subtítulos están desactivados en esta sesión.";
   card.append(note);
  }
  const scopes=new Set();
  for(const [key,label] of Object.entries(permissions)){
   if(pending&&key==="captions"&&!canCaption)continue;
   if(pending?((key==="mic"&&!pairMic)||(["captions","stop"].includes(key)&&!active)):!device.scopes.includes(key))continue;
   const line=document.createElement("label");
   line.className="check";
   if(pending){
    const box=document.createElement("input");box.type="checkbox";
    box.onchange=()=>box.checked?scopes.add(key):scopes.delete(key);
    line.append(box);
   }
   line.append(sigIco(SCOPE_ICON[key]),label);card.append(line);
  }
  const actions=document.createElement("div");actions.className="server-actions";
  if(pending){
   const approve=document.createElement("button");approve.className="primary";approve.type="button";approve.textContent="Coincide, autorizar";
   approve.onclick=()=>{
    if(!scopes.size){$("pair-feedback").textContent="Selecciona al menos un permiso.";return;}
    const ttl=$("pair-ttl").value;
    pairAction({op:"approve",id:device.id,session:active,scopes:[...scopes],
                ttl:ttl==="0"?null:Number(ttl)});
   };
   actions.append(approve);
  }
  if(!pending&&device.ttl){
   const renew=document.createElement("button");renew.className="secondary btn-ico";renew.type="button";
   renew.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+SIG_SVG.refresh+'</svg>Renovar acceso';
   renew.onclick=()=>pairAction({op:"renew",id:device.id});
   actions.append(renew);
  }
  const remove=document.createElement("button");remove.className="secondary";remove.type="button";
  remove.textContent=pending?"Rechazar":"Revocar acceso";
  remove.onclick=()=>pairAction({op:"revoke",id:device.id});
  actions.append(remove);card.append(actions);list.append(card);
 }
}
let inviteBusy=false;
async function pairAction(body){
 if(!pairEnabled)return;
 const changingInvite=body.op==="invite"||body.op==="cancel";
 if(changingInvite){
  if(inviteBusy)return;
  inviteBusy=true;
  $("pair-create").disabled=$("pair-cancel").disabled=true;
  if(body.op==="invite")hideInvite();
 }
 if(body.op==="sync"&&pairBusy)return;
 if(body.op==="sync")pairBusy=true;
 try{
  const currentUrl=pairUrl;
  const result=await api("pair",body);
  if(!pairEnabled)return;
  if(body.op==="sync"){if(currentUrl===pairUrl)drawDevices(result);return;}
  if(body.op==="invite"&&!document.hidden){
   pairUrl=result.url;pairUntil=Date.now()+90000;
   $("pair-qr").src=result.qr;$("pair-card").hidden=false;
   $("pair-time").textContent="Un solo uso · 90 s";
  }else if(body.op==="cancel"||body.op==="approve")hideInvite();
  $("pair-feedback").textContent=body.op==="approve"?"Móvil autorizado.":body.op==="revoke"?"Acceso retirado.":
   body.op==="renew"?"Acceso renovado.":"";
 }catch(e){$("pair-feedback").textContent=e.message;}
 finally{
  if(body.op==="sync")pairBusy=false;
  if(changingInvite){
   inviteBusy=false;
   $("pair-create").disabled=$("pair-cancel").disabled=false;
  }
 }
}
$("pair-create").onclick=()=>pairAction({op:"invite"});
$("pair-cancel").onclick=()=>pairAction({op:"cancel"});
$("pair-ttl").onchange=()=>{$("pair-ttl-warning").hidden=$("pair-ttl").value!=="0";};
$("pair-copy").onclick=async()=>{
 try{await navigator.clipboard.writeText(pairUrl);$("pair-feedback").textContent="Enlace copiado. Úsalo solo en tu móvil.";}
 catch{$("pair-feedback").textContent="No se pudo copiar. Escanea el código QR.";}
};
document.addEventListener("visibilitychange",()=>{if(document.hidden)hideInvite();});
setInterval(()=>{
 if(!pairEnabled)return;
 if(pairUntil){
  const seconds=Math.ceil((pairUntil-Date.now())/1000);
  if(seconds<=0)hideInvite();
  else $("pair-time").textContent="Un solo uso · "+seconds+" s";
 }
 pairAction({op:"sync"});
},1200);
function renderPasses(sig){
 $("mobile-mic-option").hidden=!info?.live;
 $("mobile-mic").onchange=()=>{$("meeting-cable").hidden=!$("mobile-mic").checked||!["darwin","win32"].includes(info?.platform);};
 $("mobile-mic").onchange();
 $("mobile-access").hidden=!(sig.running&&sig.mobileAccess);
 pairEnabled=!$("mobile-access").hidden;pairMic=!!sig.meetingMic;
 if(!pairEnabled){hideInvite();pairVersion="";$("pair-list").replaceChildren();}
 $("mobile-send").hidden=!sig.meetingMic;
 if($("mobile-access").hidden)clearPass();
 const list=$("mobile-passes");
 list.replaceChildren();
 for(const entry of sig.passes||[]){
  const row=document.createElement("div"),name=document.createElement("span"),button=document.createElement("button");
  const kind=entry.kind==="mic"?"Micrófono":"Escucha";
  row.className="server-actions";
  name.textContent=kind+" · "+entry.id.slice(0,6)+" · Caduca a las "+new Date(entry.expires*1000).toLocaleTimeString();
  button.type="button";button.className="secondary";button.textContent="Revocar";
  button.setAttribute("aria-label","Revocar "+kind+" "+entry.id.slice(0,6));
  button.onclick=()=>changePass(entry.kind,entry.id);
  row.append(sigIco(kind==="mic"?"mic":"headphones"),name,button);list.append(row);
 }
}
async function changePass(kind,id){
 if(passBusy)return;
 const mic=kind==="mic";
 const ok=await askConfirmation({
  title:id?"¿Revocar el pase "+id.slice(0,6)+"?":mic?"¿Permitir el envío de voz al PC?":"¿Permitir la escucha desde el móvil?",
  description:id?"El pase dejará de funcionar y se cerrará su conexión.":mic?"Quien tenga este pase podrá enviar voz traducida al micrófono virtual del PC durante 20 minutos.":"El pase permite traducir audio con los modelos de este equipo durante 20 minutos.",
  accept:id?"Revocar":"Crear pase"
 });
 if(!ok||passBusy)return;
 passBusy=true;clearPass();
 try{
  const result=await api(id?"mobile-revoke":"mobile-pass",id?{id,consent:true}:{kind,consent:true});
  await refreshServer();
  if(!id&&!document.hidden&&!$("mobile-access").hidden){
   $("mobile-secret").textContent=result.pass;
   $("mobile-ticket").hidden=false;
   passTimer=setTimeout(clearPass,60000);
  }
  $("mobile-feedback").textContent=id?"Pase revocado.":"Pase creado.";
 }catch(e){$("mobile-feedback").textContent=e.message;}
 finally{passBusy=false;}
}
$("mobile-listener").onclick=()=>changePass("listener");
$("mobile-send").onclick=()=>changePass("mic");
let startingTimer=0;
function signalingUi(sig){
 renderPasses(sig);
 const starting=!!(sig.running&&!sig.ready);
 $("signaling-tag").textContent=sig.installed?(starting?"Iniciando…":sig.running?"En ejecución":"Detenido"):"No instalado";
 $("signaling-install").hidden=!!sig.installed;
 $("signaling-form").hidden=!sig.installed||!!sig.running;
 $("signaling-running").hidden=!sig.running;
 if(!sig.running)$("room-result").hidden=true;
 // The child process loads local models before the socket exists; keep the
 // UI honest and polling until the probe confirms the server answers.
 const startingNote=$("signaling-starting");
 startingNote.hidden=!starting;
 startingNote.textContent="Cargando los modelos del perfil local en el servidor… Con un perfil de clonación puede tardar un par de minutos. La vinculación, las salas y los pases se habilitarán cuando el servidor responda.";
 for(const id of ["pair-create","room-create","mobile-listener","mobile-send"])$(id).disabled=starting;
 clearTimeout(startingTimer);
 if(starting)startingTimer=setTimeout(refreshServer,1500);
 $("pair-address").hidden=!(sig.running&&sig.origin?.startsWith("https://"));
 $("pair-origin").textContent=sig.origin||"";
 const note=$("signaling-mobile-note");
 note.hidden=!(sig.running&&!sig.mobileAccess&&sig.origin?.startsWith("https://"));
 note.textContent="Este servidor no tiene procesamiento privado: los móviles solo harán llamadas con audio original. Para vincular el móvil, compartir subtítulos y usar el micrófono traducido, detén el servidor y elige un perfil local en Procesamiento privado.";
 $("pair-trust").hidden=!sig.caUrl;
 $("signaling-ca-status").textContent="";
 const caQr=$("signaling-ca-qr-img");caQr.hidden=true;caQr.removeAttribute("src");
 $("signaling-url").textContent=sig.running?(sig.url||""):"";
 if(sig.running&&!$("signaling-bind").value.trim()&&sig.lanIp)$("signaling-bind").value=sig.lanIp;
 showSignalingError(sig.error||"");
}
async function signalingAction(action,body){
 showSignalingError("");
 $("signaling-start").disabled=true;
 try{signalingUi(await api(action,body));}
 catch(e){showSignalingError(e.message);}
 finally{$("signaling-start").disabled=false;}
}
$("pair-origin-copy").onclick=async()=>{
 try{await navigator.clipboard.writeText($("pair-origin").textContent);$("pair-address-status").textContent="Dirección copiada.";}
 catch{$("pair-address-status").textContent="Selecciona la dirección para copiarla.";}
};
function populateSignalingProfiles(){
 const select=$("signaling-inference");
 const previous=select.value;
 select.replaceChildren(new Option("Solo audio original (sin traducción)",""));
 // mobile_configs lists only the profiles the private engine can actually
 // load; older Studio processes fall back to the unfiltered list.
 const ready=info?(info.mobile_configs||info.configs.filter(id=>!info.cloud_configs?.includes(id))):[];
 for(const id of ready)select.append(new Option(profileName(id),id));
 if(previous&&[...select.options].some(option=>option.value===previous))select.value=previous;
 const extra=$("pair-extra");
 select.onchange=()=>{
  const current=extra.value;
  extra.replaceChildren(new Option("Solo el perfil principal",""));
  for(const opt of select.options)if(opt.value&&opt.value!==select.value)extra.add(new Option(opt.text,opt.value));
  if([...extra.options].some(o=>o.value===current))extra.value=current;
  extra.disabled=!select.value;
 };
 select.onchange();
}
async function refreshServer(){
 try{
  const server=await api("server");
  $("server-url").textContent=server.origin;
  $("server-started").textContent=new Date(server.started).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
  $("server-summary").textContent="Studio activo. Escucha solo en este equipo (127.0.0.1).";
  populateSignalingProfiles();
  signalingUi(server.signaling||{});
 }catch(e){
  $("server-summary").textContent="Este proceso de Studio no expone el estado del servidor. Ciérralo y reinícialo desde el terminal.";
 }
}
$("server-copy").onclick=async()=>{
 const status=$("server-copy-status");
 try{
  await navigator.clipboard.writeText(location.origin+"/#"+token);
  status.textContent="Enlace copiado. Incluye el token local: úsalo solo en este equipo.";
 }catch(e){status.textContent="No se pudo acceder al portapapeles.";}
};
$("signaling-expose").onchange=()=>{$("signaling-tls").hidden=!$("signaling-expose").checked;};
$("signaling-start").onclick=()=>{
 const expose=$("signaling-expose").checked;
 const body={meetingOutput:$("meeting-output").value,meetingLabel:$("meeting-output").selectedOptions[0]?.text,discover:$("pair-discover").checked,meetingMic:$("mobile-mic").checked,port:Number(value("signaling-port")),inference:value("signaling-inference")||undefined};
 if(expose){
  body.expose=true;body.extraProfile=value("pair-extra");body.bind=value("signaling-bind").trim();
  if(!body.bind){showSignalingError("Completa la dirección IPv4 del equipo.");return;}
 }
 signalingAction("signaling-start",body);
};
$("signaling-stop").onclick=()=>{clearPass();$("mobile-mic").checked=false;signalingAction("signaling-stop",{});};
$("signaling-install-run").onclick=async()=>{
 const status=$("signaling-install-status");
 status.textContent="Instalando…";
 $("signaling-install-run").disabled=true;
 try{await api("signaling-install",{consent:true});status.textContent="";await refreshServer();}
 catch(e){status.textContent="No se pudo instalar: "+e.message;}
 finally{$("signaling-install-run").disabled=false;}
};
$("room-create").onclick=async()=>{
 try{
  const room=await api("signaling-room",{});
  $("room-id").textContent=room.room;
  $("room-caller").textContent=room.caller;
  $("room-callee").textContent=room.callee;
  $("room-result").hidden=false;
 }catch(e){showSignalingError(e.message);}
};
document.querySelectorAll("[data-copy]").forEach(button=>button.onclick=async()=>{
 try{await navigator.clipboard.writeText($(button.dataset.copy).textContent);}catch(e){}
});
$("history-enroll").onclick=async()=>{
 const status=$("history-enroll-status");
 const profile=value("history-profile").trim();
 if(!/^[A-Za-z0-9_-]{1,128}$/.test(profile)){status.textContent="Indica un nombre de perfil válido (letras, números, - o _).";return;}
 status.textContent="Creando…";
 try{
  await api("history-enroll",{profile});
  status.textContent="Perfil creado. La clave vive en el almacén seguro del sistema.";
 }catch(e){status.textContent="No se pudo crear: "+e.message;}
};
// Historial de reuniones: listado de metadatos, transcripciones solo en memoria.
let historySession=null;
$("history-prepare").onclick=()=>{
 document.querySelector('[data-tab="live"]').click();
 $("record").scrollIntoView({block:"center"});
 $("record").focus();
};
function historyStatus(message){const status=$("history-status");status.textContent=message||"";status.hidden=!message;}
function historyProfile(){const profile=value("history-profile-input").trim();if(!/^[A-Za-z0-9_-]{1,128}$/.test(profile)){historyStatus("Indica un nombre de perfil válido (letras, números, - o _).");return null;}return profile;}
function fmtWhen(iso){const date=new Date(iso);return isNaN(date)?"—":date.toLocaleString();}
function historyRow(title,detail,buttons,quoted=false){
 const row=document.createElement("div");row.className="history-row";
 const info=document.createElement("div");
 const heading=document.createElement("strong");heading.textContent=title;
 const text=document.createElement("span");if(quoted)text.dataset.noI18n="";text.textContent=detail;
 info.append(heading,text);
 const actions=document.createElement("div");actions.className="history-row-actions";
 for(const button of buttons)actions.append(button);
 row.append(info,actions);
 return row;
}
function historyButton(icon,className,tooltip,key,id){
 const button=document.createElement("button");
 button.className=className+" icon-btn";button.type="button";
 button.title=tooltip;button.setAttribute("aria-label",tooltip);
 button.innerHTML=actionIcon(icon);button.dataset[key]=id;
 return button;
}
function renderHistorySessions(sessions){
 const box=$("history-sessions");box.textContent="";
 for(const session of sessions){
  box.append(historyRow(`Reunión #${session.id} · ${session.source}→${session.target} · ${session.segments} frases`,
   `${fmtWhen(session.created)} · caduca ${fmtWhen(session.expires)}`,
   [historyButton("history-view","secondary","Ver reunión #"+session.id,"historyView",session.id),
    historyButton("remove","danger","Eliminar reunión #"+session.id,"historyDelete",session.id)]));
 }
 box.hidden=!sessions.length;
}
async function refreshHistory(){
 const profile=historyProfile();if(profile===null)return;
 historyStatus("");
 try{
  const data=await api("history-list",{profile});
  renderHistorySessions(data.sessions);
  $("history-findings").hidden=true;$("history-findings").textContent="";
  $("history-search").disabled=!data.sessions.length;
   if(!data.sessions.length)historyStatus("Aún no hay reuniones guardadas. Sigue los pasos de arriba; la reunión aparecerá al detener una sesión con guardado autorizado.");
 }catch(e){historyStatus("No se pudo abrir el historial: "+e.message);}
}
async function openHistorySession(id){
 const profile=historyProfile();if(profile===null)return;
 try{
  const data=await api("history-get",{profile,session:id});
  const session=data.session;historySession=session;
  $("history-reader").hidden=false;
  $("history-reader-id").textContent="#"+session.id;
  $("history-reader-meta").textContent=`${fmtWhen(session.created)} · ${session.source}→${session.target} · ${session.segments.length} frases · caduca ${fmtWhen(session.expires)}`;
  const box=$("history-transcript");box.textContent="";
  for(const segment of session.segments){
   const row=document.createElement("div");row.className="utterance";
   const title=document.createElement("strong");title.textContent=segment.channel===0?"TÚ":"INTERLOCUTOR";
   const time=document.createElement("time");
   if(segment.time){const date=new Date(segment.time);if(!isNaN(date))time.textContent=date.toLocaleTimeString();}
   const original=document.createElement("p");original.textContent=segment.original;
   row.append(title,time,original);
   if(segment.translated&&segment.translated!==segment.original){const translation=document.createElement("small");translation.textContent=segment.translated;row.append(translation);}
   box.append(row);
  }
  $("history-download-status").textContent="";
  $("history-reader").scrollIntoView({behavior:"smooth",block:"start"});
 }catch(e){historyStatus("No se pudo abrir la reunión: "+e.message);}
}
for(const container of [$("history-sessions"),$("history-findings")])container.addEventListener("click",async ev=>{
 const view=ev.target.closest("[data-history-view]");
 if(view){await openHistorySession(Number(view.dataset.historyView));return;}
 const remove=ev.target.closest("[data-history-delete]");
 if(!remove)return;
 const id=Number(remove.dataset.historyDelete);
 if(!await askConfirmation({title:"Eliminar reunión",description:"Se borrará la reunión cifrada de este historial. Las grabaciones originales de tu aplicación de reuniones quedan fuera de VoxBridge y no se tocan.",summary:[["Reunión","#"+id]],privacyTitle:"Acción local e irreversible",privacyText:"El borrado ocurre en tu equipo y VoxBridge no puede deshacerlo.",accept:"Eliminar"}))return;
 const profile=historyProfile();if(profile===null)return;
 try{
  await api("history-delete",{profile,session:id});
  await refreshHistory();
 }catch(e){historyStatus("No se pudo eliminar: "+e.message);}
});
$("history-open").onclick=refreshHistory;
$("history-close").onclick=()=>{historySession=null;$("history-reader").hidden=true;$("history-transcript").textContent="";$("history-download-status").textContent="";};
$("history-search").onclick=async()=>{
 const profile=historyProfile();if(profile===null)return;
 const term=value("history-term").trim();
 if(!term){historyStatus("Escribe un término de búsqueda (1-120 caracteres).");return;}
 historyStatus("");
 try{
  const data=await api("history-search",{profile,term});
  const box=$("history-findings");box.textContent="";
  if(!data.meetings.length){box.hidden=true;historyStatus(`Sin resultados para «${term}».`);return;}
  historyStatus(`Resultados de «${term}» en el historial:`);
  for(const meeting of data.meetings)for(const match of meeting.matches){
   box.append(historyRow(`Reunión #${meeting.session} · frase ${match.segment+1} · ${match.language}`,match.excerpt,
    [historyButton("history-view","secondary","Abrir reunión #"+meeting.session,"historyView",meeting.session)],true));
  }
  box.hidden=false;
 }catch(e){historyStatus("La búsqueda falló: "+e.message);}
};
$("history-download").onclick=async()=>{
 if(!historySession)return;
 const profile=historyProfile();if(profile===null)return;
 const format=value("history-format");
 const filename=`voxbridge-reunion-${historySession.id}.${format}`;
 if(!await askConfirmation({title:"Exportar transcripción",description:"Se descargará una copia de esta reunión del historial cifrado.",summary:[["Formato",format.toUpperCase()],["Archivo",filename]],privacyTitle:"Archivo local",privacyText:"La copia permanecerá en tu equipo hasta que decidas eliminarla o compartirla.",accept:"Descargar"}))return;
 try{
  const data=await api("history-export",{profile,session:historySession.id,format,mono:$("history-mono").checked});
  const url=URL.createObjectURL(new Blob([data.content],{type:"text/plain;charset=utf-8"}));
  const link=document.createElement("a");link.href=url;link.download=data.filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  $("history-download-status").textContent="Descarga lista.";
 }catch(e){$("history-download-status").textContent="No se pudo exportar: "+e.message;}
};
$("models-reveal").onclick=async()=>{
 const status=$("models-reveal-status");
 status.textContent="Abriendo…";
 try{
  await api("reveal-models",{});
  status.textContent="Carpeta abierta en el explorador de archivos.";
 }catch(e){status.textContent="No se pudo abrir: "+e.message;}
};
$("signaling-ca-copy").onclick=async()=>{
 const status=$("signaling-ca-status");
 try{
  const ca=await api("signaling-ca");
  try{
   await navigator.clipboard.writeText(ca.pem);
   status.textContent="Certificado copiado. Pásatelo al teléfono y guárdalo como archivo .crt.";
  }catch(e){status.textContent="No se pudo copiar el certificado.";}
 }catch(e){status.textContent="Inicia el servidor primero: el certificado local se crea al iniciarlo.";}
};
$("signaling-ca-qr").onclick=async()=>{
 const status=$("signaling-ca-status");
 const img=$("signaling-ca-qr-img");
 try{
  const ca=await api("signaling-ca-qr");
  img.src=ca.qr;
  img.hidden=false;
  status.textContent="Código listo: escanéalo con el teléfono para capturar el certificado público y guárdalo como archivo .crt.";
 }catch(e){img.hidden=true;status.textContent=e.message||"No se pudo generar el código QR.";}
};
const profileNames={
 "whisper-tiny.example":"Whisper Tiny","whisper-small.example":"Whisper Small","parakeet.example":"Parakeet v3","parakeet-ultra.example":"Parakeet Ultra",
 "installed.example":"Paquete instalado","cloud.example":"Servicio externo","hex.example":"Hex",
 "voice-vault.example":"Muestra cifrada","voice-clone.example":"Muestra local",
 "local.example":"Perfil local","flite-en":"Inglés integrado"
};
function profileName(id){return Object.hasOwn(profileNames,id)?profileNames[id]:id.replace(/^server-/,"");}
function openStage(use,next){
 $("model-use").value=use;
 stage=next;
 renderModels();
 document.querySelector('[data-tab="models"]').click();
 document.querySelector('[data-stage="'+next+'"]').focus();
}
$("file-return").onclick=()=>{
 document.querySelector('[data-tab="files"]').click();
 $("file-target").focus();
};
$("hex-models").onclick=()=>openStage(value("hex-use"),"engine");
function missingFor(model,part){
 if(!model)return ["perfil no disponible"];
 if(model.s2st)return part==="engine"?model.missing:[];
 const asr=x=>x==="Whisper"||x==="Parakeet"||x.startsWith("Un reconocedor por idioma");
 return model.missing.filter(x=>x==="manifiesto"||(part==="engine"?asr(x):
  part==="translation"?["en-es","es-en"].includes(x):
  !asr(x)&&!["en-es","es-en"].includes(x)));
}
function recogniserMissing(chain){
 // With a pick, each language needs its own recogniser, not the engine profile's.
 const find=id=>info.models.find(m=>m.id===id);
 const engine=find(chain.config),picks={es:find(chain.asrEs),en:find(chain.asrEn)};
 if(!picks.es&&!picks.en)return missingFor(engine,"engine");
 const missing=engine.missing.filter(x=>x==="manifiesto");
 for(const [language,pick] of Object.entries(picks)){
  const needs=(pick||engine).asr?.[language];
  if(needs?.missing)missing.push(needs.missing);
  if(pick&&needs?.manifest)missing.push("manifiesto");
 }
 return [...new Set(missing)];
}
function stageNeeded(use,part){
 if(use==="file")return true;
 const modes=use==="call"?[value("inMode"),value("outMode")]:[value("inMode")];
 if(part==="voice")return modes.some(m=>["translate","normalize"].includes(m));
 const speech=modes.some(m=>!["original","mute"].includes(m));
 return speech&&(part==="engine"||value("mine")!==value("theirs"));
}
function voiceReady(use){
 const model=info.models.find(m=>m.id===stagesFor(use).voice);
 if(!stageNeeded(use,"voice")||model?.voice!=="neutts"&&model?.voice!=="xtts"||!missingFor(model,"voice").length)return true;

 $(use==="file"?"file-check":"live-check").querySelector("button")?.focus();
 return false;
}
function checkProfile(id,use){
 const box=$(id),chain=stagesFor(use);
 const issues=[],parts=[["voice",chain.voice],["engine",chain.config],["translation",chain.translation]];
 let next;
 for(const [part,key] of parts){
  if(id==="live-check"&&!stageNeeded(use,part))continue;
  if(part!=="engine"&&wholeFlow(chain))continue;
  const model=info.models.find(m=>m.id===key);
  const missing=part==="engine"&&!wholeFlow(chain)&&!model?.remoteAsr?recogniserMissing(chain):missingFor(model,part);
  if(!missing.length)continue;
  const clone=part==="voice"&&(model?.voice==="neutts"||model?.voice==="xtts");
  next??=clone&&model.missing_packages?.length?"clone":part;
  issues.push((clone?"NeuTTS":part==="voice"?"Voz":part==="engine"?"Transcripción":"Traducción")+" · "+
   missing.map(item=>item==="NeuTTS"?"modelo":item).join(", "));
 }
 box.hidden=!issues.length;
 box.replaceChildren();
 if(box.hidden)return;
 const text=document.createElement("span");
 text.textContent="Falta completar · "+issues.join(" / ");
 if(issues[0].startsWith("NeuTTS"))text.textContent+=". Completa Clonación o elige otra voz.";
 const action=document.createElement("button");
 action.className="secondary";
 action.textContent=next==="clone"?"Reparar NeuTTS":"Revisar "+({voice:"síntesis",engine:"transcripción",translation:"traducción"})[next];
 action.onclick=()=>openStage(use,next);
 box.append(text,action);
}
function refreshChecks(){
 if(!info)return;
 refreshFile();refreshHex();
 $("settings-use").textContent=listening()?"Contenido multimedia":"Llamadas";
 const chain=stagesFor(value("session-mode"));
 $("current-profile").replaceChildren(...engineRows(chain).map(([label,name,remote])=>{
  const row=document.createElement("div"),title=document.createElement("dt"),model=document.createElement("dd"),location=document.createElement("dd");
  title.textContent=label;model.textContent=name;location.textContent=remote?"Nube":"Local";
  location.classList.toggle("remote",!!remote);
  row.append(title,model,location);return row;
 }));
 cloudControls();
 checkProfile("live-check",value("session-mode"));
 checkProfile("file-check","file");
 checkProfile("profile-check",value("model-use"));
}
function checkPractice(){
 const choice=info.practiceVoices.find(v=>v.id===value("practice-config"));
 $("voice-help").textContent=!choice?"No hay voces locales para este idioma.":choice.missing.length?
  "Falta completar · "+choice.missing.join(", "):"";
 $("practice-run").disabled=!choice||!!choice.missing.length||speaking;
}
let speaking=false;
function refreshPractice(){
 const select=$("practice-config"),previous=select.value;
 const voices=info.practiceVoices.filter(v=>v.languages.includes(value("practice-language")));
 select.replaceChildren(...voices.map(v=>{
  const option=new Option(v.provider.toUpperCase()+" · "+profileName(v.id)+(v.missing.length?" (incompleto)":""),v.id);
  option.title=v.id;
  return option;
 }));
 select.disabled=!voices.length;
 const preferred=[previous,"flite-en","installed.example"].find(id=>voices.some(v=>v.id===id&&!v.missing.length));
 if(voices.length)select.value=preferred||voices.find(v=>!v.missing.length)?.id||voices[0].id;
 const ph=info.phoneme;
 if(ph&&ph.complete&&!$("phone-model").value.trim())$("phone-model").value=ph.path||"";
 checkPractice();
}
$("practice-language").onchange=refreshPractice;
$("practice-config").onchange=checkPractice;
function renderPlatform(platform,backend){
 const key=platform.startsWith("linux")?"linux":platform;
 const name=({linux:"Linux",win32:"Windows",darwin:"macOS"})[key]||platform;
 const audio=({"pipewire-pulse":"PipeWire · PulseAudio",coreaudio:"Core Audio",wasapi:"WASAPI"})[backend]||backend||"Audio local";
 const badge=$("platform"),icon=$("os-"+key);
 badge.title=name+" · "+audio;
 badge.setAttribute("role","img");
 badge.setAttribute("aria-label",badge.title);
 if(icon?.content)badge.replaceChildren(icon.content.cloneNode(true),document.createTextNode(audio));
 else badge.textContent=badge.title;
}
function initializeProfiles(){
 const fallback=value("config");
 prefs={call:fallback,listen:fallback,file:fallback,theme:"dark",...info.preferences};
 syncTheme();applyTheme();syncLanguage();syncProfile();renderBundle();trackJob();
}
(async()=>{try{info=requireInfoFields(await api("info"));if(info.version){$("app-version").textContent="v"+info.version.replace(/-(\d+)-g[0-9a-f]+$/,"+$1");$("app-version").title=info.version;$("app-version").hidden=false;}renderPlatform(info.platform,info.backend);$("windows").hidden=!["win32","darwin"].includes(info.platform);if(info.platform==="darwin"){document.querySelector('label[for="call-speaker"]').textContent="Entrada virtual de llamada (macOS)";document.querySelector('label[for="send"]').textContent="Salida virtual al interlocutor (macOS)";}populateProfiles();refreshPractice();if(info.configs.includes("installed.example"))$("config").value="installed.example";$("strict").disabled=!info.platform.startsWith("linux");$("session-mode").options[1].disabled=!info.platform.startsWith("linux");initializeProfiles();modeUI();refreshCloud();refreshServer();await poll();setInterval(poll,700);if(info.live)await refreshDevices();}catch(e){showError(e.stale?e.message:"Inicia VoxBridge Studio desde el terminal para conectar el motor: "+e.message);}})();
