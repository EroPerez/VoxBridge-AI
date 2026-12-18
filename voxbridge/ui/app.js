"use strict";
const $ = id => document.getElementById(id);
const token = location.hash.slice(1) || sessionStorage.getItem("voxbridge-token") || "";
if (location.hash) { sessionStorage.setItem("voxbridge-token", token); history.replaceState(null, "", "/"); }
const names = {live:["Conversación en vivo","Habla con naturalidad, sin barreras de idioma."],practice:["Practicar pronunciación","Escucha una voz local y practica tus frases."],files:["Archivos de audio","Traduce y sintetiza audio desde tu equipo."],hex:["Integración Hex","Conecta tu motor de reconocimiento local."],settings:["Configuración","Controla los modelos y la privacidad."]};
let info = null, lastEvents = [], lastState = null, polling = false;
function showError(message) { $("error").textContent=message; $("error").hidden=!message; }
async function api(path, body) {
 const opts = {headers:{"X-VoxBridge-Token":token}};
 if(body!==undefined){opts.method="POST";opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body);}
 const response=await fetch("/api/"+path,opts);const result=await response.json();
 if(!response.ok)throw Error(result.error||"Error de conexión");return result;
}
document.querySelectorAll(".nav").forEach(button=>button.addEventListener("click",()=>{
 document.querySelectorAll(".nav").forEach(b=>b.classList.toggle("active",b===button));
 document.querySelectorAll(".page").forEach(p=>p.hidden=p.id!==button.dataset.tab);
 const [title,description]=names[button.dataset.tab];$("page-title").textContent=title;$("page-description").textContent=description;
}));
function value(id){return $(id).value;}
function settings(){return {config:value("config"),mine:value("mine"),theirs:value("theirs"),cloud:$("cloud").checked,strict:$("strict").checked};}
function confirmCloud(data){return !info?.cloud_configs.includes(data.config) || (data.cloud && confirm("¿Autorizas el procesamiento de voz o texto en el servicio externo configurado?"));}
async function act(action, data={}){try{showError("");render(await api(action,data));if(["start","file","hex"].includes(action))document.querySelector(".diagnostics").open=true;}catch(e){showError(e.message);}}
function rawRoute(){return ["original","captions"].some(mode=>[value("outMode"),value("inMode")].includes(mode));}
function routeConsent(){ $("route-consent").hidden=!rawRoute()||$("original").checked; }
$("outMode").onchange=$("inMode").onchange=$("original").onchange=routeConsent;
function routeOptions(){
 const same=value("mine")===value("theirs");
 for(const id of ["outMode","inMode"]){const select=$(id);for(const option of select.options){option.disabled=(same&&option.value==="translate")||(!same&&option.value==="normalize");}if(select.selectedOptions[0].disabled)select.value=same?"normalize":"translate";}
 routeConsent();
}
$("mine").onchange=$("theirs").onchange=routeOptions;
$("swap").onclick=()=>{const mine=value("mine");$("mine").value=value("theirs");$("theirs").value=mine;routeOptions();};
$("refresh").onclick=async()=>{try{showError("");const devices=await api("devices");for(const group of ["sources","sinks"]){$(group).replaceChildren(...devices[group].map(d=>{const option=document.createElement("option");option.value=d.id;option.label=d.name;return option;}));}if(!$("mic").value&&devices.sources.length===1)$("mic").value=devices.sources[0].id;if(!$("headphones").value&&devices.sinks.length===1)$("headphones").value=devices.sinks[0].id;}catch(e){showError(e.message);}};
$("start").onclick=()=>{const data={...settings(),mic:value("mic"),headphones:value("headphones"),"call-speaker":value("call-speaker"),send:value("send"),echoDelay:$("echo-enabled").checked?Number(value("echo-delay")):null,outMode:value("outMode"),inMode:value("inMode"),original:$("original").checked,captions:$("captions").checked};if(rawRoute()&&!data.original){routeConsent();$("original").focus();showError("Autoriza el audio original o selecciona «Traducir y sintetizar» en las dos rutas.");return;}if(!data.mic.trim()||!data.headphones.trim()){showError("Selecciona el micrófono y los auriculares antes de iniciar.");return;}if(!confirmCloud(data))return;if(!confirm("¿Autorizas capturar los dispositivos seleccionados y has informado a los demás participantes del procesamiento de voz?"))return;data.consent=true;act("start",data);};
$("stop").onclick=$("global-stop").onclick=()=>act("stop");$("clear").onclick=()=>act("clear");
$("file-run").onclick=()=>{const data={...settings(),input:value("file-input"),output:value("file-output")};if(confirmCloud(data))act("file",data);};
$("hex-run").onclick=()=>act("hex",{input:value("hex-input"),strict:$("strict").checked});
$("phone-run").onclick=async()=>{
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
 const button=$("practice-run");button.disabled=true;showError("");
 try{
  const response=await fetch("/api/speak",{method:"POST",headers:{"X-VoxBridge-Token":token,"Content-Type":"application/json"},body:JSON.stringify({config:value("practice-config"),language:value("practice-language"),text:value("practice-text"),strict:$("strict").checked})});
  if(!response.ok)throw Error((await response.json()).error);
  if(speechUrl)URL.revokeObjectURL(speechUrl);
  speechUrl=URL.createObjectURL(await response.blob());$("practice-audio").src=speechUrl;$("practice-audio").hidden=false;
 }catch(e){showError(e.message);}finally{button.disabled=false;}
};
$("export").onclick=()=>{const captions=lastEvents.filter(e=>e.kind==="caption");if(!captions.length)return;if(!confirm("¿Guardar una copia local de la transcripción visible?"))return;const text=captions.map(e=>`[${e.time}] ${e.channel===0?"Tú":"Interlocutor"}: ${e.original}\n${e.translated}`).join("\n\n");const url=URL.createObjectURL(new Blob([text],{type:"text/plain;charset=utf-8"}));const link=document.createElement("a");link.href=url;link.download="voxbridge-transcripcion.txt";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
function render(state){
 const states={idle:"Sin sesión",starting:"Iniciando motores",active:"Sesión activa",working:"Procesando archivo",stopping:"Deteniendo",error:"Error · captura apagada"};
 $("status-text").textContent=states[state.status]||state.status;$("status-dot").className=state.status==="active"?"online":state.status==="error"?"failed":state.status==="idle"?"":"busy";
 const elapsed=state.elapsed;$("elapsed").textContent=String(Math.floor(elapsed/60)).padStart(2,"0")+":"+String(elapsed%60).padStart(2,"0");
 const busy=["starting","active","working","stopping"].includes(state.status);
 for(const id of ["start","file-run","hex-run","refresh","mine","theirs","swap","outMode","inMode","mic","headphones","echo-enabled","echo-delay","call-speaker","send","original","captions","config","cloud","strict"])$(id).disabled=busy||(id==="start"&&info&&!info.live)||(id==="strict"&&info&&!info.platform.startsWith("linux"));
 $("stop").disabled=!busy||state.status==="stopping";$("global-stop").hidden=!busy;$("global-stop").disabled=state.status==="stopping";
 const active=state.status==="active";
 $("call-routes").hidden=!active||!state.call_routes;
 $("call-route-mic").textContent=state.call_routes?.microphone||"";
 $("call-route-speaker").textContent=state.call_routes?.speaker||"";
 $("live-levels").hidden=!active;
 for(const [index,id] of ["mic-level","remote-level"].entries()){
  const peak=state.levels?.[index]??0;$(id).value=peak;$(id+"-text").textContent=peak>0?"Señal · "+Math.round(100*peak/32768)+" %":"Sin señal";
 }
 const fingerprint=state.status+":"+state.events.map(e=>e.id).join(",");
 if(lastState===fingerprint)return;lastState=fingerprint;lastEvents=state.events;
 const captions=state.events.filter(e=>e.kind==="caption");$("export").disabled=!captions.length;
 if(captions.length){$("transcript").replaceChildren(...captions.map(e=>{const row=document.createElement("div");row.className="utterance";const title=document.createElement("strong");title.textContent=e.channel===0?"TÚ":"INTERLOCUTOR";const time=document.createElement("time");time.textContent=new Date(e.time).toLocaleTimeString();const original=document.createElement("p");original.textContent=e.original;const translated=document.createElement("small");translated.textContent=e.original===e.translated? "":e.translated;row.append(title,time,original,translated);return row;}));$("transcript").scrollTop=$("transcript").scrollHeight;}
 else {const empty=document.createElement("div");empty.className="empty";const icon=document.createElement("div");icon.className="empty-icon";icon.textContent="≋";const title=document.createElement("strong");title.textContent=state.status==="starting"?"Cargando modelos locales…":active?"Esperando voz":state.status==="error"?"No se pudo mantener la sesión":"La conversación aparecerá aquí";const p=document.createElement("p");p.textContent=state.status==="starting"?"El primer inicio puede tardar unos segundos.":active?($("captions").checked?"Habla y haz una pausa breve. Para oír la traducción en la llamada, conecta los dispositivos virtuales.":"Los subtítulos están desactivados en esta sesión."):state.status==="error"?"Consulta Actividad y diagnóstico para corregir el problema.":"Inicia una sesión para ver los subtítulos bilingües.";empty.append(icon,title,p);$("transcript").replaceChildren(empty);}
 const metrics=state.events.filter(e=>e.kind==="metrics");
 const latest=metrics.at(-1);$("metric-summary").textContent=latest?("Última frase · "+(latest.latency_ms??0)+" ms desde fin de segmento · ASR "+(latest.asr_ms??0)+" ms · Traducción "+(latest.translation_ms??0)+" ms · TTS "+(latest.tts_ms??0)+" ms"):"Sin mediciones de inferencia.";
 $("logs").textContent=state.events.filter(e=>e.kind==="log").map(e=>e.text).join("\n")||"Sin actividad.";
}
async function poll(){if(polling)return;polling=true;try{render(await api("status"));}catch(e){showError("Conexión local no disponible: "+e.message);}finally{polling=false;}}
(async()=>{try{info=await api("info");$("platform").textContent=info.platform;$("windows").hidden=!["win32","darwin"].includes(info.platform);if(info.platform==="darwin"){$("call-speaker").setAttribute("list","sources");document.querySelector('label[for="call-speaker"]').textContent="Entrada virtual de llamada (macOS)";document.querySelector('label[for="send"]').textContent="Salida virtual al interlocutor (macOS)";}$("config").replaceChildren(...info.configs.map(x=>{const o=document.createElement("option");o.value=x;o.textContent=x;return o;}));$("practice-config").replaceChildren(...info.configs.filter(x=>!info.cloud_configs.includes(x)).map(x=>{const o=document.createElement("option");o.value=x;o.textContent=x;return o;}));if(info.platform.startsWith("linux")&&info.configs.includes("flite-en"))$("practice-config").value="flite-en";else if(info.configs.includes("installed.example"))$("practice-config").value="installed.example";if(info.configs.includes("installed.example"))$("config").value="installed.example";$("strict").disabled=!info.platform.startsWith("linux");await poll();setInterval(poll,700);}catch(e){showError("Inicia VoxBridge Studio desde el terminal para conectar el motor: "+e.message);}})();
