"use strict";

// Path fields need an absolute path on Studio's host. Upload fields only need
// a File object and must never try to reconstruct a path from the browser.
function attachPathPickers({request, onAudio, onError}) {
 const controls = new Map();
 let pending = false;
 for (const input of document.querySelectorAll("input[data-picker]")) {
  const kind = input.dataset.picker;
  if (kind === "upload") {
   const drop = document.getElementById(input.dataset.trigger);
   drop.onclick = () => input.click();
   input.onchange = () => { if (input.files.length) onAudio(input.files[0]); };
   drop.ondragover = event => {
    event.preventDefault();
    if (!input.disabled) drop.classList.add("dragging");
   };
   drop.ondragleave = () => drop.classList.remove("dragging");
   drop.ondrop = event => {
    event.preventDefault();
    drop.classList.remove("dragging");
    if (input.disabled) return;
    if (event.dataTransfer.files.length !== 1) return onError("Arrastra un solo archivo de audio.");
    onAudio(event.dataTransfer.files[0]);
   };
   continue;
  }
  const row = document.createElement("div");
  row.className = "path-picker";
  input.before(row);
  const browse = document.createElement("button");
  browse.type = "button";
  browse.className = "secondary path-browse";
  browse.id = input.id + "-browse";
  const label = input.labels[0].textContent;
  browse.setAttribute("aria-label", "Explorar · " + label);
  browse.title = kind === "directory" ? "Seleccionar carpeta" : "Seleccionar archivo de audio";
  browse.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 17V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v2M3 19l3-8h16l-3 9H4a1 1 0 0 1-1-1Z"/></svg><span>Explorar</span>';
  const status = document.createElement("small");
  status.className = "path-status";
  status.setAttribute("role", "status");
  status.id = input.id + "-status";
  input.setAttribute("aria-describedby", status.id);
  input.autocomplete = "off";
  input.spellcheck = false;
  input.maxLength = 4096;
  row.append(input, browse, status);
  input.addEventListener("input", () => { status.textContent = ""; });
  async function choose() {
   if (pending || input.disabled) return;
   pending = true;
   const previous = input.value;
   for (const control of controls.values()) control.button.disabled = true;
   row.setAttribute("aria-busy","true");
   status.classList.remove("path-error");
   status.textContent = "Selecciona la ruta en la ventana del sistema.";
   try {
    const {path} = await request("pick-path", {kind});
    status.textContent = "";
    if (!path || input.value !== previous) return;
    input.value = path;
    input.dispatchEvent(new Event("input", {bubbles:true}));
    input.dispatchEvent(new Event("change", {bubbles:true}));
    status.textContent = kind === "directory" ? "Carpeta seleccionada." : "Audio seleccionado.";
    input.scrollLeft = input.scrollWidth;
   } catch (error) {
    status.classList.add("path-error");
    status.textContent = error.message === "Not found" ?
     "Reinicia Studio para habilitar el selector o pega la ruta." : error.message;
   } finally {
    pending = false;
    row.removeAttribute("aria-busy");
    for (const control of controls.values()) control.button.disabled = false;
    if (document.activeElement === document.body && row.getClientRects().length) browse.focus({preventScroll:true});
   }
  }
  controls.set(input.id, {button:browse, choose});
  browse.onclick = choose;
 }
 return {choose: id => controls.get(id).choose()};
}
