"use strict";

/*
 * Frontend PT-BR da tutora (Todo 9): JS puro, sem framework e sem CDN.
 * A sessao vive SO no cookie HttpOnly do servidor (Todo 3): aqui nenhum
 * token e lido, guardado ou enviado manualmente.
 *
 * Regra central do STT: a transcricao NUNCA e enviada sozinha. Ela aparece
 * numa caixa editavel, com o selo de confianca; o envio so acontece num
 * clique explicito. Com confianca < 0.75 (needs_confirmation), o clique
 * de enviar fica bloqueado ate o aluno clicar "Confirmo o texto acima".
 * As funcoes puras abaixo decidem isso e sao testaveis com node (sem DOM).
 */

var CONFIANCA_MINIMA = 0.75;

/* ---------------- funcoes puras (testaveis com node) ---------------- */

function sttNeedsConfirmation(resultado) {
  if (!resultado) return false;
  if (resultado.needs_confirmation === true) return true;
  if (resultado.confidence === null || resultado.confidence === undefined) return false;
  var confianca = Number(resultado.confidence);
  return Number.isFinite(confianca) && confianca < CONFIANCA_MINIMA;
}

function canSendTranscript(estado) {
  if (!estado) return false;
  var texto = estado.transcript !== undefined ? estado.transcript : estado.text;
  if (!texto || !String(texto).trim()) return false;
  if (sttNeedsConfirmation(estado)) return estado.confirmed === true;
  return true;
}

function textoDoEstado(estado) {
  if (!estado) return "";
  var texto = estado.transcript !== undefined ? estado.transcript : estado.text;
  return texto ? String(texto) : "";
}

function confidencePercent(confianca) {
  var valor = Number(confianca);
  if (!Number.isFinite(valor)) return null;
  return Math.round(Math.min(1, Math.max(0, valor)) * 100);
}

/* Um estado so (R1 #8): ligado toca voz E texto; desligado nao toca nada. */
function shouldAutoplayTutor(origemOuOpcoes, toggleOn) {
  var ligado = toggleOn;
  if (origemOuOpcoes && typeof origemOuOpcoes === "object") {
    if (ligado === undefined) {
      ligado = origemOuOpcoes.toggleOn !== undefined ? origemOuOpcoes.toggleOn
        : origemOuOpcoes.autoplayToggle !== undefined ? origemOuOpcoes.autoplayToggle
        : origemOuOpcoes.enabled;
    }
  }
  if (ligado === undefined) ligado = true;
  return ligado === true;
}

function autoplayDecisionText(origemOuOpcoes, toggleOn) {
  var ligado = toggleOn;
  if (origemOuOpcoes && typeof origemOuOpcoes === "object" && ligado === undefined) {
    ligado = origemOuOpcoes.toggleOn;
  }
  if (ligado === undefined) ligado = true;
  return ligado === true
    ? "A tutora vai falar as respostas em voz alta."
    : "A tutora responde só por texto. Toque no áudio para ouvir.";
}

/* Rascunhos e preferencias (R1 #1/#8): SO texto do aluno e escolhas de
 * tela. Nunca token ou credencial — a sessao segue no cookie do servidor. */
var RASCUNHO_MENSAGEM_CHAVE = "tutora.rascunhoMensagem.v1";
var RASCUNHO_TRANSCRICAO_CHAVE = "tutora.rascunhoTranscricao.v1";
var AUTOPLAY_CHAVE = "tutora.autoplay.v1";
var SESSAO_SELECIONADA_CHAVE = "tutora.sessaoSelecionada.v1";

function lerTextoArmazenado(armazenamento, chave) {
  if (!armazenamento) return "";
  try {
    var valor = armazenamento.getItem(chave);
    return typeof valor === "string" ? valor : "";
  } catch (e) { return ""; }
}

function salvarTextoArmazenado(armazenamento, chave, texto) {
  if (!armazenamento) return false;
  try {
    if (texto && String(texto).trim()) armazenamento.setItem(chave, String(texto));
    else armazenamento.removeItem(chave);
    return true;
  } catch (e) { return false; }
}

function serializarRascunhoTranscricao(estado) {
  return JSON.stringify({
    transcript: textoDoEstado(estado),
    confidence: estado && estado.confidence !== undefined ? estado.confidence : null,
    needs_confirmation: sttNeedsConfirmation(estado),
  });
}

function parseRascunhoTranscricao(texto) {
  if (!texto || !String(texto).trim()) return null;
  var bruto = String(texto).trim();
  if (bruto.charAt(0) !== "{") {
    return { transcript: bruto, confidence: null, needs_confirmation: false, confirmed: false };
  }
  try {
    var dados = JSON.parse(bruto);
    if (!dados || !dados.transcript || !String(dados.transcript).trim()) return null;
    var estado = {
      transcript: String(dados.transcript),
      confidence: dados.confidence !== undefined ? dados.confidence : null,
      needs_confirmation: dados.needs_confirmation === true,
      confirmed: false,
    };
    estado.needs_confirmation = sttNeedsConfirmation(estado);
    return estado;
  } catch (e) { return null; }
}

function salvarRascunhoTranscricaoEm(armazenamento, estado) {
  if (!textoDoEstado(estado).trim()) {
    return salvarTextoArmazenado(armazenamento, RASCUNHO_TRANSCRICAO_CHAVE, "");
  }
  return salvarTextoArmazenado(
    armazenamento, RASCUNHO_TRANSCRICAO_CHAVE, serializarRascunhoTranscricao(estado));
}

function lerAutoplayEm(armazenamento) {
  var valor = lerTextoArmazenado(armazenamento, AUTOPLAY_CHAVE);
  if (valor === "0" || valor === "nao" || valor === "false") return false;
  return true; /* sem escolha salva: mantem o padrao atual (ligado) */
}

function salvarAutoplayEm(armazenamento, ligado) {
  return salvarTextoArmazenado(armazenamento, AUTOPLAY_CHAVE, ligado ? "1" : "0");
}

function lerSessaoSelecionadaEm(armazenamento) {
  var valor = Number(lerTextoArmazenado(armazenamento, SESSAO_SELECIONADA_CHAVE));
  return Number.isFinite(valor) && valor > 0 ? Math.floor(valor) : null;
}

/* R2: unidade pendente escolhida no Plano (especificacao R2 pede esta
 * chave literal) e rotulos de nivel conforme a ORIGEM (sem A1 fake). */
var UNIDADE_PENDENTE_CHAVE = "inglesia.pendingUnit";

function salvarUnidadePendenteEm(armazenamento, unitId) {
  if (!armazenamento || !unitId) return false;
  try {
    armazenamento.setItem(UNIDADE_PENDENTE_CHAVE, JSON.stringify({ unit_id: String(unitId) }));
    return true;
  } catch (e) { return false; }
}

function lerUnidadePendenteEm(armazenamento) {
  var bruto = lerTextoArmazenado(armazenamento, UNIDADE_PENDENTE_CHAVE);
  if (!bruto || !bruto.trim()) return null;
  try {
    var dados = JSON.parse(bruto);
    if (dados && dados.unit_id) return { unit_id: String(dados.unit_id) };
  } catch (e) { /* legado: valor puro vira unit_id */ }
  return bruto.trim() ? { unit_id: bruto.trim() } : null;
}

function limparUnidadePendenteEm(armazenamento) {
  if (!armazenamento) return false;
  try { armazenamento.removeItem(UNIDADE_PENDENTE_CHAVE); return true; }
  catch (e) { return false; }
}

/* Sem teste e sem escolha, o nivel e null — nunca "A1" inventado (R2 #6). */
function rotuloNivelPerfil(perfil) {
  if (!perfil || !perfil.nivel) return "Nível ainda não definido";
  if (perfil.level_source === "manual" || perfil.level_source === "onboarding") {
    return "Nível estimado: " + perfil.nivel + " (escolhido por você)";
  }
  if (perfil.level_source === "placement" || perfil.placement_taken === true) {
    return "Nível atual: " + perfil.nivel + " (teste)";
  }
  return "Nível atual: " + perfil.nivel;
}

function primeiroNome(displayName, email) {
  if (displayName && String(displayName).trim()) {
    return String(displayName).trim().split(/\s+/)[0];
  }
  if (email && String(email).indexOf("@") > 0) {
    return String(email).split("@")[0];
  }
  return "";
}

/* Completeza do placement no cliente (o servidor tambem barra, 400):
 * valores = array alinhado a PLACEMENT_TASKS (strings ou {id,value}). */
