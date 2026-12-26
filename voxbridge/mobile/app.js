import {route, requiresInference, originalAudio, toBase64, decodePCM} from "./audio.js";
const $=id=>document.getElementById(id);
let call=null;
const value=id=>$(id).value;
function status(text){
  const element=$("status");element.textContent=text;
  element.dataset.state=text==="En llamada"?"active":text==="Sin conexión"?"idle":"waiting";
}
const languages={es:"Español",en:"English"};
const modes={original:"Original",translate:"Traducción",normalize:"Pronunciación",captions:"Transcripción",mute:"Silencio"};
function showSession(visible){
  $("setup").hidden=visible;$("hero").hidden=visible;$("session").hidden=!visible;
  $("mobile-app").dataset.view=visible?"call":"setup";
  if(!visible){$("engine-status").hidden=true;drawWave();}
}
function setMuted(muted){const button=$("mute");$("mute-label").textContent=muted?"Tu micrófono está silenciado · sigues escuchando":"Tu micrófono está activo";button.setAttribute("aria-pressed",String(muted));const label=muted?"Activar mi micrófono":"Silenciar mi micrófono";button.setAttribute("aria-label",label);button.title=label;}
function syncFlags(){
  for(const key of ["mine","theirs"])$(key+"-flag").dataset.language=value(key);
}
function syncModes(){for(const key of ["out","in"]){const select=$(key);$(key+"-value").textContent=select.selectedOptions[0].textContent;}}
function revealToken(show){
  $("token").type=show?"text":"password";
  $("reveal-token").setAttribute("aria-pressed",String(show));
  $("reveal-token").setAttribute("aria-label",show?"Ocultar clave privada":"Mostrar clave privada");
}
function drawWave(){
  const canvas=$("wave-art"),width=canvas.clientWidth,height=canvas.clientHeight;
  if(!width||!height)return;
  const scale=Math.min(window.devicePixelRatio||1,3);
  canvas.width=Math.round(width*scale);canvas.height=Math.round(height*scale);
  const ctx=canvas.getContext("2d");if(!ctx)return;
  ctx.scale(scale,scale);
  const gradient=ctx.createLinearGradient(0,0,width,0);
  gradient.addColorStop(0,"#0075ff15");gradient.addColorStop(.21,"#007bffa0");
  gradient.addColorStop(.48,"#0dacffdd");gradient.addColorStop(.76,"#18b8ffbd");
  gradient.addColorStop(1,"#008aff15");
  for(let n=0;n<28;n++){
    const t=n/27;ctx.beginPath();
    for(let x=0;x<=width;x+=2){
      const u=x/width;
      const center=height*(.48+.21*Math.sin(u*Math.PI*3.1+1.9));
      const envelope=Math.sin(Math.PI*u)*(.32+.68*Math.sin(Math.PI*u*.68));
      const y=center+height*(t-.5)*.8*envelope*Math.sin(u*Math.PI*2.6+.2);
      if(x===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);
    }
    ctx.lineWidth=.85;ctx.strokeStyle=gradient;ctx.stroke();
  }
}


