const el = id => document.getElementById(id);
export function connect(invitation, leave, active) {
  let token = "", timer, last = "", mode = "", epoch = 0;
  const badge = (text, online = false) => {
    if (active()) return;
    el("state").textContent = text;
    el("state").dataset.state = online ? "active" : "idle";
  };
  badge("Sin vincular");
  const status = text => { el("pc-status").textContent = text; };
  el("title").textContent = "Mi PC";
  el("intro").hidden = true;
  el("device").hidden = false;
  el("pc-host").textContent = location.origin;
  const showAudio = show => {
    el("setup").hidden = el("start").hidden = !show;
    el("intro").hidden = !show;
  };
  async function send(action, secret = token) {
    const response = await fetch("/pair/" + action, {
      method:"POST", headers:{Authorization:"Bearer " + secret},
      cache:"no-store", keepalive:action === "leave"
    });
    if (!response.ok) throw Error("Solicitud caducada o rechazada. Genera otro enlace en el PC.");
    return response.json();
  }
  function reset(message) {
    ++epoch;
    clearTimeout(timer);
    token = last = mode = "";
    leave();
    showAudio(false);
    el("pc-tools").hidden = el("pc-leave").hidden = el("pc-confirm").hidden = true;
    el("pc-form").hidden = false;
    el("pc-code").textContent = el("pc-profile").textContent = el("pc-lines").textContent = "";
    badge("Sin vincular");
    status(message);
  }
  function disconnect() {
    if (token) send("leave").catch(() => {});
    reset("Sin conexión. Solicita un nuevo enlace para volver a entrar.");
  }
  el("pc-leave").onclick = disconnect;
  window.addEventListener("pagehide", disconnect);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      mode = last = "";
      showAudio(false);
      el("pc-lines").textContent = "";
      el("pc-tools").hidden = true;
    }
  });
  async function poll(id) {
    try {
      const result = await send("status");
      if (id !== epoch) return;
      if (result.offline) {
        leave(); showAudio(false); mode = last = "";
        el("pc-tools").hidden = true;
        el("pc-lines").textContent = "";
        badge("Sin conexión");
        status("Esperando a Studio. Mantén abierta la aplicación del PC.");
      } else if (!result.pending && !document.hidden) {
        const {scopes,live,captions,seconds} = result;
        el("pc-code").textContent = "";
        el("pc-profile").textContent = result.profile;
        el("pc-tools").hidden = false;
        badge("Vinculado", true);
        status("Acceso temporal · " + Math.ceil(seconds / 60) + " min restantes");
        for (const action of ["mic","listener","stop"]) {
          el("pc-" + action).hidden = !scopes.includes(action) || (action === "stop" ? !live : active());
        }
        if (!live) el("pc-confirm").hidden = true;
        el("pc-lines").hidden = !scopes.includes("captions");
        const version = JSON.stringify([live,captions]);
        if (version !== last) {
          last = version;
          el("pc-lines").textContent = live ? "Esperando nuevos subtítulos…" : "La sesión compartida terminó.";
          if (captions.length) el("pc-lines").replaceChildren();
          for (const line of [...captions].reverse()) {
            const item = document.createElement("article"), translation = document.createElement("strong");
            item.className = "panel";
            translation.textContent = line.translated;
            item.append(line.original, translation);
            el("pc-lines").append(item);
          }
        }
      }
      timer = setTimeout(() => poll(id), 1200);
    } catch (e) { if (id === epoch) reset(e.message); }
  }
  async function claim(secret) {
    el("pc-form").hidden = true;
    const id = ++epoch;
    try {
      const result = await send("claim", secret);
      if (id !== epoch) return;
      token = result.token;
      el("pc-code").textContent = result.code;
      el("pc-leave").hidden = false;
      badge("Pendiente");
      status("Comprueba que el código coincide y autoriza el móvil en Studio.");
      poll(id);
    } catch (e) { if (id === epoch) reset(e.message); }
  }
  el("pc-join").onclick = () => {
    try {
      const url = new URL(el("pc-link").value.trim());
      el("pc-link").value = "";
      if (url.origin !== location.origin || url.pathname !== location.pathname ||
          !/^#pair=[\w-]{43}$/.test(url.hash)) throw Error();
      claim(url.hash.slice(6));
    } catch { status("Pega un enlace de este mismo servidor."); }
  };
  el("pc-stop").onclick = () => { el("pc-confirm").hidden = false; };
  el("pc-no").onclick = () => { el("pc-confirm").hidden = true; };
  el("pc-yes").onclick = async () => {
    el("pc-confirm").hidden = true;
    try { await send("stop"); status("Se solicitó detener la sesión."); }
    catch (e) { status(e.message); }
  };
  for (const action of ["mic","listener"]) {
    el("pc-" + action).onclick = async () => {
      if (active()) return;
      const id = epoch;
      mode = action;
      try {
        const result = await send(action);
        if (epoch !== id || mode !== action || active() || document.hidden) return;
        el("output").value = action === "mic" ? "meeting" : "local";
        el("output").onchange();
        el("output").parentElement.hidden = el("output").parentElement.previousElementSibling.hidden = true;
        el("key").parentElement.hidden = el("key-label").hidden = el("pass-help").hidden = true;
        el("key").value = result.pass;
        showAudio(true);
        el("setup").scrollIntoView({block:"start"});
      } catch (e) { status(e.message); }
    };
  }
  if (/^[\w-]{43}$/.test(invitation)) claim(invitation);
}