function placementFaltantes(valores) {
  var faltantes = [];
  var lista = Array.isArray(valores) ? valores : [];
  lista.forEach(function (item, indice) {
    var valor = item && typeof item === "object" ? item.value : item;
    if (valor === undefined || valor === null || !String(valor).trim()) {
      faltantes.push(indice);
    }
  });
  return faltantes;
}

function placementCompleto(valores) {
  return placementFaltantes(valores).length === 0;
}

/* Campos reais de /api/progress (Todo 5) com aliases tolerados. */
function pickProgress(dados) {
  var d = dados || {};
  function campo(nomes, padrao) {
    for (var i = 0; i < nomes.length; i++) {
      if (d[nomes[i]] !== undefined && d[nomes[i]] !== null) return d[nomes[i]];
    }
    return padrao;
  }
  return {
    /* R2 #6: null continua null — quem chama decide o texto exibido. */
    nivel: campo(["nivel"], null),
    streak: campo(["streak_dias", "streak"], 0),
    correcoes: campo(["total_correcoes", "correcoes"], 0),
    dominio: campo(["vocab_dominio", "dominio"], 0),
    unidades: campo(["unidades_concluidas", "unidades"], 0),
    due: campo(["vocab_due", "due"], 0),
  };
}

/* Perguntas do teste de nivel (placement): enunciados e opcoes, SEM as
 * respostas — quem pontua e o servidor (POST /api/learning/placement). */
var PLACEMENT_TASKS = [
  { id: "p1", kind: "choice", prompt_en: "Choose the correct word: She ___ a student.", options: ["is", "are", "am", "be"] },
  { id: "p2", kind: "choice", prompt_en: "Choose the correct word: I ___ to school yesterday.", options: ["go", "went", "goes", "going"] },
  { id: "p3", kind: "choice", prompt_en: "Choose the correct word: Where ___ you live?", options: ["do", "does", "are", "is"] },
  { id: "p4", kind: "choice", prompt_en: "Choose the correct word: He has lived here ___ 2020.", options: ["since", "for", "from", "at"] },
  { id: "p5", kind: "choice", prompt_en: "Choose the correct sentence ending: If it rains tomorrow, we ___.", options: ["will stay", "would have stayed", "stays", "stayed"] },
  { id: "p6", kind: "choice", prompt_en: "Choose the correct word: The report ___ by the secretary yesterday.", options: ["wrote", "was written", "writes", "is write"] },
  { id: "p7", kind: "written", prompt_en: "Write one sentence in English about yesterday. Use a past verb." },
  { id: "p8", kind: "written", prompt_en: "Write one sentence in English explaining why learning English is useful. Use 'although' or 'because'." },
];

/* ---------------- utilidades de DOM / rede ---------------- */

function $(id) { return document.getElementById(id); }

function mostrarErro(id, mensagem) {
  var el = $(id);
  if (el) el.textContent = mensagem || "";
}

async function apiFetch(caminho, opcoes) {
  var resp = await fetch(caminho, Object.assign({ credentials: "same-origin" }, opcoes || {}));
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    var detalhe = dados && dados.detail ? String(dados.detail)
      : dados && dados.message ? String(dados.message)
      : "HTTP " + resp.status;
    var erro = new Error(detalhe);
    erro.status = resp.status;
    throw erro;
  }
  return dados;
}

function apiJson(caminho, metodo, corpo, opcoes) {
  var opts = {
    method: metodo,
    headers: { "Content-Type": "application/json", "Accept": "application/json" },
    body: JSON.stringify(corpo || {}),
  };
  if (opcoes && opcoes.signal) opts.signal = opcoes.signal;
  return apiFetch(caminho, opts);
}

function armazenamentoLocal() {
  try {
    return typeof window !== "undefined" && window.localStorage ? window.localStorage : null;
  } catch (e) { return null; }
}

function mostrarOculto(id, ocultar) {
  var el = $(id);
  if (el) el.classList.toggle("oculto", !!ocultar);
}

function mostrarAvisoRascunho(mensagem) {
  var el = $("rascunho-aviso");
  if (!el) return;
  el.textContent = mensagem || "";
  el.classList.toggle("oculto", !mensagem);
}

function persistirSessaoSelecionada(id) {
  salvarTextoArmazenado(
    armazenamentoLocal(), SESSAO_SELECIONADA_CHAVE, id ? String(id) : "");
}

async function requireLogin() {
  try {
    await apiFetch("/api/auth/me");
    return true;
  } catch (e) {
    window.location.href = "/login";
    return false;
  }
}

async function sair() {
  try { await apiFetch("/api/auth/logout", { method: "POST" }); } catch (e) { /* segue p/ login */ }
  window.location.href = "/login";
}

/* R2: destino pos-login — onboarding pendente vai p/ /onboarding;
 * qualquer falha ao ler o perfil cai para "/" (nunca trava na tela). */
async function destinoAposEntrar() {
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs && perfil.prefs.onboarding_done === false) {
      return "/onboarding";
    }
  } catch (e) { /* segue p/ inicio */ }
  return "/";
}

async function redirecionarAposEntrar() {
  window.location.href = await destinoAposEntrar();
}

/* Guarda R2: logado com onboarding pendente so fica no onboarding. */
async function exigirOnboardingConcluido() {
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs && perfil.prefs.onboarding_done === false) {
      window.location.href = "/onboarding";
      return false;
    }
    return true;
  } catch (e) { return true; /* falha nao prende o aluno fora do app */ }
}

/* ---------------- login / registro ---------------- */

async function initLogin() {
  try {
    await apiFetch("/api/auth/me");
    await redirecionarAposEntrar();
    return;
  } catch (e) { /* sem sessao: mostra o formulario */ }

  var formLogin = $("form-login");
  if (formLogin) {
    formLogin.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("login-erro", "");
      try {
        await apiJson("/api/auth/login", "POST", {
          email: $("login-email").value.trim(),
          senha: $("login-senha").value,
        });
        await redirecionarAposEntrar();
      } catch (e) {
        mostrarErro("login-erro", "Não foi possível entrar: " + e.message);
      }
    });
  }
  var formRegistro = $("form-registro");
  if (formRegistro) {
    formRegistro.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("registro-erro", "");
      try {
        await apiJson("/api/auth/register", "POST", {
          nome: $("registro-nome").value.trim(),
          email: $("registro-email").value.trim(),
          senha: $("registro-senha").value,
        });
        /* R2: conta nova sempre passa pelo onboarding primeiro. */
        window.location.href = "/onboarding";
      } catch (e) {
        mostrarErro("registro-erro", "Não foi possível criar a conta: " + e.message);
      }
    });
  }
}

/* ---------------- chat ---------------- */

var currentSessionId = null;
var transcriptState = { transcript: "", confidence: null, needs_confirmation: false, confirmed: false };
var mediaRecorder = null;
var mediaStream = null;
var recordedChunks = [];
var recordingMime = "";
var recordingCancelled = false;
var isRecording = false;
var aguardandoPermissaoMicrofone = false;
var cronometroGravacao = null;
var gravacaoInicioMs = 0;
var envioEmAndamento = null;
var ultimaFalhaEnvio = null;

function elemento(tag, classe, texto) {
  var el = document.createElement(tag);
  if (classe) el.className = classe;
  if (texto !== undefined) el.textContent = texto;
  return el;
}

async function fetchTtsReply(replyEn, explanationPt) {
  return apiJson("/api/tts/reply", "POST", {
    reply_en: replyEn || "",
    explanation_pt: explanationPt || null,
  });
}

function tocarAudio(url) {
  return new Audio(url).play();
}

async function tocarTutor(replyEn, explanationPt) {
  var dados = await fetchTtsReply(replyEn, explanationPt);
  if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
  return dados;
}

