// Página Início do pcbsim: projetos, importar do KiCad, abrir um .pcb_sim.
"use strict";

const $ = (id) => document.getElementById(id);
const api = () => (window.pywebview && window.pywebview.api) || null;
let dados = { projetos: [], preferencias: {}, raiz: "" };
let menuId = null;

async function post(caminho, corpo) {
  const r = await fetch(caminho, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo || {}) });
  let j = {};
  try { j = await r.json(); } catch (_) { j = { erro: `erro ${r.status}` }; }
  if (!r.ok || j.erro) throw new Error(j.erro || `erro ${r.status}`);
  dados = j;
  return j;
}

function el(tag, attrs = {}, ...filhos) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const f of filhos) if (f != null) e.append(f);
  return e;
}

function quando(iso) {
  if (!iso) return "nunca aberto";
  const d = new Date(iso);
  const dias = Math.floor((Date.now() - d.getTime()) / 86400000);
  if (dias <= 0) return `aberto hoje, ${d.toLocaleTimeString("pt-PT", { hour: "2-digit", minute: "2-digit" })}`;
  if (dias === 1) return "aberto ontem";
  if (dias < 7) return `aberto há ${dias} dias`;
  return `aberto a ${d.toLocaleDateString("pt-PT")}`;
}

function aplicarTema(t) {
  const claro = t === "claro";
  document.documentElement.dataset.tema = claro ? "claro" : "escuro";
  $("tema").textContent = claro ? "Tema escuro" : "Tema claro";
}

function etiquetas(p) {
  const r = (p.placas[0] && p.placas[0].resumo) || {};
  const out = [];
  if (!p.existe) out.push(el("span", { class: "etq err" }, "ficheiro em falta"));
  if (p.placas.length > 1) out.push(el("span", { class: "etq" }, `${p.placas.length} placas`));
  if (r.mcu) out.push(el("span", { class: "etq" }, r.mcu));
  if (r.componentes) out.push(el("span", { class: "etq" }, `${r.componentes} comp.`));
  if (r.erros) out.push(el("span", { class: "etq err" }, `${r.erros} erro${r.erros > 1 ? "s" : ""}`));
  else if (r.erros === 0) out.push(el("span", { class: "etq ok" }, "cobre sem erros"));
  if (r.firmware === false) out.push(el("span", { class: "etq" }, "sem firmware"));
  return out;
}

async function miniatura(caixa, p) {
  if (!p.existe) { caixa.append(el("span", { class: "vazio" }, "sem ficheiro")); return; }
  try {
    const r = await fetch(`/miniatura/${encodeURIComponent(p.id)}`);
    if (!r.ok) throw new Error();
    caixa.innerHTML = await r.text(); // SVG gerado pelo pcbsim a partir do .kicad_pcb
  } catch (_) {
    caixa.append(el("span", { class: "vazio" }, "sem PCB"));
  }
}

function render() {
  aplicarTema(dados.preferencias.tema);
  $("raiz").textContent = dados.raiz;
  $("versao").textContent = `pcbsim ${dados.versao || ""}`;
  const filtro = $("procurar").value.trim().toLowerCase();
  const lista = dados.projetos.filter((p) => !filtro || p.nome.toLowerCase().includes(filtro) || p.placas.some((pl) => pl.pcb_sim.toLowerCase().includes(filtro)));
  $("n").textContent = dados.projetos.length ? `${dados.projetos.length}` : "";
  const g = $("grelha");
  g.replaceChildren();
  if (!dados.projetos.length) {
    g.style.display = "block";
    g.append(el("div", { class: "vazio-grande" },
      el("h3", {}, "Ainda não há projetos"),
      el("div", {}, "Importa a pasta de um projeto KiCad, ou abre um .pcb_sim que já tenhas."),
      el("div", { class: "btns" },
        el("button", { class: "btn prim", onclick: () => abrirDialogo("dlg-kicad") }, "Importar projeto KiCad…"),
        el("button", { class: "btn", onclick: () => abrirDialogo("dlg-pcbsim") }, "Abrir .pcb_sim…"))));
    return;
  }
  g.style.display = "";
  for (const p of lista) {
    const caixa = el("div", { class: "mini" });
    const pl = p.placas[0];
    const cartao = el("div", { class: "cartao" + (p.existe ? "" : " falta"), title: pl.pcb_sim, "data-id": p.id },
      caixa,
      el("div", { class: "info" },
        el("div", { class: "nome" }, p.nome),
        el("div", { class: "s" }, quando(p.aberto)),
        el("div", { class: "etiquetas" }, ...etiquetas(p))),
      el("button", { class: "btn icone menu-btn", title: "Mais ações", onclick: (ev) => { ev.stopPropagation(); mostrarMenu(p.id, ev); } }, "⋯"));
    cartao.addEventListener("click", () => abrirProjeto(p.id));
    cartao.addEventListener("contextmenu", (ev) => { ev.preventDefault(); mostrarMenu(p.id, ev); });
    g.append(cartao);
    miniatura(caixa, p);
  }
  if (!lista.length) g.append(el("div", { class: "vazio" }, "Nenhum projeto com esse nome."));
}

