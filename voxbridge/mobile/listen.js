import {toBase64, decodePCM} from "./audio.js";

const el = id => document.getElementById(id);
const meeting = location.hash === "#meeting";
if (meeting) el("title").textContent = "Asistir a una reunión";
if (navigator.mediaDevices?.getDisplayMedia) {
  el("source").add(new Option("Pestaña con audio", "tab"));
}
function describe() {
  el("intro").textContent = el("source").value === "tab"
    ? "Selecciona la pestaña y comparte su audio. VoxBridge descarta el vídeo."
    : meeting ? "Para reuniones presenciales o en otro dispositivo. El micrófono no recibe llamadas de otras apps del móvil."
              : "Reproduce el contenido en otro dispositivo y acerca el móvil al altavoz.";
  el("phones").hidden = !el("voice").checked || el("source").value === "tab";
}
el("voice").onchange = el("source").onchange = describe;
describe();
let current = null;
function clear() {
  el("lines").replaceChildren();
  el("results").hidden = true;
}
el("clear").onclick = clear;
function state(text, active) {
  el("state").textContent = text;
  el("state").dataset.state = active ? "active" : "idle";
}
function stop(message = "") {
  const session = current;
  current = null;
  if (session) {
    session.abort.abort();
    clearTimeout(session.timer);
    session.stream?.getTracks().forEach(track => track.stop());
    session.context?.close().catch(() => {});
    el("consent").checked = false;
  }
  el("notice").textContent = message;
  el("setup").hidden = el("start").hidden = false;
  el("stop").hidden = true;
  describe();
  state("En pausa", false);
}
el("stop").onclick = () => stop();
function leave() {
  stop();
  clear();
  el("key").value = "";
  el("consent").checked = false;
}
window.addEventListener("pagehide", leave);
document.addEventListener("visibilitychange", () => { if (document.hidden) leave(); });

function render(result, session) {
  if (!result.original) return;
  const item = document.createElement("article");
  item.className = "panel";
  item.lang = session.source;
  item.textContent = result.original;
  const translation = document.createElement("strong");
  translation.lang = session.target;
  translation.textContent = result.translated;
  item.append(translation);
  const lines = el("lines");
  lines.prepend(item);
  if (lines.childElementCount > 40) lines.lastChild.remove();
  el("results").hidden = false;
  if (!session.voice || !result.pcm) return;
  const pcm = decodePCM(result.pcm);
  const ctx = session.context;
  if (session.next > ctx.currentTime + 12) throw Error("La reproducción se ha retrasado. Prueba solo con subtítulos.");
  const node = ctx.createBufferSource();
  node.buffer = ctx.createBuffer(1, pcm.length, 16000);
  node.buffer.copyToChannel(pcm, 0);
  node.connect(ctx.destination);
  const when = Math.max(ctx.currentTime, session.next);
  node.start(when);
  session.next = when + node.buffer.duration;
}

function submit(session, bytes) {
  if (session !== current) return;
  if (session.pending >= 3) return stop("El servidor no sigue el ritmo. Prueba con subtítulos.");
  session.pending++;
  session.queue = session.queue.then(async () => {
    if (session !== current) return;
    state("Traduciendo", true);
    const {source, target, voice, token, room} = session;
    const timeout = setTimeout(() => {
      if (current === session) stop("El servidor tardó demasiado. Vuelve a iniciar la escucha.");
    }, 45000);
    try {
      const response = await fetch("/rooms/" + room + "/listener/infer", {
        method:"POST", signal:session.abort.signal, redirect:"error", credentials:"omit",
        headers:{"Authorization":"Bearer " + token, "Content-Type":"application/json","X-Voice-Consent":"yes"},
        body: JSON.stringify({source, target, mode:voice ? "translate" : "captions", pcm:toBase64(bytes)})
      });
      if ([403,410].includes(response.status)) throw Error("Pase inválido o caducado. Solicita uno nuevo.");
      if (!response.ok) throw Error("No se pudo traducir. Comprueba los modelos del servidor.");
      const result = await response.json();
      if (current === session) {
        render(result, session);
        state("Escuchando", true);
      }
    } catch (error) {
      if (current === session) stop(error.message);
    } finally {
      clearTimeout(timeout);
      session.pending--;
    }
  });
}

el("start").onclick = async () => {
  if (current) return;
  const key = el("key").value.trim();
  if (!/^[\w-]{32}\.[\w-]{43}$/.test(key)) return stop("Introduce un pase de escucha válido.");
  if (!el("consent").checked) return stop("Confirma el permiso de procesamiento antes de iniciar.");
  if (!window.AudioContext || !navigator.mediaDevices) return stop("Este dispositivo necesita audio web y HTTPS.");
  const [room,token] = key.split(".");
  const source = el("direction").value;
  const tab = el("source").value === "tab";
  clear();
  el("notice").textContent = "";
  const session = current = {room,token,source,target:source === "en" ? "es" : "en",
    voice:el("voice").checked, pending:0, queue:Promise.resolve(), next:0, abort:new AbortController()};
  el("setup").hidden = el("start").hidden = true;
  el("stop").hidden = false;
  state("Preparando", false);
  try {
    const ctx = session.context = new AudioContext();
    // The browser requires a user gesture for tab selection. Never connect
    // either stream to the worklet before the pass has been accepted.
    if (tab) {
      const shared = await navigator.mediaDevices.getDisplayMedia({video:true,audio:true});
      if (current !== session) return shared.getTracks().forEach(track => track.stop());
      session.stream = shared;
      shared.getVideoTracks().forEach(track => track.stop());
    }
    session.timer = setTimeout(() => {
      if (current === session) stop("El servidor no responde. Comprueba la conexión.");
    }, 12000);
    const check = await fetch("/rooms/" + room + "/listener/infer", {
      method:"HEAD", signal:session.abort.signal, redirect:"error", credentials:"omit",
      headers:{Authorization:"Bearer " + token, "X-Voice-Consent":"yes"}
    });
    if (current !== session) return;
    clearTimeout(session.timer);
    if (check.status !== 204) return stop(check.status === 403 ?
      "Pase inválido o caducado. Solicita uno nuevo." : "El servidor no tiene la escucha disponible.");
    const stream = session.stream || await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true},video:false});
    if (session !== current) return stream.getTracks().forEach(track => track.stop());
    session.stream = stream;
    stream.getVideoTracks().forEach(track => track.stop());
    const [audio] = stream.getAudioTracks();
    if (!audio || audio.readyState !== "live") return stop("No se recibió audio. Comparte una pestaña con sonido.");
    audio.onended = () => { if (current === session) stop("La fuente de audio se cerró."); };
    await ctx.resume();
    await ctx.audioWorklet.addModule("/mobile/capture.js");
    if (current !== session) return;
    const capture = new AudioWorkletNode(ctx,"vox-capture");
    capture.port.onmessage = event => submit(session,event.data);
    ctx.createMediaStreamSource(stream).connect(capture).connect(ctx.destination);
    session.timer = setTimeout(() => { if (session === current) stop("Terminó la sesión de escucha."); },1200000);
    el("intro").textContent = [el("direction").selectedOptions[0].textContent,
      el("source").selectedOptions[0].textContent, session.voice ? "Texto y voz" : "Subtítulos"].join(" · ");
    state("Escuchando",true);
  } catch (error) {
    if (session === current) stop(error.name === "NotAllowedError" ? "No se autorizó el audio." : "No se pudo iniciar el audio. Comprueba los permisos y la fuente.");
  }
};