function cartaoCorrecao(correction, newVocab) {
  var temCorrecao = !!(correction && (correction.corrected || correction.explanation_pt));
  var palavras = Array.isArray(newVocab) ? newVocab : [];
  if (!temCorrecao && palavras.length === 0) return null;
  var cartao = elemento("div", "cartao-correcao");
  cartao.appendChild(elemento("h3", null, "Correção"));
  if (temCorrecao) {
    if (correction.corrected) {
      cartao.appendChild(elemento("p", null, "Em inglês: " + correction.corrected));
    }
    var acoesEn = elemento("div", "acoes");
    var btnEn = elemento("button", "secundario", "▶ Ouvir correção em inglês");
    btnEn.type = "button";
    btnEn.addEventListener("click", async function () {
      try {
        var dados = await fetchTtsReply(correction.corrected, correction.explanation_pt || null);
        if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
        else mostrarErro("chat-erro", "Áudio em inglês indisponível no momento.");
      } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
    });
    acoesEn.appendChild(btnEn);
    cartao.appendChild(acoesEn);
    if (correction.explanation_pt) {
      cartao.appendChild(elemento("p", null, "Em português: " + correction.explanation_pt));
      var acoesPt = elemento("div", "acoes");
      var btnPt = elemento("button", "secundario", "▶ Ouvir explicação em português");
      btnPt.type = "button";
      btnPt.addEventListener("click", async function () {
        try {
          var dadosPt = await fetchTtsReply(correction.corrected, correction.explanation_pt || null);
          if (dadosPt && dadosPt.pt_audio_url) await tocarAudio(dadosPt.pt_audio_url);
          else mostrarErro("chat-erro", "Áudio em português indisponível no momento.");
        } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
      });
      acoesPt.appendChild(btnPt);
      cartao.appendChild(acoesPt);
    }
  }
  if (palavras.length > 0) {
    var titulo = elemento("p", null, "Palavras novas:");
    cartao.appendChild(titulo);
    var lista = document.createElement("ul");
    palavras.forEach(function (item) {
      var texto = item.en + (item.pt ? " = " + item.pt : "");
      lista.appendChild(elemento("li", null, texto));
    });
    cartao.appendChild(lista);
  }
  return cartao;
}

function balaoTutor(replyEn, correction) {
  var balao = elemento("div", "balao balao-tutor", replyEn);
  var acoes = elemento("div", "acoes");
  var btn = elemento("button", "secundario", "▶ Ouvir tutora");
  btn.type = "button";
  btn.addEventListener("click", async function () {
    try {
      await tocarTutor(replyEn, correction ? correction.explanation_pt : null);
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoes.appendChild(btn);
  balao.appendChild(acoes);
  return balao;
}

function renderizarTurno(textoAluno, payload) {
  var lista = $("chat-messages");
  if (!lista) return null;
  lista.appendChild(elemento("div", "balao balao-aluno", textoAluno));
  var cartao = cartaoCorrecao(payload.correction, payload.new_vocab);
  if (cartao) lista.appendChild(cartao);
  var balao = balaoTutor(payload.reply_en, payload.correction);
  lista.appendChild(balao);
  lista.scrollTop = lista.scrollHeight;
  return balao;
}

function renderizarHistorico(mensagens) {
  var lista = $("chat-messages");
  if (!lista) return;
  lista.textContent = "";
  (mensagens || []).forEach(function (msg) {
    if (msg.role === "user") {
      lista.appendChild(elemento("div", "balao balao-aluno", msg.text_en || ""));
    } else {
      var correction = null;
      if (msg.correction_json) {
        correction = typeof msg.correction_json === "string"
          ? safeParse(msg.correction_json) : msg.correction_json;
      }
      if (!correction && msg.text_pt_explicacao) {
        correction = { original: null, corrected: "", explanation_pt: msg.text_pt_explicacao };
      }
      var cartao = cartaoCorrecao(correction, []);
      if (cartao) lista.appendChild(cartao);
      lista.appendChild(balaoTutor(msg.text_en || "", correction));
    }
  });
}

function safeParse(texto) {
  try { return JSON.parse(texto); } catch (e) { return null; }
}

function lerAutoplayAtual() {
  var toggle = $("autoplay-toggle");
  if (toggle) return toggle.checked === true;
  return lerAutoplayEm(armazenamentoLocal());
}

function atualizarTextoAutoplay(ligado) {
  var el = $("autoplay-decision");
  if (el) el.textContent = autoplayDecisionText("text", ligado);
  var toggle = $("autoplay-toggle");
  if (toggle) toggle.checked = ligado === true;
}

function registrarDecisaoAutoplay(origem) {
  var ligado = lerAutoplayAtual();
  atualizarTextoAutoplay(ligado);
  var el = $("autoplay-decision");
  if (el) el.setAttribute("data-ligado", ligado ? "sim" : "nao");
  return shouldAutoplayTutor(origem, ligado);
}

function avisarToqueParaOuvir() {
  var lista = $("chat-messages");
  if (!lista) return;
  var bolhas = lista.querySelectorAll(".balao-tutor");
  var ultima = bolhas[bolhas.length - 1];
  if (!ultima || ultima.querySelector(".toque-para-ouvir")) return;
  ultima.appendChild(elemento("p", "aviso toque-para-ouvir", "Toque para ouvir a tutora."));
}

async function enviarParaChat(texto, origem, signal) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  mostrarErro("chat-erro", "");
  var corpo = { message_en: limpo };
  if (currentSessionId) corpo.session_id = currentSessionId;
  /* R2 #7: unidade escolhida no Plano entra no 1o envio e sai depois
   * do sucesso (cancelar/erro mantem o contexto p/ a nova tentativa). */
  var pendente = lerUnidadePendenteEm(armazenamentoLocal());
  if (pendente && pendente.unit_id) corpo.lesson_unit_id = pendente.unit_id;
  var dados = await apiJson("/api/chat", "POST", corpo, signal ? { signal: signal } : undefined);
  if (pendente && pendente.unit_id) limparUnidadePendenteEm(armazenamentoLocal());
  currentSessionId = dados.session_id;
  persistirSessaoSelecionada(currentSessionId);
  renderizarTurno(limpo, dados);
  /* Resposta chegou: libera o campo ja (o audio automatico nao segura o texto). */
  var entradaAtual = $("message-input");
  if (entradaAtual && entradaAtual.value.trim() === limpo) {
    entradaAtual.value = "";
    salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, "");
  }
  await carregarSessoes(true);
  var autoplay = registrarDecisaoAutoplay(origem);
  if (autoplay) {
    try {
      await tocarTutor(dados.reply_en, dados.correction ? dados.correction.explanation_pt : null);
    } catch (e) {
      /* Navegador bloqueou o som automatico: o aluno toca no botao da bolha. */
      avisarToqueParaOuvir();
    }
  }
  return dados;
}

function ehAbortError(erro) {
  return !!erro && (erro.name === "AbortError" || erro.code === 20);
}

function iniciarEstadoPendente(texto) {
  mostrarOculto("chat-pendente", false);
  var rotulo = $("chat-pendente-texto");
  var bolha = null;
  var lista = $("chat-messages");
  if (lista) {
    bolha = elemento("div", "balao balao-aluno balao-pendente", "Enviando: " + texto);
    lista.appendChild(bolha);
    lista.scrollTop = lista.scrollHeight;
  }
  var inicio = Date.now();
  function atualizar() {
    if (rotulo) {
      rotulo.textContent = "Enviando… " + Math.floor((Date.now() - inicio) / 1000)
        + "s — a tutora pode levar alguns segundos.";
    }
  }
  atualizar();
  return { bolha: bolha, timer: setInterval(atualizar, 250) };
}

function encerrarEstadoPendente(pendente) {
  if (!pendente) return;
  if (pendente.timer) clearInterval(pendente.timer);
  if (pendente.bolha && pendente.bolha.parentNode) {
    pendente.bolha.parentNode.removeChild(pendente.bolha);
  }
  mostrarOculto("chat-pendente", true);
}

/* Envio unico texto/voz: mantem o texto ate a resposta chegar; em erro
 * ou cancelamento o texto fica no campo e no rascunho salvo. */
async function tentarEnviarMensagem(texto, origem, tipo) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  if (envioEmAndamento) return null;
  if (tipo === "voice") {
    salvarRascunhoTranscricaoEm(armazenamentoLocal(), transcriptState);
  } else {
    salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, limpo);
  }
  mostrarErro("chat-erro", "");
  mostrarOculto("chat-retry-btn", true);
  ultimaFalhaEnvio = null;
  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  var pendente = iniciarEstadoPendente(limpo);
  envioEmAndamento = { controller: controller, texto: limpo, origem: origem, tipo: tipo };
  var btnEnviar = $("send-btn");
  if (btnEnviar) btnEnviar.disabled = true;
  var btnEnviarTranscricao = $("transcript-send-btn");
  if (btnEnviarTranscricao) btnEnviarTranscricao.disabled = true;
  try {
    var dados = await enviarParaChat(limpo, origem, controller ? controller.signal : undefined);
    if (tipo === "voice") {
      limparTranscricao();
    } else {
      var entrada = $("message-input");
      if (entrada) entrada.value = "";
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, "");
    }
    mostrarAvisoRascunho("");
    return dados;
  } catch (e) {
    ultimaFalhaEnvio = { texto: limpo, origem: origem, tipo: tipo };
    if (ehAbortError(e)) {
      mostrarErro("chat-erro", "Envio cancelado. Seu texto foi mantido — toque em Enviar para tentar de novo.");
    } else {
      mostrarErro("chat-erro", "Não foi possível enviar: " + e.message + " Seu texto foi mantido.");
    }
    mostrarOculto("chat-retry-btn", false);
    var alvo = tipo === "voice" ? $("transcript-box") : $("message-input");
    if (alvo && alvo.focus) alvo.focus();
    return null;
  } finally {
    encerrarEstadoPendente(pendente);
    envioEmAndamento = null;
    if (btnEnviar) btnEnviar.disabled = false;
    renderTranscriptState();
  }
}

