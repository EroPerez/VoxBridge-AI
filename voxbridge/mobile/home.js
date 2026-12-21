/* Home launcher: server address, copy and optional local-CA trust hint. */
const $=id=>document.getElementById(id);
$("home-origin").value=location.origin;
$("home-config-toggle").onclick=()=>{
  const card=$("home-config"),open=card.hidden;
  card.hidden=!open;
  $("home-config-toggle").setAttribute("aria-expanded",String(open));
};
$("home-copy").onclick=async()=>{
  try{
    await navigator.clipboard.writeText(location.origin);
    $("home-copy-status").textContent="Dirección copiada.";
  }catch{
    $("home-copy-status").textContent="Selecciona la dirección y cópiala manualmente.";
  }
};
// The public certificate only exists on servers with the local authority;
// show the trust hint exclusively there.
fetch("/ca.crt",{cache:"no-store"}).then(response=>{
  if(response.ok)$("home-trust").hidden=false;
}).catch(()=>{});