function error(text){$("error").textContent=text;$("error").hidden=!text;}
function appendCaption(channel, original, translated){
  if(!original)return;
  $("empty")?.remove();
  const row=document.createElement("article");row.className="utterance";row.dataset.channel=channel;
  const label=document.createElement("strong");
  const icon=document.createElement("span");icon.className="symbol "+(channel==="out"?"mic":"person");icon.setAttribute("aria-hidden","true");label.append(icon, (channel==="out"?"TÚ":"INTERLOCUTOR")+" · "+(channel==="out"?call?.out.source:call?.in.source)?.toUpperCase());
  const text=document.createElement("p");text.textContent=original;
  const target=document.createElement("span");target.className="translation";target.textContent=translated===original?"":translated;
  row.append(label,text,target);$("captions").append(row);
  while($("captions").children.length>100)$("captions").firstElementChild.remove();
  $("captions").scrollTop=$("captions").scrollHeight;
}
class Playback {
  constructor(ctx,destination){this.ctx=ctx;this.destination=destination;this.next=0;this.nodes=new Set();}
  play(encoded){
    const pcm=decodePCM(encoded);if(!pcm.length)return;
    const when=Math.max(this.ctx.currentTime+0.02,this.next);
    if(when-this.ctx.currentTime>4)throw Error("La reproducción tiene demasiado retraso");
    const buffer=this.ctx.createBuffer(1,pcm.length,16000);buffer.copyToChannel(pcm,0);
    const node=this.ctx.createBufferSource();node.buffer=buffer;node.connect(this.destination);
    this.nodes.add(node);node.onended=()=>{this.nodes.delete(node);node.disconnect();};
    node.start(when);this.next=when+buffer.duration;
  }
  clear(){for(const n of this.nodes){try{n.stop();}catch{}n.disconnect();}this.nodes.clear();this.next=0;}
}
class Call {
  constructor(options){Object.assign(this,options);this.closed=false;this.pending=[];this.processing=false;this.controllers=new Set();this.captures=[];this.sources=[];this.localCandidates=[];this.remoteCandidates=[];this.sdpSent=false;this.chain=Promise.resolve();this.muted=false;this.started=Date.now();}
  ensure(){if(this.closed)throw Error("Llamada finalizada");}
  async start(){
    if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia||!window.RTCPeerConnection)throw Error("Se requiere HTTPS y un navegador compatible con WebRTC");
    this.ctx=new AudioContext();await this.ctx.resume();this.ensure();
    this.mic=this.out.mode==="mute"?new MediaStream():await navigator.mediaDevices.getUserMedia({video:false,audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true,channelCount:1}});
    if(this.closed){this.mic.getTracks().forEach(t=>t.stop());return;}
    this.pc=new RTCPeerConnection({iceServers:[]});
    this.sendDest=this.ctx.createMediaStreamDestination();this.sendPlayer=new Playback(this.ctx,this.sendDest);this.listenPlayer=new Playback(this.ctx,this.ctx.destination);
    const track=originalAudio(this.out)?this.mic.getAudioTracks()[0]:this.sendDest.stream.getAudioTracks()[0];
    // In synthesized/mute modes the raw microphone is never a peer track.
    this.pc.addTrack(track,originalAudio(this.out)?this.mic:this.sendDest.stream);
    if(requiresInference(this.out)||requiresInference(this.in)){
      if(!this.ctx.audioWorklet)throw Error("Este dispositivo no admite el motor de captura por frases");
      await this.ctx.audioWorklet.addModule("/mobile/capture.js");this.ensure();
    }
    this.pc.onicecandidate=e=>{if(e.candidate){const c=e.candidate;const msg={type:"ice",candidate:c.candidate,sdpMid:c.sdpMid,sdpMLineIndex:c.sdpMLineIndex};if(this.sdpSent)this.send(msg);else this.localCandidates.push(msg);}};
    this.pc.ontrack=e=>{try{this.remote(e.track);}catch(err){this.fail(err);}};
    this.pc.onconnectionstatechange=()=>{
      if(this.closed)return;
      const s=this.pc.connectionState;
      if(s==="connected"){status("En llamada");clearTimeout(this.disconnectTimer);}
      else if(s==="failed"||s==="closed")this.fail(Error("Conexión de audio finalizada"));
      else if(s==="disconnected"){status("Conexión interrumpida");clearTimeout(this.disconnectTimer);this.disconnectTimer=setTimeout(()=>this.fail(Error("Conexión interrumpida")),10000);}
    };
    const wsURL=new URL("/rooms/"+encodeURIComponent(this.room)+"/"+this.role,location.href);wsURL.protocol=location.protocol==="https:"?"wss:":"ws:";wsURL.searchParams.set("processing",this.consentProcessing?"1":"0");
    this.ws=new WebSocket(wsURL,["voxbridge.v1","vb."+this.token]);
    this.ws.onopen=()=>status("Esperando al interlocutor");
    this.ws.onmessage=e=>{this.chain=this.chain.then(()=>this.message(JSON.parse(e.data))).catch(err=>this.fail(err));};
    this.ws.onclose=()=>{if(!this.closed)this.fail(Error("Sala cerrada o credenciales inválidas"));};
    this.ws.onerror=()=>this.fail(Error("No se pudo conectar a la sala"));
    this.timer=setInterval(()=>{const s=Math.floor((Date.now()-this.started)/1000);$("time").textContent=String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0");},1000);
  }
  send(data){if(this.closed)return;if(this.ws?.readyState!==WebSocket.OPEN){this.fail(Error("Señalización no disponible"));return;}this.ws.send(JSON.stringify(data));}
  async message(data){
    this.ensure();
    if(data.type==="ready"){
      if((requiresInference(this.out)||requiresInference(this.in))&&!data.processing)throw Error("El servidor local o la autorización de ambos participantes no está disponible");
      this.inferenceAllowed=data.processing===true;
      $("engine-status").hidden=!(this.inferenceAllowed&&(requiresInference(this.out)||requiresInference(this.in)));
      if(Array.isArray(data.iceServers))this.pc.setConfiguration({iceServers:data.iceServers});
      if(requiresInference(this.out)&&!this.muted)this.capture(this.mic,this.out,"out");
      if(this.role==="caller"){await this.pc.setLocalDescription(await this.pc.createOffer());this.ensure();this.publishSDP("offer");}
    }else if(data.type==="offer"&&this.role==="callee"){
      await this.pc.setRemoteDescription({type:"offer",sdp:data.sdp});this.ensure();await this.flushRemote();await this.pc.setLocalDescription(await this.pc.createAnswer());this.ensure();this.publishSDP("answer");
    }else if(data.type==="answer"&&this.role==="caller"){
      await this.pc.setRemoteDescription({type:"answer",sdp:data.sdp});this.ensure();await this.flushRemote();
    }else if(data.type==="ice"){
      const candidate={candidate:data.candidate,sdpMid:data.sdpMid,sdpMLineIndex:data.sdpMLineIndex};
      if(this.pc.remoteDescription)await this.pc.addIceCandidate(candidate);else this.remoteCandidates.push(candidate);
    }
  }
  publishSDP(type){this.send({type,sdp:this.pc.localDescription.sdp});this.sdpSent=true;for(const c of this.localCandidates)this.send(c);this.localCandidates=[];}
  async flushRemote(){for(const c of this.remoteCandidates)await this.pc.addIceCandidate(c);this.remoteCandidates=[];}
  remote(track){
    if(this.closed||track.kind!=="audio")return;
    if(this.remoteTrack)throw Error("Pista de audio inesperada");
    this.remoteTrack=track;const stream=new MediaStream([track]);
    // Chromium feeds a remote WebRTC track into Web Audio only while a media element also consumes it.
    this.remoteSink=new Audio();this.remoteSink.muted=true;this.remoteSink.srcObject=stream;this.remoteSink.play().catch(()=>{});
    if(originalAudio(this.in)){const source=this.ctx.createMediaStreamSource(stream);source.connect(this.ctx.destination);this.sources.push(source);}
    if(requiresInference(this.in))this.capture(stream,this.in,"in");
  }
  capture(stream,r,channel){
    if(!this.inferenceAllowed)throw Error("Procesamiento no autorizado");
    const source=this.ctx.createMediaStreamSource(stream);const node=new AudioWorkletNode(this.ctx,"vox-capture",{numberOfInputs:1,numberOfOutputs:1,outputChannelCount:[1]});
    node.port.onmessage=e=>{if(!this.closed&&!(channel==="out"&&this.muted))this.enqueue(e.data,r,channel);};
    source.connect(node);const silence=this.ctx.createGain();silence.gain.value=0;node.connect(silence);silence.connect(this.ctx.destination);
    this.captures.push({node,source,silence,channel});
  }
  enqueue(bytes,r,channel){
    if(this.pending.length>=2){this.fail(Error("El motor no mantiene el ritmo de la conversación"));return;}
    this.pending.push({bytes,r,channel,created:performance.now(),muteVersion:this.muteVersion||0});void this.pump();
  }
  async pump(){
    if(this.processing||this.closed)return;this.processing=true;
    try{
      while(this.pending.length&&!this.closed){
        const {bytes,r,channel,created,muteVersion}=this.pending.shift();
        if(channel==="out"&&(this.muted||muteVersion!==(this.muteVersion||0)))continue;
        if(performance.now()-created>4000)throw Error("Frase demasiado retrasada");
        const controller=new AbortController();this.controllers.add(controller);
        const timer=setTimeout(()=>controller.abort(),20000);
        let result;
        try{
          const response=await fetch("/rooms/"+encodeURIComponent(this.room)+"/"+this.role+"/infer",{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+this.token},body:JSON.stringify({...r,pcm:toBase64(bytes)}),signal:controller.signal});
          if(!response.ok)throw Error("Motor privado no disponible o sobrecargado");
          result=await response.json();
        }finally{clearTimeout(timer);this.controllers.delete(controller);}
        this.ensure();
        if(channel==="out"&&(this.muted||muteVersion!==(this.muteVersion||0)))continue;
        appendCaption(channel,String(result.original||""),String(result.translated||""));
        if((r.mode==="translate"||r.mode==="normalize")&&result.original){
          if(!result.pcm)throw Error("La síntesis no produjo audio");
          (channel==="out"?this.sendPlayer:this.listenPlayer).play(result.pcm);
        }
      }
    }catch(e){if(!this.closed)this.fail(e);}finally{this.processing=false;}
  }
  toggleMute(){
    if(this.closed||this.out.mode==="mute")return;
    this.muted=!this.muted;this.muteVersion=(this.muteVersion||0)+1;
    this.mic?.getAudioTracks().forEach(t=>t.enabled=!this.muted);
    if(this.muted){this.sendPlayer?.clear();this.pending=this.pending.filter(p=>p.channel!=="out");
      // Discard any partial captured phrase so pre-mute audio cannot be emitted after unmuting.
      for(const entry of this.captures.filter(e=>e.channel==="out")){entry.node.port.postMessage("stop");entry.source.disconnect();entry.node.disconnect();entry.silence.disconnect();}
      this.captures=this.captures.filter(e=>e.channel!=="out");
    }else if(requiresInference(this.out)&&this.inferenceAllowed)this.capture(this.mic,this.out,"out");
    setMuted(this.muted);
  }
  fail(e){if(this.closed)return;error(e?.message||"Error de llamada");this.close();}
  close(){
    if(this.closed)return;this.closed=true;clearInterval(this.timer);clearTimeout(this.disconnectTimer);
    this.pending=[];for(const c of this.controllers)c.abort();
    this.sendPlayer?.clear();this.listenPlayer?.clear();
    for(const entry of this.captures){entry.node.port.postMessage("stop");entry.source.disconnect();entry.node.disconnect();entry.silence.disconnect();}
    for(const source of this.sources)source.disconnect();
    this.mic?.getTracks().forEach(t=>t.stop());this.sendDest?.stream.getTracks().forEach(t=>t.stop());this.remoteTrack?.stop();if(this.remoteSink)this.remoteSink.srcObject=null;
    if(this.ws?.readyState===WebSocket.OPEN){try{this.ws.send(JSON.stringify({type:"end"}));}catch{}}
    this.ws?.close();this.pc?.close();if(this.ctx?.state!=="closed")this.ctx?.close().catch(()=>{});
    this.token="";if(call===this)call=null;status("Sin conexión");showSession(false);$("join").disabled=false;
  }
}
$("swap").onclick=()=>{
  const mine=value("mine");$("mine").value=value("theirs");$("theirs").value=mine;syncFlags();
};
$("mine").onchange=syncFlags;$("theirs").onchange=syncFlags;
$("reveal-token").onclick=()=>revealToken($("token").type==="password");
$("token").onblur=e=>{if(e.relatedTarget!==$("reveal-token"))revealToken(false);};
$("reveal-token").onblur=e=>{if(e.relatedTarget!==$("token"))revealToken(false);};
$("out").onchange=syncModes;$("in").onchange=syncModes;syncFlags();syncModes();drawWave();window.addEventListener("resize",drawWave);
$("join").onclick=async()=>{
  if(call)return;error("");
  for(const key of ["room","token","processing","consent"]){
    $(key).removeAttribute("aria-invalid");$(key).removeAttribute("aria-describedby");
  }
  function invalid(key,message){
    error(message);
    const input=$(key);
    input.setAttribute("aria-invalid","true");input.setAttribute("aria-describedby","error");
    input.focus();
  }
  try{
    if(!$("consent").checked)return invalid("consent","Autoriza el micrófono para continuar.");
    const room=value("room").trim(),token=value("token").trim(),role=value("role"),mine=value("mine"),theirs=value("theirs");
    if(!/^[A-Za-z0-9_-]{20,100}$/.test(room))return invalid("room","Pega el ID completo de la sala desde tu invitación.");
    if(!/^[A-Za-z0-9_-]{30,100}$/.test(token))return invalid("token","Pega la clave privada de tu invitación, sin espacios.");
    const out=route(mine,theirs,value("out")),incoming=route(theirs,mine,value("in"));
    if((requiresInference(out)||requiresInference(incoming))&&!$("processing").checked)return invalid("processing","Autoriza el procesamiento de frases o elige Audio original en ambas rutas.");
    showSession(true);$("join").disabled=true;$("token").value="";revealToken(false);
    $("captions").replaceChildren();const initial=document.createElement("p");initial.id="empty";initial.textContent="Las transcripciones aparecerán aquí.";$("captions").append(initial);
    setMuted(out.mode==="mute");$("mute").disabled=out.mode==="mute";$("time").textContent="00:00";$("route-mine").textContent=languages[mine];$("route-theirs").textContent=languages[theirs];$("route-mine-flag").dataset.language=mine;$("route-theirs-flag").dataset.language=theirs;$("route-detail").textContent="Tu voz: "+modes[out.mode]+" · Su voz: "+modes[incoming.mode];
    status("Iniciando");const current=new Call({room,token,role,out,in:incoming,consentProcessing:$("processing").checked});call=current;
    try{await current.start();}catch(e){current.fail(e);}
  }catch(e){error(e.message);}
};
$("end").onclick=()=>call?.close();
$("mute").onclick=()=>{try{call?.toggleMute();}catch(e){call?.fail(e);}};
document.addEventListener("visibilitychange",()=>{if(document.hidden){revealToken(false);call?.close();}});
window.addEventListener("pagehide",()=>call?.close());