/* ----- painel de transcricao: NUNCA envia sozinho ----- */

function renderTranscriptState() {
  var caixa = $("transcript-box");
  if (!caixa) return;
  /* Painel so aparece gravando ou com transcricao (R1 #3). */
  var painel = $("painel-transcricao");
  if (painel) {
    var visivel = isRecording || aguardandoPermissaoMicrofone
      || !!textoDoEstado(transcriptState).trim();
    painel.classList.toggle("oculto", !visivel);
  }
  if (document.activeElement !== caixa) caixa.value = textoDoEstado(transcriptState);
  var precisa = sttNeedsConfirmation(transcriptState);
  caixa.classList.toggle("needs-confirmation", precisa);
  caixa.classList.toggle("needs_confirmation", precisa);

  var selo = $("confidence-badge");
  var pct = confidencePercent(transcriptState.confidence);
  if (selo) {
    if (pct === null) {
      selo.classList.add("oculto");
    } else {
      selo.classList.remove("oculto");
      selo.classList.toggle("baixa", precisa);
      selo.textContent = "Confiança: " + pct + "%";
    }
  }
  var aviso = $("transcript-aviso-confirmacao");
  if (aviso) aviso.classList.toggle("oculto", !(precisa && !transcriptState.confirmed));

  var btnConfirmar = $("transcript-confirm-btn");
  if (btnConfirmar) btnConfirmar.classList.toggle("oculto", !(precisa && !transcriptState.confirmed));

  var btnEnviar = $("transcript-send-btn");
  if (btnEnviar) btnEnviar.disabled = !canSendTranscript(transcriptState);
}

function limparTranscricao() {
  transcriptState = { transcript: "", confidence: null, needs_confirmation: false, confirmed: false };
  salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_TRANSCRICAO_CHAVE, "");
  var caixa = $("transcript-box");
  if (caixa) caixa.value = "";
  var lang = $("transcript-lang");
  if (lang) lang.textContent = "";
  renderTranscriptState();
}

function definirStatusGravacao(texto) {
  var el = $("gravacao-status");
  if (el) el.textContent = texto || "";
}

function pararCronometroGravacao() {
  if (cronometroGravacao) clearInterval(cronometroGravacao);
  cronometroGravacao = null;
}

function pararTrilhas() {
  if (mediaStream) {
    mediaStream.getTracks().forEach(function (trilha) { trilha.stop(); });
    mediaStream = null;
  }
  isRecording = false;
  aguardandoPermissaoMicrofone = false;
  pararCronometroGravacao();
  definirStatusGravacao("");
  var btn = $("mic-btn");
  if (btn) {
    btn.textContent = "🎤 Gravar";
    btn.disabled = false;
    btn.classList.remove("gravando");
    btn.classList.remove("pedindo-permissao");
  }
  var cancelar = $("mic-cancel-btn");
  if (cancelar) cancelar.classList.add("oculto");
  renderTranscriptState();
}

function mensagemSemMicrofone() {
  return "Não dá para gravar aqui: o navegador só libera o microfone em "
    + "página HTTPS ou em 127.0.0.1 neste computador. Abra pelo endereço "
    + "127.0.0.1:3100 ou escreva no campo de texto.";
}

async function transcreverGravacao(blob) {
  var extensao = recordingMime.indexOf("ogg") >= 0 ? "ogg" : "webm";
  var form = new FormData();
  form.append("file", blob, "audio." + extensao);
  var caminho = "/api/stt?lang=en";
  var seletor = $("stt-provider-select");
  var rotulo = $("stt-provider-label");
  var mostrarSeletor = rotulo && !rotulo.classList.contains("oculto");
  if (mostrarSeletor && seletor && seletor.value === "api") caminho += "&provider=api";
  var resp = await fetch(caminho, { method: "POST", credentials: "same-origin", body: form });
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    throw new Error(dados && dados.detail ? String(dados.detail) : "HTTP " + resp.status);
  }
  return dados;
}

async function aoPararGravacao() {
  var cancelado = recordingCancelled;
  recordingCancelled = false;
  var partes = recordedChunks;
  var mime = recordingMime;
  recordedChunks = [];
  pararTrilhas();
  if (cancelado || partes.length === 0) return;
  mostrarErro("stt-erro", "");
  definirStatusGravacao("Transcrevendo o áudio…");
  try {
    var blob = new Blob(partes, { type: mime || "audio/webm" });
    var dados = await transcreverGravacao(blob);
    transcriptState = {
      transcript: dados.transcript || "",
      confidence: dados.confidence !== undefined ? dados.confidence : null,
      needs_confirmation: sttNeedsConfirmation(dados),
      confirmed: false,
    };
    var lang = $("transcript-lang");
    if (lang) lang.textContent = dados.lang_detected ? ("Idioma detectado: " + dados.lang_detected) : "";
    salvarRascunhoTranscricaoEm(armazenamentoLocal(), transcriptState);
    definirStatusGravacao("");
    renderTranscriptState();
    /* Sem envio automatico: o aluno confere, confirma (se preciso) e envia. */
  } catch (e) {
    definirStatusGravacao("");
    mostrarErro("stt-erro", "Não foi possível transcrever o áudio: " + e.message);
  }
}

async function iniciarGravacao() {
  mostrarErro("stt-erro", "");
  /* Feedback imediato no clique (R1 #10): o botao muda antes da permissao. */
  aguardandoPermissaoMicrofone = true;
  var btnInicio = $("mic-btn");
  if (btnInicio) {
    btnInicio.disabled = true;
    btnInicio.textContent = "Pedindo permissão do microfone…";
    btnInicio.classList.add("pedindo-permissao");
  }
  definirStatusGravacao("Pedindo permissão do microfone…");
  renderTranscriptState();
  if (typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    pararTrilhas();
    mostrarErro("stt-erro", mensagemSemMicrofone());
    return false;
  }
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    pararTrilhas();
    mostrarErro("stt-erro", "Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo — ou escreva no campo de texto.");
    return false;
  }
  aguardandoPermissaoMicrofone = false;
  var candidatos = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
  recordingMime = "";
  for (var i = 0; i < candidatos.length; i++) {
    if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(candidatos[i])) {
      recordingMime = candidatos[i];
      break;
    }
  }
  mediaRecorder = recordingMime ? new MediaRecorder(mediaStream, { mimeType: recordingMime })
    : new MediaRecorder(mediaStream);
  if (!recordingMime && mediaRecorder.mimeType) recordingMime = mediaRecorder.mimeType;
  recordedChunks = [];
  recordingCancelled = false;
  mediaRecorder.ondataavailable = function (ev) {
    if (ev.data && ev.data.size > 0) recordedChunks.push(ev.data);
  };
  mediaRecorder.onstop = function () { aoPararGravacao(); };
  mediaRecorder.start();
  isRecording = true;
  gravacaoInicioMs = Date.now();
  var btn = $("mic-btn");
  if (btn) {
    btn.disabled = false;
    btn.textContent = "⏹ Parar e transcrever";
    btn.classList.remove("pedindo-permissao");
    btn.classList.add("gravando");
  }
  var cancelar = $("mic-cancel-btn");
  if (cancelar) cancelar.classList.remove("oculto");
  pararCronometroGravacao();
  cronometroGravacao = setInterval(function () {
    definirStatusGravacao("Gravando… " + Math.floor((Date.now() - gravacaoInicioMs) / 1000) + "s");
  }, 250);
  definirStatusGravacao("Gravando… 0s");
  renderTranscriptState();
  return true;
}

