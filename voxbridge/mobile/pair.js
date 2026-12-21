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
  el("title").hidden = true;
  let linked = false, announced = 0;
  const details = open => {
    el("pc-info").hidden = !open;
    el("pc-more").setAttribute("aria-expanded", String(open));
  };
  el("pc-more").onclick = () => details(el("pc-info").hidden);
  el("pc-back").onclick = () => {
    mode = "";
    leave();
    showAudio(false);
  };
  el("intro").hidden = true;
  el("device").hidden = false;
  el("pc-host").textContent = location.origin;
  const showAudio = show => {
    el("setup").hidden = el("start").hidden = !show;
    el("intro").hidden = !show;
    el("pc-back").hidden = !show;
    el("device").classList.toggle("configuring", show);
  };
  async function send(action, secret = token, signal) {
    const response = await fetch("/pair/" + action, {
      method:"POST", headers:{Authorization:"Bearer " + secret},
      cache:"no-store", keepalive:action === "leave", signal
    });
    if (response.status === 403 && (action === "leave" || action === "status")) {
      const result = await response.json();
      if (result.expired === true) return result;
    }
    if (!response.ok) throw Error("Solicitud caducada o rechazada. Genera otro enlace en el PC.");
    return response.json();
  }
  function reset(message) {
    ++epoch;
    clearTimeout(timer);
    token = last = mode = "";
    linked = false;
    announced = 0;
    details(true);
    el("pc-leave").textContent = "Cancelar solicitud";
    el("pc-feed").hidden = true;
    el("pc-announcement").textContent = "";
    el("pc-select").replaceChildren();
    leave();
    showAudio(false);
    el("pc-tools").hidden = el("pc-leave").hidden = el("pc-confirm").hidden = true;
    el("pc-form").hidden = false;
    el("pc-code").textContent = el("pc-profile").textContent = el("pc-lines").textContent = "";
    badge("Sin vincular");
    status(message);
  }
  async function disconnect() {
    const button = el("pc-leave");
    if (!token || button.disabled) return;
    const secret = token;
    reset("Retirando el acceso…");
    token = secret;
    el("pc-form").hidden = true;
    button.hidden = false;
    button.disabled = true;
    button.textContent = "Desvinculando…";
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      await send("leave", secret, controller.signal);
      reset("Acceso retirado. Solicita un nuevo enlace para volver a entrar.");
    } catch {
      badge("Revocación pendiente");
      status("No se pudo confirmar la retirada. Reintenta o revoca el acceso en Studio.");
      button.textContent = "Reintentar desvinculación";
      details(true);
    } finally {
      clearTimeout(timeout);
      button.disabled = false;
    }
  }
  el("pc-leave").onclick = disconnect;
  window.addEventListener("pagehide", disconnect);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      mode = last = "";
      showAudio(false);
      el("pc-lines").textContent = el("pc-announcement").textContent = "";
      el("pc-tools").hidden = true;
    }
  });
  async function poll(id) {
    try {
      const result = await send("status");
      if (id !== epoch) return;
      if (result.expired) return reset("Acceso retirado o caducado.");
      if (result.offline) {
        el("pc-feed").hidden = true;
        el("pc-announcement").textContent = "";
        leave(); showAudio(false); mode = last = "";
        el("pc-tools").hidden = true;
        el("pc-lines").textContent = "";
        badge("Sin conexión");
        status("Esperando a Studio. Mantén abierta la aplicación del PC.");
      } else if (!result.pending && !document.hidden) {
        const {scopes,live,captions,seconds} = result;
        el("pc-code").textContent = "";
        if (!linked) {
          details(false);
          linked = true;
          el("pc-leave").textContent = "Desvincular";
          const profiles = result.profiles || [result.profile];
          el("pc-choice").hidden = profiles.length < 2;
          el("pc-select").replaceChildren(...profiles.map((label,i)=>new Option(label,String(i))));
          el("pc-profile").hidden = profiles.length > 1 || !result.profile;
          el("pc-profile").textContent = result.profile ? "Procesamiento local · " + result.profile.replace(/^Local · /i, "") : "";
        }
        el("pc-choice").hidden = active() || el("pc-select").options.length < 2;
        el("pc-tools").hidden = false;
        badge("Vinculado", true);
        status(seconds == null ? "Acceso activo hasta revocar · retíralo desde el PC"
          : "Acceso temporal · " + Math.ceil(seconds / 60) + " min restantes");
        for (const action of ["mic","listener","stop"]) {
          el("pc-" + action).hidden = !scopes.includes(action) || (action === "stop" ? !live : active());
        }
        if (!live) el("pc-confirm").hidden = true;
        el("pc-feed").hidden = !scopes.includes("captions");
        const route = result.route || {};
        const version = JSON.stringify([live,captions,route]);
        if (version !== last) {
          last = version;
          const lines = el("pc-lines");
          lines.textContent = live ? "Esperando nuevos subtítulos…" : "La sesión compartida terminó.";
          const outgoing = captions.at(-1)?.channel === 0;
          const languages = outgoing ? [route.mine,route.theirs] : [route.theirs,route.mine];
          el("pc-lang").textContent = live && languages.every(Boolean) ? languages.join(" → ").toUpperCase() : "";
          el("pc-announcement").textContent = "";
          if (captions.length) lines.replaceChildren();
          for (const line of [...captions].reverse()) {
            const item = document.createElement("article"), label = document.createElement("div");
            const speaker = line.channel === 0 ? "Tú" : route.listen ? "Contenido" : "Interlocutor";
            item.className = "panel";
            label.className = "pc-speaker";
            label.textContent = speaker + (line.partial ? " · En curso" : "");
            const when = document.createElement("time");
            when.textContent = new Date(line.time).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
            label.append(when);
            const original = document.createElement("p");
            original.textContent = line.original;
            original.lang = (line.channel === 0 ? route.mine : route.theirs) || "";
            item.append(label,original);
            if (line.translated && line.original !== line.translated) {
              const translation = document.createElement("strong");
              translation.lang = (line.channel === 0 ? route.theirs : route.mine) || "";
              translation.textContent = line.translated;
              item.append(translation);
            }
            if (!line.partial && line.id > announced) {
              announced = line.id;
              el("pc-announcement").textContent = speaker + " · " + (line.translated || line.original);
            }
            lines.append(item);
          }
        }
      }
      timer = setTimeout(() => poll(id), 1200);
    } catch {
      if (id !== epoch) return;
      leave();
      showAudio(false);
      mode = last = "";
      el("pc-tools").hidden = el("pc-feed").hidden = el("pc-confirm").hidden = true;
      el("pc-lines").textContent = el("pc-announcement").textContent = "";
      badge("Sin conexión");
      status("Reconectando con Studio…");
      details(true);
      timer = setTimeout(() => poll(id), 2500);
    }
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
        const result = await send(action + "?profile=" + (el("pc-select").value || "0"));
        if (epoch !== id || mode !== action || active() || document.hidden) return;
        el("output").value = action === "mic" ? "meeting" : "local";
        el("output").onchange();
        el("output").parentElement.hidden = el("output").parentElement.previousElementSibling.hidden = true;
        el("key").parentElement.hidden = el("key-label").hidden = el("pass-help").hidden = true;
        el("key").value = result.pass;
        showAudio(true);
        el("pc-back").scrollIntoView({block:"start"});
      } catch (e) { status(e.message); }
    };
  }
  if (/^[\w-]{43}$/.test(invitation)) claim(invitation);
}