let abrindo = false;
async function abrirProjeto(id) {
  if (abrindo) return;
  abrindo = true;
  document.body.style.cursor = "progress";
  try {
    await post("/abrir", { id });
    // A janela fecha e a simulação abre (o firmware compila primeiro).
  } catch (e) {
    abrindo = false;
    document.body.style.cursor = "";
    alertaSuave(e.message);
  }
}

function alertaSuave(msg) {
  const d = $("dlg-nome");
  // reutiliza o estilo dos diálogos para uma mensagem simples
  const f = el("div", { class: "fundo" }, el("div", { class: "dialogo" },
    el("header", {}, el("h3", {}, "Não foi possível"), el("p", {}, msg)),
    el("footer", {}, el("button", { class: "btn prim", onclick: () => f.remove() }, "OK"))));
  d.after(f);
}

function mostrarMenu(id, ev) {
  menuId = id;
  const m = $("menu");
  m.hidden = false;
  const x = Math.min(ev.clientX, innerWidth - m.offsetWidth - 8), y = Math.min(ev.clientY, innerHeight - m.offsetHeight - 8);
  m.style.left = `${x}px`; m.style.top = `${y}px`;
}
document.addEventListener("click", (ev) => { if (!ev.target.closest("#menu")) $("menu").hidden = true; });
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") { $("menu").hidden = true; document.querySelectorAll(".fundo").forEach((f) => (f.hidden = true)); }
});

$("menu").addEventListener("click", async (ev) => {
  const a = ev.target.dataset.a;
  if (!a) return;
  $("menu").hidden = true;
  const p = dados.projetos.find((x) => x.id === menuId);
  if (!p) return;
  if (a === "abrir") abrirProjeto(p.id);
  else if (a === "renomear") { $("n-nome").value = p.nome; abrirDialogo("dlg-nome"); }
  else if (a === "mostrar") { if (api()) api().mostrar(p.placas[0].pcb_sim); }
  else if (a === "remover") {
    try { await post("/remover", { id: p.id }); render(); } catch (e) { alertaSuave(e.message); }
  }
});

function abrirDialogo(id) {
  const d = $(id);
  d.hidden = false;
  d.querySelectorAll(".erro").forEach((e) => (e.textContent = ""));
  const i = d.querySelector("input");
  if (i) setTimeout(() => i.focus(), 0);
}
document.querySelectorAll("[data-fechar]").forEach((b) => b.addEventListener("click", () => (b.closest(".fundo").hidden = true)));

async function escolher(fn, campo) {
  if (!api()) return;
  const r = await api()[fn]();
  if (r) $(campo).value = r;
}
$("k-pasta-esc").addEventListener("click", () => escolher("escolher_kicad", "k-pasta"));
$("k-fw-esc").addEventListener("click", () => escolher("escolher_pasta", "k-fw"));
$("p-esc").addEventListener("click", () => escolher("escolher_pcb_sim", "p-ficheiro"));

$("importar-kicad").addEventListener("click", () => abrirDialogo("dlg-kicad"));
$("importar-pcbsim").addEventListener("click", () => abrirDialogo("dlg-pcbsim"));

async function acao(botao, erroId, fn) {
  const b = $(botao);
  b.disabled = true;
  $(erroId).textContent = "";
  try { await fn(); } catch (e) { $(erroId).textContent = e.message; } finally { b.disabled = false; }
}

$("k-ok").addEventListener("click", () => acao("k-ok", "k-erro", async () => {
  $("k-ocupado").hidden = false;
  try {
    await post("/importar-kicad", { pasta: $("k-pasta").value, firmware: $("k-fw").value, nome: $("k-nome").value });
  } finally { $("k-ocupado").hidden = true; }
  $("dlg-kicad").hidden = true;
  ["k-pasta", "k-fw", "k-nome"].forEach((i) => ($(i).value = ""));
  render();
}));
$("p-ok").addEventListener("click", () => acao("p-ok", "p-erro", async () => {
  await post("/importar-pcb_sim", { ficheiro: $("p-ficheiro").value });
  $("dlg-pcbsim").hidden = true;
  $("p-ficheiro").value = "";
  render();
}));
$("n-ok").addEventListener("click", () => acao("n-ok", "n-erro", async () => {
  await post("/renomear", { id: menuId, nome: $("n-nome").value });
  $("dlg-nome").hidden = true;
  render();
}));

$("tema").addEventListener("click", async () => {
  const novo = dados.preferencias.tema === "claro" ? "escuro" : "claro";
  aplicarTema(novo);
  try { await post("/tema", { tema: novo }); } catch (_) { /* fica só nesta sessão */ }
  render();
});
$("procurar").addEventListener("input", render);

fetch("/projetos").then((r) => r.json()).then((j) => { dados = j; render(); });