function pararGravacaoComTranscricao() {
  if (mediaRecorder && isRecording) mediaRecorder.stop();
}

function cancelarGravacao() {
  recordingCancelled = true;
  if (mediaRecorder && isRecording) {
    mediaRecorder.stop();
  } else {
    pararTrilhas();
  }
}

/* somenteLista=true: so atualiza o seletor (apos enviar). Padrao (init):
 * abre a conversa salva ou a mais recente e carrega o historico (R1 #1). */
async function carregarSessoes(somenteLista) {
  var seletor = $("lista-sessoes");
  if (!seletor) return;
  try {
    var sessoes = await apiFetch("/api/sessions");
    seletor.textContent = "";
    var nova = document.createElement("option");
    nova.value = "";
    nova.textContent = "Nova conversa";
    seletor.appendChild(nova);
    var ids = [];
    (sessoes || []).forEach(function (s) {
      var op = document.createElement("option");
      op.value = String(s.id);
      op.textContent = s.titulo || ("Conversa " + s.id);
      seletor.appendChild(op);
      ids.push(Number(s.id));
    });
    var destino = null;
    if (currentSessionId && ids.indexOf(currentSessionId) >= 0) {
      destino = currentSessionId;
    } else {
      var salva = lerSessaoSelecionadaEm(armazenamentoLocal());
      if (salva && ids.indexOf(salva) >= 0) destino = salva;
      else if (ids.length > 0) destino = ids[0]; /* lista vem da mais recente */
    }
    if (destino) {
      currentSessionId = destino;
      seletor.value = String(destino);
      persistirSessaoSelecionada(destino);
      if (!somenteLista) {
        try {
          var msgs = await apiFetch("/api/sessions/" + destino + "/messages");
          renderizarHistorico(msgs);
        } catch (e) {
          mostrarErro("chat-erro", "Não foi possível carregar a conversa: " + e.message);
        }
      }
    } else if (currentSessionId) {
      seletor.value = String(currentSessionId);
    }
  } catch (e) { /* lista e ajuda extra: o chat segue sem ela */ }
}

async function carregarConfigStt() {
  try {
    var cfg = await apiFetch("/api/stt/config");
    /* O seletor "API (teste)" SO aparece com o provider API disponivel. */
    if (cfg && cfg.provider_api_available === true) {
      var rotulo = $("stt-provider-label");
      if (rotulo) rotulo.classList.remove("oculto");
    }
  } catch (e) { /* sem config: segue com o provider local padrao */ }
}

async function initChat() {
  await carregarSessoes();
  await carregarConfigStt();

  /* Autoplay: um estado so, lido do que o aluno escolheu (R1 #8). */
  atualizarTextoAutoplay(lerAutoplayEm(armazenamentoLocal()));
  var toggleAutoplay = $("autoplay-toggle");
  if (toggleAutoplay) {
    toggleAutoplay.addEventListener("change", function () {
      var ligado = toggleAutoplay.checked === true;
      salvarAutoplayEm(armazenamentoLocal(), ligado);
      atualizarTextoAutoplay(ligado);
    });
  }

  /* Rascunhos nao enviados voltam para o campo, com aviso (R1 #1). */
  var restaurouRascunho = false;
  var rascunhoMensagem = lerTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE);
  var entradaMensagem = $("message-input");
  if (rascunhoMensagem && entradaMensagem) {
    entradaMensagem.value = rascunhoMensagem;
    restaurouRascunho = true;
  }
  var rascunhoTranscricao = parseRascunhoTranscricao(
    lerTextoArmazenado(armazenamentoLocal(), RASCUNHO_TRANSCRICAO_CHAVE));
  if (rascunhoTranscricao) {
    transcriptState = rascunhoTranscricao;
    restaurouRascunho = true;
  }
  if (restaurouRascunho) {
    mostrarAvisoRascunho("Rascunho restaurado. Confira o texto antes de enviar — ou apague para recomeçar.");
  }
  renderTranscriptState();

  if (entradaMensagem) {
    entradaMensagem.addEventListener("input", function () {
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, entradaMensagem.value);
    });
  }

  var seletor = $("lista-sessoes");
  if (seletor) {
    seletor.addEventListener("change", async function () {
      currentSessionId = seletor.value ? Number(seletor.value) : null;
      persistirSessaoSelecionada(currentSessionId);
      if (!currentSessionId) {
        var lista = $("chat-messages");
        if (lista) lista.textContent = "";
        return;
      }
      try {
        var msgs = await apiFetch("/api/sessions/" + currentSessionId + "/messages");
        renderizarHistorico(msgs);
      } catch (e) { mostrarErro("chat-erro", "Não foi possível carregar a conversa: " + e.message); }
    });
  }

  var btnNova = $("btn-nova-conversa");
  if (btnNova) {
    btnNova.addEventListener("click", function () {
      currentSessionId = null;
      persistirSessaoSelecionada(null);
      if (seletor) seletor.value = "";
      var lista = $("chat-messages");
      if (lista) lista.textContent = "";
      limparTranscricao();
    });
  }

  var btnEnviar = $("send-btn");
  if (btnEnviar) {
    btnEnviar.addEventListener("click", async function () {
      await tentarEnviarMensagem($("message-input").value, "text", "text");
    });
  }

  var btnCancelarEnvio = $("chat-cancelar-btn");
  if (btnCancelarEnvio) {
    btnCancelarEnvio.addEventListener("click", function () {
      if (envioEmAndamento && envioEmAndamento.controller) {
        envioEmAndamento.controller.abort();
      }
    });
  }

  var btnRetry = $("chat-retry-btn");
  if (btnRetry) {
    btnRetry.addEventListener("click", async function () {
      if (!ultimaFalhaEnvio) return;
      if (ultimaFalhaEnvio.tipo === "voice") {
        /* Retry nunca pula a gate de confirmacao da transcricao. */
        if (!canSendTranscript(transcriptState)) {
          mostrarErro("chat-erro", "Confira e confirme a transcrição antes de enviar de novo.");
          return;
        }
        await tentarEnviarMensagem(textoDoEstado(transcriptState), "voice", "voice");
      } else {
        var atual = $("message-input") ? $("message-input").value : "";
        await tentarEnviarMensagem(atual.trim() ? atual : ultimaFalhaEnvio.texto, "text", "text");
      }
    });
  }

  var micBtn = $("mic-btn");
  if (micBtn) {
    micBtn.addEventListener("click", function () {
      if (isRecording) pararGravacaoComTranscricao();
      else iniciarGravacao();
    });
  }
  var micCancelar = $("mic-cancel-btn");
  if (micCancelar) micCancelar.addEventListener("click", cancelarGravacao);

  var caixa = $("transcript-box");
  if (caixa) {
    caixa.addEventListener("input", function () {
      transcriptState.transcript = caixa.value;
      salvarRascunhoTranscricaoEm(armazenamentoLocal(), transcriptState);
      /* Editar nao confirma sozinho: baixa confianca ainda exige o clique. */
      renderTranscriptState();
    });
  }
  var btnConfirmar = $("transcript-confirm-btn");
  if (btnConfirmar) {
    btnConfirmar.addEventListener("click", function () {
      transcriptState.confirmed = true;
      renderTranscriptState();
    });
  }
  var btnEnviarTranscricao = $("transcript-send-btn");
  if (btnEnviarTranscricao) {
    btnEnviarTranscricao.addEventListener("click", async function () {
      if (!canSendTranscript(transcriptState)) return;
      await tentarEnviarMensagem(textoDoEstado(transcriptState), "voice", "voice");
    });
  }
  var btnCancelarTranscricao = $("transcript-cancel-btn");
  if (btnCancelarTranscricao) {
    btnCancelarTranscricao.addEventListener("click", function () {
      var estavaGravando = isRecording;
      cancelarGravacao();
      limparTranscricao();
      if (!estavaGravando) iniciarGravacao();
    });
  }
}

/* ---------------- progresso (compartilhado) ---------------- */

var perfilAtual = null;

function renderNivelPlano(perfil) {
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = rotuloNivelPerfil(perfil);
  var btn = $("btn-refazer-placement");
  if (btn) {
    btn.textContent = perfil && perfil.placement_taken
      ? "Refazer teste de nível" : "Fazer teste de nível";
  }
  var sel = $("select-nivel");
  if (sel && perfil && perfil.nivel) sel.value = perfil.nivel;
}

async function carregarPerfil() {
  try {
    perfilAtual = await apiFetch("/api/learning/profile");
    renderNivelPlano(perfilAtual);
    return perfilAtual;
  } catch (e) {
    return perfilAtual;
  }
}

function renderProgresso(dados) {
  var p = pickProgress(dados);
  var lista = $("progresso-lista");
  if (!lista) return;
  var valores = {
    nivel: p.nivel === null || p.nivel === undefined ? "Não definido ainda" : p.nivel,
    streak: p.streak, correcoes: p.correcoes, dominio: p.dominio, unidades: p.unidades,
  };
  lista.querySelectorAll("[data-campo]").forEach(function (dd) {
    var campo = dd.getAttribute("data-campo");
    if (Object.prototype.hasOwnProperty.call(valores, campo)) dd.textContent = String(valores[campo]);
  });
  /* No Plano o #nivel-atual usa a origem (perfil); sem perfil lido,
   * mostra "nao definido" em vez do antigo A1 mascarado. */
  var nivelEl = $("nivel-atual");
  if (nivelEl && !perfilAtual) {
    nivelEl.textContent = p.nivel ? ("Nível atual: " + p.nivel) : "Nível ainda não definido";
  }
  var sel = $("select-nivel");
  if (sel && p.nivel && ["A1", "A2", "B1", "B2", "C1"].indexOf(p.nivel) >= 0) sel.value = p.nivel;
}

var retryProgressoLigado = false;

function ligarRetryProgresso() {
  if (retryProgressoLigado) return;
  var btn = $("progresso-retry-btn");
  if (!btn) return;
  retryProgressoLigado = true;
  btn.addEventListener("click", function () { carregarProgresso(); });
}

function renderProgressoCarregando() {
  var lista = $("progresso-lista");
  if (lista) {
    lista.querySelectorAll("[data-campo]").forEach(function (dd) { dd.textContent = "Carregando..."; });
  }
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Carregando...";
  mostrarOculto("progresso-retry-btn", true);
}

function renderProgressoIndisponivel(mensagem) {
  var lista = $("progresso-lista");
  if (lista) {
    lista.querySelectorAll("[data-campo]").forEach(function (dd) { dd.textContent = "Não carregado"; });
  }
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Não carregado";
  mostrarErro("progresso-erro", mensagem);
  mostrarErro("plano-erro", mensagem);
  mostrarOculto("progresso-retry-btn", false);
}

async function carregarProgresso() {
  renderProgressoCarregando();
  ligarRetryProgresso();
  try {
    var dados = await apiFetch("/api/progress");
    renderProgresso(dados);
    mostrarErro("progresso-erro", "");
    mostrarOculto("progresso-retry-btn", true);
    return dados;
  } catch (e) {
    renderProgressoIndisponivel("Não foi possível carregar o progresso: " + e.message);
    return null;
  }
}

/* ---------------- plano, trilha, placement e SRS ---------------- */

var srsFila = [];
var srsIndice = 0;

function renderTrilha(dados) {
  var ul = $("trilha-unidades");
  if (!ul) return;
  ul.textContent = "";
  var rotulos = { concluida: "Concluída", em_andamento: "Em andamento", bloqueada: "Bloqueada" };
  var unidades = (dados && dados.units) || [];
  if (unidades.length === 0) {
    ul.appendChild(elemento("li", "vazio", "Nenhuma unidade disponível neste nível ainda."));
  }
  unidades.forEach(function (u) {
    var li = document.createElement("li");
    var titulo = elemento("span", null, (u.titulo || u.id) + " — " + (u.can_do || ""));
    var status = elemento("span", "status status-" + (u.status || ""),
      rotulos[u.status] || u.status || "");
    li.appendChild(titulo);
    li.appendChild(status);
    ul.appendChild(li);
  });
  renderUnidadeAtual(unidades);
}

/* R2 #7: cartao da unidade atual com objetivo + botao grande. */
var unidadeAtualId = null;

function renderUnidadeAtual(unidades) {
  var objetivo = $("unidade-atual-objetivo");
  var btn = $("btn-unidade-atual");
  if (!objetivo || !btn) return;
  var lista = unidades || [];
  var indice = -1;
  for (var i = 0; i < lista.length; i++) {
    if (lista[i].status === "em_andamento") { indice = i; break; }
  }
  if (indice < 0) {
    unidadeAtualId = null;
    objetivo.textContent = lista.length
      ? "Todas as unidades deste nível foram concluídas. Parabéns — você pode refazer o teste ou conversar livremente."
      : "Nenhuma unidade disponível neste nível ainda.";
    btn.classList.add("oculto");
    return;
  }
  var atual = lista[indice];
  unidadeAtualId = atual.id || null;
  objetivo.textContent = (atual.titulo || atual.id) + " — " + (atual.can_do || "");
  var jaTemConcluida = lista.some(function (u) { return u.status === "concluida"; });
  btn.textContent = (indice > 0 || jaTemConcluida) ? "Continuar unidade" : "Começar unidade";
  btn.classList.remove("oculto");
}

function comecarUnidadeAtual() {
  if (!unidadeAtualId) return;
  salvarUnidadePendenteEm(armazenamentoLocal(), unidadeAtualId);
  window.location.href = "/conversa";
}

var retryPlanoLigado = false;

function ligarRetryPlano() {
  if (retryPlanoLigado) return;
  var btn = $("plano-retry-btn");
  if (!btn) return;
  retryPlanoLigado = true;
  btn.addEventListener("click", function () { carregarPlano(); carregarProgresso(); });
}

function renderPlanoCarregando() {
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Carregando...";
  var ul = $("trilha-unidades");
  if (ul) {
    ul.textContent = "";
    ul.appendChild(elemento("li", "vazio", "Carregando..."));
  }
  mostrarOculto("plano-retry-btn", true);
}

function renderPlanoIndisponivel(mensagem) {
  var ul = $("trilha-unidades");
  if (ul) {
    ul.textContent = "";
    ul.appendChild(elemento("li", "vazio", "Não foi possível carregar a trilha."));
  }
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Não carregado";
  mostrarErro("plano-erro", mensagem);
  mostrarOculto("plano-retry-btn", false);
}

async function carregarPlano() {
  renderPlanoCarregando();
  ligarRetryPlano();
  try {
    var dados = await apiFetch("/api/learning/path");
    renderTrilha(dados);
    mostrarErro("plano-erro", "");
    mostrarOculto("plano-retry-btn", true);
    return dados;
  } catch (e) {
    renderPlanoIndisponivel("Não foi possível carregar o plano: " + e.message);
    return null;
  }
}

function valoresPlacement() {
  return PLACEMENT_TASKS.map(function (task) {
    var campo = $("placement-" + task.id);
    return campo ? campo.value : "";
  });
}

var placementEnvioTentado = false;

function atualizarContadorPlacement() {
  var faltantes = placementFaltantes(valoresPlacement());
  var contador = $("placement-contador");
  if (contador) {
    contador.textContent = faltantes.length === 0
      ? "Todas as perguntas respondidas. Pronto para enviar!"
      : "Faltam " + faltantes.length + (faltantes.length === 1 ? " pergunta" : " perguntas");
  }
  PLACEMENT_TASKS.forEach(function (task, indice) {
    var campo = $("placement-" + task.id);
    if (!campo) return;
    var falta = faltantes.indexOf(indice) >= 0;
    /* Destaque so depois da 1a tentativa de envio incompleto. */
    var destacar = falta && placementEnvioTentado;
    campo.classList.toggle("campo-incompleto", destacar);
    campo.classList.toggle("incompleto", destacar);
    if (falta) campo.setAttribute("aria-invalid", "true");
    else campo.removeAttribute("aria-invalid");
  });
  return faltantes;
}

function montarPlacement() {
  var form = $("form-placement");
  if (!form || form.childNodes.length > 0) return;
  PLACEMENT_TASKS.forEach(function (task) {
    var rotulo = document.createElement("label");
    rotulo.textContent = task.prompt_en;
    rotulo.setAttribute("for", "placement-" + task.id);
    form.appendChild(rotulo);
    var campo;
    if (task.kind === "choice") {
      campo = document.createElement("select");
      /* R2 #2: placeholder vazio selecionado — nada vem pre-marcado. */
      var placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Escolha uma alternativa";
      placeholder.selected = true;
      placeholder.disabled = true;
      campo.appendChild(placeholder);
      task.options.forEach(function (op) {
        var opt = document.createElement("option");
        opt.value = op;
        opt.textContent = op;
        campo.appendChild(opt);
      });
    } else {
      campo = document.createElement("input");
      campo.type = "text";
      campo.value = "";
    }
    campo.id = "placement-" + task.id;
    campo.required = true;
    campo.setAttribute("data-task-id", task.id);
    campo.addEventListener("input", atualizarContadorPlacement);
    campo.addEventListener("change", atualizarContadorPlacement);
    form.appendChild(campo);
  });
  atualizarContadorPlacement();
}

async function enviarPlacement() {
  montarPlacement();
  placementEnvioTentado = true;
  var faltantes = atualizarContadorPlacement();
  var respostas = PLACEMENT_TASKS.map(function (task) {
    var campo = $("placement-" + task.id);
    return { id: task.id, value: campo ? campo.value : "" };
  });
  if (faltantes.length > 0) {
    /* Nunca chama a API incompleto: destaca o que falta e resume. */
    mostrarErro(
      "placement-resumo",
      "Faltam " + faltantes.length + (faltantes.length === 1 ? " pergunta" : " perguntas")
        + ": responda todas antes de enviar."
    );
    var primeiro = $("placement-" + PLACEMENT_TASKS[faltantes[0]].id);
    if (primeiro && primeiro.focus) primeiro.focus();
    return;
  }
  mostrarErro("placement-resumo", "");
  try {
    var dados = await apiJson("/api/learning/placement", "POST", { answers: respostas });
    var painel = $("placement-resultado-painel");
    if (painel) painel.classList.remove("oculto");
    var el = $("placement-resultado");
    if (el) {
      el.textContent = "Sua estimativa de nível: " + dados.nivel
        + " (pontuação " + dados.score + " de " + PLACEMENT_TASKS.length + ")";
    }
    var explicacao = $("placement-explicacao");
    if (explicacao) {
      explicacao.textContent = "É só uma estimativa para começar: se não combinar com você, ajuste manualmente abaixo.";
    }
    var ajuste = $("placement-ajuste-nivel");
    if (ajuste) ajuste.value = dados.nivel;
    await carregarPlano();
    await carregarProgresso();
    await carregarPerfil();
  } catch (e) {
    mostrarErro("plano-erro", "Não foi possível salvar o teste de nível: " + e.message);
  }
}

function renderSrsAtual() {
  var item = srsFila[srsIndice];
  var painel = $("srs-painel");
  var vazio = $("srs-vazio");
  if (!item) {
    if (painel) painel.classList.add("oculto");
    if (vazio) {
      vazio.textContent = "Revisão concluída por hoje. Volte depois de conversar — palavras novas entram aqui.";
      vazio.classList.remove("oculto");
    }
    return;
  }
  if (painel) painel.classList.remove("oculto");
  if (vazio) vazio.classList.add("oculto");
  var en = $("srs-en");
  if (en) en.textContent = item.en || "";
  var pt = $("srs-pt");
  if (pt) { pt.textContent = item.pt || "—"; pt.classList.add("oculto"); }
  var exemplo = $("srs-exemplo");
  if (exemplo) { exemplo.textContent = item.example_en || ""; exemplo.classList.add("oculto"); }
  var virar = $("btn-virar-carta");
  if (virar) virar.classList.remove("oculto");
  var contador = $("srs-contador");
  if (contador) contador.textContent = "Palavra " + (srsIndice + 1) + " de " + srsFila.length;
}

async function carregarSrs() {
  mostrarErro("srs-erro", "");
  try {
    var fila = await apiFetch("/api/vocab/due");
    srsFila = Array.isArray(fila) ? fila : [];
    srsIndice = 0;
    if (srsFila.length === 0) {
      var painel = $("srs-painel");
      if (painel) painel.classList.add("oculto");
      var vazio = $("srs-vazio");
      if (vazio) {
        vazio.textContent = "Nada vencido por hoje. Volte depois de conversar — palavras novas entram aqui.";
        vazio.classList.remove("oculto");
      }
      return;
    }
    renderSrsAtual();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível carregar o vocabulário de hoje: " + e.message);
  }
}

async function avaliarSrs(botao) {
  var item = srsFila[srsIndice];
  if (!item) return;
  var grade = Number(botao.getAttribute("data-grade"));
  try {
    await apiJson("/api/vocab/" + item.id + "/review", "POST", { grade: grade });
    srsIndice += 1;
    renderSrsAtual();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível salvar a nota: " + e.message);
  }
}

async function initPlano() {
  ligarRetryPlano();
  ligarRetryProgresso();
  await carregarPlano();
  await carregarProgresso();
  await carregarPerfil();

  var btnPlacement = $("btn-refazer-placement");
  if (btnPlacement) {
    btnPlacement.addEventListener("click", function () {
      montarPlacement();
      var secao = $("secao-placement");
      if (secao) secao.classList.remove("oculto");
    });
  }
  /* R2: vindo do onboarding (/plano#placement), abre o teste direto. */
  if (typeof window !== "undefined" && window.location.hash.indexOf("placement") >= 0) {
    montarPlacement();
    var secaoHash = $("secao-placement");
    if (secaoHash) secaoHash.classList.remove("oculto");
  }
  var btnEnviarPlacement = $("btn-enviar-placement");
  if (btnEnviarPlacement) btnEnviarPlacement.addEventListener("click", enviarPlacement);

  var btnUnidade = $("btn-unidade-atual");
  if (btnUnidade) btnUnidade.addEventListener("click", comecarUnidadeAtual);

  var btnAjustarPlacement = $("btn-ajustar-placement");
  if (btnAjustarPlacement) {
    btnAjustarPlacement.addEventListener("click", async function () {
      var selAjuste = $("placement-ajuste-nivel");
      if (!selAjuste || !selAjuste.value) return;
      try {
        await apiJson("/api/learning/level", "PATCH", { nivel: selAjuste.value });
        await carregarPlano();
        await carregarProgresso();
        await carregarPerfil();
      } catch (e) {
        mostrarErro("plano-erro", "Não foi possível ajustar o nível: " + e.message);
      }
    });
  }

  var btnSalvarNivel = $("btn-salvar-nivel");
  if (btnSalvarNivel) {
    btnSalvarNivel.addEventListener("click", async function () {
      var sel = $("select-nivel");
      if (!sel) return;
      try {
        await apiJson("/api/learning/level", "PATCH", { nivel: sel.value });
        await carregarPlano();
        await carregarProgresso();
        await carregarPerfil();
      } catch (e) {
        mostrarErro("plano-erro", "Não foi possível mudar o nível: " + e.message);
      }
    });
  }

  var btnEstudar = $("btn-estudar-vocab");
  if (btnEstudar) btnEstudar.addEventListener("click", carregarSrs);

  var btnVirar = $("btn-virar-carta");
  if (btnVirar) {
    btnVirar.addEventListener("click", function () {
      var pt = $("srs-pt");
      if (pt) pt.classList.remove("oculto");
      var exemplo = $("srs-exemplo");
      if (exemplo) exemplo.classList.remove("oculto");
      btnVirar.classList.add("oculto");
    });
  }
  document.querySelectorAll("#srs-notas button[data-grade]").forEach(function (botao) {
    botao.addEventListener("click", function () { avaliarSrs(botao); });
  });
}

/* ---------------- inicio (home, R2) ---------------- */

async function initHome() {
  var btnRetry = $("home-retry-btn");
  if (btnRetry) {
    btnRetry.addEventListener("click", function () { window.location.reload(); });
  }
  async function buscar(caminho) {
    try { return await apiFetch(caminho); } catch (e) { return null; }
  }
  var resultados = await Promise.all([
    buscar("/api/auth/me"),
    buscar("/api/learning/profile"),
    buscar("/api/progress"),
    buscar("/api/sessions"),
  ]);
  var me = resultados[0];
  var perfil = resultados[1];
  var progresso = resultados[2];
  var sessoes = resultados[3];

  var nome = "";
  if (perfil && perfil.prefs) {
    nome = primeiroNome(perfil.prefs.display_name, me && me.email);
  }
  if (!nome && me) nome = primeiroNome(me.nome, me.email);
  var saudacao = $("home-saudacao");
  if (saudacao) saudacao.textContent = nome ? ("Olá, " + nome + "!") : "Olá!";

  var nivelEl = $("home-nivel");
  if (nivelEl) {
    if (perfil) nivelEl.textContent = rotuloNivelPerfil(perfil);
    else if (progresso && progresso.nivel) nivelEl.textContent = "Nível atual: " + progresso.nivel;
    else nivelEl.textContent = "Nível ainda não definido";
  }
  var p = pickProgress(progresso || {});
  var streakEl = $("home-streak");
  if (streakEl) {
    streakEl.textContent = progresso
      ? (p.streak + (p.streak === 1 ? " dia" : " dias"))
      : "Não carregado";
  }

  var recTexto = $("home-recomendado-texto");
  var recLink = $("home-recomendado-link");
  var due = progresso ? Number(pickProgress(progresso).due) || 0 : 0;
  if (recTexto && recLink) {
    if (due > 0) {
      recTexto.textContent = "Você tem " + due + (due === 1 ? " frase" : " frases")
        + " para revisar hoje. Um pouquinho por dia fixa mais que maratonas.";
      recLink.href = "/plano";
      recLink.textContent = "Revisar frases de hoje";
    } else {
      recTexto.textContent = "Que tal uma conversa curta com a Mia para aquecer? Poucos minutos já contam.";
      recLink.href = "/conversa";
      recLink.textContent = "Fazer uma conversa curta";
    }
  }

  if (Array.isArray(sessoes) && sessoes.length > 0) {
    var ultima = sessoes[0];
    var cartao = $("home-ultima-sessao-cartao");
    var texto = $("home-ultima-sessao-texto");
    var link = $("home-ultima-sessao-link");
    if (cartao && texto && link) {
      var quando = "";
      var dataBruta = ultima.atualizado_em || ultima.criado_em;
      if (dataBruta) {
        var data = new Date(dataBruta);
        if (!isNaN(data.getTime())) quando = " — " + data.toLocaleDateString("pt-BR");
      }
      texto.textContent = (ultima.titulo || ("Conversa " + ultima.id)) + quando;
      link.href = "/conversa";
      link.addEventListener("click", function () {
        persistirSessaoSelecionada(Number(ultima.id));
      });
      cartao.classList.remove("oculto");
    }
  }

  if (!perfil && !progresso) {
    mostrarErro("home-erro", "Não foi possível carregar o início. Tente de novo.");
    mostrarOculto("home-retry-btn", false);
  } else {
    mostrarErro("home-erro", "");
    mostrarOculto("home-retry-btn", true);
  }
}

/* ---------------- onboarding (R2) ---------------- */

function coletarOnboarding() {
  var corpo = {};
  var nomeEl = $("onboarding-nome");
  if (nomeEl && nomeEl.value.trim()) corpo.display_name = nomeEl.value.trim();
  var objetivoEl = $("onboarding-objetivo");
  if (objetivoEl && objetivoEl.value) corpo.goal = objetivoEl.value;
  var famEl = $("onboarding-familiaridade");
  if (famEl && famEl.value) corpo.familiarity = famEl.value;
  var apoioEl = $("onboarding-apoio");
  if (apoioEl && apoioEl.value !== "") corpo.pt_support = apoioEl.value === "1";
  var nivelEl = $("onboarding-nivel");
  if (nivelEl && nivelEl.value) corpo.provisional_level = nivelEl.value;
  return corpo;
}

async function salvarOnboarding(corpo) {
  return apiJson("/api/learning/onboarding", "POST", corpo || {});
}

async function testarMicrofoneOnboarding() {
  var status = $("microfone-status");
  function dizer(texto) { if (status) status.textContent = texto; }
  if (typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia) {
    dizer(mensagemSemMicrofone());
    return;
  }
  dizer("Pedindo permissão do microfone…");
  try {
    var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach(function (trilha) { trilha.stop(); });
    dizer("Microfone liberado. Quando for conversar, é só gravar — sua fala aparece em texto para você conferir antes de enviar.");
  } catch (e) {
    dizer("Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo — ou use o teclado para escrever nas conversas.");
  }
}

async function initOnboarding() {
  /* Preenche o que ja existir (voltar ao onboarding nao apaga nada). */
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs) {
      var prefs = perfil.prefs;
      var nomeEl = $("onboarding-nome");
      if (nomeEl && prefs.display_name) nomeEl.value = prefs.display_name;
      var objEl = $("onboarding-objetivo");
      if (objEl && prefs.goal) objEl.value = prefs.goal;
      var famEl = $("onboarding-familiaridade");
      if (famEl && prefs.familiarity) famEl.value = prefs.familiarity;
      var apoioEl = $("onboarding-apoio");
      if (apoioEl && prefs.pt_support !== undefined) {
        apoioEl.value = prefs.pt_support ? "1" : "0";
      }
    }
  } catch (e) { /* sem perfil: formulario em branco, tudo opcional */ }

  var btnMic = $("btn-permitir-microfone");
  if (btnMic) btnMic.addEventListener("click", testarMicrofoneOnboarding);

  var btnTeste = $("btn-onboarding-teste");
  if (btnTeste) {
    btnTeste.addEventListener("click", async function () {
      mostrarErro("onboarding-erro", "");
      try {
        /* Salva o que foi preenchido e marca o onboarding como feito
         * p/ o guarda nao devolver o aluno do Plano p/ ca. */
        await salvarOnboarding(coletarOnboarding());
        window.location.href = "/plano#placement";
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível salvar suas respostas: " + e.message);
      }
    });
  }

  var btnPular = $("btn-pular-onboarding");
  if (btnPular) {
    btnPular.addEventListener("click", async function () {
      mostrarErro("onboarding-erro", "");
      try {
        await salvarOnboarding({});
        window.location.href = "/";
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível concluir agora: " + e.message);
      }
    });
  }

  var form = $("form-onboarding");
  if (form) {
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("onboarding-erro", "");
      try {
        await salvarOnboarding(coletarOnboarding());
        window.location.href = "/";
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível começar agora: " + e.message);
      }
    });
  }
}

/* ---------------- inicializacao por pagina ---------------- */

async function init() {
  var btnSair = $("btn-sair");
  if (btnSair) btnSair.addEventListener("click", sair);

  if ($("form-login") || $("form-registro")) {
    await initLogin();
    return;
  }
  if (!(await requireLogin())) return;

  /* R2: onboarding pendente redireciona (exceto na propria pagina). */
  if ($("form-onboarding")) {
    await initOnboarding();
    return;
  }
  if (!(await exigirOnboardingConcluido())) return;

  if ($("home-saudacao")) await initHome();
  if ($("chat-messages")) await initChat();
  if ($("trilha-unidades")) await initPlano();
  else if ($("progresso-lista")) { ligarRetryProgresso(); await carregarProgresso(); }
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    CONFIANCA_MINIMA: CONFIANCA_MINIMA,
    sttNeedsConfirmation: sttNeedsConfirmation,
    canSendTranscript: canSendTranscript,
    shouldAutoplayTutor: shouldAutoplayTutor,
    autoplayDecisionText: autoplayDecisionText,
    confidencePercent: confidencePercent,
    pickProgress: pickProgress,
    PLACEMENT_TASKS: PLACEMENT_TASKS,
    RASCUNHO_MENSAGEM_CHAVE: RASCUNHO_MENSAGEM_CHAVE,
    RASCUNHO_TRANSCRICAO_CHAVE: RASCUNHO_TRANSCRICAO_CHAVE,
    AUTOPLAY_CHAVE: AUTOPLAY_CHAVE,
    SESSAO_SELECIONADA_CHAVE: SESSAO_SELECIONADA_CHAVE,
    lerTextoArmazenado: lerTextoArmazenado,
    salvarTextoArmazenado: salvarTextoArmazenado,
    serializarRascunhoTranscricao: serializarRascunhoTranscricao,
    parseRascunhoTranscricao: parseRascunhoTranscricao,
    salvarRascunhoTranscricaoEm: salvarRascunhoTranscricaoEm,
    lerAutoplayEm: lerAutoplayEm,
    salvarAutoplayEm: salvarAutoplayEm,
    lerSessaoSelecionadaEm: lerSessaoSelecionadaEm,
    UNIDADE_PENDENTE_CHAVE: UNIDADE_PENDENTE_CHAVE,
    salvarUnidadePendenteEm: salvarUnidadePendenteEm,
    lerUnidadePendenteEm: lerUnidadePendenteEm,
    limparUnidadePendenteEm: limparUnidadePendenteEm,
    rotuloNivelPerfil: rotuloNivelPerfil,
    primeiroNome: primeiroNome,
    placementFaltantes: placementFaltantes,
    placementCompleto: placementCompleto,
  };
}
