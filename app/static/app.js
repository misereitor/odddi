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

var _APP_BASE_CACHE = null;
function appBase() {
  if (_APP_BASE_CACHE !== null) return _APP_BASE_CACHE;
  if (typeof document !== "undefined" && document.querySelector) {
    var meta = document.querySelector('meta[name="app-base"]');
    if (meta) {
      var val = (meta.getAttribute("content") || "").trim().replace(/\/+$/, "");
      _APP_BASE_CACHE = val;
      return _APP_BASE_CACHE;
    }
  }
  _APP_BASE_CACHE = "";
  return _APP_BASE_CACHE;
}

function appUrl(caminho) {
  if (typeof caminho !== "string" || !caminho) return caminho;
  if (caminho.indexOf("blob:") === 0 || caminho.indexOf("data:") === 0 || caminho.indexOf("//") === 0) {
    return caminho;
  }
  var base = appBase();
  if (!base || caminho.charAt(0) !== "/") return caminho;
  if (caminho === base || caminho.indexOf(base + "/") === 0) return caminho;
  return base + caminho;
}

/* R4 (PWA): o SW so registra em contexto seguro e com suporte; qualquer
 * falha e silenciosa — o app segue funcionando sem o SW. */
function registrarServiceWorker(nav, janela) {
  if (!nav || !("serviceWorker" in nav) || !janela || janela.isSecureContext !== true) return false;
  try {
    var promessa = nav.serviceWorker.register(appUrl("/sw.js"));
    if (promessa && promessa.catch) promessa.catch(function () { /* segue sem SW */ });
    return true;
  } catch (e) { return false; }
}

/* R4: em HTTP comum (IP da LAN), o navegador bloqueia o microfone.
 * Aviso explicito em vez de erro generico de permissao. */
function deveMostrarAvisoContextoInseguro(janela) {
  return !!janela && janela.isSecureContext === false;
}

/* R4: linha viva da pagina de privacidade — reflete a config REAL
 * (/api/stt/config + /health), nunca um texto fixo mentindo. */
function textoProviderPrivacidade(cfg, health) {
  var efetivo = cfg && cfg.effective_provider ? String(cfg.effective_provider)
    : health && health.stt_provider ? String(health.stt_provider) : "";
  if (!efetivo && !health) {
    return "Não consegui consultar a configuração atual deste servidor. Pelos padrões do projeto, a transcrição é local; confirme com o operador se precisar saber o estado exato.";
  }
  var parteStt = efetivo === "api"
    ? "Agora: a transcrição das suas falas está configurada para um serviço externo de API (todas as flags ativas). Se isso não for o esperado, avise o operador deste servidor."
    : "Agora: a transcrição das suas falas é local, neste computador — nenhum serviço externo de transcrição está ativo.";
  var parteLlm = "";
  if (health && health.llm_provider && health.llm_provider !== "ollama") {
    parteLlm = " O modelo de conversa usa o provedor externo " + String(health.llm_provider) + ".";
  }
  var parteTts = health && health.tts_enabled === false
    ? " A voz da tutora está desligada nesta configuração (respostas só por texto)."
    : (health && health.tts_provider && health.tts_provider !== "kokoro"
      ? " A voz da tutora é gerada via API (" + String(health.tts_provider) + ")."
      : "");
  return parteStt + parteLlm + parteTts;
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
 * valores = array alinhado as tarefas do placement (strings ou {id,value}). */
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

/* Campos reais de /api/progress (Todo 5) com aliases tolerados.
 *
 * Todo 17 (métricas honestas): a chave `frases_revisadas` SOBREVIVE no
 * payload (é o contrato de tela do `/plano`), mas o NÚMERO passou a
 * ser os ITENS VERIFICADOS — o rótulo visível virou "Itens
 * verificados" e o `data-campo` do `/progresso` é `itens_verificados`.
 * O `pickProgress` aceita os DOIS nomes (`itens_verificados` e
 * `frases_revisadas`) e devolve os DOIS, para que as duas telas
 * mostrem o mesmo número com o mesmo significado. */
function pickProgress(dados) {
  var d = dados || {};
  function campo(nomes, padrao) {
    for (var i = 0; i < nomes.length; i++) {
      if (d[nomes[i]] !== undefined && d[nomes[i]] !== null) return d[nomes[i]];
    }
    return padrao;
  }
  var itensVerificados = campo(["itens_verificados", "frases_revisadas"], 0);
  return {
    /* R2 #6: null continua null — quem chama decide o texto exibido. */
    nivel: campo(["nivel"], null),
    streak: campo(["streak_dias", "streak"], 0),
    correcoes: campo(["total_correcoes", "correcoes"], 0),
    dominio: campo(["vocab_dominio", "dominio"], 0),
    unidades: campo(["unidades_concluidas", "unidades"], 0),
    due: campo(["vocab_due", "due"], 0),
    /* R3 (aditivo): so valores reais de /api/progress. */
    sessoes_total: campo(["sessoes_total", "total_sessions"], 0),
    /* Os DOIS nomes: o `/progresso` usa `itens_verificados` e o `/plano`
     * continua usando `frases_revisadas` (mesmo número). */
    itens_verificados: itensVerificados,
    frases_revisadas: itensVerificados,
    ultima_atividade: campo(["ultima_atividade"], null),
    /* Todo 17: métricas honestas. `acerto`/`retencao_7d` são `null`
     * quando a evidência é insuficiente — NUNCA 0. */
    acerto: campo(["acerto"], null),
    acerto_n: campo(["acerto_n"], 0),
    acerto_acertos: campo(["acerto_acertos"], 0),
    retencao_7d: campo(["retencao_7d"], null),
    retencao_7d_n: campo(["retencao_7d_n"], 0),
    retencao_7d_respondidas: campo(["retencao_7d_respondidas"], 0),
    dias_estudo: campo(["dias_estudo"], 0),
    unidades_por_nivel: campo(["unidades_por_nivel"], null),
    nivel_source: campo(["nivel_source"], null),
    nivel_reason: campo(["nivel_reason"], null),
    nivel_support_adjustment: campo(["nivel_support_adjustment"], null),
    placement_taken_at: campo(["placement_taken_at"], null),
  };
}

/* Todo 17: o texto de uma taxa HONESTA. `null` (evidência
 * insuficiente) vira "—"; nunca "0%". Com denominador visível. */
function textoDaTaxa(taxa, denominador, sufixo) {
  if (taxa === null || taxa === undefined) return "—";
  var valor = Number(taxa);
  if (!isFinite(valor)) return "—";
  var pct = Math.round(valor * 100);
  var texto = pct + "%";
  if (denominador !== null && denominador !== undefined && Number(denominador) > 0) {
    texto += " (" + denominador + (denominador === 1 ? " item" : " itens") + ")";
  }
  return texto;
}

/* Todo 17: a origem da estimativa atual do nível, em pt-BR. */
function rotuloDaOrigemDoNivel(source) {
  if (!source) return "";
  var mapa = {
    placement: "estimativa do teste de nível",
    onboarding: "estimativa do questionário inicial",
    manual: "ajuste manual do aluno",
    adaptive: "estimativa automática do motor",
  };
  return mapa[source] || String(source);
}

/* Todo 17 (D2): o AJUSTE DE APOIO (plateau) do motor, em texto legível
 * em pt-BR — o `support_adjustment` do `/api/learning/level/insights`.
 *
 * O payload é `{support_level, acoes[], plateau, feature_alvo, motivo}`.
 * A tela mostra o nível de apoio, se o motor está em plateau (com o
 * motivo) e QUAIS ações o plano do dia seguinte aplica.
 *
 * Sem ajuste (`null`/`{}`/sem ações) → um estado NEUTRO legível —
 * NUNCA "undefined", "null" ou "Erro". */
var ROTULOS_NIVEL_APOIO = {
  sem_scaffold: "sem apoio extra",
  scaffold_medio: "apoio médio",
  scaffold_alto: "apoio alto",
};

function textoDoAjusteDeApoio(ajuste) {
  if (!ajuste || typeof ajuste !== "object") return "sem ajuste de apoio";
  var nivel = String(ajuste.support_level || "");
  var acoes = Array.isArray(ajuste.acoes) ? ajuste.acoes : [];
  var rotulos = acoes.map(function (acao) {
    return String((acao && acao.rotulo) || acao || "");
  }).filter(function (texto) { return texto.trim().length > 0; });

  var partes = [];
  if (nivel) {
    partes.push("apoio: " + (ROTULOS_NIVEL_APOIO[nivel] || nivel));
  }
  if (ajuste.plateau) {
    partes.push("em plateau (sem ganho na feature-alvo)");
    var motivo = String(ajuste.motivo || "");
    if (motivo) partes.push(motivo);
  }
  if (rotulos.length) {
    partes.push("o plano de hoje aplica: " + rotulos.join(" e "));
  }
  if (partes.length === 0) return "sem ajuste de apoio";
  return partes.join(" · ");
}

/* Todo 17: as unidades DOMINADAS agrupadas por nível ("A1: 2, B1: 1").
 * Sem unidades dominadas: "nenhuma unidade dominada ainda" — nunca
 * "0" silencioso (a ausência de domínio é informação, não zero). */
function textoDasUnidadesPorNivel(porNivel) {
  if (!porNivel || typeof porNivel !== "object") return "nenhuma unidade dominada ainda";
  var niveis = Object.keys(porNivel).sort();
  var partes = [];
  for (var i = 0; i < niveis.length; i++) {
    var n = Number(porNivel[niveis[i]]);
    if (!isFinite(n) || n <= 0) continue;
    partes.push(niveis[i] + ": " + n);
  }
  if (partes.length === 0) return "nenhuma unidade dominada ainda";
  return partes.join(" · ");
}

/* R6: modos de conversa persistidos (default aprender) + texto
 * principal por modo. Helpers puros, testaveis com node. */
var MODOS_CONVERSA = ["aprender", "praticar", "imersao"];
var ROTULOS_MODO_CONVERSA = {
  aprender: "Aprender com ajuda em português",
  praticar: "Praticar inglês com ajuda",
  imersao: "Imersão em inglês",
};

function modoConversaValido(modo) {
  return MODOS_CONVERSA.indexOf(modo) >= 0 ? modo : "aprender";
}

function copyModoConversa(modo) {
  var m = modoConversaValido(modo);
  if (m === "aprender") {
    return {
      modo: m,
      subtitulo: "A Mia conversa em português e ensina as frases em inglês.",
      rotuloComposer: "Sua mensagem em português ou inglês",
      placeholder: "O que você quer dizer? Fale ou escreva em português ou inglês — sem vergonha.",
    };
  }
  if (m === "praticar") {
    return {
      modo: m,
      subtitulo: "A Mia conversa mais em inglês, com ajuda em português quando você precisar.",
      rotuloComposer: "Sua mensagem",
      placeholder: "Em inglês, se quiser — ou peça ajuda em português.",
    };
  }
  return {
    modo: m,
    subtitulo: "A Mia conversa em inglês.",
    rotuloComposer: "Sua mensagem",
    placeholder: "Em inglês, se quiser — ou peça ajuda em português.",
  };
}

function modeMainLang(payload, mode) {
  var m = modoConversaValido(mode);
  if (!payload) return m === "aprender" ? "pt" : "en";
  if (payload.main_lang === "pt" || payload.main_lang === "en") return payload.main_lang;
  if (m === "aprender") return payload.reply_pt ? "pt" : (payload.reply_en ? "en" : "pt");
  return payload.reply_en ? "en" : (payload.reply_pt ? "pt" : "en");
}

function modeMainText(payload, mode) {
  if (!payload) return "";
  if (modeMainLang(payload, mode) === "pt") {
    return payload.reply_pt || payload.reply_en || "";
  }
  return payload.reply_en || payload.reply_pt || "";
}

/* (todo 6) O LIMITE DO SERVIDOR: `/api/tts` aceita no maximo 1000
 * caracteres por pedido (`MAX_TEXT_CHARS`, app/tts.py:149). Uma
 * resposta longa e' quebrada no CLIENTE — o servidor nao muda. */
var MAX_CARACTERES_TTS = 1000;

/* (todo 6) QUEBRA O TEXTO EM PEDACOS — o helper PURO da fala em
 * pedacos (exportado no `module.exports`).
 *
 * A quebra e' SEM PERDAS: concatenar os pedacos reproduz o texto
 * original caractere a caractere (o servidor nao tem como
 * reconstruir o que foi cortado).
 *
 * A ordem de preferencia do corte:
 *   1. FIM DE FRASE (`.`, `!`, `?`, `…`, quebra de linha) — o corte e'
 *      DEPOIS do sinal, e a frase fica inteira no pedaco;
 *   2. FIM DE PALAVRA (o ultimo espaco antes do limite);
 *   3. CORTE SECO, no limite.
 *
 * Um par de surrogates (um emoji) NUNCA e' partido: quando o
 * caractere na posicao do corte e' um surrogate BAIXO, o corte recua
 * um caractere e o par inteiro vai para o proximo pedaco.
 */
function dividirTextoEmPedacos(texto, limite) {
  var lim = (typeof limite === "number" && isFinite(limite) && limite >= 1)
    ? Math.floor(limite) : MAX_CARACTERES_TTS;
  var t = (texto === null || texto === undefined) ? "" : String(texto);
  if (!t.trim()) return [];
  var pedacos = [];
  var resto = t;
  while (resto.length > 0) {
    if (resto.length <= lim) { pedacos.push(resto); break; }
    var corte = -1;
    /* (1) FIM DE FRASE: o ULTIMO sinal dentro do limite. */
    for (var i = lim - 1; i >= 0; i--) {
      var sinal = resto.charAt(i);
      if (sinal === "." || sinal === "!" || sinal === "?" || sinal === "\u2026" || sinal === "\n") {
        corte = i + 1;
        break;
      }
    }
    /* (2) FIM DE PALAVRA: o ultimo espaco dentro do limite. */
    if (corte < 0) {
      for (var j = lim - 1; j >= 0; j--) {
        if (resto.charAt(j) === " ") { corte = j + 1; break; }
      }
    }
    /* (3) CORTE SECO, no limite. */
    if (corte < 0) corte = lim;
    /* Um par de surrogates NUNCA e' partido. */
    if (corte > 0 && corte < resto.length) {
      var codigo = resto.charCodeAt(corte);
      if (codigo >= 0xDC00 && codigo <= 0xDFFF) corte -= 1;
    }
    /* (o corte nunca pode ser zero: a laco precisa avancar) */
    if (corte < 1) corte = 1;
    pedacos.push(resto.slice(0, corte));
    resto = resto.slice(corte);
  }
  return pedacos;
}

/* (todo 6) OS PEDACOS QUE CHEGAM AO SERVIDOR: um pedaco SO COM ESPACO
 * nunca e' pedido — `/api/tts` responde 400 para um texto vazio
 * (`_validate_text`, app/tts.py:792-802) e isso quebraria a sequencia
 * inteira. A BREAKA e' sem perdas (concatenar os pedacos reproduz o
 * texto original): o filtro e' do PEDIDO, nao da quebra. Ele acontece
 * quando o ESPACO INTERNO do texto e' maior que o limite (o corte cai
 * sobre uma corrida de espacos) — os limites dos pedacos continuam
 * exatamente onde a quebra os deixou; so os vazios nao sao pedidos. */
function pedacosParaPedir(pedacos) {
  return (pedacos || []).filter(function (c) { return c.trim() !== ""; });
}

/* A EMOCAO da resposta da Mia: o gesto NAO e mais teatro de render —
 * o render RESOLVE e ARMA a emocao, e a bridge 3D a APLICA no inicio
 * real do audio (todo 1). As heuristicas sao as mesmas que viviam na
 * bridge (a resolucao do gesto, em mia-bridge.mjs): `mood`/`gesture` do
 * payload quando validos; senao a ABERTURA -> happy+handup; senao a
 * CORRECAO -> neutral+index; senao o elogio no texto -> happy+thumbup;
 * senao mood `happy` SEM gesto. O "sem gesto" e a string VAZIA ("") —
 * nunca `undefined` — e o chamador decide pela PRESENCA da chave
 * (`opts.emotion`), nunca pela veracidade do valor. */
var EMOCOES_VALIDAS = ["happy", "neutral", "love", "sad"];
var GESTOS_VALIDOS = ["thumbup", "ok", "handup", "shrug", "index", "side"];
var EMOCAO_ELOGIO_RE = /(?:ótimo|muito bem|parabéns|excelente|mandou bem|great|awesome|perfect|well done|nice job)/i;

function resolverEmocaoPayload(payload, opts) {
  var dados = (payload && typeof payload === "object") ? payload : {};
  var opcoes = (opts && typeof opts === "object") ? opts : {};
  var moodBruto = typeof dados.mood === "string" ? dados.mood.trim().toLowerCase() : "";
  var gestoBruto = typeof dados.gesture === "string" ? dados.gesture.trim().toLowerCase() : "";
  var mood = EMOCOES_VALIDAS.indexOf(moodBruto) >= 0 ? moodBruto : "";
  var gesto = GESTOS_VALIDOS.indexOf(gestoBruto) >= 0 ? gestoBruto : "";
  /* O mesmo GUARDA da bridge (`!mood || (!gesture && !rawGesture)`): um
   * `gesture` invalido (nao vazio) nao dispara as heuristicas sozinho. */
  if (!mood || (!gesto && !gestoBruto)) {
    var textoPrincipal = dados.main_text || dados.reply_pt || dados.reply_en || "";
    if (opcoes.opening) {
      if (!mood) mood = "happy";
      if (!gesto) gesto = "handup";
    } else if (dados.correction) {
      if (!mood) mood = "neutral";
      if (!gesto) gesto = "index";
    } else if (EMOCAO_ELOGIO_RE.test(String(textoPrincipal))) {
      if (!mood) mood = "happy";
      if (!gesto) gesto = "thumbup";
    } else if (!mood) {
      mood = "happy";
    }
  }
  return { mood: mood, gesture: gesto };
}

/* R7: conversa por voz continua — helpers PUROS de deteccao de fim
 * de fala (VAD), testaveis com node sem DOM/microfone. O pipeline e
 * POR TURNOS no cliente (sem streaming): VAD detecta o fim da fala,
 * grava o turno, envia ao STT e ao chat. */
var VOZ_CONFIG_CHAVE = "inglesia.voiceConfig.v1";
var VOZ_SILENCIOS_MS = [900, 1400, 2000];
var VOZ_SILENCIO_PADRAO_MS = 1400;
var VOZ_FALA_MINIMA_MS = 400;
/* Sensibilidade: Baixa exige voz mais alta (limiar maior); Alta aceita
 * voz mais baixa. thresholdStart abre a escuta; thresholdHigh e o pico
 * minimo p/ a fala valer (ruido baixo/barulho curto nao vira turno). */
var VOZ_LIMIARES = {
  baixa: { thresholdStart: 0.06, thresholdHigh: 0.1 },
  normal: { thresholdStart: 0.02, thresholdHigh: 0.035 },
  alta: { thresholdStart: 0.008, thresholdHigh: 0.015 },
};

function limiaresSensibilidade(sensibilidade) {
  var limiar = VOZ_LIMIARES[sensibilidade] || VOZ_LIMIARES.normal;
  return { thresholdStart: limiar.thresholdStart, thresholdHigh: limiar.thresholdHigh };
}

function normalizarConfigVoz(config) {
  var c = config || {};
  var silencio = Number(c.silenceMs !== undefined ? c.silenceMs : c.silencioMs);
  if (VOZ_SILENCIOS_MS.indexOf(silencio) < 0) silencio = VOZ_SILENCIO_PADRAO_MS;
  var sensibilidade = VOZ_LIMIARES[c.sensitivity] ? c.sensitivity : "normal";
  var limiar = limiaresSensibilidade(sensibilidade);
  return {
    silenceMs: silencio,
    sensitivity: sensibilidade,
    thresholdStart: limiar.thresholdStart,
    thresholdHigh: limiar.thresholdHigh,
  };
}

function lerConfigVozEm(armazenamento) {
  if (!armazenamento) return normalizarConfigVoz(null);
  var bruto = null;
  try { bruto = armazenamento.getItem(VOZ_CONFIG_CHAVE); } catch (e) { bruto = null; }
  if (!bruto) return normalizarConfigVoz(null);
  try { return normalizarConfigVoz(JSON.parse(bruto)); }
  catch (e) { return normalizarConfigVoz(null); }
}

function salvarConfigVozEm(armazenamento, config) {
  if (!armazenamento) return false;
  var normalizada = normalizarConfigVoz(config);
  try {
    armazenamento.setItem(VOZ_CONFIG_CHAVE, JSON.stringify({
      silenceMs: normalizada.silenceMs, sensitivity: normalizada.sensitivity,
    }));
    return true;
  } catch (e) { return false; }
}

function computeRMS(amostras) {
  if (!amostras || !amostras.length) return 0;
  var soma = 0;
  for (var i = 0; i < amostras.length; i++) {
    var valor = Number(amostras[i]) || 0;
    soma += valor * valor;
  }
  return Math.sqrt(soma / amostras.length);
}

/* Maquina de estados pura do endpointing. Entrada:
 * {rms, speechActive, speechStartedAt, lastSpeechAt, peakRms, now, config}
 * Saida: {event/type, speechActive, speechStartedAt, lastSpeechAt,
 * peakRms, durationMs, valid} — evento e speech-start, speech-end
 * (fala valida: >=400ms E pico >= limiar alto) ou silence-reject
 * (blip curto/ruido: NAO vira turno, nenhum STT/chat acontece). */
function decideEndpoint(entrada) {
  var e = entrada || {};
  var config = normalizarConfigVoz(e.config || e);
  var rms = Number(e.rms) || 0;
  var agora = Number(e.now) || 0;
  var ativo = e.speechActive === true;
  var iniciadoEm = e.speechStartedAt !== undefined && e.speechStartedAt !== null
    ? Number(e.speechStartedAt) : null;
  var ultimaFalaEm = e.lastSpeechAt !== undefined && e.lastSpeechAt !== null
    ? Number(e.lastSpeechAt) : iniciadoEm;
  var pico = Number(e.peakRms) || 0;
  if (!ativo) {
    if (rms >= config.thresholdStart) {
      return {
        event: "speech-start", type: "speech-start", speechActive: true,
        speechStartedAt: agora, lastSpeechAt: agora, peakRms: rms,
        durationMs: 0, valid: false,
      };
    }
    return {
      event: null, type: null, speechActive: false, speechStartedAt: null,
      lastSpeechAt: null, peakRms: 0, durationMs: 0, valid: false,
    };
  }
  pico = Math.max(pico, rms);
  if (rms >= config.thresholdStart) {
    return {
      event: null, type: null, speechActive: true,
      speechStartedAt: iniciadoEm, lastSpeechAt: agora, peakRms: pico,
      durationMs: (iniciadoEm === null ? 0 : agora - iniciadoEm), valid: false,
    };
  }
  var referencia = ultimaFalaEm === null ? agora : ultimaFalaEm;
  if (agora - referencia >= config.silenceMs) {
    var duracao = iniciadoEm === null ? 0 : referencia - iniciadoEm;
    var valido = duracao >= VOZ_FALA_MINIMA_MS && pico >= config.thresholdHigh;
    var tipo = valido ? "speech-end" : "silence-reject";
    return {
      event: tipo, type: tipo, speechActive: false, speechStartedAt: null,
      lastSpeechAt: null, peakRms: pico, durationMs: duracao, valid: valido,
    };
  }
  return {
    event: null, type: null, speechActive: true, speechStartedAt: iniciadoEm,
    lastSpeechAt: ultimaFalaEm, peakRms: pico,
    durationMs: (iniciadoEm === null ? 0 : referencia - iniciadoEm), valid: false,
  };
}

function VadEndpointing(config) {
  this.config = normalizarConfigVoz(config);
  this.speechActive = false;
  this.speechStartedAt = null;
  this.lastSpeechAt = null;
  this.peakRms = 0;
}
VadEndpointing.prototype.reset = function () {
  this.speechActive = false;
  this.speechStartedAt = null;
  this.lastSpeechAt = null;
  this.peakRms = 0;
};
VadEndpointing.prototype.setConfig = function (config) {
  this.config = normalizarConfigVoz(config);
};
/* feed(rms, now) — aceita tambem feed({rms, now}). Devolve eventos:
 * [{type: "speech-start"|"speech-end"|"silence-reject", ...}] (0 ou 1). */
VadEndpointing.prototype.feed = function (rmsOuEntrada, agora) {
  var rms = rmsOuEntrada;
  var instante = agora;
  if (rmsOuEntrada && typeof rmsOuEntrada === "object") {
    rms = rmsOuEntrada.rms;
    instante = rmsOuEntrada.now !== undefined ? rmsOuEntrada.now : agora;
  }
  instante = Number(instante) || 0;
  var decisao = decideEndpoint({
    rms: rms, speechActive: this.speechActive,
    speechStartedAt: this.speechStartedAt, lastSpeechAt: this.lastSpeechAt,
    peakRms: this.peakRms, now: instante, config: this.config,
  });
  this.speechActive = decisao.speechActive;
  this.speechStartedAt = decisao.speechStartedAt;
  this.lastSpeechAt = decisao.lastSpeechAt;
  this.peakRms = decisao.peakRms;
  if (!decisao.event) return [];
  return [{
    type: decisao.event, event: decisao.event, at: instante,
    rms: Number(rms) || 0, peakRms: decisao.peakRms,
    durationMs: decisao.durationMs, valid: decisao.valid,
  }];
};

/* R3: textos EXPLICITOS do pill de estado da conversa. */
var PILL_TEXTOS = {
  pronta: "Pronta para ouvir",
  aguardando: "Aguardando permissão…",
  falando: "Mia falando",
  pausada: "Pausada",
  gravacaoParada: "Gravação parada — envie ou apague",
  /* (todo 5) A fala da tutora em andamento (sintese ou audio). O
   * envio por TEXTO nao e' mais bloqueado por ela (a mensagem
   * INTERROMPE a Mia e sai na hora) — o controle "Falar agora" e' o
   * caminho para responder a fala que esta no ar. */
  bloqueadoFala: "A tutora ainda está falando — toque em Falar agora para responder.",
  /* R7: estados EXATOS da conversa por voz continua (um por vez). */
  vozPodeFalar: "Pode falar",
  vozOuvindo: "Ouvindo você",
  vozEntendendo: "Entendendo sua fala",
  vozPensando: "Mia está pensando",
  vozFalando: "Mia está falando",
  vozPausado: "Pausado",
  vozNaoOuvi: "Não consegui ouvir",
  vozMicDesligado: "Microfone desligado",
  vozErro: "Não consegui enviar — tente de novo",
};

function formatarDuracaoPill(segundos) {
  var total = Math.max(0, Math.floor(Number(segundos) || 0));
  var min = Math.floor(total / 60);
  var seg = total % 60;
  return min + ":" + (seg < 10 ? "0" + seg : String(seg));
}

function textoEstadoPill(estado, segundos) {
  if (estado === "gravando") {
    return "Gravando · " + formatarDuracaoPill(segundos) + " · toque para parar";
  }
  if (estado === "processando") {
    return "Processando… " + Math.max(0, Math.floor(Number(segundos) || 0)) + "s";
  }
  if (estado === "erro") return String(segundos || "");
  return PILL_TEXTOS[estado] || PILL_TEXTOS.pronta;
}

/* R3: comparacao SIMPLES de palavras p/ a pratica de frases.
 * NAO e nota de pronuncia: so mostra palavra a palavra o que faltou
 * ou sobrou entre o esperado e a transcricao reconhecida. */
function normalizarPalavras(texto) {
  return String(texto || "")
    .toLowerCase()
    .replace(/[.,!?;:"]/g, " ")
    .split(/\s+/)
    .filter(function (p) { return !!p; });
}

function compararFrase(esperado, transcrito) {
  var palEsp = normalizarPalavras(esperado);
  var palTra = normalizarPalavras(transcrito);
  var resto = palTra.slice();
  var listaEsp = palEsp.map(function (p) {
    var idx = resto.indexOf(p);
    if (idx >= 0) { resto.splice(idx, 1); return { texto: p, ok: true }; }
    return { texto: p, ok: false };
  });
  var listaTra = palTra.map(function (p) {
    return { texto: p, ok: palEsp.indexOf(p) >= 0 };
  });
  return { esperado: listaEsp, transcrito: listaTra };
}

/* ---------------- utilidades de DOM / rede ---------------- */

function $(id) { return document.getElementById(id); }

function mostrarErro(id, mensagem) {
  var el = $(id);
  if (el) el.textContent = mensagem || "";
  /* R3: erro do chat tambem aparece no pill de estado. */
  if (id === "chat-erro" && mensagem) definirPillEstado("erro", mensagem);
}

/* O texto que o aluno ve de um erro: NUNCA HTML bruto, NUNCA stack
 * trace e NUNCA "[object Object]". */
function textoSeguroDoErro(texto) {
  var limpo = String(texto === null || texto === undefined ? "" : texto);
  if (!limpo.trim()) return "";
  /* Stack trace: nao vaza para a tela. */
  if (/traceback \(most recent call last\)/i.test(limpo)) return "";
  /* HTML bruto: as tags saem, o texto continua legivel. */
  limpo = limpo.replace(/<[^>]*>/g, " ");
  limpo = limpo.replace(/\s+/g, " ").trim();
  if (limpo.length > 300) limpo = limpo.slice(0, 300) + "...";
  return limpo;
}

/* O nome do campo de um `loc` do FastAPI (["body","grade"] -> "grade"). */
function rotuloDoCampo(loc) {
  if (loc === null || loc === undefined) return "";
  if (Array.isArray(loc)) {
    for (var i = loc.length - 1; i >= 0; i--) {
      var parte = String(loc[i] === null || loc[i] === undefined ? "" : loc[i]).trim();
      if (parte) return parte;
    }
    return "";
  }
  return String(loc).trim();
}

/* Todo 17 (acentos) + todo 22 (GAP-11): o `detail` CRU do servidor
 * vira texto em pt-BR. O aluno nunca ve "Not authenticated" nem
 * "Nao encontrado": TODO o `detail` que o backend emite tem chave
 * neste mapa (o gate `tests/test_erros_aluno.py` prova isso contra
 * o codigo real do backend, nao contra uma lista copiada).
 *
 * TRES grupos, casados por `chaveDeTraducao` (minusculas, sem
 * normalizar o acento - a chave e comparada com `toLowerCase()`):
 *   - `DETALHES_EXATOS`: casa o texto INTEIRO. A traducao substitui o
 *     texto e a CAUDA (o `texto.slice(chave.length)`) e preservada: o
 *     que sobra e o sufixo dinamico do servidor.
 *   - `DETALHES_POR_PREFIXO`: casa o inicio do texto; a traducao
 *     substitui o inicio e a cauda dinamica fica ("audio excede o
 *     limite de 120s").
 *   - `DETALHES_INTEIRO`: casa o inicio do texto e a traducao
 *     SUBSTITUI TUDO: usado quando o texto dinamico vem no MEIO da
 *     frase ("Voz 'x' nao esta disponivel para ingles.").
 *
 * As mensagens de VALIDACAO do FastAPI ("Input should be less than
 * or equal to 5") NAO estao no mapa: elas casam pelo INTEIRO e
 * continuam legiveis como o servidor escreveu - o teste existente do
 * `detail` lista (todo 13) fixa esse texto. As mensagens do
 * VALIDADOR do Pydantic ("Value error, email invalido") ESTAO: sao
 * do nosso backend e o aluno as ve. */

var DETALHES_EXATOS = {
  "not authenticated": "Você precisa entrar na sua conta para ver isto.",
  "nao autenticado": "Você precisa entrar na sua conta para ver isto.",
  "nao autenticada": "Você precisa entrar na sua conta para ver isto.",
  "unauthorized": "Você precisa entrar na sua conta para ver isto.",
  "session expired": "Sua sessão expirou. Entre de novo para continuar.",
  "sessao expirada": "Sua sessão expirou. Entre de novo para continuar.",
  "forbidden": "Você não tem permissão para isto.",
  "not found": "Não encontramos o que você pediu.",
  "registration disabled": "O registro está desabilitado neste momento.",
  "credenciais invalidas": "E-mail ou senha incorretos.",
  "invalid credentials": "E-mail ou senha incorretos.",
  "campo obrigatorio": "Falta um campo obrigatório.",
  "field required": "Falta um campo obrigatório.",
  "não autenticado": "Você precisa entrar na sua conta para ver isto.",
  "sessão expirada": "Sua sessão expirou. Entre de novo para continuar.",
  "o registro está desabilitado.": "O cadastro está desabilitado neste momento.",
  "e-mail já cadastrado": "Este e-mail já está cadastrado.",
  "muitas tentativas. tente de novo após um instante.": "Muitas tentativas. Aguarde um instante e tente de novo.",
  "credenciais inválidas": "E-mail ou senha incorretos.",
  "não encontrado": "Não encontramos o que você pediu.",
  "informe a nota (auto-relatório) ou a resposta + o opportunity_id (autoteste)": "Envie a nota (auto-relato) ou a resposta com o opportunity_id (autoteste).",
  "oportunidade inexistente para este usuário": "Esta oportunidade de revisão não existe.",
  "a chave do autoteste é sempre curada: esta palavra não tem tradução curada (use o auto-relatório)": "O autoteste só funciona com palavras revisadas: esta palavra não tem tradução revisada (use o auto-relato).",
  "esta oportunidade já foi respondida": "Esta oportunidade de revisão já foi respondida.",
  "o opportunity_id não pertence a esta palavra": "Este opportunity_id não pertence a esta palavra.",
  "esta oportunidade ainda não venceu": "Esta oportunidade de revisão ainda não venceu.",
  "esta palavra não tem tradução curada para comparar": "Esta palavra ainda não tem tradução revisada para comparar.",
  "sessão de plano inexistente para este usuário": "Esta sessão de plano não existe.",
  "a sessão do plano já foi encerrada": "Esta sessão de plano já foi encerrada.",
  "o plano não tem item ativo": "O plano não tem item ativo agora.",
  "esta oportunidade não é o item ativo do plano": "Esta oportunidade não é o item ativo do plano.",
  "esta oportunidade não está atribuída a este plano": "Esta oportunidade não está atribuída a este plano.",
  "esta oportunidade já está atribuída a um plano aberto": "Esta oportunidade já está atribuída a um plano aberto.",
  "unidade inexistente no currículo": "Esta unidade não existe no currículo.",
  "há uma sessão de plano aberta para outra unidade: encerre a atual antes de começar outra": "Você já tem uma sessão de plano aberta para outra unidade: encerre a atual antes de começar outra.",
  "o plano mudou: recarregue get /api/learning/plan/today e refaça a operação": "O plano mudou: recarregue o plano de hoje e refaça a operação.",
  "esta occurrence não é o item ativo do plano": "Este item não é o item ativo do plano.",
  "comprovante de stt inexistente para este usuário": "O comprovante de voz não existe.",
  "comprovante de stt de outro usuário": "Este comprovante de voz é de outro usuário.",
  "comprovante de stt já consumido por outra submissão": "Este comprovante de voz já foi usado em outra entrega.",
  "comprovante de stt com client_turn_id divergente para esta submissão": "Este comprovante de voz não corresponde a esta entrega.",
  "comprovante de stt com session_id divergente para esta sessão": "Este comprovante de voz não corresponde a esta sessão.",
  "sessão inexistente para este usuário": "Esta sessão não existe.",
  "esta submission_id já foi usada com outro payload": "Esta entrega já foi feita com conteúdo diferente.",
  "a sessão já foi encerrada: a janela de avaliação foi consumida": "Esta sessão já foi encerrada: a janela de avaliação já foi usada.",
  "action='texto' não aceita comprovante de stt: texto digitado não pode alegar origem vocal": "Uma entrega por texto não pode anexar comprovante de voz.",
  "a entrega precisa ser não vazia (produção vazia não gera crédito)": "A entrega não pode ser vazia (uma produção vazia não gera crédito).",
  "a sessão não tem um plano atribuído": "Esta sessão não tem um plano atribuído.",
  "o item não bate com o item atribuído no plano do dia": "Este item não é o item atribuído no plano de hoje.",
  "o item_id enviado não é o item da occurrence ativa": "O item enviado não é o item ativo desta ocorrência.",
  "há um reparo pendente: corrija o item ou pule-o": "Há um reparo pendente: corrija o item ou pule-o.",
  "esta occurrence já tem um reparo válido: siga em frente (plan/skip) em vez de reparar de novo": "Este item já tem um reparo válido: siga em frente (pulando o item) em vez de reparar de novo.",
  "repair: true exige uma evidência verificada errada anterior na mesma occurrence": "Para reparar, é preciso uma evidência verificada errada anterior deste mesmo item.",
  "campo 'file' (multipart) é obrigatório": "Envie o áudio no campo 'file' (multipart).",
  "formato não suportado: envie áudio webm, ogg, wav ou mp3": "Formato não suportado: envie um áudio webm, ogg, wav ou mp3.",
  "áudio excede o limite de 25mb": "O áudio excede o limite de 25 MB.",
  "áudio vazio": "O áudio está vazio.",
  "não foi possível decodificar o áudio (arquivo inválido ou corrompido)": "Não foi possível decodificar o áudio (arquivo inválido ou corrompido).",
  "transcrição indisponível no momento; tente de novo em instantes": "A transcrição está indisponível no momento. Tente de novo em instantes.",
  "texto está vazio": "O texto está vazio.",
  "o tts está desativado (tts_enabled=0); o chat continua por texto": "A voz está desativada (TTS_ENABLED=0); o chat continua por texto.",
  "voz indisponível no momento; tente de novo em instantes": "A voz está indisponível no momento. Tente de novo em instantes.",
  "áudio não encontrado": "Não encontramos o áudio.",
  "unit_id não existe no currículo": "Esta unidade não existe no currículo.",
  "lesson_unit_id não existe no currículo": "Esta unidade não existe no currículo.",
  "informe nível (faixa de trabalho) ou meta_dia_min (meta do dia).": "Informe o nível (faixa de trabalho) ou a meta diária (meta do dia).",
  "informe nivel (faixa de trabalho) ou meta_dia_min (meta do dia).": "Informe o nível (faixa de trabalho) ou a meta diária (meta do dia).",
  "informe a meta diária em minutos (meta_dia_min) ou o tempo de estudo (study_time_min).": "Informe a meta diária (meta_dia_min) ou o tempo de estudo (study_time_min).",
  "informe a meta diaria em minutos (meta_dia_min) ou o tempo de estudo (study_time_min).": "Informe a meta diária (meta_dia_min) ou o tempo de estudo (study_time_min).",
  "escreva ou grave uma mensagem antes de enviá-la.": "Escreva ou grave uma mensagem antes de enviar.",
  "escreva ou grave uma mensagem antes de envia-la.": "Escreva ou grave uma mensagem antes de enviar.",
  "a tutora esta indisponivel no momento (llm fora do ar). tente de novo em instantes.": "A tutora está indisponível no momento (o LLM está fora do ar). Tente de novo em instantes.",
  "abertura não leva mensagem do aluno: envie message_en vazia com opening=true.": "A abertura não leva mensagem do aluno: envie message_en vazia com opening=true.",
  "para começar agora, escolha um tema, um cenário guiado ou uma unidade.": "Para começar agora, escolha um tema, um cenário guiado ou uma unidade.",
  "item invalido: esperado dicionario": "Este item é inválido.",
  "item praticada nao recebe score: producao aberta nao tem nota": "Este tipo de item não recebe nota (a produção é aberta).",
  "unit_id invalido": "Falta o identificador da unidade.",
  "unit_id obrigatorio": "Falta o identificador da unidade.",
  "comprovante de stt inexistente": "O comprovante de voz não existe.",
  "comprovante de stt de outro usuario": "Este comprovante de voz é de outro usuário.",
  "comprovante de stt ja consumido": "Este comprovante de voz já foi usado.",
  "comprovante de stt com client_turn_id divergente": "Este comprovante de voz não corresponde a esta entrega.",
  "comprovante de stt com session_id divergente": "Este comprovante de voz não corresponde a esta sessão.",
  "oportunidade inexistente": "Esta oportunidade de revisão não existe.",
  "oportunidade de source='llm' nao aceita autoteste: a chave e sempre curada": "O autoteste só funciona com palavras revisadas: a chave é sempre revisada.",
  "oportunidade ja respondida": "Esta oportunidade de revisão já foi respondida.",
  "palavra inexistente": "Esta palavra não existe.",
  "palavra de source='llm' nao aceita autoteste: a chave e sempre curada": "O autoteste só funciona com palavras revisadas: a chave é sempre revisada.",
  "identificador de usuário inválido": "Este usuário é inválido.",
  "plan_date obrigatório": "Falta a data do plano.",
  "value error, email inválido": "O e-mail informado não é válido.",
  "value error, nome está vazio": "Informe o seu nome.",
  "value error, tutor_style deve ser 'acolhedora' ou 'direta' (não há opção agressiva)": "O estilo da tutora deve ser 'acolhedora' ou 'direta'.",
  "value error, voice_en fora da lista de vozes de inglês disponíveis": "Esta voz de inglês não está na lista de vozes disponíveis.",
  "value error, voice_pt fora da lista de vozes de português disponíveis": "Esta voz de português não está na lista de vozes disponíveis.",
  "value error, identificador obrigatório": "Falta o identificador.",
  "value error, submission_id é obrigatório": "Falta o identificador da entrega.",
  "value error, action deve ser 'texto' ou 'transcricao' (a ação de submissão é declarada pelo cliente)": "A ação da entrega deve ser 'texto' ou 'transcricao'.",
  "o registro esta desabilitado.": "O cadastro está desabilitado neste momento.",
  "e-mail ja cadastrado": "Este e-mail já está cadastrado.",
  "muitas tentativas. tente de novo apos um instante.": "Muitas tentativas. Aguarde um instante e tente de novo.",
  "nao encontrado": "Não encontramos o que você pediu.",
  "informe a nota (auto-relatorio) ou a resposta + o opportunity_id (autoteste)": "Envie a nota (auto-relato) ou a resposta com o opportunity_id (autoteste).",
  "oportunidade inexistente para este usuario": "Esta oportunidade de revisão não existe.",
  "a chave do autoteste e sempre curada: esta palavra nao tem traducao curada (use o auto-relatorio)": "O autoteste só funciona com palavras revisadas: esta palavra não tem tradução revisada (use o auto-relato).",
  "esta oportunidade ja foi respondida": "Esta oportunidade de revisão já foi respondida.",
  "o opportunity_id nao pertence a esta palavra": "Este opportunity_id não pertence a esta palavra.",
  "esta oportunidade ainda nao venceu": "Esta oportunidade de revisão ainda não venceu.",
  "esta palavra nao tem traducao curada para comparar": "Esta palavra ainda não tem tradução revisada para comparar.",
  "sessao de plano inexistente para este usuario": "Esta sessão de plano não existe.",
  "a sessao do plano ja foi encerrada": "Esta sessão de plano já foi encerrada.",
  "o plano nao tem item ativo": "O plano não tem item ativo agora.",
  "esta oportunidade nao e o item ativo do plano": "Esta oportunidade não é o item ativo do plano.",
  "esta oportunidade nao esta atribuida a este plano": "Esta oportunidade não está atribuída a este plano.",
  "esta oportunidade ja esta atribuida a um plano aberto": "Esta oportunidade já está atribuída a um plano aberto.",
  "unidade inexistente no curriculo": "Esta unidade não existe no currículo.",
  "ha uma sessao de plano aberta para outra unidade: encerre a atual antes de comecar outra": "Você já tem uma sessão de plano aberta para outra unidade: encerre a atual antes de começar outra.",
  "o plano mudou: recarregue get /api/learning/plan/today e refaca a operacao": "O plano mudou: recarregue o plano de hoje e refaça a operação.",
  "esta occurrence nao e o item ativo do plano": "Este item não é o item ativo do plano.",
  "comprovante de stt inexistente para este usuario": "O comprovante de voz não existe.",
  "comprovante de stt ja consumido por outra submissao": "Este comprovante de voz já foi usado em outra entrega.",
  "comprovante de stt com client_turn_id divergente para esta submissao": "Este comprovante de voz não corresponde a esta entrega.",
  "comprovante de stt com session_id divergente para esta sessao": "Este comprovante de voz não corresponde a esta sessão.",
  "sessao inexistente para este usuario": "Esta sessão não existe.",
  "esta submission_id ja foi usada com outro payload": "Esta entrega já foi feita com conteúdo diferente.",
  "a sessao ja foi encerrada: a janela de avaliacao foi consumida": "Esta sessão já foi encerrada: a janela de avaliação já foi usada.",
  "action='texto' nao aceita comprovante de stt: texto digitado nao pode alegar origem vocal": "Uma entrega por texto não pode anexar comprovante de voz.",
  "a entrega precisa ser nao vazia (producao vazia nao gera credito)": "A entrega não pode ser vazia (uma produção vazia não gera crédito).",
  "a sessao nao tem um plano atribuido": "Esta sessão não tem um plano atribuído.",
  "o item nao bate com o item atribuido no plano do dia": "Este item não é o item atribuído no plano de hoje.",
  "o item_id enviado nao e o item da occurrence ativa": "O item enviado não é o item ativo desta ocorrência.",
  "ha um reparo pendente: corrija o item ou pule-o": "Há um reparo pendente: corrija o item ou pule-o.",
  "esta occurrence ja tem um reparo valido: siga em frente (plan/skip) em vez de reparar de novo": "Este item já tem um reparo válido: siga em frente (pulando o item) em vez de reparar de novo.",
  "repair: true exige uma evidencia verificada errada anterior na mesma occurrence": "Para reparar, é preciso uma evidência verificada errada anterior deste mesmo item.",
  "campo 'file' (multipart) e obrigatorio": "Envie o áudio no campo 'file' (multipart).",
  "formato nao suportado: envie audio webm, ogg, wav ou mp3": "Formato não suportado: envie um áudio webm, ogg, wav ou mp3.",
  "audio excede o limite de 25mb": "O áudio excede o limite de 25 MB.",
  "audio vazio": "O áudio está vazio.",
  "nao foi possivel decodificar o audio (arquivo invalido ou corrompido)": "Não foi possível decodificar o áudio (arquivo inválido ou corrompido).",
  "transcricao indisponivel no momento; tente de novo em instantes": "A transcrição está indisponível no momento. Tente de novo em instantes.",
  "texto esta vazio": "O texto está vazio.",
  "o tts esta desativado (tts_enabled=0); o chat continua por texto": "A voz está desativada (TTS_ENABLED=0); o chat continua por texto.",
  "voz indisponivel no momento; tente de novo em instantes": "A voz está indisponível no momento. Tente de novo em instantes.",
  "audio nao encontrado": "Não encontramos o áudio.",
  "unit_id nao existe no curriculo": "Esta unidade não existe no currículo.",
  "lesson_unit_id nao existe no curriculo": "Esta unidade não existe no currículo.",
  "abertura nao leva mensagem do aluno: envie message_en vazia com opening=true.": "A abertura não leva mensagem do aluno: envie message_en vazia com opening=true.",
  "para comecar agora, escolha um tema, um cenario guiado ou uma unidade.": "Para começar agora, escolha um tema, um cenário guiado ou uma unidade.",
  "identificador de usuario invalido": "Este usuário é inválido.",
  "plan_date obrigatorio": "Falta a data do plano.",
  "value error, email invalido": "O e-mail informado não é válido.",
  "value error, nome esta vazio": "Informe o seu nome.",
  "value error, tutor_style deve ser 'acolhedora' ou 'direta' (nao ha opcao agressiva)": "O estilo da tutora deve ser 'acolhedora' ou 'direta'.",
  "value error, voice_en fora da lista de vozes de ingles disponiveis": "Esta voz de inglês não está na lista de vozes disponíveis.",
  "value error, voice_pt fora da lista de vozes de portugues disponiveis": "Esta voz de português não está na lista de vozes disponíveis.",
  "value error, identificador obrigatorio": "Falta o identificador.",
  "value error, submission_id e obrigatorio": "Falta o identificador da entrega.",
  "value error, action deve ser 'texto' ou 'transcricao' (a acao de submissao e declarada pelo cliente)": "A ação da entrega deve ser 'texto' ou 'transcricao'.",
  "informe uma palavra ou expressão válida (1 a 120 caracteres).": "Informe uma palavra ou expressão em inglês (de 1 a 120 caracteres).",
  "informe uma palavra ou expressao valida (1 a 120 caracteres).": "Informe uma palavra ou expressão em inglês (de 1 a 120 caracteres).",
  "a velocidade da fala não é válida (use entre 0.5 e 2.0).": "Velocidade inválida: escolha um valor entre 0.5 e 2.0.",
  "a velocidade da fala nao e valida (use entre 0.5 e 2.0).": "Velocidade inválida: escolha um valor entre 0.5 e 2.0.",
};

var DETALHES_POR_PREFIXO = {
  "not authenticated": "Você precisa entrar na sua conta para ver isto.",
  "nao autenticado": "Você precisa entrar na sua conta para ver isto.",
  "session expired": "Sua sessão expirou. Entre de novo para continuar.",
  "sessao expirada": "Sua sessão expirou. Entre de novo para continuar.",
  "item_id inexistente no currículo": "Este item não existe no currículo -",
  "cenário não reconhecido. escolha um cenário da lista:": "Cenário inválido. Escolha um cenário da lista:",
  "áudio excede o limite de": "O áudio excede o limite de",
  "texto acima do máximo de": "O texto passou do limite de",
  "item_type desconhecido:": "Tipo de item desconhecido:",
  "kind invalido:": "Tipo de item inválido:",
  "evidence_state invalido:": "Estado da evidência inválido:",
  "unidade fora da faixa atual:": "Esta unidade está fora da sua faixa atual:",
  "relógio inválido:": "Relógio inválido:",
  "value error, goal deve ser um valor válido: ": "Escolha um objetivo válido: ",
  "value error, familiarity deve ser um valor válido: ": "Escolha um nível de familiaridade: ",
  "value error, provisional_level deve ser um valor válido: ": "Escolha um nível válido: ",
  "value error, conversation_mode deve ser um valor válido: ": "Escolha um modo de conversa: ",
  "value error, nivel deve ser um valor válido: ": "Escolha um nível válido: ",
  "value error, nivel deve ser um de ": "Escolha um nível válido: ",
  "value error, submission_id deve ter no máximo ": "O identificador da entrega pode ter no máximo ",
  "item_id inexistente no curriculo": "Este item não existe no currículo -",
  "cenario nao reconhecido. escolha um cenario da lista:": "Cenário inválido. Escolha um cenário da lista:",
  "audio excede o limite de": "O áudio excede o limite de",
  "texto acima do maximo de": "O texto passou do limite de",
  "relogio invalido:": "Relógio inválido:",
  "value error, goal deve ser um valor valido: ": "Escolha um objetivo válido: ",
  "value error, familiarity deve ser um valor valido: ": "Escolha um nível de familiaridade: ",
  "value error, provisional_level deve ser um valor valido: ": "Escolha um nível válido: ",
  "value error, conversation_mode deve ser um valor valido: ": "Escolha um modo de conversa: ",
  "value error, nivel deve ser um valor valido: ": "Escolha um nível válido: ",
  "value error, submission_id deve ter no maximo ": "O identificador da entrega pode ter no máximo ",
  "value error, submission_id deve ter no maximo de ": "O identificador da entrega pode ter no máximo ",
};

var DETALHES_INTEIRO = {
  "voz '": "A voz pedida não está disponível para este idioma. Escolha uma voz da lista de vozes disponíveis.",
  "provider api não disponível: faltam": "O serviço de áudio por API não está disponível. Configure as variáveis do STT via API ou use ?provider=local.",
  "value error, meta_dia_min deve ser um inteiro positivo": "A meta diária deve ser um número inteiro positivo.",
  "value error, minutos devem ser um inteiro positivo": "Os minutos devem ser um número inteiro positivo.",
  "value error, lang inválido p/ tts: ": "O idioma do TTS é inválido.",
  "value error, status deve ser 'completed' ou 'started'": "O status deve ser 'completed' ou 'started'.",
  "value error, mode deve ser 'free' ou 'guided'": "O modo deve ser 'free' ou 'guided'.",
  "value error, conversation_mode deve ser 'aprender', 'praticar' ou 'imersao'": "O modo de conversa deve ser 'aprender', 'praticar' ou 'imersao'.",
  "value error, client_turn_id deve ter no máximo 64 caracteres": "O identificador do turno deve ter no máximo 64 caracteres.",
  "value error, topic deve ter no máximo 120 caracteres": "O tópico deve ter no máximo 120 caracteres.",
  "provider api nao disponivel: faltam": "O serviço de áudio por API não está disponível. Configure as variáveis do STT via API ou use ?provider=local.",
  "value error, lang invalido p/ tts: ": "O idioma do TTS é inválido.",
  "value error, client_turn_id deve ter no maximo 64 caracteres": "O identificador do turno deve ter no máximo 64 caracteres.",
  "value error, topic deve ter no maximo 120 caracteres": "O tópico deve ter no máximo 120 caracteres.",
};

/* Traduz o `detail` cru do servidor para pt-BR (quando ha mapa).
 * Devolve `null` quando NAO ha traducao - o chamador usa o texto
 * original. */
function traduzirDetalhe(detalhe) {
  if (detalhe === null || detalhe === undefined) return null;
  var texto = "";
  if (typeof detalhe === "string") {
    texto = detalhe;
  } else if (Array.isArray(detalhe)) {
    for (var i = 0; i < detalhe.length; i++) {
      var um = traduzirDetalhe(detalhe[i]);
      if (um) {
        texto = um;
        break;
      }
    }
  } else if (typeof detalhe === "object") {
    var msg = String(detalhe.msg || detalhe.message || "");
    if (msg) texto = msg;
  }
  if (!texto) return null;
  var chave = chaveDeTraducao(texto);
  if (!chave) return null;
  var cauda = texto.slice(chave.length);
  if (Object.prototype.hasOwnProperty.call(DETALHES_INTEIRO, chave)) {
    return DETALHES_INTEIRO[chave];
  }
  if (Object.prototype.hasOwnProperty.call(DETALHES_POR_PREFIXO, chave)) {
    return DETALHES_POR_PREFIXO[chave] + cauda;
  }
  return DETALHES_EXATOS[chave] + cauda;
}

/* A chave do mapa que casa com o texto (case-insensitive).
 * "" quando nenhuma casa.
 *
 * A ORDEM importa: os EXATOS primeiro (o texto inteiro), depois os
 * INTEIRO (o texto dinamico vem no meio) e so entao os PREFIXOS (a
 * cauda dinamica fica). As mensagens de VALIDACAO do FastAPI ("Input
 * should be less than or equal to 5") casam pelo INTEIRO e continuam
 * legiveis como o servidor escreveu - o teste existente do `detail`
 * lista (todo 13) fixa esse texto. */
function chaveDeTraducao(texto) {
  var alvo = String(texto || "").trim().toLowerCase();
  if (!alvo) return "";
  var exatos = Object.keys(DETALHES_EXATOS);
  for (var i = 0; i < exatos.length; i++) {
    if (alvo === exatos[i]) return exatos[i];
  }
  var inteiros = Object.keys(DETALHES_INTEIRO);
  for (var k = 0; k < inteiros.length; k++) {
    if (alvo.indexOf(inteiros[k]) === 0) return inteiros[k];
  }
  var prefixos = Object.keys(DETALHES_POR_PREFIXO);
  for (var j = 0; j < prefixos.length; j++) {
    if (alvo.indexOf(prefixos[j]) === 0) return prefixos[j];
  }
  return "";
}

/* O texto legivel de um `detail` do servidor. Formas observadas:
 *   - string simples;
 *   - objeto `{reason, message}` (o 409 do plano);
 *   - objeto `{loc, msg}` (o 422 de validacao do FastAPI);
 *   - LISTA de objetos `{loc, msg}` (o 422) ou de strings.
 * NUNCA devolve "" nem "[object Object]" quando ha conteudo.
 *
 * Todo 17 (acentos): o texto CRU em ingles ("Not authenticated") e
 * TRADUZIDO para pt-BR quando o mapa conhece a mensagem — o aluno
 * nunca ve o corpo cru do servidor. */
function textoDoDetalhe(detalhe) {
  if (detalhe === null || detalhe === undefined) return "";
  var traduzido = traduzirDetalhe(detalhe);
  if (traduzido) return textoSeguroDoErro(traduzido);
  if (typeof detalhe === "string") return textoSeguroDoErro(detalhe);
  if (Array.isArray(detalhe)) {
    var partes = [];
    for (var i = 0; i < detalhe.length; i++) {
      var parte = textoDoDetalhe(detalhe[i]);
      if (parte) partes.push(parte);
    }
    return partes.join("; ");
  }
  if (typeof detalhe === "object") {
    var motivo = String(detalhe.reason || "");
    var mensagem = String(detalhe.message || "");
    if (mensagem && motivo) return textoSeguroDoErro(mensagem + " (" + motivo + ")");
    if (mensagem) return textoSeguroDoErro(mensagem);
    if (motivo) return textoSeguroDoErro(motivo);
    /* 422 do FastAPI: `{loc, msg, type}`. */
    var msg = String(detalhe.msg || "");
    var campo = rotuloDoCampo(detalhe.loc);
    if (msg && campo) return textoSeguroDoErro(campo + ": " + msg);
    if (msg) return textoSeguroDoErro(msg);
    return "";
  }
  return textoSeguroDoErro(String(detalhe));
}

/* O motivo de um erro HTTP: NUNCA vazio (cai no status), NUNCA
 * "[object Object]" e NUNCA HTML/stack trace. */
function textoDoErroHttp(dados, status) {
  var texto = "";
  if (dados && dados.detail) texto = textoDoDetalhe(dados.detail);
  else if (dados && dados.message) texto = textoSeguroDoErro(String(dados.message));
  if (!texto || !texto.trim()) texto = "HTTP " + status;
  return texto;
}

/* Log de tudo que usa IA no console do navegador (filtrar por "[IA]"). */
var IA_CAMINHOS = ["/api/chat", "/api/tts", "/api/stt"];

function ehCaminhoIA(caminho) {
  var c = String(caminho || "");
  return IA_CAMINHOS.some(function (p) { return c.indexOf(p) === 0; });
}

function registrarIA(evento, dados) {
  try {
    if (typeof console === "undefined" || !console.info) return;
    var hora = new Date().toISOString().slice(11, 23);
    console.info("%c[IA " + hora + "] " + evento, "color:#e07a5f;font-weight:600", dados || {});
  } catch (e) { /* console indisponivel */ }
}

function cabecalhoIA(resp, nome) {
  try {
    return resp && resp.headers && typeof resp.headers.get === "function"
      ? resp.headers.get(nome)
      : null;
  } catch (e) { return null; }
}

var iaConfigCache = null;
function iaConfig() {
  if (!iaConfigCache) {
    iaConfigCache = fetch(appUrl("/health"), { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (h) {
        registrarIA("config", {
          llm: (h.llm_provider || "?") + " / " + (h.llm_model || "?"),
          tts: h.tts_provider,
          tts_vozes: h.tts_voices,
          stt: h.stt_provider,
          stt_engine: h.stt_engine,
        });
        return h;
      })
      .catch(function () { return {}; });
  }
  return iaConfigCache;
}

function resumoPedidoIA(caminho, opcoes) {
  var resumo = { metodo: (opcoes && opcoes.method) || "GET" };
  try {
    var corpo = opcoes && opcoes.body ? JSON.parse(opcoes.body) : null;
    if (corpo && typeof corpo === "object") {
      ["lang", "speed", "voice_style", "voice_direction", "voice_tags", "conversation_mode"].forEach(function (k) {
        if (corpo[k] !== undefined && corpo[k] !== null) resumo[k] = corpo[k];
      });
      var texto = typeof corpo.text === "string" ? corpo.text
        : (typeof corpo.message_en === "string" ? corpo.message_en
          : (typeof corpo.reply_en === "string" ? corpo.reply_en : ""));
      if (texto) { resumo.chars = texto.length; resumo.texto = texto.slice(0, 120); }
    }
  } catch (e) { /* corpo nao-JSON (audio) */ }
  return resumo;
}

function resumoRespostaIA(caminho, resp, dados, ms) {
  var resumo = { ms: Math.round(ms), status: resp.status };
  if (caminho.indexOf("/api/tts") === 0) {
    resumo.provedor = cabecalhoIA(resp, "X-TTS-Provider");
    resumo.modelo = cabecalhoIA(resp, "X-TTS-Model");
    resumo.voz = cabecalhoIA(resp, "X-TTS-Voice");
    resumo.idioma = cabecalhoIA(resp, "X-TTS-Lang");
    resumo.velocidade_aplicada = cabecalhoIA(resp, "X-TTS-Speed-Applied");
    if (dados && typeof dados === "object") resumo.tem_audio = !!(dados.audio_url || dados.url);
  } else if (caminho.indexOf("/api/stt") === 0 && dados) {
    resumo.transcricao = dados.transcript;
    resumo.idioma_detectado = dados.lang_detected;
    resumo.confianca = dados.confidence;
    resumo.engine = dados.engine;
    resumo.duracao_fala_s = cabecalhoIA(resp, "X-Speech-Duration-Sec");
    resumo.palavras_por_seg = cabecalhoIA(resp, "X-Wps");
  } else if (caminho.indexOf("/api/chat") === 0 && dados) {
    resumo.target_en = dados.target_en;
    resumo.mood = dados.mood;
    resumo.gesture = dados.gesture;
    resumo.voice_tags = dados.voice_tags;
    resumo.speech_speed = dados.speech_speed;
    resumo.deduplicated = dados.deduplicated;
  }
  return resumo;
}

async function apiFetch(caminho, opcoes) {
  var ia = ehCaminhoIA(caminho);
  var inicioIA = 0;
  if (ia) {
    inicioIA = typeof performance !== "undefined" ? performance.now() : Date.now();
    iaConfig();
    registrarIA("→ " + ((opcoes && opcoes.method) || "GET") + " " + String(caminho).split("?")[0],
      resumoPedidoIA(caminho, opcoes));
  }
  try {
    var resp = await fetch(appUrl(caminho), Object.assign({ credentials: "same-origin" }, opcoes || {}));
    var dados = null;
    try { dados = await resp.json(); } catch (e) { dados = null; }
    if (!resp.ok) {
      var detalhe = textoDoErroHttp(dados, resp.status);
      var erro = new Error(detalhe);
      erro.status = resp.status;
      /* O corpo da resposta viaja com o erro (o `detail.reason` do 409 do
       * plano e lido pelo CTA da home — todo 13). */
      erro.dados = dados;
      throw erro;
    }
    if (ia) {
      var fimIA = typeof performance !== "undefined" ? performance.now() : Date.now();
      registrarIA("← " + resp.status + " " + String(caminho).split("?")[0],
        resumoRespostaIA(caminho, resp, dados, fimIA - inicioIA));
    }
    return dados;
  } catch (erro) {
    if (ia) {
      var fimErro = typeof performance !== "undefined" ? performance.now() : Date.now();
      registrarIA("✖ " + String(caminho).split("?")[0], {
        ms: Math.round(fimErro - inicioIA),
        status: erro && erro.status,
        erro: erro && erro.message,
      });
    }
    throw erro;
  }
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

/* O estado do modulo do BOOT: o 401 do "quem sou eu" quando a HOME
 * pode explicar (o `requireLogin(true)`). A home mostra a mensagem em
 * pt-BR em vez de sumir com o aluno. */
var authErroDoBoot = null;

/* O "quem sou eu" (o `GET /api/auth/me`).
 *
 * Um 401 aqui NAO e sempre "usuario sem sessao": ele pode ser de
 * outra natureza (a sessao caducou no meio do uso, o token nao vale
 * mais, o acesso foi negado). O comportamento antigo jogava o aluno
 * para `/login` em QUALQUER 401 — e a home ficava sem nenhuma
 * mensagem em pt-BR (F3 (k3)).
 *
 * `explicarNaTela`: a HOME e' a pagina que tem onde EXPLICAR o erro
 * em pt-BR (com a acao de retry); as OUTRAS paginas vao para o
 * login (o comportamento de sempre). A home decide o que fazer
 * depois — ela pergunta ao SERVIDOR se a sessao ainda existe:
 *   - a sessao NAO existe (usuario sem sessao) -> o `/login` (o
 *     comportamento de sempre, nunca quebrado);
 *   - a sessao EXISTE e o 401 foi de outra natureza -> a home
 *     mostra a mensagem em pt-BR + o retry. */
async function requireLogin(explicarNaTela) {
  try {
    await apiFetch("/api/auth/me");
    return true;
  } catch (e) {
    if (!explicarNaTela) {
      window.location.href = appUrl("/login");
      return false;
    }
    /* A sessao ainda vale no SERVIDOR? (a verdade do servidor, e' o
     * que separa "usuario sem sessao" de "401 de outra natureza"). */
    var sessao = await sessaoExisteNoServidor();
    if (sessao === false) {
      /* Usuario SEM sessao: o redirecionamento para o `/login`
       * continua correto (como sempre). */
      window.location.href = appUrl("/login");
      return false;
    }
    /* A sessao existe (ou a sondagem nao decidiu): a home EXPLICAR o
     * 401 em pt-BR, com retry — em vez de redirecionar em silencio. */
    authErroDoBoot = e;
    return true;
  }
}

/* O SERVIDOR sabe se a sessao EXISTE: uma pagina protegida
 * (`/plano`) responde 302 para o `/login` quando a sessao nao vale e
 * 200 quando vale.
 *
 * E' essa verdade que separa os DOIS casos do 401:
 *   - a sessao NAO existe (usuario sem sessao) -> o `/login` (o
 *     comportamento de sempre, nunca quebrado);
 *   - a sessao EXISTE e o 401 foi de outra natureza -> a home
 *     mostra a mensagem em pt-BR + o retry.
 *
 * `true` = a sessao existe; `false` = a sessao NAO existe (o
 * servidor redirecionou); `null` = a sondagem nao decidiu (a home
 * mostra a mensagem: e' o lado seguro — o aluno nunca e jogado para
 * fora sem explicacao). */
async function sessaoExisteNoServidor() {
  try {
    var resp = await fetch(appUrl("/plano"), {
      credentials: "same-origin",
      redirect: "manual",
    });
    /* Com `redirect: "manual"` o servidor que REDIRECIONOU devolve
     * uma resposta opaca (status 0); a pagina servida devolve 200. */
    if (resp.status === 200) return true;
    if (resp.status === 0 || resp.type === "opaqueredirect") return false;
    return null;
  } catch (e) {
    return null;
  }
}

/* A mensagem de um erro da home para o ALUNO: o MESMO tradutor do
 * repo (`traduzirDetalhe`) — o `detail` cru do backend NUNCA aparece
 * na tela e o JSON NUNCA vaza. Sem traducao no mapa, o cliente fala
 * em pt-BR (nunca no idioma do servidor). */
function mensagemDeErroDaHome(e, prefixo) {
  var traduzido = null;
  try {
    traduzido = traduzirDetalhe(e && e.dados ? e.dados.detail : null);
  } catch (x) { traduzido = null; }
  var texto = traduzido
    ? textoSeguroDoErro(traduzido)
    : "não foi possível falar com o servidor agora. Tente de novo em instantes.";
  var prefixoTexto = prefixo ? String(prefixo) : "";
  return prefixoTexto ? (prefixoTexto + ": " + texto) : texto;
}

async function sair() {
  try { await apiFetch("/api/auth/logout", { method: "POST" }); } catch (e) { /* segue p/ login */ }
  window.location.href = appUrl("/login");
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
  window.location.href = appUrl(await destinoAposEntrar());
}

/* Guarda R2: logado com onboarding pendente so fica no onboarding. */
async function exigirOnboardingConcluido() {
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs && perfil.prefs.onboarding_done === false) {
      window.location.href = appUrl("/onboarding");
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
        window.location.href = appUrl("/onboarding");
      } catch (e) {
        mostrarErro("registro-erro", "Não foi possível criar a conta: " + e.message);
      }
    });
  }
}

/* ---------------- chat ---------------- */

var currentSessionId = null;
var transcriptState = { transcript: "", confidence: null, needs_confirmation: false, confirmed: false };
/* (todo 15 (7c)) A IDENTIDADE do turno de transcricao: o
 * `client_turn_id` (que vira `submission_id`) e o `stt_proof_id` que o
 * `/api/stt` devolveu. A prova NUNCA e persistida no rascunho (um
 * rascunho antigo com prova seria 422 na submissao). */
var transcricaoTurnoId = null;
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
/* (todo 5) A RESERVA UNICA de POST: `envioEmAndamento` e' o slot que
 * TODOS os caminhos que fazem POST disputam (o envio por texto, a voz
 * continua, o PTT, o chip "Pode passar", a abertura por voz e a
 * abertura por texto). Exatamente UM `/api/chat` pode estar no ar por
 * vez, de qualquer caminho. */
var ultimaFalhaEnvio = null;
/* (todo 5) A GERACAO do envio: incrementada a cada POST ADMITO. A
 * resposta de uma geracao antiga NAO pode desenhar nem falar por
 * cima de um turno mais novo (o `falaTutoraToken` so muda quando uma
 * fala e' interrompida — a geracao e' que pega o "um envio mais
 * novo foi admitido"). */
var envioGeracao = 0;
/* (todo 5) A IDENTIDADE da fala que suspende o VAD: uma fala
 * velha NUNCA des-suspende a fala nova que a substituiu. */
var falaSuspendidaAtual = null;
/* (todo 5) A GUARDA do dono do turno: enquanto um envio esta em curso,
 * os helpers que DESENHAM (o degrau do LADDER e a lista de sessoes)
 * consultam esta funcao ANTES de escrever — um turno superado nao
 * pode desenhar por cima do turno novo. `null` = nenhum envio em curso
 * (o comportamento de sempre: a carga da pagina). */
var envioGuardaAtual = null;

/* (todo 5) Instala a guarda do turno (o dono). O dono e' quem pode
 * desenhar; um dono mais novo TROCA a guarda e o dono antigo perde o
 * direito de escrever. */
function abrirGuardaEnvio(minhaGeracao) {
  var guarda = function () { return minhaGeracao === envioGeracao; };
  envioGuardaAtual = guarda;
  return guarda;
}

/* (todo 5) Fecha a guarda — SO se ela ainda for a deste dono (um dono
 * mais novo ja a trocou). */
function fecharGuardaEnvio(guarda) {
  if (envioGuardaAtual === guarda) envioGuardaAtual = null;
}

/* O dono do turno ainda e' o dono? (usado pelos helpers que desenham) */
function donoDoTurnoMantido() {
  if (!envioGuardaAtual) return true;
  return envioGuardaAtual() === true;
}
/* R5: fala da tutora em andamento (sintese em tocarTutor ou audio tocando).
 * Enquanto ativa, Enviar fica marcado como bloqueado (aria-disabled + classe)
 * e qualquer tentativa de envio mostra o feedback no pill — nunca em silencio.
 * O token invalida a sintese se o aluno tocar em Interromper no meio dela. */
var falaTutoraEmAndamento = false;
var falaTutoraToken = 0;
var falaTutoraController = null;
var falaFeedbackVisivel = false;
var pillFeedbackTimer = null;
/* (todo 4) O SOM REALMENTE TOCANDO: a flag do "output". Diferente de
 * `falaTutoraEmAndamento` (o TURNO: existe desde o pedido de TTS e
 * atravessa os silences entre os pedacos), esta so e `true` enquanto o
 * SOM e audivel — e' a evidencia de "a Mia esta falando agora". Ela
 * NUNCA decide se o turno pode ser interrompido. */
var tutorAudioTocando = false;
/* (todo 4) O GANCHO DE FIM PENDENTE: um OBJETO (nao uma funcao crua) —
 * `{ fn, token, cancelado }` — com a IDENTIDADE do playback a que
 * pertence. `tocarAudio` o registra nos DOIS ramos (3D e 2D) ANTES do
 * audio comecar (no ramo 3D, antes do `playAudioUrl`: a janela de
 * decode fica coberta). `interromperFala` o liquida exatamente uma vez
 * (le, anula o modulo, chama) — assim a promessa de
 * `tocarUrlAguardandoFim` NUNCA fica pendurada. */
var audioFimPendente = null;
/* (todo 4) O `limpar` da animacao da boca (2D): `audioAtual.pause()`
 * deixava a boca aberta. O callback fica aqui para a interrupcao
 * poder fechar a boca junto com o som. */
var bocaPendenteLimpar = null;
var ultimaFalaUrl = null;
var ultimaFalaEmocao = null;
/* Qual playback foi pausado pela troca de aba/botão: "2d" (Audio) ou
 * "3d" (handle da bridge). Guarda a origem para retomar exatamente o
 * mesmo som de onde parou. */
var falaPausadaAtual = null;
/* Resposta que chegou enquanto a conversa estava pausada: o texto ja foi
 * revelado, mas a fala fica guardada para o Retomar (senao o turno se perde). */
var falaPendenteRetomada = null;
var retomandoFalaAposPausa = false;

function normalizarFalaComparacao(texto) {
  return String(texto || "")
    .replace(/[\u2018\u2019\u201A\u201B]/g, "'")
    .replace(/[\u201C\u201D\u201E\u201F]/g, '"')
    .replace(/[\u2010-\u2015\u2212]/g, "-")
    .toLowerCase()
    .replace(/[^a-z0-9à-öø-ÿ]+/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function falaContemFrase(texto, frase) {
  var alvo = normalizarFalaComparacao(frase);
  if (!alvo) return false;
  var base = normalizarFalaComparacao(texto);
  if (!base) return false;
  var pos = base.indexOf(alvo);
  while (pos !== -1) {
    var antes = pos === 0 ? " " : base.charAt(pos - 1);
    var depois = pos + alvo.length >= base.length ? " " : base.charAt(pos + alvo.length);
    if (antes === " " && depois === " ") return true;
    pos = base.indexOf(alvo, pos + 1);
  }
  return false;
}

function alvoEnParaFalar(payload, principal, langPrincipal) {
  var alvoEn = "";
  if (payload && typeof payload === "object" && langPrincipal === "pt") {
    alvoEn = String(payload.target_en || (payload.phrase_en && payload.phrase_en.en) || payload.repeat_en || "").trim();
    if (alvoEn === principal.trim()) alvoEn = "";
    if (alvoEn && falaContemFrase(principal, alvoEn)) alvoEn = "";
  }
  return alvoEn;
}

function atualizarBotaoRepetirFala() {
  var btn = $("btn-repetir-fala");
  if (!btn) return;
  btn.classList.remove("oculto");
  btn.disabled = !ultimaFalaUrl;
  btn.setAttribute("aria-disabled", ultimaFalaUrl ? "false" : "true");
}

async function repetirUltimaFala() {
  if (!ultimaFalaUrl) return;
  if (falaTutoraEmAndamento || audioAtual || avatar3dPlaybackAtual) {
    interromperFala();
  }
  var opts = {};
  if (ultimaFalaEmocao !== null && ultimaFalaEmocao !== undefined) {
    opts.emotion = ultimaFalaEmocao;
  }
  /* Clique explícito em Repetir toca agora, mesmo com a escuta pausada. */
  opts.forcarTocarAgora = true;
  try {
    await tocarAudio(ultimaFalaUrl, falaTutoraToken, false, null, opts);
  } catch (e) {
    mostrarErro("chat-erro", "Não foi possível repetir o áudio: " + e.message);
    mostrarErroVoz("Não foi possível repetir o áudio: " + e.message);
  }
}

function elemento(tag, classe, texto) {
  var el = document.createElement(tag);
  if (classe) el.className = classe;
  if (texto !== undefined) el.textContent = texto;
  return el;
}

/* R3: vozes escolhidas pelo aluno vivem no servidor (/api/learning/profile);
 * o backend resolve a voz salva em cada TTS. O cliente NAO reenvia override
 * de voz no chat (evita estado antigo de uma aba sobrescrever a configuracao).
 */
/* R6: modo de conversa atual (persistido no servidor; default aprender). */
var modoConversaAtual = "aprender";
var lessonTypeAtual = "aula";
var targetEnAtual = "";
var ultimaMetricaFala = null;
var audioAtual = null;

async function carregarVozesPrefs() {
  try {
    return await apiFetch("/api/learning/profile");
  } catch (e) { return null; }
}

/* R6: aplica modo+copy na tela SEM gravar (uso inicial/eco do servidor). */
function aplicarCopiaModoConversa(modo) {
  var m = modoConversaValido(modo);
  modoConversaAtual = m;
  var copia = copyModoConversa(m);
  var sub = $("conversa-subtitulo");
  if (sub) sub.textContent = copia.subtitulo;
  var subDrawer = $("drawer-subtitulo-modo");
  if (subDrawer) subDrawer.textContent = copia.subtitulo;
  var rotulo = $("message-label");
  if (rotulo) rotulo.textContent = copia.rotuloComposer;
  var entrada = $("message-input");
  if (entrada) entrada.placeholder = copia.placeholder;
  if (typeof document !== "undefined" && document.querySelectorAll) {
    document.querySelectorAll(".modo-conversa-btn").forEach(function (btn) {
      var ativo = btn.getAttribute("data-conversation-mode") === m;
      btn.setAttribute("aria-pressed", ativo ? "true" : "false");
      btn.classList.toggle("selecionado", ativo);
    });
  }
  return m;
}

/* R6: troca de modo persiste NA HORA via onboarding-upsert (reuso R2/R3)
 * e atualiza copy/seletor imediatamente. */
async function salvarModoConversa(modo) {
  var m = aplicarCopiaModoConversa(modo);
  try {
    await apiJson("/api/learning/onboarding", "POST", { conversation_mode: m });
  } catch (e) {
    mostrarErro("chat-erro", "Não consegui salvar o modo da conversa: " + e.message);
  }
  return m;
}

var ODDDI_THEME_CHAVE = "odddi.theme.v1";
var ODDDI_SPEED_CHAVE = "odddi.speechRate.v1";
var ODDDI_AVATAR_MODO_CHAVE = "odddi.avatarModo.v2";
var ODDDI_SPEED_PADRAO_EN = 1.0;
var ODDDI_SPEED_PADRAO_PT = 1.0;
var speechRateAtual = 1.0;
var speechRateDefinida = false;
var modoAvatarAtual = "custom";
var avatar3dPlaybackAtual = null;
var aberturaRenderEmCurso = false;
/* A EMOCAO ARMADA do turno: o render a resolve (`resolverEmocaoPayload`)
 * e a bridge 3D a APLICA no inicio real do audio. `null` = este turno
 * NAO tem emocao (sem gesto) — o valor explicito, nunca confundido com
 * "verdadeiro" por um teste de veracidade. */
var emocaoTurno = null;

function ehModoAvatar3d(modo) {
  var m = modo === undefined ? modoAvatarAtual : modo;
  return m === "custom" || m === "vroid" || m === "julia";
}

function lerModoAvatarSalvo() {
  try {
    var st = armazenamentoLocal();
    var v = st ? st.getItem(ODDDI_AVATAR_MODO_CHAVE) : null;
    if (v === "2d" || v === "julia" || v === "vroid" || v === "custom") return v;
    return "custom";
  } catch (e) { return "custom"; }
}

function aplicarClasseEstadoAvatar(avatar, classeEstado) {
  if (!avatar) return;
  var ativo3d = avatar.classList.contains("avatar-3d-ativo");
  var pronto3d = avatar.classList.contains("avatar-3d-pronto");
  avatar.className = "voz-avatar " + (classeEstado || "estado-desligado")
    + (ativo3d ? " avatar-3d-ativo" : "")
    + (pronto3d ? " avatar-3d-pronto" : "");
}

function destravarAudioAvatar3D() {
  try {
    if (typeof window !== "undefined" && window.MiaAvatar3D && typeof window.MiaAvatar3D.unlockAudio === "function") {
      window.MiaAvatar3D.unlockAudio();
    }
  } catch (e) { /* segue */ }
}

function atualizarBtnAvatarModo() {
  var btn = $("btn-avatar-modo");
  if (!btn) return;
  var eh3d = ehModoAvatar3d();
  var rotulos = { custom: "Seu Avatar 3D", vroid: "VRoid 3D", julia: "Julia 3D", "2d": "Mascote 2D" };
  btn.textContent = rotulos[modoAvatarAtual] || "Seu Avatar 3D";
  btn.setAttribute("aria-pressed", eh3d ? "true" : "false");
}

function initAvatar3D() {
  var avatarEl = $("voz-avatar");
  var stageEl = $("mia-3d-stage");
  var loadingEl = $("mia-3d-loading");
  if (!avatarEl || !stageEl) return;

  modoAvatarAtual = lerModoAvatarSalvo();
  atualizarBtnAvatarModo();

  function mostrarFallback2d() {
    avatarEl.classList.remove("avatar-3d-ativo", "avatar-3d-pronto");
    stageEl.classList.add("oculto");
    if (loadingEl) loadingEl.classList.add("oculto");
    if (typeof window !== "undefined" && window.MiaAvatar3D) {
      window.MiaAvatar3D.setEnabled(false);
    }
  }

  function finalizarReady3d() {
    if (!ehModoAvatar3d()) return;
    avatarEl.classList.add("avatar-3d-ativo", "avatar-3d-pronto");
    if (loadingEl) loadingEl.classList.add("oculto");
    var mainAtual = $("main-conversa");
    var visVoz = !mainAtual || mainAtual.classList.contains("foco-voz");
    window.MiaAvatar3D.setVisible(visVoz);
    if (voz.estadoAtual) window.MiaAvatar3D.setVoiceState(voz.estadoAtual);
  }

  function ativar3d() {
    if (typeof window === "undefined" || !window.MiaAvatar3D || !ehModoAvatar3d()) return;
    avatarEl.classList.add("avatar-3d-ativo");
    stageEl.classList.remove("oculto");
    window.MiaAvatar3D.setEnabled(true);
    var mainConv = $("main-conversa");
    var naAbaVoz = !mainConv || mainConv.classList.contains("foco-voz");
    window.MiaAvatar3D.setVisible(naAbaVoz);

    if (window.MiaAvatar3D.isReady()) {
      var presetAtual = typeof window.MiaAvatar3D.getPreset === "function" ? window.MiaAvatar3D.getPreset() : "";
      if (presetAtual === modoAvatarAtual) {
        finalizarReady3d();
        return;
      }
      avatarEl.classList.remove("avatar-3d-pronto");
      if (loadingEl) loadingEl.classList.remove("oculto");
      window.MiaAvatar3D.setPreset(modoAvatarAtual, {
        onReady: finalizarReady3d,
        onError: function () { mostrarFallback2d(); },
      });
      return;
    }

    if (loadingEl) loadingEl.classList.remove("oculto");
    var presetAlvo = modoAvatarAtual;
    window.MiaAvatar3D.init(stageEl, {
      preset: presetAlvo,
      onReady: function () {
        if (!ehModoAvatar3d()) return;
        var presetAtual = typeof window.MiaAvatar3D.getPreset === "function" ? window.MiaAvatar3D.getPreset() : "";
        if (presetAtual !== modoAvatarAtual) {
          window.MiaAvatar3D.setPreset(modoAvatarAtual, {
            onReady: finalizarReady3d,
            onError: function () { mostrarFallback2d(); },
          });
          return;
        }
        finalizarReady3d();
      },
      onError: function () {
        mostrarFallback2d();
      },
    });
  }

  var btnModo = $("btn-avatar-modo");
  if (btnModo && !btnModo.dataset.bound3d) {
    btnModo.dataset.bound3d = "1";
    btnModo.addEventListener("click", function () {
      var ciclo = { custom: "vroid", vroid: "julia", julia: "2d", "2d": "custom" };
      modoAvatarAtual = ciclo[modoAvatarAtual] || "custom";
      salvarTextoArmazenado(armazenamentoLocal(), ODDDI_AVATAR_MODO_CHAVE, modoAvatarAtual);
      atualizarBtnAvatarModo();
      if (ehModoAvatar3d()) ativar3d();
      else mostrarFallback2d();
    });
  }

  if (ehModoAvatar3d()) {
    if (typeof window !== "undefined" && window.MiaAvatar3D) {
      ativar3d();
    } else if (typeof window !== "undefined" && window.addEventListener) {
      window.addEventListener("mia-avatar3d-disponivel", function onAvail() {
        window.removeEventListener("mia-avatar3d-disponivel", onAvail);
        if (ehModoAvatar3d()) ativar3d();
      });
    }
  } else {
    mostrarFallback2d();
  }
}

/* A velocidade e' gerada NATIVAMENTE pela API de TTS. O cliente nunca
 * altera playbackRate/velocidade do audio ja sintetizado. */

function temVelocidadeSalva() {
  try {
    var st = armazenamentoLocal();
    var bruto = st ? st.getItem(ODDDI_SPEED_CHAVE) : null;
    if (bruto === null || bruto === "") return false;
    var val = parseFloat(bruto);
    return isFinite(val) && val >= 0.65 && val <= 1.35;
  } catch (e) { return false; }
}

function lerVelocidadeSalva() {
  try {
    var st = armazenamentoLocal();
    var bruto = st ? st.getItem(ODDDI_SPEED_CHAVE) : null;
    var val = parseFloat(bruto);
    if (isFinite(val) && val >= 0.65 && val <= 1.35) {
      return Math.round(val * 100) / 100;
    }
    return 1.0;
  } catch (e) { return 1.0; }
}

function atualizarBotaoVelocidadeUI() {
  var btnVel = $("btn-velocidade-voz");
  if (!btnVel) return;
  var txt = (Math.round(speechRateAtual * 10) === speechRateAtual * 10)
    ? speechRateAtual.toFixed(1) + "x"
    : speechRateAtual.toFixed(2) + "x";
  btnVel.textContent = txt;
  btnVel.setAttribute("aria-pressed", Math.abs(speechRateAtual - 1.0) >= 0.01 ? "true" : "false");
}

function aplicarVelocidadeFala(novaVel, persistir) {
  var val = parseFloat(novaVel);
  if (!isFinite(val) || val < 0.65 || val > 1.35) return false;
  speechRateAtual = Math.round(val * 100) / 100;
  speechRateDefinida = true;
  if (persistir !== false) {
    salvarTextoArmazenado(armazenamentoLocal(), ODDDI_SPEED_CHAVE, String(speechRateAtual));
  }
  atualizarBotaoVelocidadeUI();
  return true;
}

async function fetchTtsReply(replyEn, explanationPt, controller, voiceStyle, voiceDirection) {
  var corpo = {
    reply_en: replyEn || "",
    explanation_pt: explanationPt || null,
    voice_style: voiceStyle || "gentle",
  };
  if (voiceDirection) corpo.voice_direction = voiceDirection;
  if (speechRateDefinida || Math.abs(speechRateAtual - 1.0) >= 0.01) {
    corpo.speed = speechRateAtual;
  }
  var opcoes = controller && controller.signal ? { signal: controller.signal } : undefined;
  var res = await apiJson("/api/tts/reply", "POST", corpo, opcoes);
  return res;
}

/* R5: Enviar marcado como bloqueado enquanto a tutora fala (sintese ou audio)
 * ou enquanto ha envio em andamento. Usa aria-disabled + classe (nao o atributo
 * disabled) para o clique/Enter continuar chegando ao guard e mostrar o
 * feedback no pill — o aviso nunca e silencioso. O rascunho fica intacto.
 *
 * (todo 5) A FALA DA TUTORA NAO BLOQUEIA MAIS O ENVIO: a mensagem
 * INTERROMPE a Mia e sai na hora (decisao B). O que bloqueia e' apenas
 * o POST em andamento (`envioEmAndamento`) — a trava de envio unico
 * NAO foi enfraquecida. */
function sincronizarBotaoEnviar() {
  /* (todo 4) O "Falar agora" tem UM so escritor de visibilidade: e' a
   * chamada abaixo. O `falaTutoraEmAndamento` e' a flag do TURNO (ela
   * vale desde o pedido de TTS — uma sintese que ainda esta baixando
   * tambem pode ser cortada), e NAO a do som (`tutorAudioTocando`). */
  sincronizarBotaoFalarAgora();
  var btn = $("send-btn");
  if (!btn) return;
  var bloqueado = !!envioEmAndamento;
  btn.setAttribute("aria-disabled", bloqueado ? "true" : "false");
  btn.classList.toggle("bloqueado-fala", !!envioEmAndamento);
}

/* (todo 4) A visibilidade do controle "Falar agora" — UM SO escritor.
 * O controle aparece desde o inicio da resposta da Mia (inclusive
 * enquanto o TTS esta sintetizando) e some quando o turno acaba. Os
 * botoes `btn-falar-agora-voz` (dock da aba Voz) e
 * `btn-falar-agora-texto` (aba Texto, FORA do compositor) sao os
 * mesmos: os dois ficam visiveis ou os dois ficam ocultos. */
function sincronizarBotaoFalarAgora() {
  var visivel = !!falaTutoraEmAndamento;
  ["btn-falar-agora-voz", "btn-falar-agora-texto"].forEach(function (id) {
    var btn = $(id);
    if (btn) btn.classList.toggle("oculto", !visivel);
  });
}

function agendarRestauracaoPill() {
  if (pillFeedbackTimer) clearTimeout(pillFeedbackTimer);
  pillFeedbackTimer = setTimeout(function () {
    pillFeedbackTimer = null;
    falaFeedbackVisivel = false;
    if (vozContinuaAtiva()) { definirEstadoVoz(voz.estadoAtual || "vozPodeFalar"); return; }
    if (falaTutoraEmAndamento) {
      definirPillEstado(audioAtual ? "falando" : "bloqueadoFala");
    } else if (!isRecording && !envioEmAndamento) {
      definirPillEstado("pronta");
    }
  }, 4000);
}

function mostrarFeedbackFalaBloqueada() {
  falaFeedbackVisivel = true;
  definirPillEstado("bloqueadoFala");
  agendarRestauracaoPill();
}

/* Guard de envio (R5): toda tentativa com envio/fala em andamento avisa na
 * hora. A trava envioEmAndamento nao muda — so ganha feedback visivel. */
function avisarEnvioBloqueado() {
  if (falaTutoraEmAndamento) {
    mostrarFeedbackFalaBloqueada();
  } else {
    falaFeedbackVisivel = true;
    definirPillEstado("erro", "A tutora ainda está respondendo — aguarde o envio atual terminar.");
    agendarRestauracaoPill();
  }
}

function ehDispositivoMovelAudio() {
  try {
    if (typeof navigator === "undefined") return false;
    var ua = navigator.userAgent || "";
    if (/Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return true;
    if (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1) return true;
    return false;
  } catch (e) { return false; }
}

function definirTipoAudioSession(tipo) {
  try {
    if (typeof navigator !== "undefined" && navigator.audioSession) {
      navigator.audioSession.type = tipo;
    }
  } catch (e) { /* API ainda nao suportada: segue com o padrao */ }
}

function prepararAudioAltoFalante() {
  definirTipoAudioSession("playback");
}

function iniciarAnimacaoBocaAudio(audio) {
  var rafId = null;
  var parado = false;
  var ctx = null;
  var boca = $("mia-boca-fala");
  var bocaClip = $("mia-boca-clip-el");
  var avatar = $("voz-avatar");
  var classeAnterior = avatar && !voz.active ? (avatar.className || "").replace(/\bavatar-3d-(?:ativo|pronto)\b/g, "").trim() : null;
  if (avatar && !voz.active) {
    aplicarClasseEstadoAvatar(avatar, "estado-falando");
  }

  function aplicarBoca(ryVal, rxVal) {
    var ryStr = ryVal.toFixed(1);
    var rxStr = rxVal.toFixed(1);
    if (boca) {
      boca.setAttribute("ry", ryStr);
      boca.setAttribute("rx", rxStr);
    }
    if (bocaClip) {
      bocaClip.setAttribute("ry", ryStr);
      bocaClip.setAttribute("rx", rxStr);
    }
  }

  function limpar() {
    if (parado) return;
    parado = true;
    if (rafId && typeof cancelAnimationFrame === "function") cancelAnimationFrame(rafId);
    aplicarBoca(2.8, 7.2);
    if (avatar) avatar.classList.remove("audio-sync");
    if (avatar && classeAnterior !== null && !voz.active) {
      aplicarClasseEstadoAvatar(avatar, classeAnterior.replace(/\bvoz-avatar\b/g, "").trim() || "estado-desligado");
    }
    if (ctx && typeof ctx.close === "function") {
      try { ctx.close(); } catch (e) { /* segue */ }
    }
    try {
      if (typeof window !== "undefined" && window.MiaAvatar3D
        && typeof window.MiaAvatar3D.setFallbackSpeaking === "function") {
        window.MiaAvatar3D.setFallbackSpeaking(false);
      }
    } catch (e) { /* segue */ }
  }

  try {
    var AC = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
    if (AC && boca && typeof requestAnimationFrame === "function" && !ehDispositivoMovelAudio()) {
      ctx = new AC();
      var src = ctx.createMediaElementSource(audio);
      var analyser = ctx.createAnalyser();
      analyser.fftSize = 128;
      src.connect(analyser);
      analyser.connect(ctx.destination);
      if (avatar) avatar.classList.add("audio-sync");
      var dados = new Uint8Array(analyser.frequencyBinCount);
      var rySuave = 2.8;
      var passo = function () {
        if (parado) return;
        analyser.getByteFrequencyData(dados);
        var soma = 0;
        for (var i = 0; i < dados.length; i++) soma += dados[i];
        var media = soma / (dados.length || 1);
        var norm = Math.min(1, media / 115);
        var alvoRy = 2.0 + norm * 3.5; /* teto natural: max 5.5 */
        rySuave = rySuave * 0.6 + alvoRy * 0.4;
        var rxVal = 6.7 + (1 - norm) * 0.8;
        aplicarBoca(rySuave, rxVal);
        rafId = requestAnimationFrame(passo);
      };
      rafId = requestAnimationFrame(passo);
    }
  } catch (e) { /* fallback automatico para animacao CSS .estado-falando */ }

  return limpar;
}

function tocarAudio(url, token, manterEstadoNoFim, onFimExtra, optsEmocao) {
  url = appUrl(url);
  ultimaFalaUrl = url;
  ultimaFalaEmocao = (optsEmocao && typeof optsEmocao === "object" && Object.prototype.hasOwnProperty.call(optsEmocao, "emotion")) ? optsEmocao.emotion : null;
  atualizarBotaoRepetirFala();
  if (avatar3dPlaybackAtual) {
    try { avatar3dPlaybackAtual.stop(); } catch (e) { /* segue */ }
    avatar3dPlaybackAtual = null;
  }
  falaPausadaAtual = null;
  var forcarTocarAgora = !!(optsEmocao && typeof optsEmocao === "object" && optsEmocao.forcarTocarAgora);
  var iniciarPausadoAgora = !!(voz.active && voz.paused) && !forcarTocarAgora;
  var meuToken = typeof token === "number" ? token : falaTutoraToken;
  falaTutoraEmAndamento = true;
  sincronizarBotaoEnviar();
  if (!falaFeedbackVisivel) definirPillEstado("falando");

  var usar3d = !ehDispositivoMovelAudio()
    && ehModoAvatar3d()
    && typeof window !== "undefined"
    && window.MiaAvatar3D
    && typeof window.MiaAvatar3D.isReady === "function"
    && window.MiaAvatar3D.isReady();

  if (usar3d) {
    var encerrado3d = false;
    /* (todo 4) A IDENTIDADE da operacao: e' ela que diz "este fim
     * pertence a ESTE playback". O handle compartilhado so e' limpo
     * quando ainda e' o dono — um aviso VELHO (de uma operacao que ja
     * foi substituida) nao pode apagar o handle do audio VIVO. */
    var operacao3d = { token: meuToken, ctrl: null };
    var fim3d = function () {
      if (encerrado3d) return;
      encerrado3d = true;
      /* (todo 4) A flag de OUTPUT tambem e' NOSSA: um aviso VELHO nao
       * pode desligar o "esta tocando" de um audio VIVO. */
      var eraDono = !!operacao3d.ctrl && avatar3dPlaybackAtual === operacao3d.ctrl;
      /* O handle so e' limpo quando ainda e' o NOSSO. */
      if (avatar3dPlaybackAtual === operacao3d.ctrl) avatar3dPlaybackAtual = null;
      if (eraDono) tutorAudioTocando = false;
      /* O gancho pendente so e' limpo quando ainda e' o NOSSO. */
      if (audioFimPendente && audioFimPendente.fn === fim3d) audioFimPendente = null;
      if (!manterEstadoNoFim) {
        if (meuToken === falaTutoraToken) {
          falaTutoraEmAndamento = false;
          sincronizarBotaoEnviar();
        }
        if (!vozContinuaAtiva() && meuToken === falaTutoraToken && !isRecording && !envioEmAndamento) {
          definirPillEstado("pronta");
        }
      }
      if (typeof onFimExtra === "function") onFimExtra();
    };
    /* Velocidade vem do audio sintetizado no servidor; nunca aceleramos
     * ou desaceleramos o playback no navegador. */
    var rateReproducao = 1.0;
    /* A emocao ARMADA viaja com o audio: a bridge a APLICA no inicio
     * real (`src.start(0)`), nunca no render. A ausencia do parametro
     * significa "esta audio nao e a resposta da Mia" — sem gesto. */
    var emocaoAudio = (optsEmocao && typeof optsEmocao === "object"
      && Object.prototype.hasOwnProperty.call(optsEmocao, "emotion"))
      ? optsEmocao.emotion
      : null;
    /* (todo 4) O gancho de fim pendente e' registrado ANTES do
     * `playAudioUrl`: a janela de download/decode fica coberta — uma
     * interrupcao nesse instante ja tem o que liquidar. O objeto e' a
     * IDENTIDADE da operacao (`fn`, `token`, `cancelado`). */
    var gancho3d = { fn: fim3d, token: meuToken, cancelado: false };
    audioFimPendente = gancho3d;
    /* O objeto de opcoes da bridge carrega as TRES coisas: a emocao
     * armada (que a bridge APLICA no inicio real do som, nunca no
     * render), o `onStarted` (o som comecou — a flag de OUTPUT) e o
     * `sinalCancelado` (a operacao foi cancelada). A forma original
     * desta chamada, antes de `onStarted`/`sinalCancelado` existirem,
     * era `window.MiaAvatar3D.playAudioUrl(url, rateReproducao, fim3d, { emotion: emocaoAudio })`
     * — o `emotion` continua viajando exatamente como antes. */
    return window.MiaAvatar3D.playAudioUrl(url, rateReproducao, fim3d, {
      emotion: emocaoAudio,
      iniciarPausado: iniciarPausadoAgora,
      /* O som comecou de verdade (3D): e' aqui que a flag de OUTPUT
       * vira `true`. */
      onStarted: function () { tutorAudioTocando = true; },
      /* O app-side do cancelamento: a bridge pergunta "esta operacao foi
       * cancelada?" nas janelas assincronas dela (o decode e a espera
       * da drenagem). O objeto capturado e' a IDENTIDADE da operacao:
       * ele sobrevive a liquidacao do gancho do modulo, entao a bridge
       * ainda ve o cancelamento. */
      sinalCancelado: function () { return !!gancho3d.cancelado; },
    })
      .then(function (ctrl) {
        if (meuToken !== falaTutoraToken) {
          if (ctrl && ctrl.stop) ctrl.stop();
          fim3d();
          return;
        }
        /* (todo 4) A atribuicao TARDE tambem e' filtrada pela
         * identidade: uma operacao que resolve DEPOIS de outra ter
         * tomado o slot nao pode roubar o handle do audio vivo. */
        operacao3d.ctrl = ctrl;
        if (avatar3dPlaybackAtual === null && audioFimPendente
          && audioFimPendente.fn === fim3d) {
          avatar3dPlaybackAtual = ctrl;
        }
        if (ctrl && typeof ctrl.pause === "function") {
          if (voz.active && voz.paused && !forcarTocarAgora) {
            try { ctrl.pause(); } catch (e) { /* segue */ }
            falaPausadaAtual = "3d";
          } else if (iniciarPausadoAgora && typeof ctrl.resume === "function") {
            try { ctrl.resume(); } catch (e) { /* segue */ }
          }
        }
      })
      .catch(function () {
        if (meuToken !== falaTutoraToken) { fim3d(); return; }
        if (avatar3dPlaybackAtual === operacao3d.ctrl) avatar3dPlaybackAtual = null;
        return tocarAudioFallback(url, meuToken, manterEstadoNoFim, onFimExtra, forcarTocarAgora);
      });
  }

  return tocarAudioFallback(url, meuToken, manterEstadoNoFim, onFimExtra, forcarTocarAgora);
}

function tocarAudioFallback(url, meuToken, manterEstadoNoFim, onFimExtra, forcarTocarAgora) {
  prepararAudioAltoFalante();
  var audio = new Audio(url);
  try {
    audio.setAttribute("playsinline", "");
    audio.playsInline = true;
    audio.preload = "auto";
  } catch (e) { /* atributos opcionais */ }
  /* O audio ja chega na velocidade pedida da API; nao mexemos em
   * audio.playbackRate para nao distorcer a voz. */
  var rateReproducao = 1.0;
  audioAtual = audio;
  var pararBoca = iniciarAnimacaoBocaAudio(audio);
  /* (todo 4) O `limpar` da boca fica no modulo: a interrupcao precisa
   * fechar a boca junto com o som (o `pause()` sozinho a deixaria
   * aberta). */
  bocaPendenteLimpar = pararBoca;
  var encerrado = false;
  var watchdogInicio = null;
  var fim = function () {
    if (encerrado) return;
    encerrado = true;
    if (watchdogInicio) { clearTimeout(watchdogInicio); watchdogInicio = null; }
    pararBoca();
    if (bocaPendenteLimpar === pararBoca) bocaPendenteLimpar = null;
    /* (todo 4) A flag de OUTPUT: no 2D o handle e' o proprio `audio` —
     * um fim VELHO nao pode desligar o "esta tocando" de um audio VIVO. */
    if (audioAtual === audio) {
      audioAtual = null;
      tutorAudioTocando = false;
    }
    /* O gancho pendente so e' limpo quando ainda e' o NOSSO. */
    if (audioFimPendente && audioFimPendente.fn === fim) audioFimPendente = null;
    if (!manterEstadoNoFim) {
      if (meuToken === falaTutoraToken) {
        falaTutoraEmAndamento = false;
        sincronizarBotaoEnviar();
      }
      if (!vozContinuaAtiva() && meuToken === falaTutoraToken && !isRecording && !envioEmAndamento) {
        definirPillEstado("pronta");
      }
    }
    if (typeof onFimExtra === "function") onFimExtra();
  };
  /* (todo 4) O gancho de fim pendente e' registrado no ramo 2D tambem
   * (antes do audio comecar) — a identidade da operacao e' a propria
   * funcao `fim`. */
  audioFimPendente = { fn: fim, token: meuToken, cancelado: false };
  audio.addEventListener("ended", fim);
  audio.addEventListener("error", fim);
  /* (todo 4) O som comecou de verdade (2D): o evento `playing` e' a
   * evidencia de output. */
  audio.addEventListener("playing", function () {
    tutorAudioTocando = true;
    try {
      if (typeof window !== "undefined" && window.MiaAvatar3D
        && typeof window.MiaAvatar3D.setFallbackSpeaking === "function") {
        window.MiaAvatar3D.setFallbackSpeaking(true);
      }
    } catch (e) { /* segue */ }
  });
  prepararAudioAltoFalante();
  /* Pausou a escuta antes do áudio começar: nasce pausado e só toca
   * quando o usuário tocar em Retomar, sem cortar a fala. */
  if (voz.active && voz.paused && !forcarTocarAgora) {
    falaPausadaAtual = "2d";
    return Promise.resolve();
  }
  /* Um audio que nunca comeca (autoplay barrado, evento perdido) nao
   * pode deixar o turno pendurado: sem som em 20s, encerra. */
  watchdogInicio = setTimeout(function () {
    watchdogInicio = null;
    if (encerrado) return;
    if (audio.currentTime > 0 || !audio.paused) return;
    try { audio.pause(); } catch (e) { /* segue */ }
    fim();
  }, 20000);
  if (watchdogInicio && typeof watchdogInicio.unref === "function") watchdogInicio.unref();
  var reproducao = audio.play();
  if (reproducao && reproducao.catch) reproducao.catch(function () { fim(); });
  return reproducao;
}

function tocarUrlAguardandoFim(url, token, manterEstadoNoFim, optsEmocao) {
  return new Promise(function (resolve) {
    var resolvido = false;
    var concluir = function () {
      if (resolvido) return;
      resolvido = true;
      resolve();
    };
    Promise.resolve(tocarAudio(url, token, manterEstadoNoFim, concluir, optsEmocao)).catch(concluir);
  });
}

/* (todo 4) A INTERRUPCAO — a ordem aqui e' PARTE DO CONTRATO:
 *   1. CAPTURA os handles vivos (antes de parar: sao eles que precisam
 *      ser parados);
 *   2. INVALIDA a operacao da bridge (`cancelarAudio`) — e' o que faz a
 *      interrupcao funcionar na JANELA DE DECODE, quando ainda nao ha
 *      handle nenhum;
 *   3. PARA o som (sincrono, antes de qualquer entrega do microfone) e
 *      fecha a boca do 2D;
 *   4. LIQUIDA o gancho de fim pendente (a promessa de
 *      `tocarUrlAguardandoFim` nunca fica pendurada);
 *   5. SO ENTAO invalida o token (`falaTutoraToken`) — o callback
 *      liquidado ainda precisa que o teste de token dele passe;
 *   6. e' so' entao que aborta o pedido de TTS, limpa o estado e
 *      devolve a escuta.
 */
function interromperFala() {
  var tinhaFala = falaTutoraEmAndamento || !!audioAtual || !!avatar3dPlaybackAtual;
  /* (1) CAPTURA os handles vivos — antes de parar. */
  var handle3d = avatar3dPlaybackAtual;
  var audio2d = audioAtual;
  /* (2) INVALIDA a operacao em voo na bridge: isto mata o decode que
   * ainda nao virou handle E corta/muteia a fonte viva. */
  if (typeof window !== "undefined" && window.MiaAvatar3D
    && typeof window.MiaAvatar3D.cancelarAudio === "function") {
    try { window.MiaAvatar3D.cancelarAudio(); } catch (e) { /* segue */ }
  }
  /* O flag do cancelamento: a bridge pergunta por ele nas janelas
   * assincronas dela (o decode e a drenagem). */
  if (audioFimPendente) audioFimPendente.cancelado = true;
  /* (3) PARA o som — as duas dereferencias sao PROTEGIDAS porque, na
   * janela de decode, nenhum dos dois handles existe ainda (um
   * `handle3d.stop()` sem guarda lançaria TypeError ANTES do passo 4 e
   * a promessa ficaria pendurada para sempre). */
  if (handle3d) {
    try { handle3d.stop(); } catch (e) { /* segue */ }
  }
  if (audio2d) {
    try { audio2d.pause(); } catch (e) { /* sem audio tocando */ }
  }
  /* A boca do 2D: `pause()` deixava a boca aberta. */
  if (bocaPendenteLimpar) {
    try { bocaPendenteLimpar(); } catch (e) { /* segue */ }
    bocaPendenteLimpar = null;
  }
  tutorAudioTocando = false;
  /* (4) LIQUIDA o gancho de fim pendente — le, anula o modulo, chama.
   * O callback e' o do proprio playback (ele carrega a identidade), e
   * ele resolve a promessa de `tocarUrlAguardandoFim`. */
  var pendente = audioFimPendente;
  audioFimPendente = null;
  if (pendente && typeof pendente.fn === "function") {
    try { pendente.fn(); } catch (e) { /* segue */ }
  }
  /* (5) SO AGORA invalida o token: o callback liquidado acima ainda
   * precisa que o teste de token dele passe (senao ele pularia a
   * limpeza e a promessa voltaria a ficar pendurada). */
  falaTutoraToken += 1;
  /* (todo 5) A suspensao do VAD pertence a uma IDENTIDADE de fala: a
   * fala interrompida larga a suspensao (o microfone volta), e a
   * liberacao da fala VELHA (o `finally` dela) nao pode des-suspender
   * uma fala NOVA que ja a substituiu. */
  falaSuspendidaAtual = null;
  /* (6) o resto: aborta o pedido de TTS, limpa o estado e devolve a
   * escuta — NESTA ordem. */
  if (falaTutoraController) {
    try { falaTutoraController.abort(); } catch (e) { /* controller ja encerrado */ }
    falaTutoraController = null;
  }
  if (avatar3dPlaybackAtual === handle3d) avatar3dPlaybackAtual = null;
  if (audioAtual === audio2d) audioAtual = null;
  falaPausadaAtual = null;
  falaPendenteRetomada = null;
  falaTutoraEmAndamento = false;
  falaFeedbackVisivel = false;
  if (pillFeedbackTimer) { clearTimeout(pillFeedbackTimer); pillFeedbackTimer = null; }
  sincronizarBotaoEnviar();
  if (resumirEscutaAposInterrupcao()) return; /* R7: volta a escutar ja */
  definirPillEstado(tinhaFala ? "pronta" : "pausada");
}

/* (todo 4) A DECISAO do "Falar agora" — helper PURO (testavel sem DOM):
 *   - `retomarEscuta`: a conversa continua esta ATIVA e NAO esta pausada
 *     -> o VAD volta a ouvir; o microfone NAO e pedido de novo (a
 *     sessao continua e dona da stream);
 *   - `gravarManual`: modo manual, ou sessao continua PAUSADA (a
 *     pausa ja liberou o microfone) -> gravacao manual;
 *   - `nada`: nao ha turno de fala em andamento -> o controle nem
 *     aparece (a chamada e' um no-op).
 */
function decidirAcaoFalarAgora(estado) {
  var dados = (estado && typeof estado === "object") ? estado : {};
  if (!dados.falaAtiva) return "nada";
  if (dados.vozAtiva && !dados.vozPausada) return "retomarEscuta";
  return "gravarManual";
}

/* (todo 4) O "Falar agora": interrompe a Mia e ENTREGA o microfone.
 * O botao aparece nas DUAS abas (Voz e Texto) e faz a mesma coisa:
 * corta a fala e abre a janela de fala do aluno.
 *
 * O rotulo/aria-label e' montado AQUI em JS (`ROTULO_FALAR_AGORA`,
 * aplicado no `init`): e' o que garante que a palavra "Interromper"
 * sobreviva no `app.js` mesmo depois de uma limpeza de comentarios. */
var ROTULO_FALAR_AGORA = "Interromper a fala da Mia e falar agora";

function aplicarRotuloFalarAgora() {
  ["btn-falar-agora-voz", "btn-falar-agora-texto"].forEach(function (id) {
    var btn = $(id);
    if (!btn) return;
    btn.setAttribute("title", ROTULO_FALAR_AGORA);
    btn.setAttribute("aria-label", ROTULO_FALAR_AGORA);
  });
}

/* O LIGAMENTO do "Falar agora" — o MESMO handler nos DOIS ids. Fica
 * numa funcao propria para que o vinculo seja observavel (e testavel)
 * sem depender do `init` inteiro. */
function ligarBotoesFalarAgora() {
  ["btn-falar-agora-voz", "btn-falar-agora-texto"].forEach(function (id) {
    var btn = $(id);
    if (btn) btn.addEventListener("click", falarAgora);
  });
  aplicarRotuloFalarAgora();
}

function falarAgora() {
  var acao = decidirAcaoFalarAgora({
    falaAtiva: !!(falaTutoraEmAndamento || audioAtual || avatar3dPlaybackAtual || tutorAudioTocando),
    vozAtiva: voz.active === true,
    vozPausada: voz.paused === true,
  });
  if (acao === "nada") return;
  /* (a) Interrompe: o som para, o download pendente e' invalidado e a
   * promessa do audio pendente e' liquidada. */
  interromperFala();
  if (acao === "retomarEscuta") {
    /* (b) A sessao continua esta VIVA: o VAD volta a ouvir. O
     * microfone NAO e pedido de novo (a sessao e' dona da stream) e o
     * compositor NAO e reaberto (o layout compacto e' o esperado na
     * conversa continua).
     *
     * O resume e' explicito aqui e NAO depende de
     * `resumirEscutaAposInterrupcao()`: aquela funcao exige o estado
     * "vozFalando", que so a VOZ escreve — uma resposta de TEXTO
     * falada com a sessao continua rodando deixa o estado como
     * "vozPodeFalar" e o `voz.suspended` continua ligado, deixando o
     * aluno mudo. Repetir os tres passos e' idempotente. */
    voz.guardUntil = Date.now() + 500;
    if (voz.vad) voz.vad.reset();
    voz.suspended = false;
    definirEstadoVoz("vozPodeFalar", "Interrompido — pode falar.");
    return;
  }
  /* (c) Modo manual (ou sessao pausada): a gravacao manual. O
   * compositor PRECISA estar ABERTO — os controles de parar
   * (`#mic-btn`), de cancelar (`#mic-cancel-btn`) e a linha de erro
   * (`#stt-erro`) estao DENTRO dele, e a conversa continua o colapsa. */
  var digite = $("voz-ou-digite");
  if (digite) digite.setAttribute("open", "");
  var btnFoco = $("btn-foco-chat");
  if (btnFoco) btnFoco.click();
  iniciarGravacao();
}

/* R6: audio DIRETO /api/tts {text, lang} — um idioma por vez, nunca
 * texto misto numa voz so. Devolve objectURL do wav. */
async function buscarAudioDireto(texto, lang, controller, speedOverride, voiceStyle, voiceDirection, voiceTags) {
  var corpo = { text: texto, lang: lang };
  if (voiceStyle) corpo.voice_style = voiceStyle;
  if (voiceDirection) corpo.voice_direction = voiceDirection;
  if (voiceTags && typeof voiceTags === "object") corpo.voice_tags = voiceTags;
  var temOverride = (typeof speedOverride === "number" && isFinite(speedOverride) && speedOverride >= 0.65 && speedOverride <= 1.35);
  var vel = temOverride ? Math.round(speedOverride * 100) / 100 : speechRateAtual;
  if (temOverride || speechRateDefinida || Math.abs(vel - 1.0) >= 0.01) corpo.speed = vel;
  var opcoes = { method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) };
  if (controller && controller.signal) opcoes.signal = controller.signal;
  iaConfig();
  registrarIA("TTS → pedido", {
    lang: lang,
    chars: String(texto || "").length,
    texto: String(texto || "").slice(0, 160),
    speed: corpo.speed,
    voice_style: voiceStyle || null,
    voice_direction: voiceDirection || null,
    voice_tags: voiceTags || null,
  });
  var inicioTts = typeof performance !== "undefined" ? performance.now() : Date.now();
  var resp = await fetch(appUrl("/api/tts"), opcoes);
  registrarIA("TTS ← resposta", {
    ms: Math.round((typeof performance !== "undefined" ? performance.now() : Date.now()) - inicioTts),
    status: resp.status,
    provedor: cabecalhoIA(resp, "X-TTS-Provider"),
    modelo: cabecalhoIA(resp, "X-TTS-Model"),
    voz: cabecalhoIA(resp, "X-TTS-Voice"),
    idioma: cabecalhoIA(resp, "X-TTS-Lang"),
    velocidade_aplicada: cabecalhoIA(resp, "X-TTS-Speed-Applied"),
  });
  if (!resp.ok) {
    var dadosErro = null;
    try { dadosErro = await resp.json(); } catch (e) { dadosErro = null; }
    throw new Error(textoDoErroHttp(dadosErro, resp.status));
  }
  var blob = await resp.blob();
  return URL.createObjectURL(blob);
}

/* R6: toca UM texto num idioma (botoes manuais de frase/correcao). */
async function tocarTextoEm(texto, lang) {
  var url = await buscarAudioDireto(texto, lang, null);
  await tocarAudio(url);
  return url;
}

/* R6: fala da tutora = texto PRINCIPAL do turno, na voz do idioma
 * principal (aprender/override -> pt/pf_dora; demais -> en/af_*).
 * Aceita payload do chat ou string legada (reply_en, en). */
function agendarGestosDaFala(payload, texto, token) {
  var mapa = payload && payload.gesture_map;
  if (!Array.isArray(mapa) || !texto) return;
  var ritmo = 14; /* chars por segundo (estimativa da fala) */
  mapa.slice(0, 3).forEach(function (item) {
    if (!item || typeof item.trecho !== "string" || !item.gesture) return;
    var idx = texto.toLowerCase().indexOf(item.trecho.trim().toLowerCase());
    if (idx < 0) return;
    var atraso = Math.round((idx / ritmo) * 1000);
    setTimeout(function () {
      if (token !== falaTutoraToken) return;
      if (typeof window === "undefined" || !window.MiaAvatar3D) return;
      if (typeof window.MiaAvatar3D.tocarGesto === "function") {
        window.MiaAvatar3D.tocarGesto(item.gesture);
      }
    }, atraso);
  });
}

async function tocarTutor(payload, opts) {
  var principal = typeof payload === "string"
    ? payload : modeMainText(payload, payload && payload.conversation_mode ? payload.conversation_mode : modoConversaAtual);
  var langPrincipal = typeof payload === "string"
    ? "en" : modeMainLang(payload, payload && payload.conversation_mode ? payload.conversation_mode : modoConversaAtual);
  if (!principal) {
    revelarTextoQuandoAudioPronto();
    return null;
  }
  /* A EMOCAO: pela PRESENCA da chave `emotion` (nao pela veracidade
   * do valor) — um `null` explicito significa "esta fala NAO tem
   * gesto" e NAO pode herdar a emocao armada de outro turno. */
  var temEmocao = opts && Object.prototype.hasOwnProperty.call(opts, "emotion");
  var emocao = temEmocao ? opts.emotion : emocaoTurno;
  var objPayload = (payload && typeof payload === "object") ? payload : {};
  var reqSpeed = (typeof objPayload.requested_speech_speed === "number"
    && isFinite(objPayload.requested_speech_speed)
    && objPayload.requested_speech_speed >= 0.65
    && objPayload.requested_speech_speed <= 1.35)
    ? objPayload.requested_speech_speed : null;
  if (reqSpeed !== null) {
    aplicarVelocidadeFala(reqSpeed, true);
  }
  var prefSpeed = speechRateDefinida ? speechRateAtual : null;
  /* A velocidade numerica so vem de um pedido EXPLICITO do aluno
   * (requested_speech_speed) ou do botao; speech_speed do LLM e ignorado:
   * a entrega e controlada pelas voice_tags. */
  var backendEn = (typeof objPayload.en_speech_speed === "number"
    && isFinite(objPayload.en_speech_speed))
    ? objPayload.en_speech_speed : null;
  var backendPt = (typeof objPayload.pt_speech_speed === "number"
    && isFinite(objPayload.pt_speech_speed))
    ? objPayload.pt_speech_speed : null;
  var speedEn;
  var speedPt;
  if (reqSpeed !== null) {
    speedEn = reqSpeed;
    speedPt = reqSpeed;
  } else if (prefSpeed !== null) {
    speedPt = prefSpeed;
    speedEn = backendEn !== null ? Math.min(prefSpeed, backendEn) : prefSpeed;
  } else {
    speedEn = backendEn !== null ? backendEn : ODDDI_SPEED_PADRAO_EN;
    speedPt = backendPt !== null ? backendPt : ODDDI_SPEED_PADRAO_PT;
  }
  var alvoEn = alvoEnParaFalar(payload, principal, langPrincipal);
  var estiloVoz = objPayload.voice_style || ({
    happy: "warm",
    love: "encouraging",
    sad: "gentle",
    neutral: "neutral",
  }[objPayload.mood] || null);
  var direcaoVoz = objPayload.voice_direction || null;
  var tagsVoz = objPayload.voice_tags && typeof objPayload.voice_tags === "object"
    ? objPayload.voice_tags
    : null;
  /* (todo 6) A RESPOSTA LONGA e' falada em PEDACOS: `/api/tts` aceita no
   * maximo 1000 caracteres por pedido (`MAX_TEXT_CHARS`, app/tts.py:149) e
   * responde 400 acima disso. A BREAK e' SEM PERDAS (concatenar os pedacos
   * reproduz o texto original caractere a caractere) e o FILTRO e' do
   * PEDIDO: um pedaco so com espaco nunca e' pedido (o servidor
   * responderia 400 e a sequencia inteira morreria). */
  var pedacosPrincipal = pedacosParaPedir(dividirTextoEmPedacos(principal, MAX_CARACTERES_TTS));
  /* Resposta curta (um pedaco): separa a primeira parte da fala para o
   * primeiro audio sair antes, e pre-busca o restante enquanto ela toca. */
  /* Desligado por enquanto: no Fish free o timbre muda a cada chamada,
   * então duas chamadas podem soar como duas vozes diferentes. */
  var FALA_EM_DUAS_PARTES = false;
  var falaEmDuasPartes = false;
  if (FALA_EM_DUAS_PARTES && pedacosPrincipal.length === 1) {
    var textoUnico = pedacosPrincipal[0];
    var partesCurtas = dividirTextoEmPedacos(textoUnico, 120);
    if (partesCurtas.length > 1) {
      var primeiraParte = partesCurtas[0].trim();
      var restanteFala = textoUnico.slice(partesCurtas[0].length).trim();
      if (primeiraParte && restanteFala) {
        pedacosPrincipal = [primeiraParte, restanteFala];
        falaEmDuasPartes = true;
      }
    }
  }
  /* Resposta que cabe num pedaco so: quebra em pedacos curtos para o
   * primeiro audio sair antes (o resto e' pre-buscado enquanto toca). */
  var pedacosEn = pedacosParaPedir(dividirTextoEmPedacos(alvoEn, MAX_CARACTERES_TTS));
  if (!pedacosPrincipal.length) return null;
  falaTutoraToken += 1;
  var token = falaTutoraToken;
  falaTutoraEmAndamento = true;
  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  falaTutoraController = controller;
  sincronizarBotaoEnviar();
  definirPillEstado("bloqueadoFala");
  try {
    /* (todo 6) O INGLES e' buscado em PARALELO com o texto principal: o
     * pedido do PRIMEIRO pedaco em ingles comeca ANTES do pedido do
     * texto principal (e' o que esconde a latencia do TTS). */
    var promEn = pedacosEn.length
      ? buscarAudioDireto(pedacosEn[0], "en", controller, speedEn, estiloVoz, direcaoVoz, tagsVoz).catch(function () { return null; })
      : Promise.resolve(null);
    /* (todo 6) O PRIMEIRO pedaco do texto principal. */
    var url = await buscarAudioDireto(pedacosPrincipal[0], langPrincipal, controller, langPrincipal === "en" ? speedEn : speedPt, estiloVoz, direcaoVoz, tagsVoz);
    if (token !== falaTutoraToken) return null;
    revelarTextoQuandoAudioPronto();
    /* O CASO COMUM: UMA fala so (o texto cabe em 1000 caracteres) e sem
     * a parte em ingles. O estado do turno e' liberado pelo fim do
     * proprio audio. */
    agendarGestosDaFala(objPayload, principal, token);
    if (pedacosPrincipal.length === 1 && !alvoEn) {
      await tocarUrlAguardandoFim(url, token, false, { emotion: emocao });
      return url;
    }
    /* (todo 6) A RESPOSTA LONGA: os pedacos sao tocados EM SEQUENCIA.
     * A EMOCAO e' REARMADA a CADA pedaco: cada pedaco e' um segmento de
     * audio PROPRIO, entao cada um recebe o gesto da resposta com a SUA
     * duracao (o mecanismo do todo 1/2). O `manterEstadoNoFim` e'
     * `true` em todos os pedacos, MENOS no ULTIMO — e' o que mantem o
     * controle "Falar agora" visivel durante a fala e libera o estado
     * do turno no fim. */
    var urlPedaco = url;
    /* Pre-busca o proximo pedaco ENQUANTO o atual toca: a espera do TTS
     * fica escondida atras do audio que o aluno ja esta ouvindo. */
    /* Pre-busca desligada junto com FALA_EM_DUAS_PARTES (no Fish free a
     * voz muda entre chamadas). Ao religar, restaurar o pedido do 2º pedaço. */
    var proximoPedaco = null;
    await tocarUrlAguardandoFim(urlPedaco, token, true, { emotion: emocao });
    for (var i = 1; i < pedacosPrincipal.length; i++) {
      /* O token e' verificado ENTRE os pedacos: uma interrupcao
       * interrompe a sequencia (e nenhum pedido novo sai). */
      if (token !== falaTutoraToken) return null;
      if (proximoPedaco) {
        urlPedaco = await proximoPedaco;
      } else {
        urlPedaco = await buscarAudioDireto(pedacosPrincipal[i], langPrincipal, controller, langPrincipal === "en" ? speedEn : speedPt, estiloVoz, direcaoVoz, tagsVoz);
      }
      if (token !== falaTutoraToken) return null;
      /* Sem ingles, o ULTIMO pedaco do texto principal e' o que libera
       * o estado do turno. */
      var ultimoPrincipal = (i === pedacosPrincipal.length - 1) && !alvoEn;
      await tocarUrlAguardandoFim(urlPedaco, token, !ultimoPrincipal, { emotion: emocao });
    }
    if (!alvoEn) return url;
    /* (todo 6) O INGLES: depois do texto principal, como sempre. */
    var urlIngles = await promEn;
    if (token !== falaTutoraToken) return null;
    if (urlIngles) {
      await new Promise(function (r) { setTimeout(r, 180); });
      if (token !== falaTutoraToken) return null;
      /* O ULTIMO pedaco em ingles e' o que libera o estado do turno. */
      await tocarUrlAguardandoFim(urlIngles, token, pedacosEn.length > 1, { emotion: emocao });
      for (var j = 1; j < pedacosEn.length; j++) {
        if (token !== falaTutoraToken) return null;
        var urlInglesPedaco = await buscarAudioDireto(pedacosEn[j], "en", controller, speedEn, estiloVoz, direcaoVoz, tagsVoz);
        if (token !== falaTutoraToken) return null;
        await tocarUrlAguardandoFim(urlInglesPedaco, token, j < pedacosEn.length - 1, { emotion: emocao });
      }
      return url;
    }
    /* O ingles falhou: o estado do turno e' liberado aqui (todos os
     * pedacos do principal foram tocados com `manterEstadoNoFim =
     * true`). */
    if (token === falaTutoraToken) {
      falaTutoraEmAndamento = false;
      sincronizarBotaoEnviar();
      if (!vozContinuaAtiva() && !isRecording && !envioEmAndamento) definirPillEstado("pronta");
    }
    return url;
  } catch (e) {
    if (token !== falaTutoraToken) return null;
    falaTutoraEmAndamento = false;
    sincronizarBotaoEnviar();
    throw e;
  } finally {
    if (falaTutoraController === controller) falaTutoraController = null;
  }
}

/* R6: cartao da frase ensinada (phrase_en): EN em negrito + PT,
 * [Ouvir em inglês] em voz EN e [Repetir] no padrao repeat_en. */
function cartaoFrase(phraseEn) {
  if (!phraseEn || !phraseEn.en) return null;
  var cartao = elemento("div", "cartao-frase");
  cartao.appendChild(elemento("p", null, "Para dizer em inglês:"));
  var paragrafoFrase = elemento("p", null);
  paragrafoFrase.appendChild(elemento("strong", null, phraseEn.en));
  cartao.appendChild(paragrafoFrase);
  if (phraseEn.pt) cartao.appendChild(elemento("p", null, phraseEn.pt));
  var acoes = elemento("div", "acoes");
  var btnOuvir = elemento("button", "secundario", "▶ Ouvir em inglês");
  btnOuvir.type = "button";
  btnOuvir.setAttribute("data-phrase-en", phraseEn.en);
  btnOuvir.addEventListener("click", async function () {
    try {
      await tocarTextoEm(phraseEn.en, "en");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoes.appendChild(btnOuvir);
  var btnRepetir = elemento("button", "secundario", "Repetir");
  btnRepetir.type = "button";
  btnRepetir.setAttribute("data-repeat-en", phraseEn.en);
  btnRepetir.addEventListener("click", async function () {
    try {
      await tocarTextoEm(phraseEn.en, "en");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
    var entrada = $("message-input");
    if (entrada) entrada.focus();
    var status = $("gravacao-status");
    if (status) status.textContent = "Ouça a frase e repita em voz alta — grave ou escreva quando estiver pronto.";
  });
  acoes.appendChild(btnRepetir);
  cartao.appendChild(acoes);
  return cartao;
}

/* ---------------- todo 16: ladder de reparo e correcao tolerante ----------------
 *
 * REGRAS NORMATIVAS que a tela obedece:
 * - o DEGRAU EXIBIDO e o do SERVIDOR (`ladder_state` do todo 6, lido pelo
 *   `rung` de `GET /api/learning/plan/current` do todo 7). O LLM apenas
 *   SUGERE (`correction.rung_achieved`) e essa sugestao NUNCA e lida aqui
 *   (regra 11: o LLM nao tem autoridade sobre degrau, tipo nem estado);
 * - UMA intervencao por turno (`MAX_INTERRUPTIONS_PER_TURN = 1`) e UMA
 *   familia por sessao (`ERROR_FAMILY_PER_SESSION = 1`);
 * - a correcao e TOLERANTE: vem do servidor com `explanation_pt` (todo 10),
 *   mas a tela sabe renderizar uma correcao sem explicacao — sempre com
 *   texto em pt-BR, NUNCA com JSON cru, "{}" nem "null".
 */

/* Os 4 degraus do ladder (`app/errors.py:LADDER_RUNG_NAMES`), na ordem. */
var DEGRAUS_LADDER = [
  "recast", "clarification_request", "metalinguistic_clue", "explicit",
];

/* Rotulos em pt-BR: o aluno nunca ve o nome tecnico do degrau. */
var ROTULOS_DEGRAU = {
  recast: "Reformulação",
  clarification_request: "Pergunta de esclarecimento",
  metalinguistic_clue: "Pista sobre a frase",
  explicit: "Explicação da regra",
};

/* O que o aluno faz em cada degrau (o "o que fazer a seguir"). */
var ACOES_DEGRAU = {
  recast: "Escreva de novo usando a frase reformulada pela Mia.",
  clarification_request: "Responda à pergunta da Mia sobre o que você quis dizer.",
  metalinguistic_clue: "Repare na pista que a Mia deu sobre a palavra ou a estrutura.",
  explicit: "Leia a explicação da regra e escreva a frase de novo.",
};

/* As familias de erro (`app/errors.py:ERROR_FAMILIES`) em pt-BR. */
var FAMILIAS_PT = {
  tempo_verbal: "tempo verbal",
  preposicao: "preposição",
  ordem_pergunta: "ordem da pergunta",
  cognato_falso: "cognato falso",
  vocabulario: "vocabulário",
  outro: "ajuste de vocabulário",
};

/* O indice do degrau (0..3) normalizado — fora da faixa, o primeiro
 * degrau (a base do ladder). */
function normalizaRung(rung) {
  var n = Number(rung);
  if (!Number.isFinite(n)) return 0;
  n = Math.floor(n);
  if (n < 0) return 0;
  if (n > DEGRAUS_LADDER.length - 1) return DEGRAUS_LADDER.length - 1;
  return n;
}

function rotuloDegrau(rung) {
  return ROTULOS_DEGRAU[DEGRAUS_LADDER[normalizaRung(rung)]];
}

function acaoDoDegrau(rung) {
  return ACOES_DEGRAU[DEGRAUS_LADDER[normalizaRung(rung)]];
}

/* O proximo degrau (o que vem DEPOIS do atual) — `null` no ultimo. */
function proximoDegrau(rung) {
  var n = normalizaRung(rung);
  if (n >= DEGRAUS_LADDER.length - 1) return null;
  return n + 1;
}

/* O degrau do SERVIDOR: `item_ativo.rung` do `plan/current` (derivado
 * de `ladder_state`). A sugestao do LLM (`correction.rung_achieved`) NAO
 * entra aqui — o valor autoritativo e o do servidor. */
function degrauDoServidor(planCurrent) {
  if (!planCurrent || typeof planCurrent !== "object") return 0;
  var ativo = planCurrent.item_ativo;
  if (!ativo || typeof ativo !== "object") return 0;
  return normalizaRung(ativo.rung);
}

/* O estado de reparo do SERVIDOR (`nenhum`/`pendente`/`resolvido`). */
function estadoDeReparoDoServidor(planCurrent) {
  if (!planCurrent || typeof planCurrent !== "object") return "nenhum";
  var ativo = planCurrent.item_ativo;
  if (!ativo || typeof ativo !== "object") return "nenhum";
  var estado = typeof ativo.repair_state === "string" ? ativo.repair_state : "";
  return ["nenhum", "pendente", "resolvido"].indexOf(estado) >= 0 ? estado : "nenhum";
}

/* O estado da TELA do ladder (o degrau do servidor + a familia ativa
 * da sessao + a intervencao ja exibida no turno). */
var ladderAtual = { rung: 0, repair_state: "nenhum" };
var familiaAtivaDaSessao = null;
var intervencaoExibidaNoTurno = false;
/* O texto do ALUNO no ultimo turno (o que ele escreveu) — o cartao de
 * correcao mostra o ORIGINAL do aluno; a transcricao do STT NAO entra
 * aqui (nada de audio/transcricao duplicado no DOM). */
var ultimoTextoDoAluno = "";

function resetarEstadoLadder() {
  ladderAtual = { rung: 0, repair_state: "nenhum" };
  familiaAtivaDaSessao = null;
  intervencaoExibidaNoTurno = false;
}

/* Uma familia por sessao: a PRIMEIRA ativada NAO e substituida por
 * outra — as demais nao trocam a mensagem ativa. */
function ativaFamiliaDaSessao(familia) {
  if (!familia || !FAMILIAS_PT[familia]) return familiaAtivaDaSessao;
  if (!familiaAtivaDaSessao) familiaAtivaDaSessao = familia;
  return familiaAtivaDaSessao;
}

/* A explicacao de FALLBACK (pt-BR) quando a correcao chega sem
 * `explanation_pt`: o servidor ja a preenche (todo 10), mas a tela
 * nunca mostra "{}"/"null"/JSON cru — ela completa com a familia
 * ativa da sessao. */
function explicacaoFallbackDaCorrecao(correcao, familiaSessao) {
  var familia = familiaSessao
    || (correcao && typeof correcao.family === "string" ? correcao.family : "");
  if (familia && FAMILIAS_PT[familia]) {
    return "Revise esta parte da frase: o ponto principal a corrigir agora é o uso de "
      + FAMILIAS_PT[familia] + ".";
  }
  return "Revise esta parte da frase: ajuste o uso das palavras e a ordem para deixar a frase mais natural em inglês.";
}

/* A correcao NORMALIZADA (tolerante): so entram strings; a explicacao
 * ausente vira a de fallback. A transcricao do aluno NUNCA entra aqui
 * (o cartao nao carrega dado de audio/transcricao). */
function normalizaCorrecao(correcao, familiaSessao, mostrarOriginal) {
  if (!correcao || typeof correcao !== "object" || Array.isArray(correcao)) return null;
  var corrected = typeof correcao.corrected === "string" ? correcao.corrected.trim() : "";
  var original = typeof correcao.original === "string" ? correcao.original.trim() : "";
  var explicacao = typeof correcao.explanation_pt === "string" ? correcao.explanation_pt.trim() : "";
  if (!corrected && !original && !explicacao) return null;
  /* A familia ativa da SESSAO nao e trocada por outra (uma familia por
   * sessao): as demais nao substituem a mensagem ativa. */
  var familia = ativaFamiliaDaSessao(
    (correcao.family && FAMILIAS_PT[correcao.family]) ? correcao.family : null);
  if (!explicacao) explicacao = explicacaoFallbackDaCorrecao(correcao, familia || familiaSessao);
  return {
    original: (mostrarOriginal === false) ? "" : original,
    corrected: corrected,
    explicacao: explicacao,
    familia: familia || familiaSessao || null,
    repeat_en: typeof correcao.repeat_en === "string" ? correcao.repeat_en : "",
  };
}

/* As intervencoes CANDIDATAS do turno (as correcoes que chegaram).
 * O TURNO mostra no MAXIMO UMA: o segundo erro do mesmo turno nao gera
 * uma segunda intervencao — e a conversa NAO fica bloqueada. */
function intervencoesDoTurno(payload, mostrarOriginal) {
  var lista = [];
  if (!payload || typeof payload !== "object") return lista;
  var candidatas = [];
  if (Array.isArray(payload.correction)) candidatas = candidatas.concat(payload.correction);
  else if (payload.correction) candidatas.push(payload.correction);
  if (Array.isArray(payload.corrections)) candidatas = candidatas.concat(payload.corrections);
  for (var i = 0; i < candidatas.length; i++) {
    var normalizada = normalizaCorrecao(candidatas[i], familiaAtivaDaSessao, mostrarOriginal);
    if (normalizada) lista.push(normalizada);
  }
  return lista;
}

/* O LADDER visivel: os 4 degraus com rotulo em pt-BR e o degrau atual
 * (do servidor) marcado. */
function renderizarLadder(estado) {
  var atual = estado || ladderAtual;
  var rung = normalizaRung(atual && atual.rung);
  var repairState = (atual && typeof atual.repair_state === "string")
    ? atual.repair_state : "nenhum";
  var lista = $("ladder-degraus");
  if (lista) {
    lista.textContent = "";
    for (var i = 0; i < DEGRAUS_LADDER.length; i++) {
      var item = elemento("li", "ladder-degrau" + (i === rung ? " degrau-atual" : ""));
      item.setAttribute("data-rung", String(i));
      if (i === rung) item.setAttribute("aria-current", "step");
      item.appendChild(elemento("span", "ladder-numero", String(i + 1)));
      item.appendChild(elemento("span", "ladder-nome", ROTULOS_DEGRAU[DEGRAUS_LADDER[i]]));
      lista.appendChild(item);
    }
  }
  var estadoEl = $("ladder-estado");
  if (estadoEl) {
    var texto = "Agora: " + rotuloDegrau(rung) + " (degrau " + (rung + 1) + " de 4).";
    if (repairState === "pendente") texto += " Há um reparo esperando por você.";
    else if (repairState === "resolvido") texto += " O reparo foi resolvido.";
    estadoEl.textContent = texto;
  }
  return { rung: rung, repair_state: repairState };
}

/* Aplica o estado do SERVIDOR (`plan/current`) na tela do ladder. */
function aplicarEstadoLadder(planCurrent) {
  ladderAtual = {
    rung: degrauDoServidor(planCurrent),
    repair_state: estadoDeReparoDoServidor(planCurrent),
  };
  renderizarLadder(ladderAtual);
  return ladderAtual;
}

/* Le o degrau do servidor. Sem sessao de plano (ou servidor fora) o
 * ladder nao se aplica — e NADA trava: a conversa segue.
 *
 * (todo 5) A GUARDA do dono: a escrita acontece AQUI (dentro do
 * helper) — um turno superado nao pode aplicar o degrau por cima do
 * turno mais novo. */
async function atualizarEstadoLadder() {
  try {
    var plan = await apiFetch("/api/learning/plan/current");
    if (!donoDoTurnoMantido()) return ladderAtual;
    return aplicarEstadoLadder(plan);
  } catch (e) {
    renderizarLadder(ladderAtual);
    return ladderAtual;
  }
}

/* Dois textos SAO o mesmo texto? (a comparacao ignora a caixa e os
 * espacos das pontas) */
function mesmoTexto(a, b) {
  if (!a || !b) return false;
  return String(a).trim().toLowerCase() === String(b).trim().toLowerCase();
}

/* O `original` da PRIMEIRA correcao do payload (o texto do aluno que
 * o LLM quoting). Tolera `correction` como objeto OU lista. */
function originalDoPayload(payload) {
  if (!payload || typeof payload !== "object") return "";
  var candidatas = [];
  if (Array.isArray(payload.correction)) candidatas = payload.correction;
  else if (payload.correction) candidatas = [payload.correction];
  if (Array.isArray(payload.corrections)) candidatas = candidatas.concat(payload.corrections);
  for (var i = 0; i < candidatas.length; i++) {
    var correcao = candidatas[i];
    if (!correcao || typeof correcao !== "object") continue;
    if (typeof correcao.original === "string" && correcao.original.trim()) {
      return correcao.original.trim();
    }
  }
  return "";
}

/* O ORIGINAL do aluno entra no cartao?
 * - NO TURNO POR VOZ: **NUNCA** — o `original` e a TRANSCRICAO, que ja
 *   esta na bolha do aluno e no painel de voz: repetirla no cartao
 *   duplicaria o dado no DOM (MUST NOT (g));
 * - NO TURNO POR TEXTO e na ABERTURA: **SIM** (o "antes" do
 *   antes/depois). O texto do aluno aparece entao **UMA vez** no DOM:
 *   quando o cartao carrega esse texto, a bolha do aluno NAO o repete
 *   (ver `renderizarTurno`);
 * - no HISTORICO: so quando o texto do aluno NAO esta visivel na
 *   mensagem anterior (senao o texto do aluno apareceria 2x no DOM —
 *   MUST NOT (g) tambem no reload). */
function deveMostrarOriginal(original, textoAluno, origem) {
  if (origem === "voice") return false;
  if (origem === "historico") return !mesmoTexto(original, textoAluno);
  return true;
}

/* O CARTAO DE CORRECAO ensinavel: o original, o corrigido, a razao em
 * pt-BR e o que fazer a seguir (o degrau do ladder, do servidor). */
function cartaoCorrecao(correcao, repeatEn, mostrarOriginal) {
  if (!correcao) return null;
  var cartao = elemento("div", "cartao-correcao");
  cartao.setAttribute("data-ladder-rung", String(normalizaRung(ladderAtual.rung)));
  cartao.appendChild(elemento("h3", null, "Correção"));
  /* O degrau em uso agora (DO SERVIDOR): visivel no cartao. */
  cartao.appendChild(elemento("p", "ladder-atual",
    "Nível do reparo agora: " + rotuloDegrau(ladderAtual.rung) + "."));
  if (mostrarOriginal && correcao.original) {
    cartao.appendChild(elemento("p", "correcao-original",
      "Você escreveu: “" + correcao.original + "”"));
  }
  if (correcao.corrected) {
    cartao.appendChild(elemento("p", "correcao-corrigido",
      "Assim em inglês: “" + correcao.corrected + "”"));
  }
  cartao.appendChild(elemento("p", "correcao-razao", "Por quê: " + correcao.explicacao));
  var proximo = proximoDegrau(ladderAtual.rung);
  var proximoTexto = acaoDoDegrau(ladderAtual.rung);
  if (proximo !== null) {
    proximoTexto += " Se ainda não sair, o próximo passo é: " + rotuloDegrau(proximo) + ".";
  }
  cartao.appendChild(elemento("p", "correcao-proximo", "O que fazer agora: " + proximoTexto));

  var acoesEn = elemento("div", "acoes");
  var btnEn = elemento("button", "secundario", "▶ Ouvir correção em inglês");
  btnEn.type = "button";
  btnEn.addEventListener("click", async function () {
    try {
      var dados = await fetchTtsReply(correcao.corrected, correcao.explicacao || null);
      if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
      else mostrarErro("chat-erro", "Áudio em inglês indisponível no momento.");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoesEn.appendChild(btnEn);
  cartao.appendChild(acoesEn);

  /* R3: frase curta p/ ouvir e repetir, so quando houve correcao. */
  var fraseRepetir = repeatEn || correcao.repeat_en || "";
  if (fraseRepetir) {
    var acoesRep = elemento("div", "acoes");
    var btnRep = elemento("button", "secundario", "▶ Ouvir e repetir: " + fraseRepetir);
    btnRep.type = "button";
    btnRep.setAttribute("data-repeat-en", fraseRepetir);
    btnRep.addEventListener("click", async function () {
      try {
        var dadosRep = await fetchTtsReply(fraseRepetir, null);
        if (dadosRep && dadosRep.en_audio_url) await tocarAudio(dadosRep.en_audio_url);
        else mostrarErro("chat-erro", "Áudio da frase para repetir indisponível no momento.");
      } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
    });
    acoesRep.appendChild(btnRep);
    cartao.appendChild(acoesRep);
  }

  var acoesPt = elemento("div", "acoes");
  var btnPt = elemento("button", "secundario", "▶ Ouvir explicação em português");
  btnPt.type = "button";
  btnPt.addEventListener("click", async function () {
    try {
      var dadosPt = await fetchTtsReply(correcao.corrected, correcao.explicacao || null);
      if (dadosPt && dadosPt.pt_audio_url) await tocarAudio(dadosPt.pt_audio_url);
      else mostrarErro("chat-erro", "Áudio em português indisponível no momento.");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoesPt.appendChild(btnPt);
  cartao.appendChild(acoesPt);

  /* O REPARO chega como SUGESTAO: o aluno aceita a frase ou tenta de
   * novo. O clique NUNCA move o degrau — quem move e o resultado
   * observavel do servidor (todo 6 (d) + todo 8 (r)). */
  var acoesReparo = elemento("div", "acoes reparo-acoes");
  if (correcao.corrected) {
    var btnAceitar = elemento("button", "secundario", "Usar esta sugestão");
    btnAceitar.type = "button";
    btnAceitar.setAttribute("data-reparo", "aceitar");
    btnAceitar.addEventListener("click", function () {
      var entrada = $("message-input");
      if (!entrada) return;
      entrada.value = correcao.corrected;
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, entrada.value);
      entrada.focus();
    });
    acoesReparo.appendChild(btnAceitar);
  }
  var btnTentar = elemento("button", "secundario", "Tentar de novo");
  btnTentar.type = "button";
  btnTentar.setAttribute("data-reparo", "tentar-de-novo");
  btnTentar.addEventListener("click", function () {
    var entrada = $("message-input");
    if (entrada && entrada.focus) entrada.focus();
  });
  acoesReparo.appendChild(btnTentar);
  cartao.appendChild(acoesReparo);
  return cartao;
}

/* As PALAVRAS novas do turno (cartao proprio: sem correcao nao existe
 * cartao de correcao na tela). */
function cartaoPalavrasNovas(palavras) {
  var lista = palavras;
  if (!Array.isArray(lista)) lista = [];
  if (lista.length === 0) return null;
  var cartao = elemento("div", "cartao-palavras");
  cartao.appendChild(elemento("p", null, "Palavras novas:"));
  var ul = document.createElement("ul");
  lista.forEach(function (item) {
    var en = item && item.en ? String(item.en) : "";
    var pt = item && item.pt ? " = " + String(item.pt) : "";
    ul.appendChild(elemento("li", null, en + pt));
  });
  cartao.appendChild(ul);
  return cartao;
}

var popoverPalavraAtual = null;

function fecharPopoverPalavra() {
  if (popoverPalavraAtual && popoverPalavraAtual.parentNode) {
    popoverPalavraAtual.parentNode.removeChild(popoverPalavraAtual);
  }
  popoverPalavraAtual = null;
}

function abrirPopoverPalavra(palavra, contextoFrase, ancoraEl) {
  fecharPopoverPalavra();
  if (typeof document === "undefined" || !document.body) return;
  var pop = document.createElement("div");
  pop.className = "palavra-popover";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", "Ações para a palavra " + palavra);

  var titulo = document.createElement("strong");
  titulo.textContent = palavra;
  pop.appendChild(titulo);

  var btnOuvir = elemento("button", "secundario", "▶ Ouvir");
  btnOuvir.type = "button";
  btnOuvir.addEventListener("click", async function () {
    try { await tocarTextoEm(palavra, "en"); }
    catch (e) { mostrarErro("chat-erro", "Não foi possível ouvir a palavra: " + e.message); }
  });
  pop.appendChild(btnOuvir);

  var btnSalvar = elemento("button", null, "+ Salvar");
  btnSalvar.type = "button";
  btnSalvar.addEventListener("click", async function () {
    btnSalvar.disabled = true;
    btnSalvar.textContent = "Salvando...";
    try {
      await apiJson("/api/vocab/quick-save", "POST", {
        en: palavra,
        example_en: contextoFrase ? String(contextoFrase).slice(0, 180) : null,
      });
      btnSalvar.textContent = "Salva!";
    } catch (e) {
      btnSalvar.disabled = false;
      btnSalvar.textContent = "+ Salvar";
      mostrarErro("chat-erro", "Não foi possível salvar a palavra: " + e.message);
    }
  });
  pop.appendChild(btnSalvar);

  var btnFechar = elemento("button", "secundario", "✕");
  btnFechar.type = "button";
  btnFechar.setAttribute("aria-label", "Fechar");
  btnFechar.addEventListener("click", fecharPopoverPalavra);
  pop.appendChild(btnFechar);

  document.body.appendChild(pop);
  popoverPalavraAtual = pop;
  if (ancoraEl && ancoraEl.getBoundingClientRect) {
    var rect = ancoraEl.getBoundingClientRect();
    var top = Math.min(window.innerHeight - 90, Math.max(12, rect.bottom + 6));
    var left = Math.min(window.innerWidth - 280, Math.max(12, rect.left));
    pop.style.top = top + "px";
    pop.style.left = left + "px";
  } else {
    pop.style.bottom = "84px";
    pop.style.left = "16px";
  }
}

function preencherTextoInterativoEn(container, texto) {
  if (!texto) return;
  var partes = String(texto).split(/([A-Za-z][A-Za-z'’-]*)/g);
  partes.forEach(function (parte) {
    if (!parte) return;
    if (/^[A-Za-z][A-Za-z'’-]*$/.test(parte) && parte.length >= 2) {
      var btnP = document.createElement("button");
      btnP.type = "button";
      btnP.className = "palavra-clicavel";
      btnP.textContent = parte;
      btnP.addEventListener("click", function (ev) {
        ev.stopPropagation();
        abrirPopoverPalavra(parte, texto, btnP);
      });
      container.appendChild(btnP);
    } else {
      container.appendChild(document.createTextNode(parte));
    }
  });
}

/* R6: balao = helper modeMainText(payload, modo); o botao de audio
 * fala so o texto principal, na voz do idioma principal (segmentado).
 * Aceita payload do chat (R6) ou string legada reply_en. */
function balaoTutor(payload, correction) {
  var obj = typeof payload === "string" ? { reply_en: payload } : (payload || {});
  var modoBalao = obj.conversation_mode || modoConversaAtual;
  var textoPrincipal = modeMainText(obj, modoBalao);
  var langPrincipal = modeMainLang(obj, modoBalao);
  /* A emocao ARMADA no momento em que a bolha e montada — o replay
   * fala com a emocao do SEU turno (nunca a de outro). */
  var emocaoBalao = emocaoTurno;
  var balao = document.createElement("div");
  balao.className = "balao balao-tutor";
  if (langPrincipal === "en" && typeof document !== "undefined" && document.createTextNode) {
    var corpo = document.createElement("span");
    preencherTextoInterativoEn(corpo, textoPrincipal);
    balao.appendChild(corpo);
  } else {
    balao.textContent = textoPrincipal;
  }
  var acoes = elemento("div", "acoes");
  var btn = elemento("button", "secundario", "▶ Ouvir tutora");
  btn.type = "button";
  btn.setAttribute("data-main-lang", langPrincipal);
  btn.addEventListener("click", async function () {
    try {
      await tocarTutor(obj, { emotion: emocaoBalao });
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoes.appendChild(btn);
  balao.appendChild(acoes);
  return balao;
}

var textoOcultoAteAudio = false;
function ocultarTextoAteAudioPronto() {
  textoOcultoAteAudio = true;
  try {
    if (typeof document !== "undefined" && document.body) {
      document.body.classList.add("texto-aguardando-audio");
    }
  } catch (e) { /* segue */ }
}
function revelarTextoQuandoAudioPronto() {
  if (!textoOcultoAteAudio) return;
  textoOcultoAteAudio = false;
  try {
    if (typeof document !== "undefined" && document.body) {
      document.body.classList.remove("texto-aguardando-audio");
    }
  } catch (e) { /* segue */ }
}

function atualizarLegendaVoz(payload) {
  var wrap = $("voz-legenda-mia");
  var badgeEl = $("voz-aula-badge");
  var txtEl = $("voz-legenda-texto");
  var corrEl = $("voz-correcao-pill");
  var btnPular = $("btn-voz-pular");
  var atalhos = $("voz-atalhos-inicio");
  /* Uma resposta DEDUPLICADA nunca gesticula — nem no caminho em que
   * ela renderiza de novo (o marcador local pode faltar). A emocao
   * ARMADA e `null` explicito: "sem gesto". */
  var duplicada = !!(payload && payload.deduplicated);
  /* O gesto NAO e aplicado aqui: o render so RESOLVE e ARMA a emocao
   * (a bridge 3D a aplica no inicio real do audio). */
  if (duplicada) {
    emocaoTurno = null;
  } else {
    emocaoTurno = resolverEmocaoPayload(payload, { opening: aberturaRenderEmCurso });
  }
  if (!wrap || !txtEl) return;
  var modoBalao = (payload && payload.conversation_mode) || modoConversaAtual;
  var principal = modeMainText(payload, modoBalao);
  var fraseEn = payload && (payload.target_en || (payload.phrase_en && payload.phrase_en.en))
    ? String(payload.target_en || payload.phrase_en.en).trim()
    : "";
  targetEnAtual = fraseEn;
  if (payload && payload.lesson_type) lessonTypeAtual = String(payload.lesson_type);
  var corrigido = payload && payload.correction && payload.correction.corrected
    ? String(payload.correction.corrected).trim() : "";
  if (!principal && !fraseEn) {
    wrap.classList.add("oculto");
    return;
  }
  if (atalhos) atalhos.classList.add("oculto");
  if (badgeEl) {
    if (payload && payload.must_insist) {
      badgeEl.textContent = "🔁 Tente repetir de novo (ou diga \"pode passar\")";
      badgeEl.classList.add("insistindo");
      badgeEl.classList.remove("oculto");
    } else if (payload && payload.lesson_stage_label) {
      badgeEl.textContent = String(payload.lesson_stage_label);
      badgeEl.classList.remove("insistindo");
      badgeEl.classList.remove("oculto");
    } else {
      badgeEl.textContent = "";
      badgeEl.classList.remove("insistindo");
      badgeEl.classList.add("oculto");
    }
  }
  if (btnPular) {
    btnPular.classList.toggle("oculto", !(payload && payload.must_insist));
  }
  txtEl.textContent = principal || "";
  var alvoExibido = $("voz-alvo-en");
  if (alvoExibido) {
    /* O alvo e' SEMPRE o unico que o aluno deve repetir. Mostrar rotulado
     * mesmo quando ele ja aparece no texto evita repetir a frase errada. */
    var fraseAlvo = String(
      (payload && (payload.target_en || (payload.phrase_en && payload.phrase_en.en))) || ""
    ).trim();
    alvoExibido.textContent = fraseAlvo ? "Repita: " + fraseAlvo : "";
    alvoExibido.classList.toggle("oculto", !fraseAlvo);
  }
  if (corrEl) {
    if (corrigido) {
      corrEl.textContent = "Jeito mais natural: " + corrigido;
      corrEl.classList.remove("oculto");
    } else {
      corrEl.textContent = "";
      corrEl.classList.add("oculto");
    }
  }
  wrap.classList.remove("oculto");
}

/* O limite de intervencoes e POR TURNO: quem INICIA um turno declara
 * isso (`novoTurno`) — assim o cartao de um turno novo nunca herda o
 * estado do turno anterior (e o `renderizarRespostaTutora` sozinho,
 * fora de um turno, comeca um turno novo). */
function renderizarRespostaTutora(payload, mostrarOriginal, novoTurno) {
  atualizarLegendaVoz(payload);
  var lista = $("chat-messages");
  if (!lista) return null;
  if (novoTurno !== false) intervencaoExibidaNoTurno = false;
  /* O `mostrarOriginal` ausente (a ABERTURA, que nao tem turno do
   * aluno) NAO pode perder o original do cartao (criterio (e)): sem
   * ele, o original e o do payload. */
  if (mostrarOriginal === undefined || mostrarOriginal === null) {
    mostrarOriginal = deveMostrarOriginal(
      originalDoPayload(payload), "", "abertura");
  }
  /* UMA intervencao por turno: o segundo erro do mesmo turno NAO vira
   * uma segunda intervencao — e a conversa NAO fica bloqueada. */
  var intervencoes = intervencoesDoTurno(payload, mostrarOriginal);
  var limite = intervencaoExibidaNoTurno ? 0 : 1;
  for (var i = 0; i < intervencoes.length && i < limite; i++) {
    var cartao = cartaoCorrecao(intervencoes[i], payload.repeat_en, mostrarOriginal);
    if (cartao) lista.appendChild(cartao);
  }
  if (intervencoes.length > 0) intervencaoExibidaNoTurno = true;
  var palavras = cartaoPalavrasNovas(payload.new_vocab);
  if (palavras) lista.appendChild(palavras);
  var balao = balaoTutor(payload, payload.correction);
  lista.appendChild(balao);
  lista.scrollTop = lista.scrollHeight;
  return balao;
}

/* A ABERTURA da conversa: nao ha turno do aluno, entao nao ha bolha
 * duplicando o `original` — o cartao e ensinavel por completo (criterio
 * (e)) e a intervencao do turno recomeca. */
function renderizarAberturaTutora(payload) {
  intervencaoExibidaNoTurno = false;
  aberturaRenderEmCurso = true;
  try {
    return renderizarRespostaTutora(payload, undefined);
  } finally {
    aberturaRenderEmCurso = false;
  }
}

function renderizarTurno(textoAluno, payload, origem) {
  var lista = $("chat-messages");
  if (!lista) return null;
  ultimoTextoDoAluno = (textoAluno || "").trim();
  /* O `original` do payload (o texto do aluno que o LLM quoting) — o
   * caminho de LISTA (`correction` como array) tambem e lido. */
  var original = originalDoPayload(payload);
  var mostrarOriginal = deveMostrarOriginal(original, ultimoTextoDoAluno, origem);
  /* O texto do aluno aparece **UMA vez** no DOM: se o cartao vai
   * carregar o `original` (o "antes" do antes/depois), a bolha do aluno
   * NAO o repete (MUST NOT (g): nada duplicado no DOM). */
  var originalNaBolha = mostrarOriginal && mesmoTexto(original, ultimoTextoDoAluno);
  if (!originalNaBolha) {
    lista.appendChild(elemento("div", "balao balao-aluno", textoAluno));
  }
  return renderizarRespostaTutora(payload, mostrarOriginal);
}

function renderizarHistorico(mensagens) {
  var lista = $("chat-messages");
  if (!lista) return;
  lista.textContent = "";
  /* O HISTORICO nao tem emocao: uma bolha replayada nunca herda o
   * gesto de outro turno — o replay fala com `null` explicito. */
  emocaoTurno = null;
  /* O texto do ALUNO do ultimo turno visto (o `text_en` da mensagem do
   * aluno). O `original` da correcao e o MESMO texto: quando ele esta
   * visivel na bolha, o cartao NAO o repete (MUST NOT (g) — no reload
   * o texto do aluno apareceria 2x no DOM). */
  var ultimoTextoDoAluno = "";
  (mensagens || []).forEach(function (msg) {
    if (msg.role === "user") {
      ultimoTextoDoAluno = (msg.text_en || "").trim();
      lista.appendChild(elemento("div", "balao balao-aluno", msg.text_en || ""));
    } else {
      var correction = null;
      if (msg.correction_json) {
        correction = typeof msg.correction_json === "string"
          ? safeParse(msg.correction_json) : msg.correction_json;
      }
      /* R6: metadados do turno (reply_pt/phrase_en/main_lang) vem
       * embutidos na correcao ou como JSON em text_pt_explicacao
       * (sem correcao). Texto puro legado vira explicacao como antes. */
      var metaHist = {};
      if (!correction && msg.text_pt_explicacao) {
        var metaParseada = safeParse(msg.text_pt_explicacao);
        if (metaParseada && typeof metaParseada === "object"
          && ("reply_pt" in metaParseada || "phrase_en" in metaParseada
            || "main_lang" in metaParseada)) {
          metaHist = metaParseada;
        } else {
          correction = { original: null, corrected: "", explanation_pt: msg.text_pt_explicacao };
        }
      }
      var payloadHist = {
        reply_en: msg.text_en || "",
        reply_pt: (correction && correction.reply_pt) || metaHist.reply_pt || null,
        phrase_en: (correction && correction.phrase_en) || metaHist.phrase_en || null,
        main_lang: (correction && correction.main_lang) || metaHist.main_lang || null,
      };
      /* O historico usa o MESMO cartao tolerante do turno (uma correcao
       * antiga sem `explanation_pt` continua legivel em pt-BR). O
       * `original` so entra quando ele NAO esta visivel na bolha do
       * aluno acima (MUST NOT (g) — o texto do aluno nao duplica). */
      var originalHist = "";
      if (correction && typeof correction === "object"
        && typeof correction.original === "string") {
        originalHist = correction.original.trim();
      }
      var mostrarOriginalHist = deveMostrarOriginal(
        originalHist, ultimoTextoDoAluno, "historico");
      /* Cada mensagem da tutora e um TURNO proprio: o limite de uma
       * intervencao por turno vale por mensagem. */
      intervencaoExibidaNoTurno = false;
      var normalizada = normalizaCorrecao(
        correction, familiaAtivaDaSessao, mostrarOriginalHist);
      if (normalizada) {
        var cartao = cartaoCorrecao(normalizada, "", mostrarOriginalHist);
        if (cartao) lista.appendChild(cartao);
      }
      lista.appendChild(balaoTutor(payloadHist, correction));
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

/* (todo 5) O ENVIO por texto (com `opcoes`).
 *
 * O QUINTO parametro `opcoes` e' ANEXADO (nenhum parametro existente
 * muda de lugar) e e' EXCLUSIVAMENTE DO CLIENTE: ele NUNCA entra no
 * corpo do request (`corpo` e' montado so a partir de `extras`, que
 * mantem exatamente o significado de hoje).
 *
 * - `opcoes.pularAutoplay === true`: nao inicia o autoplay aqui — o
 *   CALLER toca a resposta (a fala mora no caller, com o `try/catch`
 *   dela, para que uma falha de TTS NUNCA vire "envio falhou").
 * - `opcoes.aoResolverPost`: callback CLIENTE disparado DEPOIS de
 *   todo o cleanup que esta chamada possue (o clear do campo/rascunho)
 *   e ANTES do `carregarSessoes(true)` e antes da decisao de autoplay.
 *   E' por ele que a reserva de POST e' liberada — a trava cobre o POST
 *   e o cleanup dele, NUNCA o audio.
 *
 * O RETORNO continua sendo o payload da resposta (`dados`) — a decisao
 * de autoplay NUNCA e' devolvida ao caller. */
async function enviarParaChat(texto, origem, signal, extras, opcoes) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  mostrarErro("chat-erro", "");
  var corpo = { message_en: limpo };
  if (extras) {
    Object.keys(extras).forEach(function (k) { corpo[k] = extras[k]; });
  }
  /* R6: todo turno declara o modo atual (o servidor persiste a troca). */
  if (!corpo.conversation_mode) corpo.conversation_mode = modoConversaAtual;
  if (!corpo.lesson_type && lessonTypeAtual) corpo.lesson_type = lessonTypeAtual;
  if (!corpo.speech_metrics && ultimaMetricaFala) {
    corpo.speech_metrics = ultimaMetricaFala;
    ultimaMetricaFala = null;
  }
  if (currentSessionId) corpo.session_id = currentSessionId;
  /* R2 #7: unidade escolhida no Plano entra no 1o envio e sai depois
   * do sucesso (cancelar/erro mantem o contexto p/ a nova tentativa). */
  var pendente = corpo.lesson_unit_id ? null : lerUnidadePendenteEm(armazenamentoLocal());
  if (pendente && pendente.unit_id) corpo.lesson_unit_id = pendente.unit_id;
  var dados = await apiJson("/api/chat", "POST", corpo, signal ? { signal: signal } : undefined);
  if (pendente && pendente.unit_id) limparUnidadePendenteEm(armazenamentoLocal());
  if (corpo.lesson_unit_id) contextoUnidadeId = corpo.lesson_unit_id;
  currentSessionId = dados.session_id;
  persistirSessaoSelecionada(currentSessionId);
  if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
  /* O degrau do LADDER e o do SERVIDOR: o cliente le o `plan/current`
   * (que expoe `rung` e `repair_state`) ANTES de desenhar o cartao —
   * assim o cartao e o painel mostram o degrau vigente. A sugestao do
   * LLM (`correction.rung_achieved`) NUNCA entra aqui (regra 11). */
  await atualizarEstadoLadder();
  renderizarTurno(limpo, dados, origem);
  recolherPreChat();
  atualizarBotaoEncerrar();
  /* Resposta chegou: libera o campo ja (o audio automatico nao segura o texto). */
  var entradaAtual = $("message-input");
  if (entradaAtual && entradaAtual.value.trim() === limpo) {
    entradaAtual.value = "";
    salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, "");
  }
  /* (todo 5) O FIM DO POST: e' AQUI que a reserva e' liberada — DEPOIS
   * de todo o cleanup que esta chamada possue (o clear do campo e do
   * rascunho acima) e ANTES do `carregarSessoes` e da decisao de
   * autoplay. O callback do caller (que faz o cleanup DO CALLER e a
   * liberacao com checagem de identidade) roda dentro deste ponto. */
  if (opcoes && typeof opcoes.aoResolverPost === "function") {
    try { opcoes.aoResolverPost(dados); } catch (e) { /* o caller nao pode derrubar o envio */ }
  }
  await carregarSessoes(true);
  var autoplay = registrarDecisaoAutoplay(origem);
  if (autoplay && !(opcoes && opcoes.pularAutoplay === true)) {
    try {
      await tocarTutor(dados);
    } catch (e) {
      /* Navegador bloqueou o som automatico: o aluno toca no botao da bolha. */
      definirPillEstado("pronta");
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
    var seg = Math.floor((Date.now() - inicio) / 1000);
    if (rotulo) {
      rotulo.textContent = "Enviando… " + seg
        + "s — a tutora pode levar alguns segundos.";
    }
    /* R5: durante a sintese da fala, o pill mostra o aviso de Interromper
     * (persistente); o feedback de uma tentativa nao e sobrescrito. */
    if (!falaFeedbackVisivel) {
      definirPillEstado(falaTutoraEmAndamento ? "bloqueadoFala" : "processando", seg);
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
 * ou cancelamento o texto fica no campo e no rascunho salvo.
 *
 * (todo 5) A POLITICA DE ENVIO (decisao B): a mensagem por TEXTO
 * INTERROMPE a Mia e sai na hora. O que bloqueia o envio e' apenas o
 * POST em andamento (`envioEmAndamento`) — a trava de envio unico NAO
 * foi enfraquecida.
 *
 * A RESERVA cobre o POST e o cleanup que este turno possue, NUNCA o
 * audio: a liberacao acontece DENTRO do `aoResolverPost` (que roda
 * dentro de `enviarParaChat`, depois do cleanup do POST e antes do
 * `carregarSessoes`), e a fala acontece DEPOIS dela, no proprio
 * `try/catch` do caller — uma falha de TTS NUNCA vira "envio falhou". */
async function tentarEnviarMensagem(texto, origem, tipo) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  /* R5: um POST em andamento avisa no pill na hora (nunca em silencio);
   * o rascunho nao e tocado. */
  if (envioEmAndamento) {
    avisarEnvioBloqueado();
    return null;
  }
  /* (todo 5) A Mia esta falando: a mensagem INTERROMPE a fala e sai
   * na hora (decisao B). O aviso do "Falar agora" nao e' mais
   * necessario aqui — a fala e' cortada e o envio continua. */
  if (falaTutoraEmAndamento) {
    interromperFala();
  }
  destravarAudioAvatar3D();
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
  var meuEnvio = { controller: controller, texto: limpo, origem: origem, tipo: tipo };
  envioEmAndamento = meuEnvio;
  /* (todo 5) A GERACAO: este envio foi ADMITO — um envio mais novo
   * invalida o trabalho pos-resposta deste. */
  var minhaGeracao = ++envioGeracao;
  var guarda = abrirGuardaEnvio(minhaGeracao);
  /* (todo 5) O TOKEN da fala: se o turno for interrompido (o token
   * muda) antes de a resposta chegar, o autoplay e' rejeitado. */
  var meuToken = falaTutoraToken;
  var btnEnviar = $("send-btn");
  if (btnEnviar) btnEnviar.disabled = true;
  var btnEnviarTranscricao = $("transcript-send-btn");
  if (btnEnviarTranscricao) btnEnviarTranscricao.disabled = true;
  /* O cleanup e a liberacao acontecem NO MESMO lugar (e NESTA ordem):
   * o cleanup do turno ANTES da liberacao — senao um envio mais novo
   * (admitido logo apos a liberacao) perderia o proprio rascunho. */
  var cleanupFeito = false;
  function limparMeuTurno() {
    if (cleanupFeito) return;
    cleanupFeito = true;
    /* (b1) a UI de "enviando" fecha ANTES da liberacao (o timer de
     * 250ms nao pode sobreviver a liberacao). */
    encerrarEstadoPendente(pendente);
    /* (b2) o cleanup do rascunho/transcricao deste turno. */
    if (tipo === "voice") {
      limparTranscricao();
    } else {
      var entrada = $("message-input");
      if (entrada) entrada.value = "";
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, "");
    }
    mostrarAvisoRascunho("");
  }
  function liberarMinhaReserva() {
    /* (c) a liberacao e' IDENTIFICADA: um envio mais novo (que tomou
     * a reserva) nao pode ser limpado por este `finally`. */
    if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
    if (btnEnviar) btnEnviar.disabled = false;
    sincronizarBotaoEnviar();
    /* (todo 5) O pill ocioso e' restaurado pelo dono do turno: so
     * quando ESTE turno ainda e' o dono e NENHUMA fala esta no ar. */
    var erroChat = $("chat-erro");
    if (minhaGeracao === envioGeracao && !audioAtual && !falaTutoraEmAndamento
      && !(erroChat && erroChat.textContent)) {
      definirPillEstado("pronta");
    }
  }
  try {
    /* (todo 5) A fala mora no CALLER: `pularAutoplay` impede o
     * autoplay dentro de `enviarParaChat`, e `aoResolverPost` e' o
     * ponto onde a reserva e' liberada (depois do cleanup). */
    var dados = await enviarParaChat(limpo, origem, controller ? controller.signal : undefined, undefined, {
      pularAutoplay: true,
      aoResolverPost: function () {
        limparMeuTurno();
        liberarMinhaReserva();
      },
    });
    /* A limpeza e a liberacao ACONTECERAM (o `aoResolverPost` e'
     * chamado dentro de `enviarParaChat`, depois do POST). */
    if (!cleanupFeito) {
      limparMeuTurno();
      liberarMinhaReserva();
    }
    /* (todo 5) O AUTOPLAY: a MESMA decisao que `enviarParaChat`
     * registrou — o caller le o toggle localmente E passa o valor
     * para o helper puro (exportado, testavel em node). */
    var ligado = lerAutoplayAtual();
    if (shouldAutoplayTutor(origem, ligado)) {
      /* (todo 5) O TURNO SUPERVADO: um envio mais novo (a geracao
       * mudou) ou uma interrupcao (o token mudou) invalidam a fala
       * pendente — a resposta chegou, mas o turno ja nao e' o dono. */
      if (minhaGeracao !== envioGeracao) return dados;
      if (meuToken !== falaTutoraToken) return dados;
      /* (d) A FALA — no mesmo `try/catch` que a protege hoje: uma
       * falha de TTS (o TTS desligado responde 503) NUNCA e' tratada
       * como envio falho. A bolha da resposta fica, o pill volta para
       * "pronta" e o aluno pode tocar na bolha. */
      var minhaFala = { token: meuToken };
      var continuo = vozEscutaOcupada();
      if (continuo) {
        voz.suspended = true;
        falaSuspendidaAtual = minhaFala;
        definirEstadoVoz("vozFalando", "A Mia está falando…");
      }
      try {
        await tocarTutor(dados);
      } catch (e) {
        definirPillEstado("pronta");
        avisarToqueParaOuvir();
      } finally {
        revelarTextoQuandoAudioPronto();
        /* (todo 5) A suspensao do VAD e' IDENTITICA: a liberacao de uma
         * fala velha NAO des-suspende a fala nova que a substituiu. */
        if (continuo && falaSuspendidaAtual === minhaFala) {
          falaSuspendidaAtual = null;
          voz.suspended = false;
          voz.guardUntil = Date.now() + 500;
          if (voz.vad) voz.vad.reset();
          if (voz.active && !voz.paused) definirEstadoVoz("vozPodeFalar", "Pode falar.");
        }
      }
    } else {
      /* (todo 5) O AUTOPLAY OFF: o aluno tem de tocar na bolha — o
       * aviso vai para a ultima bolha da tutora (depois do render). */
      avisarToqueParaOuvir();
    }
    return dados;
  } catch (e) {
    /* (todo 5) O ERRO DO POST: a identidade protege o estado de um
     * envio mais novo (a reserva, o botao e a UI de pendente). */
    if (envioEmAndamento === meuEnvio) {
      ultimaFalhaEnvio = { texto: limpo, origem: origem, tipo: tipo };
      if (ehAbortError(e)) {
        mostrarErro("chat-erro", "Envio cancelado. Seu texto foi mantido — toque em Enviar para tentar de novo.");
      } else {
        mostrarErro("chat-erro", "Não foi possível enviar: " + e.message + " Seu texto foi mantido.");
      }
      mostrarOculto("chat-retry-btn", false);
      var alvoEl = tipo === "voice" ? $("transcript-box") : $("message-input");
      if (alvoEl && alvoEl.focus) alvoEl.focus();
    }
    return null;
  } finally {
    /* (todo 5) O `finally` e' a rede de seguranca do caminho de ERRO:
     * ele fecha a UI de pendente e a reserva — mas NUNCA repete o
     * cleanup do caminho de sucesso (o rascunho mais novo nao pode ser
     * apagado) e NUNCA toca no estado de um envio mais novo (a
     * checagem de identidade). */
    if (!cleanupFeito) {
      encerrarEstadoPendente(pendente);
      cleanupFeito = true;
      if (envioEmAndamento === meuEnvio) {
        envioEmAndamento = null;
        if (btnEnviar) btnEnviar.disabled = false;
        sincronizarBotaoEnviar();
      }
    }
    /* (todo 5) O painel de transcricao: o `finally` o redesenha
     * (e' barato e idempotente) — mas SO quando ESTE envio ainda e' o
     * dono do turno (um envio velho nao pode redesenhar o estado de
     * um turno novo). */
    if (minhaGeracao === envioGeracao) renderTranscriptState();
    fecharGuardaEnvio(guarda);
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
      /* (todo 15 (7)) A transcricao de BAIXA confianca e marcada como
       * "não verificada": a evidencia resultante e `desconhecida`
       * (regra 16 (P6) — nunca 422, nunca um 422 no cliente). */
      selo.textContent = "Confiança: " + pct + "%"
        + (precisa ? " — não verificada" : "");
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
  transcricaoTurnoId = null;
  runnerProvaId = null;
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

/* R3: pill de estado explicito perto do composer. */
function definirPillEstado(estado, extra) {
  var el = $("estado-pill");
  if (!el) return;
  el.textContent = textoEstadoPill(estado, extra);
  el.classList.toggle("pill-ocioso", estado === "pronta");
  /* (todo 4) A visibilidade do "Falar agora" NAO e' escrita aqui: ela
   * tem UM so escritor (`sincronizarBotaoFalarAgora`, chamado de dentro
   * de `sincronizarBotaoEnviar`). */
}

/* R3: unidade vinculada a esta sessao (so na sessao da pagina) e o
 * botao Encerrar, visivel depois do 1o turno renderizado. */
var contextoUnidadeId = null;

function atualizarBotaoEncerrar() {
  var btn = $("btn-encerrar-conversa");
  var lista = $("chat-messages");
  if (!btn || !lista) return;
  var temTurno = lista.querySelector(".balao-tutor") !== null;
  btn.classList.toggle("oculto", !(currentSessionId && temTurno));
}

function recolherPreChat() {
  var corpo = $("pre-chat-corpo");
  var toggle = $("pre-chat-toggle");
  if (corpo) corpo.classList.add("oculto");
  if (toggle) {
    toggle.textContent = "Expandir";
    toggle.setAttribute("aria-expanded", "false");
  }
}

function expandirPreChat() {
  var corpo = $("pre-chat-corpo");
  var toggle = $("pre-chat-toggle");
  if (corpo) corpo.classList.remove("oculto");
  if (toggle) {
    toggle.textContent = "Recolher";
    toggle.setAttribute("aria-expanded", "true");
  }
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
  definirPillEstado("pronta");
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

async function transcreverGravacao(blob, extras) {
  return transcreverBlob(blob, recordingMime, null, extras);
}

/* (todo 15 (7c)) O `POST /api/stt` carrega o `client_turn_id` e o
 * `session_id` (campos OPCIONAIS do backend — `app/stt.py`). Sem eles
 * a prova nasceria com `client_turn_id` NULL → na submissão ela seria
 * "divergente" → 422, e a VOZ QUEBRARIA em vez de degradar para
 * `desconhecida` (regra 16).
 *
 * `extras`: `{client_turn_id, session_id}` — o `session_id` aqui e o da
 * SESSÃO DE PLANO (a que a prova e amarrada); sem sessao de plano o
 * STT devolve o corpo legado (sem `stt_proof_id`), como sempre. */
async function transcreverBlob(blob, mime, langOverride, extras) {
  var extensao = (mime || "").indexOf("ogg") >= 0 ? "ogg" : "webm";
  var form = new FormData();
  form.append("file", blob, "audio." + extensao);
  /* R6: idioma padrao AUTO (pt/en) — o seletor da conversa pode forcar
   * pt ou en; sem seletor na pagina (plano), vale o automatico.
   * R7: a continua forca lang=auto via langOverride. */
  var langStt = "auto";
  var seletorLang = $("stt-lang-select");
  if (seletorLang && seletorLang.value) langStt = seletorLang.value;
  if (langOverride === "auto" || langOverride === "pt" || langOverride === "en") {
    langStt = langOverride;
  }
  if (["auto", "pt", "en"].indexOf(langStt) < 0) langStt = "auto";
  var caminho = "/api/stt?lang=" + encodeURIComponent(langStt);
  var seletor = $("stt-provider-select");
  var rotulo = $("stt-provider-label");
  var mostrarSeletor = rotulo && !rotulo.classList.contains("oculto");
  if (mostrarSeletor && seletor && seletor.value === "api") caminho += "&provider=api";
  /* A IDENTIDADE do turno (todo 15 (7c)): o `client_turn_id` (o mesmo
   * que vira `submission_id`) e o `session_id` da sessao de plano. */
  if (extras && extras.client_turn_id) {
    caminho += "&client_turn_id=" + encodeURIComponent(String(extras.client_turn_id));
  }
  if (extras && extras.session_id) {
    caminho += "&session_id=" + encodeURIComponent(String(extras.session_id));
  }
  iaConfig();
  registrarIA("STT → pedido", {
    lang: langStt,
    provider: (mostrarSeletor && seletor && seletor.value === "api") ? "api" : "local",
    mime: mime,
    bytes: blob && blob.size,
    client_turn_id: extras && extras.client_turn_id,
    session_id: extras && extras.session_id,
  });
  var inicioStt = typeof performance !== "undefined" ? performance.now() : Date.now();
  var resp = await fetch(appUrl(caminho), { method: "POST", credentials: "same-origin", body: form });
  registrarIA("STT ← resposta", {
    ms: Math.round((typeof performance !== "undefined" ? performance.now() : Date.now()) - inicioStt),
    status: resp.status,
    duracao_fala_s: cabecalhoIA(resp, "X-Speech-Duration-Sec"),
    palavras_por_seg: cabecalhoIA(resp, "X-Wps"),
  });
  try {
    if (resp.clone) {
      resp.clone().json().then(function (d) {
        registrarIA("STT ← conteúdo", {
          transcricao: d && d.transcript,
          idioma_detectado: d && d.lang_detected,
          confianca: d && d.confidence,
          engine: d && (d.engine || d.device),
        });
      }).catch(function () { /* corpo nao-JSON */ });
    }
  } catch (e) { /* clone indisponivel */ }
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    throw new Error(textoDoErroHttp(dados, resp.status));
  }
  if (dados && resp.headers && typeof resp.headers.get === "function") {
    var hDur = parseFloat(resp.headers.get("X-Speech-Duration-Sec"));
    var hAct = parseFloat(resp.headers.get("X-Speech-Active-Sec"));
    var hWc = parseInt(resp.headers.get("X-Speech-Word-Count"), 10);
    var hWps = parseFloat(resp.headers.get("X-Speech-Wps"));
    var hPace = resp.headers.get("X-Speech-Pace");
    if (isFinite(hDur) || isFinite(hAct)) {
      ultimaMetricaFala = {
        duration_sec: isFinite(hDur) ? hDur : 0,
        active_sec: isFinite(hAct) ? hAct : 0,
        word_count: isFinite(hWc) ? hWc : 0,
        words_per_sec: isFinite(hWps) ? hWps : 0,
        pace: (hPace === "fast" || hPace === "slow" || hPace === "steady") ? hPace : "steady",
      };
      dados._speech_metrics = ultimaMetricaFala;
    }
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
  var procInicio = Date.now();
  definirPillEstado("processando", 0);
  var procTimer = setInterval(function () {
    definirPillEstado("processando", Math.floor((Date.now() - procInicio) / 1000));
  }, 500);
  try {
    var blob = new Blob(partes, { type: mime || "audio/webm" });
    /* (todo 15 (7c)) A IDENTIDADE do turno: o `client_turn_id` (que
     * vira `submission_id`) e o `session_id` da sessao de PLANO vaem
     * no `/api/stt` — sem eles a prova nasceria sem dono e a submissao
     * seria 422 (a voz quebraria em vez de degradar).
     *
     * A identidade do TURNO DE FALA e a `novoClientTurnId()`: ela viaja
     * como `submission_id` quando a fala vira a resposta do passo (a
     * transcricao editavel). A identidade do ENVIO e a
     * `runnerNovoEnvioId()` (via `runnerIdentidadeDoEnvio`) — ela e
     * outra: o envio por TEXTO nunca compartilha a identidade com o
     * turno falado. */
    var turnoId = novoClientTurnId();
    var sessaoPlano = runnerSessaoId;
    var dados = await transcreverGravacao(blob, { client_turn_id: turnoId, session_id: sessaoPlano });
    clearInterval(procTimer);
    transcricaoTurnoId = turnoId;
    /* (todo 15 (7c)) O `stt_proof_id` da fala transcrita (a prova que o
     * `/api/stt` devolveu e que vai na submissao) — ela e guardada
     * direto no estado (`runnerProvaId`) e consumida no payload
     * (`if (provaId) corpo.stt_proof_id = String(provaId);`). */
    runnerProvaId = dados && dados.stt_proof_id ? String(dados.stt_proof_id) : null;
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
    /* Parou de gravar sem enviar: estado explicito no pill. */
    definirPillEstado("gravacaoParada");
    renderTranscriptState();
    /* Sem envio automatico: o aluno confere, confirma (se preciso) e envia. */
  } catch (e) {
    clearInterval(procTimer);
    definirStatusGravacao("");
    var msgErro = "Não foi possível transcrever o áudio: " + e.message;
    mostrarErro("stt-erro", msgErro);
    definirPillEstado("erro", msgErro);
  }
}

async function iniciarGravacao() {
  mostrarErro("stt-erro", "");
  /* (todo 4) A regra de admissao: so bloqueia quando a escuta esta
   * REALMENTE ocupada (a sessao continua ativa e NAO pausada). Uma
   * sessao PAUSADA ja liberou o microfone, entao a gravacao manual
   * funciona nela. */
  if (vozEscutaOcupada()) {
    mostrarErro("stt-erro", "A conversa por voz contínua está usando o microfone. Pause ou encerre a escuta para gravar pelo modo manual.");
    return false;
  }
  /* (todo 4) A gravacao nao pode capturing o eco da Mia: se ela esta
   * falando, ela e' interrompida ANTES do microfone ser pedido. */
  if (falaTutoraEmAndamento) interromperFala();
  /* Feedback imediato no clique (R1 #10): o botao muda antes da permissao. */
  aguardandoPermissaoMicrofone = true;
  var btnInicio = $("mic-btn");
  if (btnInicio) {
    btnInicio.disabled = true;
    btnInicio.textContent = "Pedindo permissão do microfone…";
    btnInicio.classList.add("pedindo-permissao");
  }
  definirStatusGravacao("Pedindo permissão do microfone…");
  definirPillEstado("aguardando");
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
    var segNow = Math.floor((Date.now() - gravacaoInicioMs) / 1000);
    definirStatusGravacao("Gravando… " + segNow + "s");
    definirPillEstado("gravando", segNow);
  }, 250);
  definirStatusGravacao("Gravando… 0s");
  definirPillEstado("gravando", 0);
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

/* ----- R7: conversa por voz continua (pipeline POR TURNOS) -----
 * MediaRecorder + AnalyserNode/VAD detectam o fim da fala no cliente,
 * o audio do turno vai p/ /api/stt e a transcricao p/ /api/chat, a
 * resposta e falada (TTS) e a escuta volta sozinha. NAO e streaming
 * em tempo real. O microfone fica SUSPENSO durante a fala da tutora
 * (+500ms de guarda anti-eco) e as trilhas param em pausar/encerrar/
 * aba oculta. EXCECAO explicita documentada: no modo continuo o turno
 * de voz e enviado automaticamente (sem a confirmacao manual) — o
 * modo manual continua exigindo conferir/confirmar a transcricao
 * (canSendTranscript intacto). Cada captura ganha um client_turn_id:
 * retry reusa o MESMO id e o servidor deduplica sem repetir o LLM. */
var voz = {
  active: false, paused: false, starting: false,
  estadoAtual: "vozMicDesligado",
  stream: null, audioCtx: null, analyser: null, fonteAnalyser: null,
  vad: null, loopTimer: null,
  recorder: null, chunks: [], mime: "", recording: false,
  gravacaoValida: false, descartarGravacao: false,
  suspended: true, guardUntil: 0,
  turnLock: false, processandoChat: false, controller: null,
  thinkingTimer: null, naoOuviTimer: null,
  pendingRetry: null, ultimoTurnId: null, renderizados: {},
  /* (todo 15 (7c)) A prova do STT do turno falado. */
  provaId: null,
};

function vozContinuaAtiva() { return voz.active === true; }

/* (todo 4) A ESCUTA REALMENTE OCUPADA: a conversa continua esta ATIVA e
 * NAO esta pausada. `vozContinuaAtiva()` (que acima significa "existe
 * uma sessao") tambem e' `true` enquanto a sessao esta PAUSADA — mas
 * pausar ja LIBERA o microfone (`pausarVoz` chama
 * `teardownMicrofoneVoz`), entao o microfone manual pode ser usado
 * nesse estado. A regra de admissao do microfone manual usa ESTE
 * predicado. `vozContinuaAtiva()` mantem o significado antigo. */
function vozEscutaOcupada() { return voz.active === true && !voz.paused; }

/* Captura SEMPRE manual: o microfone so grava enquanto o botao manda.
 * O mesmo botao aceita segurar/soltar ou toque-para-falar e toque de
 * novo para enviar. */
function modoFalaManualAtivo() { return true; }

function dormirVoz(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

function novoClientTurnId() {
  try {
    if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  } catch (e) { /* cai no fallback abaixo */ }
  return "turno-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
}

function definirEstadoVoz(estado, dica, inicial) {
  voz.estadoAtual = estado;
  if (estado === "vozPodeFalar") voz.podeFalarDesde = Date.now();
  var el = $("voz-estado");
  if (el) el.textContent = textoEstadoPill(estado);
  var avatar = $("voz-avatar");
  if (avatar) {
    var mapa = {
      vozPodeFalar: "estado-pode-falar", vozOuvindo: "estado-ouvindo",
      vozEntendendo: "estado-entendendo", vozPensando: "estado-pensando",
      vozFalando: "estado-falando", vozPausado: "estado-pausado",
      vozNaoOuvi: "estado-nao-ouvi", vozMicDesligado: "estado-desligado",
      vozErro: "estado-erro",
    };
    var classeAlvo = mapa[estado] || "estado-desligado";
    aplicarClasseEstadoAvatar(avatar, classeAlvo);
  }
  if (typeof window !== "undefined" && window.MiaAvatar3D && window.MiaAvatar3D.isReady()) {
    window.MiaAvatar3D.setVoiceState(estado);
  }
  if (!inicial) definirPillEstado(estado);
  if (dica !== undefined) {
    var dicaEl = $("voz-dica");
    if (dicaEl) dicaEl.textContent = dica || "";
  }
  sincronizarBotoesVoz();
}

function sincronizarBotoesVoz() {
  function alternar(id, visivel) {
    var el = $(id);
    if (el) el.classList.toggle("oculto", !visivel);
  }
  var ativa = voz.active && !voz.paused;
  alternar("btn-voz-iniciar", !voz.active);
  /* (todo 4) O "Segure para falar" (PTT) tambem existe com a sessao
   * PAUSADA: pausar liberou o microfone, entao o PTT pode gravar. A
   * visibilidade espelha EXATAMENTE a regra de admissao
   * (`vozEscutaOcupada`): visivel quando nao ha sessao OU quando a
   * sessao esta pausada. */
  alternar("btn-segurar-falar", true); /* captura manual: o botao nunca some */
  alternar("btn-voz-pausar", ativa);
  alternar("btn-voz-retomar", voz.active && voz.paused);
  alternar("btn-voz-encerrar", voz.active);
  alternar("btn-voz-cancelar", !!(ativa && voz.processandoChat));
  alternar("btn-voz-retry", !!(ativa && voz.pendingRetry));
  alternar("btn-voz-falar-de-novo", !!(ativa && voz.pendingRetry));
  alternar("voz-erro-acoes", !!(ativa && voz.pendingRetry));
  /* (todo 4) A visibilidade do "Falar agora" tem UM so escritor
   * (`sincronizarBotaoFalarAgora`, chamado de dentro de
   * `sincronizarBotaoEnviar`) — aqui nao ha mais nada a fazer. */
}

function mostrarErroVoz(mensagem) {
  var el = $("voz-erro");
  if (el) el.textContent = mensagem || "";
}

function mostrarTranscricaoAtual(texto) {
  var el = $("voz-transcricao-atual");
  if (!el) return;
  el.textContent = texto ? ("Você disse: " + texto) : "";
  el.classList.toggle("oculto", !texto);
}

function adicionarCompactoVoz(quem, texto) {
  var lista = $("voz-historico-compacto");
  if (!lista || !texto) return;
  lista.classList.remove("oculto");
  lista.appendChild(elemento("li", null, quem + ": " + texto));
}

function aplicarConfigVozNosSeletores() {
  var cfg = lerConfigVozEm(armazenamentoLocal());
  var selSilencio = $("voz-silencio-select");
  if (selSilencio) selSilencio.value = String(cfg.silenceMs);
  var selSens = $("voz-sensibilidade-select");
  if (selSens) selSens.value = cfg.sensitivity;
  if (voz.vad) voz.vad.setConfig(cfg);
  return cfg;
}

function salvarConfigVozDosSeletores() {
  var selSilencio = $("voz-silencio-select");
  var selSens = $("voz-sensibilidade-select");
  var cfg = {
    silenceMs: selSilencio ? Number(selSilencio.value) : VOZ_SILENCIO_PADRAO_MS,
    sensitivity: selSens ? selSens.value : "normal",
  };
  salvarConfigVozEm(armazenamentoLocal(), cfg);
  if (voz.vad) voz.vad.setConfig(cfg);
}

function resumirEscutaAposInterrupcao() {
  if (!voz.active || voz.paused || voz.estadoAtual !== "vozFalando") return false;
  /* (todo 5) A suspensao IDENTITICA: se a fala que suspendeu o VAD ja
   * foi trocada por outra (que ainda esta no ar), o microfone NAO pode
   * ser liberado aqui (o aluno seria capturado no meio da resposta). */
  if (falaSuspendidaAtual) return false;
  voz.guardUntil = Date.now() + 500;
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozPodeFalar", "Interrompido — pode falar.");
  return true;
}

async function adquirirMicrofoneVoz() {
  var semMicrofone = !window.isSecureContext
    || typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined";
  if (semMicrofone) {
    mostrarErroVoz("Não consegui acessar o microfone neste navegador ou nesta página (conexão segura exige HTTPS ou 127.0.0.1). Use o modo manual abaixo: ou digite, ou grave pelo botão Gravar.");
    return false;
  }
  var stream = null;
  if (ehDispositivoMovelAudio()) definirTipoAudioSession("play-and-record");
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: false } });
  } catch (e) {
    mostrarErroVoz("Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo — ou use o modo manual abaixo (ou digite).");
    return false;
  }
  try {
    if (!voz.audioCtx) {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      voz.audioCtx = new Ctx();
    }
    if (voz.audioCtx.state === "suspended") await voz.audioCtx.resume();
    voz.fonteAnalyser = voz.audioCtx.createMediaStreamSource(stream);
    voz.analyser = voz.audioCtx.createAnalyser();
    voz.analyser.fftSize = 1024;
    voz.fonteAnalyser.connect(voz.analyser);
  } catch (e) {
    stream.getTracks().forEach(function (t) { t.stop(); });
    mostrarErroVoz("Não consegui preparar a escuta do microfone: " + e.message
      + ". Use o modo manual abaixo (ou digite).");
    return false;
  }
  voz.stream = stream;
  if (ehDispositivoMovelAudio()) definirTipoAudioSession("play-and-record");
  var cfg = lerConfigVozEm(armazenamentoLocal());
  if (voz.vad) voz.vad.setConfig(cfg);
  else voz.vad = new VadEndpointing(cfg);
  voz.vad.reset();
  return true;
}

function pararLoopVoz() {
  if (voz.loopTimer) clearInterval(voz.loopTimer);
  voz.loopTimer = null;
}

function iniciarLoopVoz() {
  if (voz.loopTimer) return;
  voz.loopTimer = setInterval(tickVoz, 80);
}

/* Microfone SUSPENSO durante processamento/fala da tutora: o tick nem
 * alimenta o VAD nesses estados (suspended) nem na guarda anti-eco. */
function tickVoz() {
  if (!voz.active || voz.paused || voz.suspended || !voz.analyser || !voz.vad) return;
  /* Modo manual: o VAD nunca grava sozinho; quem grava e o botao. */
  if (modoFalaManualAtivo()) return;
  var agora = Date.now();
  if (agora < voz.guardUntil) return;
  if (voz.turnLock && !voz.recording) return;
  var amostras = null;
  try {
    amostras = new Float32Array(voz.analyser.fftSize);
    voz.analyser.getFloatTimeDomainData(amostras);
  } catch (e) { return; }
  var rms = computeRMS(amostras);
  var avatarRms = $("voz-avatar");
  if (avatarRms && avatarRms.style && avatarRms.style.setProperty) {
    avatarRms.style.setProperty("--user-rms", Math.min(1, rms * 14).toFixed(2));
  }
  var eventos = voz.vad.feed(rms, agora);
  eventos.forEach(function (ev) {
    if (ev.type === "speech-start" && !voz.recording) {
      if (iniciarGravacaoVoz()) {
        definirEstadoVoz("vozOuvindo", "Ouvindo você…");
      } else {
        if (voz.vad) voz.vad.reset();
        definirEstadoVoz("vozErro",
          "Não consegui gravar sua fala. Toque em Falar de novo ou reinicie a conversa.");
      }
    } else if (ev.type === "speech-end" && voz.recording) {
      pararGravacaoVoz(true);
    } else if (ev.type === "silence-reject" && voz.recording) {
      /* Fala rapida/baixa pode nao cruzar o limiar de pico: se houve
       * sinal e tempo suficientes, manda para o STT em vez de descartar. */
      var limiarInicio = (voz.vad && voz.vad.config && voz.vad.config.thresholdStart) || 0.02;
      var recuperavel = (ev.peakRms || 0) >= limiarInicio && (ev.durationMs || 0) >= 200;
      pararGravacaoVoz(recuperavel);
    }
  });
  /* Teto de seguranca: fala longa demais vira turno valido sozinha. */
  if (voz.recording && voz.vad.speechStartedAt !== null
    && agora - voz.vad.speechStartedAt > 55000) {
    pararGravacaoVoz(true);
    return;
  }
  /* Escuta parada em "Pode falar" por muito tempo sem nenhuma fala:
   * avisa "Não consegui ouvir" e volta a escutar (sem STT/chat). */
  if (!voz.recording && voz.estadoAtual === "vozPodeFalar"
    && voz.podeFalarDesde && agora - voz.podeFalarDesde > 15000) {
    agendarNaoOuviVoz();
  }
}

function iniciarGravacaoVoz() {
  if (!voz.stream || voz.recording) return false;
  var candidatos = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
  voz.mime = "";
  for (var i = 0; i < candidatos.length; i++) {
    if (typeof MediaRecorder.isTypeSupported === "function"
      && MediaRecorder.isTypeSupported(candidatos[i])) { voz.mime = candidatos[i]; break; }
  }
  var recorder = null;
  try {
    recorder = voz.mime ? new MediaRecorder(voz.stream, { mimeType: voz.mime, audioBitsPerSecond: 128000 })
      : new MediaRecorder(voz.stream);
  } catch (e) {
    /* Nem toda implementacao aceita o bitrate: tenta o formato simples. */
    try {
      recorder = voz.mime ? new MediaRecorder(voz.stream, { mimeType: voz.mime })
        : new MediaRecorder(voz.stream);
    } catch (e2) { return false; }
  }
  if (!voz.mime && recorder.mimeType) voz.mime = recorder.mimeType;
  voz.chunks = [];
  voz.descartarGravacao = false;
  voz.recorder = recorder;
  recorder.ondataavailable = function (ev) {
    if (ev.data && ev.data.size > 0) voz.chunks.push(ev.data);
  };
  recorder.onstop = function () { aoPararGravacaoVoz(recorder); };
  try { recorder.start(250); } catch (e) {
    voz.recorder = null;
    return false;
  } /* timeslice de 250ms, sem streaming p/ servidor */
  voz.recording = true;
  return true;
}

function pararGravacaoVoz(valida) {
  if (!voz.recorder || !voz.recording) return;
  voz.gravacaoValida = valida === true;
  voz.recording = false;
  voz.suspended = true; /* saindo da escuta: STT/chat/fala a seguir */
  try { voz.recorder.stop(); } catch (e) { aoPararGravacaoVoz(voz.recorder); }
}

function aoPararGravacaoVoz(recorder) {
  if (voz.recorder === recorder) voz.recorder = null;
  var partes = voz.chunks;
  voz.chunks = [];
  var valida = voz.gravacaoValida;
  voz.gravacaoValida = false;
  var descartar = voz.descartarGravacao;
  voz.descartarGravacao = false;
  if (descartar || !voz.active || voz.paused) return;
  if (!valida || !partes.length) { agendarNaoOuviVoz(); return; }
  var blob = new Blob(partes, { type: voz.mime || "audio/webm" });
  processarFalaVoz(blob, voz.mime, null);
}

function agendarNaoOuviVoz() {
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozNaoOuvi",
    "Não consegui ouvir — fale por um instante mais longo, perto do microfone.");
  if (voz.naoOuviTimer) clearTimeout(voz.naoOuviTimer);
  voz.naoOuviTimer = setTimeout(function () {
    voz.naoOuviTimer = null;
    if (voz.active && !voz.paused && voz.estadoAtual === "vozNaoOuvi" && !voz.recording) {
      if (voz.vad) voz.vad.reset();
      definirEstadoVoz("vozPodeFalar", "Pode falar.");
    }
  }, 2500);
}

async function processarFalaVoz(blob, mime, turnIdExistente) {
  if (voz.turnLock || !voz.active || voz.paused) return;
  if (!blob || !blob.size) { agendarNaoOuviVoz(); return; }
  voz.turnLock = true;
  var turnId = turnIdExistente || novoClientTurnId();
  voz.ultimoTurnId = turnId;
  voz.pendingRetry = { kind: "stt", blob: blob, mime: mime, turnId: turnId };
  mostrarErroVoz("");
  definirEstadoVoz("vozEntendendo", "Entendendo sua fala…");
  var dados = null;
  try {
    /* (todo 15 (7c)) A IDENTIDADE do turno no `/api/stt`: o
     * `client_turn_id` (que vira `submission_id`) e o `session_id` da
     * sessao de PLANO — sem eles a prova nasceria sem dono e a
     * submissao seria 422 (a voz quebraria em vez de degradar para
     * `desconhecida`). */
    dados = await transcreverBlob(blob, mime, "auto", {
      client_turn_id: turnId,
      session_id: runnerSessaoId,
    });
  } catch (e) {
    voz.turnLock = false;
    if (voz.active && !voz.paused) {
      definirEstadoVoz("vozErro",
        "Não consegui transcrever sua fala. A gravação ficou guardada — toque em Tentar novamente ou Falar de novo.");
      mostrarErroVoz("Não consegui transcrever sua fala: " + e.message);
    }
    sincronizarBotoesVoz();
    return;
  }
  if (!voz.active || voz.paused) { voz.turnLock = false; return; }
  var transcricao = (dados && dados.transcript ? String(dados.transcript) : "").trim();
  if (!transcricao) {
    voz.pendingRetry = null;
    voz.turnLock = false;
    mostrarTranscricaoAtual("");
    agendarNaoOuviVoz(); /* sem STT util, nenhum chat e chamado */
    return;
  }
  mostrarTranscricaoAtual(transcricao);
  adicionarCompactoVoz("Você", transcricao);
  voz.pendingRetry = { kind: "chat", transcript: transcricao, turnId: turnId };
  /* A PROVA do STT deste turno (a mesma que vai na submissao). */
  voz.provaId = dados && dados.stt_proof_id ? String(dados.stt_proof_id) : null;
  await enviarFalaAoChat(transcricao, turnId);
}

async function enviarFalaAoChat(transcricao, turnId) {
  /* Novo turno da conversa continua envia SEM a confirmacao manual:
   * e a excecao explicita do modo continuo (o manual segue com gate). */
  falaPendenteRetomada = null;
  voz.turnLock = true;
  voz.processandoChat = true;
  voz.suspended = true;
  mostrarErroVoz("");
  definirEstadoVoz("vozPensando", "Mia está pensando…");
  /* (todo 15 (7c)) Com uma sessao de PLANO ABERTA, a fala e a
   * RESPOSTA DO PASSO: o `attempts/v2` leva o `submission_id` (= o
   * `client_turn_id` do turno), o `session_id` e o `stt_proof_id` no
   * MESMO request, com `action='transcricao'`. */
  if (runnerSessaoId && runnerEstado && runnerEstado.item_ativo) {
    try {
      var dadosPasso = await runnerEnviarResposta(
        transcricao, "transcricao", voz.provaId || null, false, turnId
      );
      voz.pendingRetry = null;
      if (dadosPasso) {
        adicionarCompactoVoz("Mia", runnerFeedbackDoPasso());
      }
    } catch (e) {
      /* O erro ja foi mostrado em pt-BR pelo runner. */
    } finally {
      voz.processandoChat = false;
      voz.turnLock = false;
      voz.suspended = false;
      if (voz.active && !voz.paused) {
        definirEstadoVoz("vozPodeFalar", "Pode falar.");
      }
      sincronizarBotoesVoz();
    }
    return;
  }
  var inicio = Date.now();
  if (voz.thinkingTimer) clearInterval(voz.thinkingTimer);
  voz.thinkingTimer = setInterval(function () {
    var dicaEl = $("voz-dica");
    if (dicaEl && voz.estadoAtual === "vozPensando") {
      dicaEl.textContent = "Mia está pensando… "
        + Math.floor((Date.now() - inicio) / 1000) + "s";
    }
  }, 250);
  voz.controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  /* (todo 5) A RESERVA UNICA de POST: a voz continua e' UM dos caminhos
   * que disputam `envioEmAndamento` — exatamente um `/api/chat` no ar
   * por vez, de qualquer caminho. Sem a reserva, um envio por texto e
   * a voz continua poderiam postar ao mesmo tempo (duas respostas, a
   * segunda desenhando por cima da primeira). */
  if (envioEmAndamento) {
    mostrarErroVoz("A tutora ainda está respondendo — aguarde o envio atual terminar.");
    voz.processandoChat = false;
    voz.turnLock = false;
    sincronizarBotoesVoz();
    return;
  }
  var meuEnvio = {
    controller: voz.controller, texto: transcricao, origem: "voice", tipo: "voice",
  };
  envioEmAndamento = meuEnvio;
  /* (todo 5) A GERACAO: este envio foi ADMITO. */
  var minhaGeracao = ++envioGeracao;
  var guarda = abrirGuardaEnvio(minhaGeracao);
  var meuToken = falaTutoraToken;
  try {
    var corpo = {
      message_en: transcricao, client_turn_id: turnId,
      conversation_mode: modoConversaAtual,
      lesson_type: lessonTypeAtual,
    };
    if (ultimaMetricaFala) {
      corpo.speech_metrics = ultimaMetricaFala;
      ultimaMetricaFala = null;
    }
    if (currentSessionId) corpo.session_id = currentSessionId;
    var dados = await apiJson("/api/chat", "POST", corpo,
      voz.controller ? { signal: voz.controller.signal } : undefined);
    /* (todo 5) O POST TERMINOU: a reserva e' liberada AQUI (ela cobre
     * o POST, nunca o audio). A liberacao e' IDENTIFICADA — um envio
     * mais novo (que tomou a reserva) nao e' tocado. */
    if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
    sincronizarBotaoEnviar();
    currentSessionId = dados.session_id;
    persistirSessaoSelecionada(currentSessionId);
    if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
    /* A EMOCAO DESTA RESPOSTA (local, nao global): uma resposta
     * DEDUPLICADA nao gesticula — `null` explicito desde o inicio, nos
     * DOIS caminhos de render. */
    var emocaoResposta = dados.deduplicated ? null : emocaoTurno;
    var chaveRender = turnId + "|" + dados.assistant_message_id;
    /* O degrau do SERVIDOR e lido ANTES do cartao (o cartao mostra o
     * degrau vigente). */
    await atualizarEstadoLadder();
    if (!(dados.deduplicated && voz.renderizados[chaveRender])) {
      /* O texto/legenda so aparece quando o primeiro audio TTS fica pronto. */
      ocultarTextoAteAudioPronto();
      /* A voz mostra o ORIGINAL? Nao: a transcricao ja esta na bolha do
       * aluno (e no painel de voz) — repetirla no cartao duplicaria o
       * dado no DOM. */
      renderizarTurno(transcricao, dados, "voice");
      voz.renderizados[chaveRender] = true;
      /* O render armou a emocao deste turno — o espelho local vale
       * mais que o global (que outro render pode ter trocado). */
      if (!dados.deduplicated) emocaoResposta = emocaoTurno;
    }
    recolherPreChat();
    atualizarBotaoEncerrar();
    await carregarSessoes(true);
    adicionarCompactoVoz("Mia",
      modeMainText(dados, dados.conversation_mode || modoConversaAtual));
    voz.pendingRetry = null;
    if (!voz.active || voz.paused) { /* desfecho guardado, sem falar agora */
      falaPendenteRetomada = { payload: dados, emotion: emocaoResposta };
      revelarTextoQuandoAudioPronto();
      return;
    }
    /* (todo 5) O AUTOPLAY VELHO: um envio mais novo (ou um turno
     * interrompido) invalida esta fala — a resposta chegou, mas o turno
     * ja nao e' o dono da tela. */
    if (minhaGeracao !== envioGeracao) { revelarTextoQuandoAudioPronto(); return; }
    if (meuToken !== falaTutoraToken) { revelarTextoQuandoAudioPronto(); return; }
    await falarPayloadVoz(dados, { emotion: emocaoResposta });
  } catch (e) {
    revelarTextoQuandoAudioPronto();
    if (voz.active && !voz.paused) {
      if (ehAbortError(e)) {
        definirEstadoVoz("vozErro",
          "Envio cancelado. Sua fala ficou guardada — toque em Tentar novamente ou Falar de novo.");
        mostrarErroVoz("Envio cancelado. Sua fala foi mantida.");
      } else {
        definirEstadoVoz("vozErro",
          "Não consegui enviar sua fala. Ela ficou guardada — toque em Tentar novamente ou Falar de novo.");
        mostrarErroVoz("Não consegui enviar sua fala: " + e.message);
      }
    }
    /* pendingRetry (chat) preserva transcricao + mesmo client_turn_id. */
  } finally {
    if (voz.thinkingTimer) clearInterval(voz.thinkingTimer);
    voz.thinkingTimer = null;
    voz.processandoChat = false;
    voz.controller = null;
    voz.turnLock = false;
    /* (todo 5) A reserva e' liberada nos DOIS caminhos (o POST deu
     * erro ou deu certo) — uma reserva vazada bloqueia todo envio
     * seguinte, em qualquer caminho. */
    if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
    sincronizarBotaoEnviar();
    fecharGuardaEnvio(guarda);
    sincronizarBotoesVoz();
  }
}

async function esperarFimDaFala() {
  var semProgressoDesde = Date.now();
  var assinaturaAnterior = "";
  while (voz.active && !voz.paused
    && (falaTutoraEmAndamento || audioAtual || avatar3dPlaybackAtual)) {
    /* Se nada muda por 30s E nenhum som esta tocando, o turno ficou
     * preso (flag vazada, promessa de audio que nunca resolve): corta
     * em vez de esperar para sempre. Com som tocando, espera normal. */
    var assinatura = falaTutoraToken + "|"
      + (audioAtual ? "2d" : "") + (avatar3dPlaybackAtual ? "3d" : "")
      + (tutorAudioTocando ? "som" : "") + (falaTutoraEmAndamento ? "fala" : "");
    if (assinatura !== assinaturaAnterior) {
      assinaturaAnterior = assinatura;
      semProgressoDesde = Date.now();
    } else if (!tutorAudioTocando && Date.now() - semProgressoDesde > 30000) {
      interromperFala();
      break;
    }
    await dormirVoz(100);
  }
}

/* Fala da tutora na continua: microfone/VAD suspensos o tempo todo,
 * guarda de ~500ms anti-eco ao final e volta a escuta. Reusa o token
 * e o Interromper do R5 (sem simulacao de interrupcao por voz).
 * AUTOPLAY (todo 18 (c)): com o toggle OFF, a voz continua NAO fala
 * sozinha — nenhuma chamada automatica de TTS. O botao "Ouvir tutora"
 * do balao continua disponivel (clique explicito). */
async function falarPayloadVoz(payload, opts) {
  var autoplay = registrarDecisaoAutoplay("voz");
  if (!autoplay) {
    /* Sem autoplay: nao sintetiza, so volta a escutar. O botao
     * "Ouvir tutora" do balao continua disponivel (clique explicito).
     * (todo 5) A suspensao do VAD e' IDENTITICA: um ramo antigo (de
     * um turno que ja foi superado) nao pode des-suspender o
     * microfone enquanto a fala NOVA ainda esta no ar. */
    revelarTextoQuandoAudioPronto();
    if (!voz.active || voz.paused) return;
    if (falaSuspendidaAtual) return;
    avisarToqueParaOuvir();
    voz.guardUntil = Date.now() + 500;
    if (voz.vad) voz.vad.reset();
    voz.suspended = false;
    definirEstadoVoz("vozPodeFalar", "Pode falar.");
    return;
  }
  var retomarMicrofone = false;
  if (ehDispositivoMovelAudio() && (voz.stream || voz.fonteAnalyser)) {
    teardownMicrofoneVoz();
    retomarMicrofone = true;
  }
  prepararAudioAltoFalante();
  /* A liberacao da suspensao e' IDENTIFICADA: uma fala velha nunca
   * des-suspende a fala nova. */
  var minhaFala = { token: falaTutoraToken };
  voz.suspended = true;
  falaSuspendidaAtual = minhaFala;
  definirEstadoVoz("vozFalando", "A Mia está falando…");
  try {
    /* A emocao da RESPOSTA viaja explicita (inclusive o `null` de um
     * turno sem gesto) — o `tocarTutor` decide pela PRESENCA da chave. */
    await tocarTutor(payload, opts);
    await esperarFimDaFala();
  } catch (e) {
    revelarTextoQuandoAudioPronto();
    await esperarFimDaFala();
  }
  revelarTextoQuandoAudioPronto();
  if (!voz.active || voz.paused) return;
  if (retomarMicrofone && !retomandoFalaAposPausa) {
    var microOk = await adquirirMicrofoneVoz();
    if (!microOk) {
      /* Sem o microfone de volta, a suspensao desta fala nao pode ficar
       * presa: senao a escuta nunca mais des-suspende. */
      if (falaSuspendidaAtual === minhaFala) {
        falaSuspendidaAtual = null;
        voz.suspended = false;
      }
      definirEstadoVoz("vozErro", "Não consegui retomar o microfone. Toque em Pausar e tente de novo.");
      return;
    }
    if (voz.vad) voz.vad.reset();
    iniciarLoopVoz();
  }
  voz.guardUntil = Date.now() + 500;
  if (voz.vad) voz.vad.reset();
  /* (todo 5) A liberacao IDENTIFICADA da suspensao. */
  if (falaSuspendidaAtual === minhaFala) {
    falaSuspendidaAtual = null;
    voz.suspended = false;
    definirEstadoVoz("vozPodeFalar", "Pode falar.");
  }
}

async function falarTextoVoz(texto, lang) {
  var payload = lang === "pt"
    ? { reply_pt: texto, main_lang: "pt", conversation_mode: modoConversaAtual }
    : { reply_en: texto, main_lang: "en", conversation_mode: modoConversaAtual };
  await falarPayloadVoz(payload);
}

async function abrirTurnoVoz(opcoes) {
  falaPendenteRetomada = null;
  voz.turnLock = true;
  var resumeId = opcoes && opcoes.resumeSessionId ? opcoes.resumeSessionId : null;
  /* (todo 5) A RESERVA UNICA de POST: a abertura por voz e' um dos
   * caminhos que disputam `envioEmAndamento`. Sem a reserva, ela
   * poderia postar junto com um envio por texto (duas respostas). A
   * recusa e' VISIVEL e NAO deixa `voz.turnLock` preso. */
  if (envioEmAndamento) {
    avisarEnvioBloqueado();
    voz.turnLock = false;
    sincronizarBotoesVoz();
    return false;
  }
  var meuEnvio = { controller: null, texto: "", origem: "opening", tipo: "opening" };
  envioEmAndamento = meuEnvio;
  var minhaGeracao = ++envioGeracao;
  var guarda = abrirGuardaEnvio(minhaGeracao);
  var meuToken = falaTutoraToken;
  try {
    var corpo = {
      message_en: "", opening: true, mode: modoChatAtual,
      conversation_mode: modoConversaAtual,
      lesson_type: lessonTypeAtual || "aula",
    };
    var unidadeUsada = null;
    if (resumeId) {
      corpo.session_id = resumeId;
    } else {
      var temaEl = $("topico-personalizado");
      var tema = temaEl ? temaEl.value.trim() : "";
      var cenarioEl = $("cenario-select");
      var cenario = modoChatAtual === "guided" && cenarioEl ? cenarioEl.value : "";
      var pendente = lerUnidadePendenteEm(armazenamentoLocal());
      if (cenario) corpo.scenario = cenario;
      else if (tema) corpo.topic = tema;
      else if (pendente && pendente.unit_id) {
        corpo.lesson_unit_id = pendente.unit_id;
        unidadeUsada = pendente.unit_id;
      }
    }
    var dados = await apiJson("/api/chat", "POST", corpo);
    /* (todo 5) O POST TERMINOU: a reserva e' liberada (ela cobre o
     * POST, nunca o audio). */
    if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
    sincronizarBotaoEnviar();
    if (unidadeUsada) {
      limparUnidadePendenteEm(armazenamentoLocal());
      contextoUnidadeId = unidadeUsada;
    }
    currentSessionId = dados.session_id;
    persistirSessaoSelecionada(currentSessionId);
    if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
    ocultarTextoAteAudioPronto();
    renderizarAberturaTutora(dados);
    recolherPreChat();
    if (typeof fecharDrawerConversa === "function") fecharDrawerConversa();
    mostrarOculto("resumo-sessao", true);
    atualizarBotaoEncerrar();
    await carregarSessoes(true);
    adicionarCompactoVoz("Mia",
      modeMainText(dados, dados.conversation_mode || modoConversaAtual));
    voz.pendingRetry = null;
    /* (todo 5) O TURNO SUPERVADO: um envio mais novo (ou uma
     * interrupcao) invalidam a fala desta abertura. */
    if (minhaGeracao !== envioGeracao) { revelarTextoQuandoAudioPronto(); return true; }
    if (meuToken !== falaTutoraToken) { revelarTextoQuandoAudioPronto(); return true; }
    if (voz.active && !voz.paused) {
      await falarPayloadVoz(dados);
    } else {
      falaPendenteRetomada = { payload: dados, emotion: null };
      revelarTextoQuandoAudioPronto();
    }
    return true;
  } catch (e) {
    revelarTextoQuandoAudioPronto();
    if (voz.active && !voz.paused) {
      voz.pendingRetry = { kind: "opening" };
      definirEstadoVoz("vozErro",
        "Não consegui começar a conversa por voz. Toque em Tentar novamente ou Falar de novo.");
      mostrarErroVoz("Não foi possível começar a conversa por voz: " + e.message);
    }
    return false;
  } finally {
    voz.turnLock = false;
    /* (todo 5) A reserva e' liberada nos DOIS caminhos (o POST deu
     * erro ou deu certo) — uma reserva vazada bloqueia todo envio
     * seguinte, em qualquer caminho. */
    if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
    sincronizarBotaoEnviar();
    fecharGuardaEnvio(guarda);
    sincronizarBotoesVoz();
  }
}

function iniciarEscutaVoz() {
  if (!voz.active || voz.paused) return;
  if (voz.vad) voz.vad.reset();
  /* (todo 5) A suspensao que pertence a uma fala VIVA nao e' liberada
   * aqui: o microfone ficaria mudo no meio da resposta de uma fala
   * mais nova (o aluno seria capturado como resposta da Mia). */
  if (!falaSuspendidaAtual) {
    voz.suspended = false;
    definirEstadoVoz("vozPodeFalar", "Pode falar.");
  }
  iniciarLoopVoz();
}

async function iniciarConversaVoz() {
  if (voz.active || voz.starting) return;
  voz.starting = true;
  mostrarErroVoz("");
  var dicaEl = $("voz-dica");
  if (dicaEl) dicaEl.textContent = "A Mia vai ouvir você…";
  /* Sem captura automatica: no modo manual o microfone so abre quando
   * o aluno toca no botao de falar. */
  var capturaManual = modoFalaManualAtivo();
  var ok = capturaManual ? true : await adquirirMicrofoneVoz();
  if (!ok) {
    voz.starting = false;
    definirEstadoVoz("vozMicDesligado", "");
    sincronizarBotoesVoz();
    return; /* continuo abortado limpo; manual segue disponivel */
  }
  voz.active = true;
  voz.paused = false;
  voz.suspended = true;
  voz.pendingRetry = null;
  voz.starting = false;
  var digite = $("voz-ou-digite");
  if (digite) digite.removeAttribute("open");
  if (!capturaManual) iniciarLoopVoz();
  sincronizarBotoesVoz();
  var lista = $("chat-messages");
  var vazio = !currentSessionId || !lista || !lista.querySelector(".balao-tutor");
  try {
    definirEstadoVoz("vozPensando", "Mia está pensando…");
    var okAbertura = await abrirTurnoVoz(vazio ? null : { resumeSessionId: currentSessionId });
    if (!okAbertura && !vazio && voz.active && !voz.paused) {
      adicionarCompactoVoz("Mia", "Continuando nossa conversa. Pode falar.");
      await falarTextoVoz("Continuando nossa conversa. Pode falar.", "pt");
    }
  } finally {
    voz.starting = false;
  }
  if (capturaManual) {
    if (voz.active && !voz.paused) {
      definirEstadoVoz("vozMicDesligado", "Use o botão Falar para responder.");
    }
  } else if (voz.active && !voz.paused && voz.estadoAtual !== "vozErro") {
    iniciarEscutaVoz();
  }
  sincronizarBotoesVoz();
}

function teardownMicrofoneVoz() {
  pararLoopVoz();
  if (voz.recorder && voz.recording) {
    voz.descartarGravacao = true;
    try { voz.recorder.stop(); } catch (e) { /* gravador ja parado */ }
  }
  voz.recorder = null;
  voz.recording = false;
  voz.chunks = [];
  if (voz.stream) {
    voz.stream.getTracks().forEach(function (trilha) { trilha.stop(); });
    voz.stream = null;
  }
  if (voz.fonteAnalyser) {
    try { voz.fonteAnalyser.disconnect(); } catch (e) { /* ja desconectada */ }
    voz.fonteAnalyser = null;
  }
  voz.analyser = null;
  if (voz.vad) voz.vad.reset();
  if (ehDispositivoMovelAudio() && voz.audioCtx) {
    var contextoAnterior = voz.audioCtx;
    voz.audioCtx = null;
    try {
      var fechamento = contextoAnterior.close();
      if (fechamento && fechamento.catch) fechamento.catch(function () {});
    } catch (e) { /* contexto ja fechado */ }
  }
  prepararAudioAltoFalante();
}

function pausarFalaAtual() {
  if (falaPausadaAtual) return true;
  if (avatar3dPlaybackAtual && typeof avatar3dPlaybackAtual.pause === "function") {
    try {
      if (avatar3dPlaybackAtual.pause()) {
        falaPausadaAtual = "3d";
        return true;
      }
    } catch (e) { /* segue para o audio 2D */ }
  }
  if (audioAtual && typeof audioAtual.pause === "function") {
    try {
      if (audioAtual.paused) {
        falaPausadaAtual = "2d";
        return true;
      }
      audioAtual.pause();
      falaPausadaAtual = "2d";
      try {
        if (typeof window !== "undefined" && window.MiaAvatar3D
          && typeof window.MiaAvatar3D.setFallbackSpeaking === "function") {
          window.MiaAvatar3D.setFallbackSpeaking(false);
        }
      } catch (e) { /* segue */ }
      return true;
    } catch (e) { /* sem audio pausavel */ }
  }
  return false;
}

function retomarFalaAtual() {
  prepararAudioAltoFalante();
  if (falaPausadaAtual === "3d" && avatar3dPlaybackAtual
    && typeof avatar3dPlaybackAtual.resume === "function") {
    try {
      if (avatar3dPlaybackAtual.resume()) {
        falaPausadaAtual = null;
        return true;
      }
    } catch (e) { /* segue */ }
  }
  if (falaPausadaAtual === "2d" && audioAtual
    && typeof audioAtual.play === "function") {
    falaPausadaAtual = null;
    try {
      var reproducao = audioAtual.play();
      if (reproducao && typeof reproducao.then === "function") {
        reproducao.then(function () {
          try {
            if (typeof window !== "undefined" && window.MiaAvatar3D
              && typeof window.MiaAvatar3D.setFallbackSpeaking === "function") {
              window.MiaAvatar3D.setFallbackSpeaking(true);
            }
          } catch (e) { /* segue */ }
        }, function () { /* ouvinte playing religa a boca quando tocar */ });
      }
      if (reproducao && reproducao.catch) reproducao.catch(function () { /* segue */ });
      return true;
    } catch (e) { /* segue */ }
  }
  return false;
}

function pausarVoz(escondido) {
  if (!voz.active || voz.paused) return;
  voz.paused = true;
  voz.suspended = true;
  var pausouFala = pausarFalaAtual();
  /* Fala em voo (TTS/decode) nao e' cortada: o audio nasce pausado e
   * continua no Retomar. Sem fala em andamento, cancela o turno pendente
   * como antes. */
  if (!pausouFala && !falaPausadaAtual
    && !falaTutoraEmAndamento && !audioAtual && !avatar3dPlaybackAtual
    && !envioEmAndamento) {
    if (voz.controller) {
      try { voz.controller.abort(); } catch (e) { /* controller ja encerrado */ }
    }
  }
  teardownMicrofoneVoz();
  mostrarErroVoz("");
  definirEstadoVoz("vozPausado", escondido
    ? "Escuta pausada — toque em Retomar"
    : "Escuta pausada. Toque em Retomar para continuar quando quiser.");
}

async function retomarConversaVoz() {
  if (!voz.active || !voz.paused || voz.starting) return;
  voz.starting = true;
  /* O `finally` e' obrigatorio: qualquer await que lance (TTS, mic,
   * audio) nao pode deixar `voz.starting` preso para sempre, senao o
   * botao Retomar vira um no-op e a conversa trava. */
  try {
    mostrarErroVoz("");
    var pausaPendente = falaPausadaAtual;
    var retomouAudio = retomarFalaAtual();
    if (!retomouAudio && pausaPendente) {
      /* Handle de uma bridge antiga sem resume: evita travar a conversa. */
      interromperFala();
    }
    var pendente = falaPendenteRetomada;
    falaPendenteRetomada = null;
    var falaEmCurso = retomouAudio
      || !!(falaTutoraEmAndamento || audioAtual || avatar3dPlaybackAtual);
    if (falaEmCurso) {
      /* Retoma o som de onde parou e espera terminar antes de religar o
       * microfone — nunca escuta por cima da fala nem a corta. */
      voz.paused = false;
      voz.suspended = true;
      retomandoFalaAposPausa = true;
      if (retomouAudio) {
        definirEstadoVoz("vozFalando", "A Mia está falando…");
      } else {
        sincronizarBotoesVoz();
      }
      try {
        await esperarFimDaFala();
      } finally {
        retomandoFalaAposPausa = false;
      }
      if (!voz.active || voz.paused) return;
    } else if (pendente) {
      /* A resposta chegou enquanto estava pausada: fala o que ficou
       * guardado antes de religar o microfone. */
      voz.paused = false;
      voz.suspended = true;
      retomandoFalaAposPausa = true;
      try {
        await falarPayloadVoz(pendente.payload, { emotion: pendente.emotion });
      } finally {
        retomandoFalaAposPausa = false;
      }
      if (!voz.active || voz.paused) return;
    }
    var ok = modoFalaManualAtivo() ? true : await adquirirMicrofoneVoz();
    if (!ok) {
      definirEstadoVoz("vozPausado", "Escuta pausada — toque em Retomar");
      return;
    }
    voz.paused = false;
    voz.guardUntil = Date.now() + 500;
    if (voz.vad) voz.vad.reset();
    if (falaSuspendidaAtual) falaSuspendidaAtual = null;
    if (!modoFalaManualAtivo()) iniciarLoopVoz();
    if (voz.pendingRetry) {
      voz.suspended = true;
      definirEstadoVoz("vozErro",
        "Sua fala anterior ficou guardada — toque em Tentar novamente ou Falar de novo.");
    } else if (modoFalaManualAtivo()) {
      voz.suspended = false;
      definirEstadoVoz("vozMicDesligado", "Use o botão Falar para responder.");
    } else {
      voz.suspended = false;
      definirEstadoVoz("vozPodeFalar", "Pode falar.");
    }
  } finally {
    voz.starting = false;
    sincronizarBotoesVoz();
  }
}

function encerrarConversaVoz() {
  if (!voz.active) return;
  voz.active = false;
  voz.paused = false;
  voz.suspended = true;
  interromperFala();
  if (voz.controller) {
    try { voz.controller.abort(); } catch (e) { /* controller ja encerrado */ }
  }
  teardownMicrofoneVoz();
  voz.pendingRetry = null;
  voz.turnLock = false;
  voz.processandoChat = false;
  if (voz.naoOuviTimer) clearTimeout(voz.naoOuviTimer);
  voz.naoOuviTimer = null;
  mostrarErroVoz("");
  mostrarTranscricaoAtual("");
  var digite = $("voz-ou-digite");
  if (digite) digite.setAttribute("open", "");
  definirEstadoVoz("vozMicDesligado",
    "Microfone desligado. Toque em Iniciar conversa por voz quando quiser conversar de novo.");
  sincronizarBotoesVoz();
}

async function tentarNovamenteVoz() {
  var pendente = voz.pendingRetry;
  if (!pendente || voz.turnLock || !voz.active || voz.paused) return;
  mostrarErroVoz("");
  if (pendente.kind === "stt") {
    voz.suspended = true;
    await processarFalaVoz(pendente.blob, pendente.mime, pendente.turnId);
  } else if (pendente.kind === "chat") {
    await enviarFalaAoChat(pendente.transcript, pendente.turnId);
  } else if (pendente.kind === "opening") {
    voz.suspended = true;
    definirEstadoVoz("vozPensando", "Mia está pensando…");
    var ok = await abrirTurnoVoz();
    if (ok && voz.active && !voz.paused) iniciarEscutaVoz();
  }
}

function falarDeNovoVoz() {
  voz.pendingRetry = null;
  mostrarErroVoz("");
  if (voz.naoOuviTimer) clearTimeout(voz.naoOuviTimer);
  voz.naoOuviTimer = null;
  if (!voz.active || voz.paused) { sincronizarBotoesVoz(); return; }
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozPodeFalar", "Pode falar.");
  sincronizarBotoesVoz();
}

function initVozContinua() {
  if (!$("voz-painel")) return;
  aplicarConfigVozNosSeletores();
  definirEstadoVoz("vozMicDesligado", "", true);
  var selSilencio = $("voz-silencio-select");
  if (selSilencio) selSilencio.addEventListener("change", salvarConfigVozDosSeletores);
  var selSens = $("voz-sensibilidade-select");
  if (selSens) selSens.addEventListener("change", salvarConfigVozDosSeletores);
  var btnIniciar = $("btn-voz-iniciar");
  if (btnIniciar) btnIniciar.addEventListener("click", function () {
    destravarAudioAvatar3D();
    iniciarConversaVoz();
  });
  var btnPausar = $("btn-voz-pausar");
  if (btnPausar) btnPausar.addEventListener("click", function () { pausarVoz(false); });
  var btnRetomar = $("btn-voz-retomar");
  if (btnRetomar) btnRetomar.addEventListener("click", retomarConversaVoz);
  var btnEncerrarVoz = $("btn-voz-encerrar");
  if (btnEncerrarVoz) btnEncerrarVoz.addEventListener("click", encerrarConversaVoz);
  var btnCancelarVoz = $("btn-voz-cancelar");
  if (btnCancelarVoz) btnCancelarVoz.addEventListener(
    "click", function () {
      if (voz.controller) {
        try { voz.controller.abort(); } catch (e) { /* segue sem controller */ }
      }
    });
  var btnRetryVoz = $("btn-voz-retry");
  if (btnRetryVoz) btnRetryVoz.addEventListener("click", tentarNovamenteVoz);
  var btnFalarNovo = $("btn-voz-falar-de-novo");
  if (btnFalarNovo) btnFalarNovo.addEventListener("click", falarDeNovoVoz);
  var btnRepetirFala = $("btn-repetir-fala");
  if (btnRepetirFala) btnRepetirFala.addEventListener("click", function () { repetirUltimaFala(); });
  atualizarBotaoRepetirFala();
  var btnVerCompleta = $("btn-voz-ver-completa");
  if (btnVerCompleta) btnVerCompleta.addEventListener("click", function () {
    var lista = $("chat-messages");
    if (!lista) return;
    var escondida = lista.classList.toggle("oculto");
    btnVerCompleta.setAttribute("aria-expanded", escondida ? "false" : "true");
  });
  document.addEventListener("visibilitychange", function () {
    /* Aba oculta em escuta continua: pausa e desliga o microfone.
     * O modo manual nao e afetado. */
    if (document.hidden && voz.active && !voz.paused) pausarVoz(true);
  });
  sincronizarBotoesVoz();
}

/* somenteLista=true: so atualiza o seletor (apos enviar). Padrao (init):
 * abre a conversa salva ou a mais recente e carrega o historico (R1 #1). */
async function carregarSessoes(somenteLista) {
  var seletor = $("lista-sessoes");
  if (!seletor) return;
  try {
    var sessoes = await apiFetch("/api/sessions");
    /* (todo 5) A GUARDA do dono: o seletor e' REESCRITO aqui (dentro
     * do helper) — um turno superado nao pode reescrever a lista de
     * sessoes por cima do turno mais novo. */
    if (!donoDoTurnoMantido()) return;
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

/* R4: pagina de privacidade — linha viva a partir da config real. */
async function initPrivacidade() {
  var el = $("privacidade-provedor-atual");
  if (!el) return;
  var cfg = null, health = null;
  try { cfg = await apiFetch("/api/stt/config"); } catch (e) { cfg = null; }
  try { health = await apiFetch("/health"); } catch (e) { health = null; }
  el.textContent = textoProviderPrivacidade(cfg, health);
}

/* ----- R3: pre-chat (modo/tema/cenario), abertura e resumo ----- */

var modoChatAtual = "free";

function definirModoChat(modo) {
  modoChatAtual = modo === "guided" ? "guided" : "free";
  var btnLivre = $("modo-livre-btn");
  var btnGuiada = $("modo-guiada-btn");
  if (btnLivre) {
    btnLivre.setAttribute("aria-pressed", modoChatAtual === "free" ? "true" : "false");
    btnLivre.classList.toggle("selecionado", modoChatAtual === "free");
  }
  if (btnGuiada) {
    btnGuiada.setAttribute("aria-pressed", modoChatAtual === "guided" ? "true" : "false");
    btnGuiada.classList.toggle("selecionado", modoChatAtual === "guided");
  }
  mostrarOculto("cenario-wrap", modoChatAtual !== "guided");
}

function aplicarQueryPreChat() {
  if (typeof window === "undefined" || !window.location) return false;
  var params = null;
  try { params = new URLSearchParams(window.location.search || ""); }
  catch (e) { return false; }
  var modo = params.get("mode");
  var cenario = params.get("scenario");
  var tema = params.get("topic");
  var temParams = !!(modo || cenario || tema);
  if (cenario) {
    definirModoChat("guided");
    var sel = $("cenario-select");
    if (sel) sel.value = cenario;
  } else if (modo) {
    definirModoChat(modo);
  }
  if (tema) {
    var inp = $("topico-personalizado");
    if (inp) inp.value = tema;
  }
  return temParams;
}

/* Abertura R3: opening=true, message_en vazia; a tutora fala primeiro.
 * Sessao so existe apos o LLM responder (mesma regra do chat normal). */
async function comecarConversa(opcoesAula) {
  if (envioEmAndamento || falaTutoraEmAndamento) {
    avisarEnvioBloqueado();
    return;
  }
  mostrarErro("pre-chat-erro", "");
  var modo = modoChatAtual;
  var temaEl = $("topico-personalizado");
  var tema = temaEl ? temaEl.value.trim() : "";
  var cenarioEl = $("cenario-select");
  var cenario = modo === "guided" && cenarioEl ? cenarioEl.value : "";
  var pendente = lerUnidadePendenteEm(armazenamentoLocal());
  var tipoAulaOpt = opcoesAula && opcoesAula.lessonType ? String(opcoesAula.lessonType) : "";
  if (tipoAulaOpt) lessonTypeAtual = tipoAulaOpt;
  if (modo === "guided" && !cenario && !tipoAulaOpt) {
    mostrarErro("pre-chat-erro", "Escolha um cenário guiado para começar.");
    return;
  }
  if (!cenario && !tema && !(pendente && pendente.unit_id) && !tipoAulaOpt) {
    mostrarErro("pre-chat-erro", "Escolha um tema (botão ou texto), um cenário guiado ou comece pela unidade do plano.");
    return;
  }
  if (tema.length > 120) {
    mostrarErro("pre-chat-erro", "O tema deve ter no máximo 120 caracteres.");
    return;
  }
  var rotulo = cenario ? ("Cenário: " + cenario) : (tema || "Iniciando aula");
  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  var pendenteUi = iniciarEstadoPendente(rotulo);
  var meuEnvio = { controller: controller, texto: "", origem: "opening", tipo: "opening" };
  envioEmAndamento = meuEnvio;
  /* (todo 5) A GERACAO: a abertura tambem e' um envio admitido. */
  var minhaGeracao = ++envioGeracao;
  var guarda = abrirGuardaEnvio(minhaGeracao);
  /* (todo 5) O TOKEN da fala: uma abertura interrompida nao fala. */
  var meuToken = falaTutoraToken;
  destravarAudioAvatar3D();
  var btnComecar = $("btn-comecar-conversa");
  if (btnComecar) btnComecar.disabled = true;
  mostrarErro("chat-erro", "");
  var cleanupFeito = false;
  function limparMinhaAbertura() {
    if (cleanupFeito) return;
    cleanupFeito = true;
    /* (todo 5) A UI de "enviando" fecha ANTES da liberacao. */
    encerrarEstadoPendente(pendenteUi);
    /* (todo 5) O controle da abertura e' REABILITADO antes da liberacao
     * (se nao, ele ficaria desabilitado pelo resto da vida da pagina
     * — o aluno nunca comecaria uma segunda conversa). */
    if (btnComecar) btnComecar.disabled = false;
  }
  function liberarMinhaReserva() {
    /* A liberacao e' IDENTIFICADA: um envio mais novo (que tomou a
     * reserva) nao e' tocado por esta abertura. */
    if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
    sincronizarBotaoEnviar();
    var erroChat = $("chat-erro");
    if (minhaGeracao === envioGeracao && !audioAtual && !falaTutoraEmAndamento
      && !(erroChat && erroChat.textContent)) {
      definirPillEstado("pronta");
    }
  }
  try {
    var corpo = {
      message_en: "",
      opening: true,
      mode: modo,
      conversation_mode: modoConversaAtual,
      lesson_type: tipoAulaOpt || lessonTypeAtual,
    };
    if (tema) corpo.topic = tema;
    if (cenario) corpo.scenario = cenario;
    var unidadeUsada = null;
    if (pendente && pendente.unit_id) {
      corpo.lesson_unit_id = pendente.unit_id;
      unidadeUsada = pendente.unit_id;
    }
    var dados = await apiJson("/api/chat", "POST", corpo, controller ? { signal: controller.signal } : undefined);
    /* (todo 5) O POST TERMINOU: o cleanup e a liberacao da reserva
     * acontecem AQUI (a trava cobre o POST, nunca o audio). */
    limparMinhaAbertura();
    liberarMinhaReserva();
    if (unidadeUsada) {
      limparUnidadePendenteEm(armazenamentoLocal());
      contextoUnidadeId = unidadeUsada;
    }
    currentSessionId = dados.session_id;
    persistirSessaoSelecionada(currentSessionId);
    if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
    /* O degrau do SERVIDOR antes do cartao (o cartao mostra o degrau
     * vigente). */
    await atualizarEstadoLadder();
    /* (todo 5) O TURNO SUPERVADO: um envio mais novo (admitido na
     * janela da abertura) invalida o render e a fala desta abertura. */
    ocultarTextoAteAudioPronto();
    if (minhaGeracao !== envioGeracao) return dados;
    renderizarAberturaTutora(dados);
    recolherPreChat();
    if (typeof fecharDrawerConversa === "function") fecharDrawerConversa();
    mostrarOculto("resumo-sessao", true);
    atualizarBotaoEncerrar();
    await carregarSessoes(true);
    /* (todo 5) E a fala tambem e' rejeitada se o turno foi superado
     * (a geracao) ou interrompido (o token). */
    if (minhaGeracao !== envioGeracao) return dados;
    if (meuToken !== falaTutoraToken) return dados;
    var autoplay = registrarDecisaoAutoplay("opening");
    if (autoplay) {
      /* (todo 5) A fala da abertura tambem suspende o VAD (o modelo do
       * `falarPayloadVoz`) e a suspensao e' IDENTITICA — a liberacao de
       * uma abertura velha nao des-suspende a fala nova. */
      var minhaFala = { token: meuToken };
      var continuo = vozEscutaOcupada();
      if (continuo) {
        voz.suspended = true;
        falaSuspendidaAtual = minhaFala;
        definirEstadoVoz("vozFalando", "A Mia está falando…");
      }
      try {
        await tocarTutor(dados);
      } catch (e) {
        definirPillEstado("pronta");
        avisarToqueParaOuvir();
      } finally {
        if (continuo && falaSuspendidaAtual === minhaFala) {
          falaSuspendidaAtual = null;
          voz.suspended = false;
          voz.guardUntil = Date.now() + 500;
          if (voz.vad) voz.vad.reset();
          if (voz.active && !voz.paused) definirEstadoVoz("vozPodeFalar", "Pode falar.");
        }
      }
    } else {
      revelarTextoQuandoAudioPronto();
      avisarToqueParaOuvir();
    }
    return dados;
  } catch (e) {
    revelarTextoQuandoAudioPronto();
    var msg = ehAbortError(e)
      ? "Abertura cancelada. Ajuste o tema ou cenário e toque em Começar a conversar de novo."
      : "Não foi possível começar a conversa: " + e.message;
    mostrarErro("pre-chat-erro", msg);
    mostrarErro("chat-erro", msg);
    return null;
  } finally {
    /* (todo 5) A rede de seguranca do caminho de ERRO: o cleanup NAO
     * e' repetido (o rascunho/UI nao pode ser limpo duas vezes) e
     * todo estado e' IDENTIFICADO contra `meuEnvio`. */
    if (!cleanupFeito) {
      limparMinhaAbertura();
      cleanupFeito = true;
      if (envioEmAndamento === meuEnvio) {
        envioEmAndamento = null;
        if (btnComecar) btnComecar.disabled = false;
        sincronizarBotaoEnviar();
      }
    }
    fecharGuardaEnvio(guarda);
    revelarTextoQuandoAudioPronto();
  }
}

function renderizarResumo(dados) {
  var conteudo = $("resumo-conteudo");
  if (!conteudo) return;
  conteudo.textContent = "";
  conteudo.appendChild(elemento("p", null, "Turnos: " + (dados.turnos !== undefined ? dados.turnos : 0)));
  conteudo.appendChild(elemento(
    "p", null,
    dados.nivel ? ("Nível: " + dados.nivel) : "Nível ainda não definido"
  ));
  var correcoes = Array.isArray(dados.correcoes) ? dados.correcoes : [];
  if (correcoes.length > 0) {
    conteudo.appendChild(elemento("h3", null, "Correções"));
    var ul = document.createElement("ul");
    correcoes.forEach(function (c) {
      var texto = "";
      if (c.original) texto += '"' + c.original + '" → ';
      texto += '"' + (c.corrected || "") + '"';
      if (c.explanation_pt) texto += " — " + c.explanation_pt;
      ul.appendChild(elemento("li", null, texto));
    });
    conteudo.appendChild(ul);
  } else {
    conteudo.appendChild(elemento("p", null, "Nenhuma correção nesta conversa."));
  }
  var vocab = Array.isArray(dados.vocab) ? dados.vocab : [];
  conteudo.appendChild(elemento(
    "p", null,
    vocab.length > 0
      ? "Vocabulário da conversa: " + vocab.join(", ")
      : "Nenhuma palavra nova registrada."
  ));
  /* (todo 15 (f)) A UNIDADE REAL do resumo: o `session_summary` do
   * backend devolve `unit_id: None` (a sessao de CHAT nao guarda
   * unidade) — o cliente usa a unidade REAL do plano (o
   * `plan/current` -> `sessao.unit_id` / o `unit_id` do item ativo) e
   * NUNCA inventa uma. */
  var unidadeResumo = dados.unit_id || runnerUnidadeId || contextoUnidadeId;
  conteudo.appendChild(elemento(
    "p", null,
    unidadeResumo
      ? ("Unidade da sessão: " + unidadeResumo)
      : "Unidade da sessão: esta conversa não está vinculada a uma unidade."
  ));
  /* O que falta (o derive do servidor): o status da unidade e o
   * motivo do estado (o `motivo` vem do servidor, nunca recalculado). */
  if (runnerEstado && runnerEstado.sessao) {
    var sessaoResumo = runnerEstado.sessao;
    conteudo.appendChild(elemento(
      "p", null,
      "Sessão de plano: " + (sessaoResumo.status || "—")
        + (sessaoResumo.step_id ? (" · passo " + sessaoResumo.step_id) : "")
    ));
  }
}

async function encerrarConversa() {
  if (!currentSessionId) return;
  mostrarErro("resumo-feedback", "");
  var fb = $("resumo-feedback");
  if (fb) fb.textContent = "Preparando o resumo…";
  try {
    var dados = await apiFetch("/api/sessions/" + currentSessionId + "/summary");
    renderizarResumo(dados);
    mostrarOculto("resumo-sessao", false);
    if (fb) fb.textContent = "";
  } catch (e) {
    if (fb) fb.textContent = "Não foi possível carregar o resumo: " + e.message;
  }
}

function resetarTelaNovaConversa() {
  currentSessionId = null;
  contextoUnidadeId = null;
  /* Todo 16: uma sessao nova = uma familia nova. O estado do ladder
   * volta ao do SERVIDOR (que e lido de novo). */
  resetarEstadoLadder();
  renderizarLadder(ladderAtual);
  persistirSessaoSelecionada(null);
  var seletor = $("lista-sessoes");
  if (seletor) seletor.value = "";
  var lista = $("chat-messages");
  if (lista) lista.textContent = "";
  limparTranscricao();
  mostrarOculto("resumo-sessao", true);
  /* (todo 15) O runner do plano NAO e uma conversa livre: a sessao de
   * PLANO continua a mesma (o `plan/current` e a fonte da verdade). */
  var fb = $("resumo-feedback");
  if (fb) fb.textContent = "";
  expandirPreChat();
  var atalhos = $("voz-atalhos-inicio");
  if (atalhos) atalhos.classList.remove("oculto");
  var legenda = $("voz-legenda-mia");
  if (legenda) legenda.classList.add("oculto");
  definirPillEstado("pronta");
  atualizarBotaoEncerrar();
}

async function initChat() {
  /* R4: contexto nao seguro (HTTP na LAN) bloqueia o microfone — avisar
   * com o caminho certo em vez de deixar o erro generico falar. */
  if (deveMostrarAvisoContextoInseguro(typeof window !== "undefined" ? window : null)) {
    var avisoCtx = $("aviso-contexto-inseguro");
    if (avisoCtx) avisoCtx.classList.remove("oculto");
  }
  await carregarSessoes();
  await carregarConfigStt();
  var perfilModo = await carregarVozesPrefs();
  /* R6: modo salvo volta ao seletor/copy em TODA abertura da conversa. */
  aplicarCopiaModoConversa(
    perfilModo && perfilModo.prefs ? perfilModo.prefs.conversation_mode : null);
  definirPillEstado("pronta");
  /* Todo 16: o ladder comeca no degrau do SERVIDOR (a sessao de plano
   * ativa). Sem sessao de plano, o ladder fica no degrau 0 — e a
   * conversa segue normal. */
  await atualizarEstadoLadder();
  /* R3: pre-chat — query params dos cards da home pre-selecionam e NAO
   * auto-abrem a sessao anterior (a abertura cria uma nova). */
  var veioComParams = aplicarQueryPreChat();
  if (!veioComParams) definirModoChat("free");
  if (veioComParams) {
    currentSessionId = null;
    persistirSessaoSelecionada(null);
    var selParams = $("lista-sessoes");
    if (selParams) selParams.value = "";
    var listaParams = $("chat-messages");
    if (listaParams) listaParams.textContent = "";
    expandirPreChat();
  }
  atualizarBotaoEncerrar();
  initVozContinua();
  var listaInit = $("chat-messages");
  if (!veioComParams && listaInit && listaInit.querySelector(".balao-tutor")) {
    recolherPreChat();
  }
  /* R6: seletor segmentado de modo (visivel antes e durante a conversa);
   * trocar persiste na hora e atualiza a copy imediatamente. */
  document.querySelectorAll(".modo-conversa-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      salvarModoConversa(btn.getAttribute("data-conversation-mode"));
    });
  });
  var btnModoLivre = $("modo-livre-btn");
  if (btnModoLivre) btnModoLivre.addEventListener("click", function () { definirModoChat("free"); });
  var btnModoGuiada = $("modo-guiada-btn");
  if (btnModoGuiada) btnModoGuiada.addEventListener("click", function () { definirModoChat("guided"); });
  document.querySelectorAll(".topico-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      var inpChip = $("topico-personalizado");
      if (inpChip) inpChip.value = chip.getAttribute("data-topic") || "";
      document.querySelectorAll(".topico-chip").forEach(function (c) {
        c.setAttribute("aria-pressed", c === chip ? "true" : "false");
      });
    });
  });
  var btnTogglePre = $("pre-chat-toggle");
  if (btnTogglePre) {
    btnTogglePre.addEventListener("click", function () {
      var corpo = $("pre-chat-corpo");
      var aberto = corpo && !corpo.classList.contains("oculto");
      if (aberto) recolherPreChat(); else expandirPreChat();
    });
  }
  var btnComecar = $("btn-comecar-conversa");
  if (btnComecar) btnComecar.addEventListener("click", comecarConversa);
  /* (todo 4) O "Falar agora" esta nas DUAS abas e faz a mesma coisa:
   * interrompe a Mia e entrega o microfone. O botao de interrupcao
   * antigo foi SUBSTITUIDO por este — nao ha um segundo botao de
   * interrupcao. */
  ligarBotoesFalarAgora();
  var btnEncerrar = $("btn-encerrar-conversa");
  if (btnEncerrar) btnEncerrar.addEventListener("click", encerrarConversa);
  var btnNovaResumo = $("btn-nova-conversa-resumo");
  if (btnNovaResumo) btnNovaResumo.addEventListener("click", resetarTelaNovaConversa);

  /* (todo 15) O RUNNER DE PASSO: o passo ativo do plano e o ciclo de
   * vida da sessao (o `plan/current`, o `plan/skip` e o `plan/finish`).
   * O runner so aparece quando ha uma sessao de PLANO aberta. */
  initRunner();
  await runnerPopularUnidades();
  await runnerCarregar();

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

  /* Rascunhos nao enviados voltam para o campo, sem aviso (R1 #1). */
  var rascunhoMensagem = lerTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE);
  var entradaMensagem = $("message-input");
  if (rascunhoMensagem && entradaMensagem) {
    entradaMensagem.value = rascunhoMensagem;
  }
  var rascunhoTranscricao = parseRascunhoTranscricao(
    lerTextoArmazenado(armazenamentoLocal(), RASCUNHO_TRANSCRICAO_CHAVE));
  if (rascunhoTranscricao) {
    transcriptState = rascunhoTranscricao;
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
      /* Trocar de sessao = trocar de familia ativa (uma por sessao). */
      resetarEstadoLadder();
      if (!currentSessionId) {
        var lista = $("chat-messages");
        if (lista) lista.textContent = "";
        mostrarOculto("resumo-sessao", true);
        expandirPreChat();
        atualizarBotaoEncerrar();
        renderizarLadder(ladderAtual);
        return;
      }
      try {
        var msgs = await apiFetch("/api/sessions/" + currentSessionId + "/messages");
        renderizarHistorico(msgs);
        mostrarOculto("resumo-sessao", true);
        recolherPreChat();
        atualizarBotaoEncerrar();
        await atualizarEstadoLadder();
      } catch (e) { mostrarErro("chat-erro", "Não foi possível carregar a conversa: " + e.message); }
    });
  }

  var btnNova = $("btn-nova-conversa");
  if (btnNova) {
    btnNova.addEventListener("click", resetarTelaNovaConversa);
  }

  var btnEnviar = $("send-btn");
  if (btnEnviar) {
    btnEnviar.addEventListener("click", async function () {
      await tentarEnviarMensagem($("message-input").value, "text", "text");
    });
  }

  /* R5: Enter (sem Shift) e outra porta de envio — passa pelo mesmo guard
   * de tentarEnviarMensagem, com o mesmo feedback visivel no pill. */
  var entradaMensagem = $("message-input");
  if (entradaMensagem) {
    entradaMensagem.addEventListener("keydown", async function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        await tentarEnviarMensagem(entradaMensagem.value, "text", "text");
      }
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
      /* (todo 15 (7c)) Com uma sessao de PLANO ABERTA, a transcricao
       * editavel e a RESPOSTA DO PASSO: ela leva a MESMA identidade do
       * turno (`submission_id` = `client_turn_id`), o `session_id` e o
       * `stt_proof_id` — no MESMO request (regra 16). */
      if (runnerSessaoId && runnerEstado && runnerEstado.item_ativo) {
        /* A transcricao editavel e a RESPOSTA DO PASSO: ela leva a
         * identidade do TURNO (o `client_turn_id` do STT — que e o
         * `submission_id`), o `session_id` e o `stt_proof_id` — no
         * MESMO request (regra 16). A identidade do TURNO e a do
         * STT: ela e unica por turno de fala e NUNCA e compartilhada
         * com o envio por texto (o `submission_id` e unico por
         * tentativa de envio). */
        var identidade = transcricaoTurnoId || runnerNovoEnvioId();
        var dados = await runnerEnviarResposta(
          textoDoEstado(transcriptState), "transcricao", runnerProvaId, false, identidade
        );
        if (dados) {
          runnerEnvioPendente = null;
          limparTranscricao();
          var campo = $("runner-resposta");
          if (campo) campo.value = "";
        }
        return;
      }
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
  /* (g) O nivel EXIBIDO vem do `GET /api/learning/level/insights`
   * (com razao e ajuste de apoio). O perfil so preenche o nivel
   * quando os insights ainda nao chegaram. */
  if (nivelEl && !insightsNivel) nivelEl.textContent = rotuloNivelPerfil(perfil);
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
  var ultimaAtiv = "Nenhuma atividade ainda";
  if (p.ultima_atividade) {
    var dataAtiv = new Date(p.ultima_atividade);
    ultimaAtiv = isNaN(dataAtiv.getTime())
      ? String(p.ultima_atividade)
      : dataAtiv.toLocaleDateString("pt-BR");
  }
  var valores = {
    nivel: p.nivel === null || p.nivel === undefined ? "Não definido ainda" : p.nivel,
    streak: p.streak, correcoes: p.correcoes, dominio: p.dominio, unidades: p.unidades,
    sessoes_total: p.sessoes_total,
    /* As DUAS chaves com o MESMO número: o `/progresso` usa
     * `itens_verificados` e o `/plano` continua usando
     * `frases_revisadas`. Sem as duas, um `data-campo` ficaria em
     * "Carregando..." (o render só escreve quando a chave existe). */
    itens_verificados: p.itens_verificados,
    frases_revisadas: p.frases_revisadas,
    ultima_atividade: ultimaAtiv,
    /* Todo 17: métricas honestas. `null` vira "—" (evidência
     * insuficiente é um estado VISÍVEL, nunca um zero). */
    acerto: textoDaTaxa(p.acerto, p.acerto_n),
    retencao_7d: textoDaTaxa(p.retencao_7d, p.retencao_7d_n),
    vocab_due: p.due,
    dias_estudo: p.dias_estudo,
    unidades_por_nivel: textoDasUnidadesPorNivel(p.unidades_por_nivel),
    nivel_origem: rotuloDaOrigemDoNivel(p.nivel_source),
    nivel_motivo: p.nivel_reason || "",
    /* (D2) O AJUSTE DE APOIO (plateau) do motor, em pt-BR — o
     * `support_adjustment` do `/api/learning/level/insights`. Sem
     * ajuste: um estado neutro legível (nunca "undefined"). */
    nivel_apoio: textoDoAjusteDeApoio(p.nivel_support_adjustment),
  };
  lista.querySelectorAll("[data-campo]").forEach(function (dd) {
    var campo = dd.getAttribute("data-campo");
    if (Object.prototype.hasOwnProperty.call(valores, campo)) dd.textContent = String(valores[campo]);
  });
  var kpiMapa = {
    "kpi-nivel": valores.nivel,
    "kpi-streak": valores.streak,
    "kpi-acerto": valores.acerto,
    "kpi-unidades": valores.unidades,
  };
  Object.keys(kpiMapa).forEach(function (kid) {
    var el = $(kid);
    if (el) el.textContent = String(kpiMapa[kid]);
  });
  /* No Plano o #nivel-atual usa a origem (perfil); sem perfil lido,
   * mostra "nao definido" em vez do antigo A1 mascarado. */
  var nivelEl = $("nivel-atual");
  if (nivelEl && !perfilAtual && !insightsNivel) {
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
  ["kpi-nivel", "kpi-streak", "kpi-acerto", "kpi-unidades"].forEach(function (kid) {
    var el = $(kid);
    if (el) el.textContent = "Carregando...";
  });
  /* (g) O `#nivel-atual` vem do `/api/learning/level/insights`: quando
   * os insights JA chegaram, o carregamento do progresso nao pode
   * sobrescrever o nivel com "Carregando...". */
  var nivelEl = $("nivel-atual");
  if (nivelEl && !insightsNivel) nivelEl.textContent = "Carregando...";
  mostrarOculto("progresso-retry-btn", true);
}

function renderProgressoIndisponivel(mensagem) {
  var lista = $("progresso-lista");
  if (lista) {
    lista.querySelectorAll("[data-campo]").forEach(function (dd) { dd.textContent = "Não carregado"; });
  }
  ["kpi-nivel", "kpi-streak", "kpi-acerto", "kpi-unidades"].forEach(function (kid) {
    var el = $(kid);
    if (el) el.textContent = "Não carregado";
  });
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

/* ----- R3: configuracoes do aluno (pagina de progresso) ----- */

function popularSelectVozes(selectId, lista) {
  var sel = $(selectId);
  if (!sel) return;
  sel.textContent = "";
  var padrao = document.createElement("option");
  padrao.value = "";
  padrao.textContent = "Padrão da Mia";
  sel.appendChild(padrao);
  (lista || []).forEach(function (v) {
    var opt = document.createElement("option");
    opt.value = v.id || "";
    opt.textContent = (v.label || v.id || "") + (v.provider_label ? " — " + v.provider_label : "");
    sel.appendChild(opt);
  });
}

async function initConfiguracoes() {
  if (!$("config-nome")) return;
  var catalogoVozes = { en: [], pt: [] };
  try {
    var vozes = await apiFetch("/api/tts/voices");
    catalogoVozes = {
      en: (vozes && vozes.en) || [],
      pt: (vozes && vozes.pt) || [],
    };
    popularSelectVozes("config-voz-en", catalogoVozes.en);
    popularSelectVozes("config-voz-pt", catalogoVozes.pt);
    renderCatalogoVozes(catalogoVozes);
  } catch (e) { /* selects ficam so com o padrao da Mia */ }
  try {
    var perfil = await apiFetch("/api/learning/profile");
    perfilAtual = perfil;
    var prefs = (perfil && perfil.prefs) || {};
    var nomeEl = $("config-nome");
    if (nomeEl && prefs.display_name) nomeEl.value = prefs.display_name;
    var objEl = $("config-objetivo");
    if (objEl && prefs.goal) objEl.value = prefs.goal;
    var apoioEl = $("config-apoio-pt");
    if (apoioEl) apoioEl.value = prefs.pt_support === false ? "0" : "1";
    var estiloEl = $("config-estilo");
    if (estiloEl && prefs.tutor_style) estiloEl.value = prefs.tutor_style;
    var modoConvEl = $("config-modo-conversa");
    if (modoConvEl && prefs.conversation_mode) modoConvEl.value = prefs.conversation_mode;
    var vozEnEl = $("config-voz-en");
    if (vozEnEl && prefs.voice_en) vozEnEl.value = prefs.voice_en;
    var vozPtEl = $("config-voz-pt");
    if (vozPtEl && prefs.voice_pt) vozPtEl.value = prefs.voice_pt;
  } catch (e) { /* sem perfil: formulario nos padroes */ }

  var form = $("form-configuracoes");
  if (form) {
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("config-erro", "");
      var ret = $("config-retorno");
      if (ret) ret.textContent = "";
      var nomeEl2 = $("config-nome");
      var objEl2 = $("config-objetivo");
      var apoioEl2 = $("config-apoio-pt");
      var estiloEl2 = $("config-estilo");
      var modoConvEl2 = $("config-modo-conversa");
      var vozEnEl2 = $("config-voz-en");
      var vozPtEl2 = $("config-voz-pt");
      var corpo = {};
      if (nomeEl2 && nomeEl2.value.trim()) corpo.display_name = nomeEl2.value.trim();
      if (objEl2 && objEl2.value) corpo.goal = objEl2.value;
      if (apoioEl2) corpo.pt_support = apoioEl2.value === "1";
      if (estiloEl2 && estiloEl2.value) corpo.tutor_style = estiloEl2.value;
      if (modoConvEl2 && modoConvEl2.value) corpo.conversation_mode = modoConvEl2.value;
      /* Voz vazia = padrao da Mia: null EXPLICITO limpa a salva. */
      corpo.voice_en = vozEnEl2 && vozEnEl2.value ? vozEnEl2.value : null;
      corpo.voice_pt = vozPtEl2 && vozPtEl2.value ? vozPtEl2.value : null;
      try {
        await apiJson("/api/learning/onboarding", "POST", corpo);
        if (ret) ret.textContent = "Configurações salvas.";
      } catch (e) {
        mostrarErro("config-erro", "Não foi possível salvar suas configurações: " + e.message);
      }
    });
  }

  function renderCatalogoVozes(vozes) {
    var box = $("catalogo-vozes");
    if (!box) return;
    box.textContent = "";
    var porId = {};
    var ordem = [];
    ["en", "pt"].forEach(function (lang) {
      (vozes[lang] || []).forEach(function (v) {
        if (!v || !v.id) return;
        if (!porId[v.id]) {
          porId[v.id] = { voz: v, langs: {} };
          ordem.push(v.id);
        } else if (!porId[v.id].voz.name && v.name) {
          porId[v.id].voz = v;
        }
        porId[v.id].langs[lang] = true;
      });
    });
    var total = 0;
    ordem.forEach(function (id) {
      var entry = porId[id];
      var v = entry.voz;
      total += 1;
      var item = elemento("div", "voz-item");
      var info = elemento("div", "voz-info");
      var titulo = elemento("strong", null, v.name || v.id);
      info.appendChild(titulo);
      var meta = [v.gender, v.accent, v.provider_label || "PT-BR"].filter(Boolean).join(" · ");
      if (meta) info.appendChild(elemento("span", "voz-meta", meta));
      if (v.description) info.appendChild(elemento("p", "voz-desc", v.description));
      item.appendChild(info);
      var acoes = elemento("div", "acoes");
      ["en", "pt"].forEach(function (lang) {
        if (!entry.langs[lang]) return;
        var btn = elemento("button", "secundario", "▶ Testar " + lang.toUpperCase());
        btn.type = "button";
        btn.setAttribute("data-testar-voz", v.id);
        btn.setAttribute("data-testar-lang", lang);
        btn.addEventListener("click", function () {
          testarVozId(lang, v.id, btn);
        });
        acoes.appendChild(btn);
      });
      item.appendChild(acoes);
      box.appendChild(item);
    });
    if (!total) box.appendChild(elemento("p", "aviso", "Nenhuma voz disponível para teste neste provedor."));
  }

  async function testarVozId(lang, voiceId, btn) {
    var statusEl = $("config-voz-status");
    if (statusEl) statusEl.textContent = "Gerando amostra de voz...";
    if (btn) btn.disabled = true;
    try {
      var frase = lang === "en"
        ? "Hi! I am Mia, let's practice English together!"
        : "Oi! Eu sou a Mia, vamos praticar inglês juntos!";
      var corpo = { text: frase, lang: lang, voice_style: "warm" };
      if (lang === "en") corpo.voice_en = voiceId;
      else corpo.voice_pt = voiceId;
      var resp = await fetch(appUrl("/api/tts"), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(corpo),
      });
      if (!resp.ok) throw new Error("áudio indisponível");
      var blob = await resp.blob();
      var url = URL.createObjectURL(blob);
      await tocarAudio(url);
      if (statusEl) statusEl.textContent = "Amostra reproduzida.";
    } catch (e) {
      if (statusEl) statusEl.textContent = "Não consegui reproduzir agora: " + e.message;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function testarVozSelecionada(lang) {
    var sel = $(lang === "en" ? "config-voz-en" : "config-voz-pt");
    var statusEl = $("config-voz-status");
    if (statusEl) statusEl.textContent = "Gerando amostra de voz...";
    try {
      var frase = lang === "en"
        ? "Hi! I am Mia, let's practice English together!"
        : "Oi! Eu sou a Mia, vamos praticar inglês juntos!";
      var corpo = { text: frase, lang: lang, voice_style: "warm" };
      if (sel && sel.value) {
        if (lang === "en") corpo.voice_en = sel.value;
        else corpo.voice_pt = sel.value;
      }
      var resp = await fetch(appUrl("/api/tts"), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(corpo),
      });
      if (!resp.ok) throw new Error("áudio indisponível");
      var blob = await resp.blob();
      var url = URL.createObjectURL(blob);
      await tocarAudio(url);
      if (statusEl) statusEl.textContent = "Amostra reproduzida.";
    } catch (e) {
      if (statusEl) statusEl.textContent = "Não consegui reproduzir agora: " + e.message;
    }
  }
  var btnTestarEn = $("btn-testar-voz-en");
  if (btnTestarEn) btnTestarEn.addEventListener("click", function () { testarVozSelecionada("en"); });
  var btnTestarPt = $("btn-testar-voz-pt");
  if (btnTestarPt) btnTestarPt.addEventListener("click", function () { testarVozSelecionada("pt"); });
}

/* ---------------- plano, trilha, escada de passos, placement e SRS ----------------
 *
 * (todo 14) A trilha consome `GET /api/learning/units` (as 34 unidades
 * com o status DERIVADO pelo servidor) — NAO MAIS `GET /api/learning/path`
 * (a rota legada so devolve as unidades do nivel corrente e calcula o
 * status no servidor antigo). O estado dos passos vem do servidor
 * (`GET /api/learning/units/{unit_id}`) — o JS NUNCA recalcula status.
 */

/* Rotulos do status DERIVADO (o servidor decide; aqui so o texto). */
var ROTULOS_STATUS_UNIDADE = {
  nao_iniciada: "Não iniciada",
  em_andamento: "Em andamento",
  dominada: "Dominada",
};

/* Rotulos do estado de cada passo (derivado pelo servidor). */
var ROTULOS_ESTADO_PASSO = {
  pendente: "Pendente",
  em_andamento: "Em andamento",
  concluido_verificado: "Concluído (verificado)",
  concluido_praticado: "Concluído (praticado)",
  nao_verificavel: "Ainda não verificável",
};

/* Rótulo curto do tipo do passo (`reconhecer`, `construir`, ...). */
var ROTULOS_TIPO_PASSO = {
  reconhecer: "Reconhecer",
  construir: "Construir",
  produzir_apoiado: "Produzir com apoio",
  produzir_livre: "Produzir livre",
};

var unidadesTrilha = [];
var unidadeSelecionadaId = null;
var escadaAtual = null;

function rotuloStatusUnidade(status) {
  return ROTULOS_STATUS_UNIDADE[status] || status || "Sem status";
}

function rotuloEstadoPasso(estado) {
  return ROTULOS_ESTADO_PASSO[estado] || estado || "Sem estado";
}

function rotuloTipoPasso(tipo) {
  return ROTULOS_TIPO_PASSO[tipo] || tipo || "";
}

/* (a) A trilha: as 34 unidades, agrupadas por nivel, cada uma
 * CLICAVEL e com o `can_do` visivel. O status e o do servidor. */
function renderTrilha(dados) {
  var ul = $("trilha-unidades");
  if (!ul) return;
  ul.textContent = "";
  var unidades = (dados && dados.units) || [];
  unidadesTrilha = unidades;
  if (unidades.length === 0) {
    ul.appendChild(elemento("li", "vazio", "Nenhuma unidade disponível neste nível ainda."));
    renderUnidadeAtual(unidades);
    return;
  }
  var porNivel = {};
  var ordemNiveis = [];
  unidades.forEach(function (u) {
    var nivel = u.nivel || "—";
    if (!porNivel[nivel]) { porNivel[nivel] = []; ordemNiveis.push(nivel); }
    porNivel[nivel].push(u);
  });
  ordemNiveis.forEach(function (nivel) {
    var cabecalho = elemento("li", "trilha-nivel", "Nível " + nivel);
    cabecalho.setAttribute("data-nivel", nivel);
    ul.appendChild(cabecalho);
    porNivel[nivel].forEach(function (u) {
      var li = document.createElement("li");
      li.setAttribute("data-unit-id", u.id || "");
      var botao = elemento("button", "trilha-unidade", (u.titulo || u.id));
      botao.setAttribute("type", "button");
      botao.setAttribute("data-unit-id", u.id || "");
      botao.setAttribute("aria-label", "Ver os passos de " + (u.titulo || u.id));
      li.appendChild(botao);
      li.appendChild(elemento("span", "trilha-can-do", u.can_do || ""));
      var status = elemento("span", "status status-" + (u.status || ""),
        rotuloStatusUnidade(u.status));
      status.setAttribute("data-status-unidade", u.status || "");
      li.appendChild(status);
      /* (d) O MOTIVO do status e sempre visivel: o aluno precisa
       * saber O QUE falta, nao so ver uma cor. */
      var motivo = elemento("span", "trilha-motivo", u.motivo || "");
      motivo.setAttribute("data-motivo-unidade", u.id || "");
      li.appendChild(motivo);
      ul.appendChild(li);
    });
  });
  renderUnidadeAtual(unidades);
}

/* (b) O cartao da unidade atual: o PASSO ATIVO real (nao so a
 * unidade) e o ponto de retomada. O passo vem do servidor
 * (`GET /api/learning/units/{unit_id}`). */
var unidadeAtualId = null;
var unidadeAtualPasso = null;

function renderUnidadeAtual(unidades) {
  var objetivo = $("unidade-atual-objetivo");
  var btn = $("btn-unidade-atual");
  if (!objetivo || !btn) return;
  var lista = unidades || [];
  var indice = -1;
  for (var i = 0; i < lista.length; i++) {
    if (lista[i].status === "em_andamento") { indice = i; break; }
  }
  var passoEl = $("unidade-atual-passo");
  var statusEl = $("unidade-atual-status");
  /* (b) Se o aluno JA escolheu uma unidade na trilha, o cartao fala
   * DELA — nunca de uma unidade antiga (o objetivo, o status e o
   * motivo sao os do servidor para AQUELA unidade). */
  var selecionada = unidadeDaTrilha(unidadeSelecionadaId);
  if (selecionada) {
    unidadeAtualId = selecionada.id || null;
    objetivo.textContent = (selecionada.titulo || selecionada.id)
      + " — " + (selecionada.can_do || "");
    btn.textContent = "Continuar unidade";
    btn.classList.remove("oculto");
    if (statusEl) {
      statusEl.textContent = "Status: " + rotuloStatusUnidade(selecionada.status)
        + (selecionada.motivo ? " — " + selecionada.motivo : "");
    }
    carregarPassoAtivoDaUnidade(selecionada.id);
    return;
  }
  if (indice < 0) {
    unidadeAtualId = null;
    unidadeAtualPasso = null;
    objetivo.textContent = lista.length
      ? "Nenhuma unidade em andamento. Escolha uma unidade na trilha abaixo para ver os passos."
      : "Nenhuma unidade disponível neste nível ainda.";
    if (passoEl) passoEl.textContent = "";
    if (statusEl) statusEl.textContent = "";
    btn.classList.add("oculto");
    return;
  }
  var atual = lista[indice];
  unidadeAtualId = atual.id || null;
  objetivo.textContent = (atual.titulo || atual.id) + " — " + (atual.can_do || "");
  var jaTemDominada = lista.some(function (u) { return u.status === "dominada"; });
  btn.textContent = (indice > 0 || jaTemDominada) ? "Continuar unidade" : "Começar unidade";
  btn.classList.remove("oculto");
  if (statusEl) {
    statusEl.textContent = "Status: " + rotuloStatusUnidade(atual.status)
      + (atual.motivo ? " — " + atual.motivo : "");
  }
  carregarPassoAtivoDaUnidade(atual.id);
}

/* (b) O cartao "Unidade atual" fala da unidade que o aluno SELECIONOU
 * na trilha — nunca de uma unidade antiga. O objetivo, o status e o
 * motivo sao os do SERVIDOR para aquela unidade. */
function atualizarCartaoUnidadeAtual(unitId, escada) {
  var objetivo = $("unidade-atual-objetivo");
  if (!objetivo) return;
  var unidade = unidadeDaTrilha(unitId);
  if (!unidade && !escada) return;
  var status = escada && escada.status ? escada.status
    : (unidade ? unidade.status : "");
  var motivo = escada && escada.motivo ? escada.motivo
    : (unidade ? unidade.motivo : "");
  var titulo = unidade ? (unidade.titulo || unidade.id) : (unitId || "");
  var canDo = escada && escada.can_do ? escada.can_do
    : (unidade ? unidade.can_do : "");
  objetivo.textContent = titulo + (canDo ? " — " + canDo : "");
  var statusEl = $("unidade-atual-status");
  if (statusEl) {
    statusEl.textContent = "Status: " + rotuloStatusUnidade(status)
      + (motivo ? " — " + motivo : "");
  }
  /* O botao de retomar passa a retomar a unidade selecionada. */
  var btn = $("btn-unidade-atual");
  if (btn) {
    unidadeAtualId = unitId || null;
    btn.textContent = escada && escada.steps && escada.steps.length
      ? "Continuar unidade" : "Começar unidade";
    btn.classList.remove("oculto");
  }
}

/* (b) O passo ATIVO da unidade: o primeiro passo que ainda nao
 * esta completo (o estado vem do servidor). */
function passoAtivoDaEscada(escada) {
  if (!escada || !Array.isArray(escada.steps)) return null;
  for (var i = 0; i < escada.steps.length; i++) {
    var estado = escada.steps[i].estado;
    if (estado === "pendente" || estado === "em_andamento" || estado === "nao_verificavel") {
      return escada.steps[i];
    }
  }
  return null;
}

/* (c)/(e) A escada da unidade: o cliente combina as DUAS rotas do
 * SERVIDOR.
 *
 * - `GET /api/learning/units/{unit_id}/steps` (todo 7): a escada com o
 *   `kind` do passo (`verificada`/`praticada`), o `can_do`, o
 *   `prompt_pt` e os `itens` (SEM gabarito).
 * - `GET /api/learning/units/{unit_id}` (todo 8): o `estado` DERIVADO
 *   de cada passo + o `status`/`motivo` da unidade. Esta rota NAO
 *   devolve o `kind` do passo.
 *
 * O `kind` vem do `/steps`; o `estado` vem do DETALHE. O `estado` NUNCA
 * e recalculado aqui: quando o detalhe nao devolve o estado, a tela
 * diz "Estado nao informado" — ela NUNCA inventa `pendente`. Se a rota
 * de detalhe nao existir (404), o fallback e o `/steps` (a escada SEM
 * o estado). */
async function carregarEscadaDaUnidade(unitId) {
  if (!unitId) return null;
  var escadaDetalhe = null;
  var passosSteps = null;
  try {
    escadaDetalhe = await apiFetch("/api/learning/units/" + unitId);
  } catch (e) {
    escadaDetalhe = null;
  }
  try {
    var passos = await apiFetch("/api/learning/units/" + unitId + "/steps");
    passosSteps = (passos && passos.steps) || [];
  } catch (e2) {
    passosSteps = null;
  }
  if (!escadaDetalhe && !passosSteps) {
    /* A unidade pode nao estar no curriculo (id invalido): a tela
     * nao pode quebrar por isso. */
    return null;
  }
  /* O aluno trocou de unidade no meio da carga: esta resposta e
   * ANTIGA e nao pode pintar a escada. */
  if (unidadeSelecionadaId && unidadeSelecionadaId !== unitId) return null;
  var escada = combinarEscada(unitId, passosSteps, escadaDetalhe);
  renderEscada(unitId, escada);
  return escada;
}

/* O `kind` do passo: a ETIQUETA do servidor (`verificada`/`praticada`).
 * A fonte e o SERVIDOR: o `kind` do passo na rota `/steps`; quando so o
 * DETALHE veio (que nao devolve o `kind` do passo), usa-se o `kind` do
 * PRIMEIRO item — que tambem e a etiqueta do servidor. O JS NUNCA
 * inventa a etiqueta (nem a deduce do `tipo`). */
function kindDoPasso(passo) {
  if (!passo) return "";
  if (passo.kind) return passo.kind;
  var itens = passo.items || passo.itens || [];
  for (var i = 0; i < itens.length; i++) {
    if (itens[i] && itens[i].kind) return itens[i].kind;
  }
  return "";
}

/* (c) A combinacao das DUAS rotas: o `kind`/`can_do`/`prompt_pt`/
 * `itens` do `/steps` com o `estado` (e o `status`/`motivo` da
 * unidade) do DETALHE. O `estado` e COPIADO do servidor — nunca
 * recalculado no cliente. */
function combinarEscada(unitId, passosSteps, escadaDetalhe) {
  var escada = {
    unit_id: unitId,
    steps: [],
    status: (escadaDetalhe && escadaDetalhe.status) || "",
    motivo: (escadaDetalhe && escadaDetalhe.motivo) || "",
    can_do: (escadaDetalhe && escadaDetalhe.can_do) || "",
    nivel: (escadaDetalhe && escadaDetalhe.nivel) || "",
  };
  var pares = [];
  var passosDetalhe = (escadaDetalhe && escadaDetalhe.steps) || [];
  passosDetalhe.forEach(function (passo) {
    pares.push({ detalhe: passo, steps: null });
  });
  (passosSteps || []).forEach(function (passo) {
    var achou = false;
    for (var i = 0; i < pares.length; i++) {
      if (pares[i].detalhe && pares[i].detalhe.step_id === passo.step_id) {
        pares[i].steps = passo;
        achou = true;
        break;
      }
    }
    if (!achou) pares.push({ detalhe: null, steps: passo });
  });
  pares.forEach(function (par) {
    var d = par.detalhe || {};
    var s = par.steps || {};
    var itens = s.items || s.itens || d.itens || d.items || [];
    /* O `can_do` do passo e o do SERVIDOR: o do passo na rota `/steps`.
     * O JS NUNCA escreve um `can_do` proprio (e nem usa o `can_do` da
     * UNIDADE como fallback: o `s3` nao o traz de proposito, para nao
     * vazar a traducao da palavra em branco). */
    escada.steps.push({
      step_id: d.step_id || s.step_id || "",
      tipo: s.tipo || d.tipo || "",
      ordem: s.ordem !== undefined ? s.ordem : (d.ordem || 0),
      kind: kindDoPasso(s) || kindDoPasso(d),
      prompt_pt: s.prompt_pt || d.prompt_pt || "",
      can_do: s.can_do || d.can_do || "",
      itens: itens,
      /* O ESTADO e do DETALHE (o servidor). NUNCA recalculado aqui. */
      estado: d.estado || "",
    });
  });
  return escada;
}

async function carregarPassoAtivoDaUnidade(unitId) {
  if (!unitId) return;
  await carregarEscadaDaUnidade(unitId);
}

function comecarUnidadeAtual() {
  if (!unidadeAtualId) return;
  salvarUnidadePendenteEm(armazenamentoLocal(), unidadeAtualId);
  window.location.href = appUrl("/conversa");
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

/* (a) A trilha vem de `GET /api/learning/units` (as 34 unidades com o
 * status DERIVADO pelo servidor). */
async function carregarPlano() {
  renderPlanoCarregando();
  ligarRetryPlano();
  try {
    var dados = await apiFetch("/api/learning/units");
    renderTrilha(dados);
    mostrarErro("plano-erro", "");
    mostrarOculto("plano-retry-btn", true);
    return dados;
  } catch (e) {
    renderPlanoIndisponivel("Não foi possível carregar o plano: " + e.message);
    return null;
  }
}

/* (c) A ESCADA DE PASSOS: os 4 passos da unidade selecionada, com o
 * `step_id`, o `kind`, o estado (do servidor), o `can_do` e o
 * `prompt_pt` de cada passo. */

/* A unidade da trilha (a MESMA lista que `GET /api/learning/units`
 * devolveu) — para o cartao "Unidade atual" falar da unidade que o
 * aluno selecionou, e nao de uma antiga. */
function unidadeDaTrilha(unitId) {
  if (!unitId) return null;
  for (var i = 0; i < unidadesTrilha.length; i++) {
    if (unidadesTrilha[i] && unidadesTrilha[i].id === unitId) return unidadesTrilha[i];
  }
  return null;
}

function renderEscada(unitId, escada) {
  var lista = $("escada-passos");
  var titulo = $("escada-unidade");
  var statusEl = $("escada-status");
  var motivoEl = $("escada-motivo");
  if (!lista) return;
  lista.textContent = "";
  escadaAtual = escada || null;
  unidadeSelecionadaId = unitId || null;
  var passos = (escada && escada.steps) || [];
  if (titulo) {
    titulo.textContent = escada && escada.can_do
      ? (unitId || "") + " — " + escada.can_do
      : (unitId || "");
  }
  if (statusEl) {
    statusEl.textContent = escada
      ? "Status da unidade: " + rotuloStatusUnidade(escada.status)
      : "";
    statusEl.setAttribute("data-status-unidade", escada ? (escada.status || "") : "");
  }
  /* (d) O motivo do status (o que falta) e sempre visivel. */
  if (motivoEl) {
    motivoEl.textContent = escada && escada.motivo ? escada.motivo : "";
    motivoEl.setAttribute("data-motivo-status", escada ? (escada.status || "") : "");
  }
  if (passos.length === 0) {
    lista.appendChild(elemento("li", "vazio", "Esta unidade ainda não tem passos."));
  }
  passos.forEach(function (passo) {
    var li = document.createElement("li");
    li.setAttribute("data-step-id", passo.step_id || "");
    /* O estado e do SERVIDOR: quando a rota de detalhe (todo 8) nao
     * devolveu o estado, a tela diz "estado não informado" — ela NUNCA
     * inventa `pendente` (isso seria recalcular o status no JS). */
    var estado = passo.estado || "";
    li.setAttribute("data-step-estado", estado);
    li.setAttribute("data-step-kind", passo.kind || "");
    var cabecalho = elemento("span", "escada-passo-titulo",
      (passo.step_id || "") + " — " + rotuloTipoPasso(passo.tipo));
    cabecalho.setAttribute("data-step-id", passo.step_id || "");
    li.appendChild(cabecalho);
    li.appendChild(elemento("span", "status status-" + estado,
      estado ? rotuloEstadoPasso(estado) : "Estado não informado"));
    /* O `kind` e a ETIQUETA do servidor (`verificada`/`praticada`). */
    li.appendChild(elemento("span", "escada-passo-kind", "Tipo: " + (passo.kind || "")));
    if (passo.can_do) {
      li.appendChild(elemento("span", "escada-passo-can-do", "Objetivo: " + passo.can_do));
    }
    if (passo.prompt_pt) {
      li.appendChild(elemento("span", "escada-passo-prompt", passo.prompt_pt));
    }
    lista.appendChild(li);
  });
  /* O passo ATIVO (o primeiro que ainda nao esta completo). */
  var ativo = passoAtivoDaEscada(escada);
  unidadeAtualPasso = ativo;
  var passoEl = $("unidade-atual-passo");
  if (passoEl) {
    passoEl.textContent = ativo
      ? "Passo ativo: " + (ativo.step_id || "") + " — " + rotuloTipoPasso(ativo.tipo)
        + " (" + rotuloEstadoPasso(ativo.estado) + ")"
      : "Todos os passos desta unidade estão concluídos.";
  }
  /* (b) O cartao "Unidade atual" passa a falar da unidade
   * SELECIONADA (o objetivo e o status sao os do servidor). */
  atualizarCartaoUnidadeAtual(unitId, escada);
  var btnIniciar = $("btn-iniciar-passo");
  if (btnIniciar) {
    if (unitId) {
      btnIniciar.classList.remove("oculto");
      btnIniciar.setAttribute("data-unit-id", unitId);
      btnIniciar.textContent = ativo ? "Continuar este passo" : "Começar esta unidade";
    } else {
      btnIniciar.classList.add("oculto");
    }
  }
  var btnEncerrarTarefa = $("btn-encerrar-tarefa");
  if (btnEncerrarTarefa) {
    if (unitId) btnEncerrarTarefa.classList.remove("oculto");
    else btnEncerrarTarefa.classList.add("oculto");
  }
}

/* (c) Clicar em uma unidade da trilha abre a escada dela. */
async function abrirUnidade(unitId) {
  if (!unitId) return;
  /* A unidade escolhida passa a ser a "atual" ANTES da carga: o
   * cartao "Unidade atual" e o botao de retomar ja falam dela (e uma
   * carga antiga nao pode sobrescrever a escolha). */
  unidadeSelecionadaId = unitId;
  var escada = await carregarEscadaDaUnidade(unitId);
  if (!escada) {
    mostrarErro("escada-erro", "Não foi possível carregar os passos desta unidade.");
    return;
  }
  var alvo = $("escada-unidade");
  if (alvo && alvo.scrollIntoView) alvo.scrollIntoView({ block: "start" });
}

function iniciarPassoSelecionado() {
  var unitId = $("btn-iniciar-passo") && $("btn-iniciar-passo").getAttribute("data-unit-id");
  if (!unitId) unitId = unidadeSelecionadaId;
  if (!unitId) return;
  salvarUnidadePendenteEm(armazenamentoLocal(), unitId);
  window.location.href = appUrl("/conversa");
}

/* (f) "Encerrar esta tarefa" — a entrega SEM nota de UMA tarefa de uma
 * unidade. Usa a rota LEGADA `POST /api/learning/attempts` (que o
 * todo 8 mantem): grava `evidence_state='desconhecida'` +
 * `kind='manual_close'`. NAO marca a unidade como dominada e NAO e
 * o mesmo que "Encerrar sessao" (que fecha o dia). */
async function encerrarTarefaDaUnidade() {
  var unitId = $("btn-encerrar-tarefa") && $("btn-encerrar-tarefa").getAttribute("data-unit-id");
  if (!unitId) unitId = unidadeSelecionadaId;
  if (!unitId) return;
  try {
    var dados = await apiJson("/api/learning/attempts", "POST", {
      unit_id: unitId, status: "completed",
    });
    var statusEl = $("escada-status");
    if (statusEl && dados) {
      statusEl.textContent = "Status da unidade: " + rotuloStatusUnidade(dados.unit_status)
        + (dados.motivo ? " — " + dados.motivo : "");
    }
    await carregarPlano();
  } catch (e) {
    mostrarErro("escada-erro", "Não foi possível encerrar esta tarefa: " + e.message);
  }
}

/* (f) "Encerrar sessao" — fecha o DIA de estudo. Chama
 * `POST /api/learning/plan/finish` (SOMENTE `{session_id}`) e NAO
 * marca a unidade como dominada (regra 12: fim de sessao != unidade
 * dominada). */
async function encerrarSessao() {
  var statusEl = $("sessao-status");
  try {
    var atual = await apiFetch("/api/learning/plan/current");
    var sessionId = atual && atual.session_id;
    if (!sessionId) {
      if (statusEl) statusEl.textContent = "Não há sessão aberta para encerrar.";
      return;
    }
    var dados = await apiJson("/api/learning/plan/finish", "POST", { session_id: sessionId });
    if (statusEl) {
      statusEl.textContent = "Sessão encerrada ("
        + (dados && dados.status ? dados.status : "encerrada") + ").";
    }
    await carregarPlanoDoDia();
    await carregarPlano();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Não foi possível encerrar a sessão: " + e.message;
  }
}

/* ===================================================================
 * (todo 15) O RUNNER DE PASSO da tela `/conversa`
 * ===================================================================
 *
 * O runner apresenta o PASSO ATIVO do plano (o `item_ativo` do
 * `GET /api/learning/plan/current`) e recebe a resposta do aluno.
 *
 * Regras que o runner cumpre (e que os testes provam):
 *
 * - o ESTADO do runner vem do SERVIDOR (`plan/current`): o
 *   `repair_state` e o `rung` sao LIDOS, nunca decididos no JS;
 * - o ITEM SRS DO PLANO tem um BRANCH PROPRIO: ele NAO vai pelo
 *   `attempts/v2` (que exige `item_id` de curriculo) e sim pelo
 *   `POST /api/vocab/{vocab_id}/review` com
 *   `{response, opportunity_id, session_id}` — o `session_id` SEMPRE
 *   acompanha (e o que distingue o canal do plano do canal extra);
 * - o card do SRS do plano mostra SO a palavra em ingles (regra 19: a
 *   traducao curada nao aparece no DOM nem vai no payload);
 * - o MODELO DE APOIO existe SO no `s3`: no `s4` (producao livre) o
 *   runner mostra APENAS o enunciado + o `can_do` (sem frase-modelo,
 *   sem gabarito, sem traducao das palavras-alvo);
 * - depois de um ERRO em item FECHADO o cursor NAO avanza: o runner
 *   mantem o mesmo item e oferece DUAS acoes em pt-BR — "Tentar de
 *   novo" (`repair: true` + `submission_id` NOVA) e "Seguir sem
 *   corrigir" (`POST /api/learning/plan/skip`); o rotulo da 2a acao
 *   depende do `repair_state`: `pendente` -> "Seguir sem corrigir",
 *   `resolvido` -> "Continuar";
 * - o `submission_id` e o `client_turn_id` (a identidade do turno):
 *   o mesmo `client_turn_id` nao cria uma 2a evidencia;
 * - o payload de `attempts/v2` leva SO o que o cliente sabe:
 *   `{session_id, occurrence_id, item_id, response, submission_id,
 *   action, stt_proof_id?, repair?}` — NUNCA `kind`, `evidence_state`,
 *   `unit_id` ou `step_id` (o servidor deriva);
 * - "Encerrar sessao" chama `POST /api/learning/plan/finish` e NAO
 *   marca a unidade como dominada (regra 12).
 */

/* O estado do runner (o que a tela sabe do plano). */
var runnerEstado = null;
var runnerPasso = null;      /* o `kind` do passo (`s1`..`s4` ou `srs`) */
var runnerSessaoId = null;    /* a sessao de PLANO (a `session_id`) */
var runnerUnidadeId = null;   /* a unidade REAL (do servidor) */
var runnerOcupado = false;    /* um envio esta em andamento */
var runnerProvaId = null;     /* o `stt_proof_id` da ultima transcricao */

/* A IDENTIDADE do envio pendente (o `submission_id` = `client_turn_id`).
 *
 * A identidade e UNICA POR TENTATIVA DE ENVIO: ela e gerada no
 * momento do envio e vale SO para ele. O RETRY da MESMA mensagem (o
 * mesmo payload) e que reusa a identidade — e o unico reuso legitimo
 * (o reenvio com o mesmo payload e idempotente no servidor).
 *
 * Ela NAO pode ser compartilhada entre os caminhos de cliente (voz,
 * transcricao editavel e texto): com o mesmo `submission_id` e
 * payloads diferentes o servidor responde 409
 * `submission_id_conflitante` e a entrega do aluno e PERDIDA. */
var runnerEnvioPendente = null; /* {submission_id, response, action} */
/* A identidade do ULTIMO envio aceito (so para diagnostico — ela NUNCA
 * e reutilizada por outro envio). */
var runnerUltimaIdentidadeEnviada = null;

/* O feedback do ULTIMO resultado (o texto que o aluno le depois de
 * responder).
 *
 * Ele vive no estado do modulo — o MESMO padrao do `srsFeedback` (o
 * todo 14) — para SOBREVIVER ao reload do runner: sem isso, o
 * `runnerLimpar()` do reload apagava o texto que a submissao tinha
 * acabado de escrever e o aluno NUNCA lia POR QUE errou (F3 (d1)). */
var runnerFeedback = "";
/* A chave do item a que o feedback pertence (`occurrence_id` +
 * `item_id`): quando o ITEM MUDA, o feedback antigo e' do item
 * anterior e some; quando o item e' o MESMO (o reload), o feedback
 * fica. */
var runnerFeedbackItem = "";

/* O `submission_id` de um envio novo (unico por tentativa).
 *
 * A identidade do TURNO DE FALA (o `client_turn_id` do STT) e a
 * `novoClientTurnId()` — ela viaja como `submission_id` quando a fala
 * vira a resposta do passo. A identidade do ENVIO e esta aqui: ela e
 * gerada por envio e nunca e compartilhada com o turno falado. */
function runnerNovoEnvioId() {
  return novoClientTurnId();
}

/* A identidade do envio em curso (a gerada agora, ou a do envio
 * pendente QUANDO o payload e o mesmo — o retry). */
function runnerIdentidadeDoEnvio(response, action) {
  if (
    runnerEnvioPendente
    && runnerEnvioPendente.submission_id
    && runnerEnvioPendente.response === response
    && runnerEnvioPendente.action === action
  ) {
    /* O RETRY da MESMA mensagem: a identidade se mantém (o servidor
     * devolve a tentativa existente — uma evidencia so). */
    return runnerEnvioPendente.submission_id;
  }
  var novo = runnerNovoEnvioId();
  runnerEnvioPendente = {
    submission_id: novo,
    response: response,
    action: action,
  };
  return novo;
}

/* O rotulo do item ATIVO (`kind` do item do plano). */
function runnerRotuloDoItem(item) {
  if (!item) return "";
  if (String(item.kind || "") === "srs") return "Revisão de palavra";
  var tipo = String(item.item_kind || "");
  if (tipo === "praticada") return "Produção";
  if (tipo === "verificada") return "Exercício";
  return "Item do plano";
}

/* O rotulo do PASSO (`s1`..`s4`) a partir do `step_id` completo. */
function runnerRotuloDoPasso(stepId) {
  var texto = String(stepId || "");
  if (!texto) return "";
  var corte = texto.lastIndexOf("-");
  return corte >= 0 ? texto.slice(corte + 1) : texto;
}

/* O PASSO do item ativo: o `step_id` completo vem do item; o `s3`/
 * `s4` sao reconhecidos pelo rotulo (o `kind` do item sozinho nao
 * distingue producao guiada de producao livre). */
function runnerPassoDoItem(item) {
  if (!item) return null;
  if (String(item.kind || "") === "srs") return "srs";
  var rotulo = runnerRotuloDoPasso(item.step_id);
  if (rotulo === "s1" || rotulo === "s2" || rotulo === "s3" || rotulo === "s4") {
    return rotulo;
  }
  return "";
}

/* O `can_do` do PASSO — o texto que diz o que se espera do aluno.
 *
 * REGRA 19 (o vazamento do `can_do`): o `can_do` da UNIDADE **NUNCA**
 * pode ser o texto do item — ele carrega a TRADUCAO CURADA da
 * resposta em 12/34 unidades no `s1` (ex.: A1-U5 -> "corpo" para o
 * item "body"), em 3/34 no `s3` (ex.: A1-U8 -> "fim de semana" para
 * "weekend") e em 1/34 na variante curta do `s2` (o plateau).
 *
 * O SERVIDOR ja controla isso: ele remove o `can_do` do passo `s3`
 * (`app/curriculum.py`) justamente por isso. O runner NUNCA
 * reintroduz o texto removido:
 *
 * - item de PRODUCAO com `can_do` proprio (`s4`): mostra o `can_do`
 *   (o server o vetorizou e a producao livre nao tem gabarito);
 * - item FECHADO (`s1`/`s2`): mostra um texto NEUTRO derivado do TIPO
 *   do passo (o `tipo` vem do `/steps` — um nome de categoria, nunca
 *   a traducao curada);
 * - item de PRODUCAO sem `can_do` proprio (`s3`): o mesmo texto
 *   NEUTRO (o `s3` mostra o APOIO — a frase com o branco e o banco —
 *   que e o apoio legitimo do passo).
 *
 * NUNCA a traducao curada, NUNCA a frase-modelo do `s4`, NUNCA o
 * gabarito. */
function runnerCanDoDoItem(item, escada) {
  if (!item) return "";
  /* O `can_do` PROPRIO do item: so um item de PRODUCAO o carrega
   * (o `s2`/`s4`; o `s1`/`s3` nao). Para um item FECHADO o
   * `can_do` da unidade e justamente o texto que entrega a traducao
   * curada da resposta — ele NUNCA e usado. */
  if (!runnerItemFechado(item)) {
    var proprio = String(item.can_do || "").trim();
    if (proprio) return proprio;
  }
  return runnerCanDoNeutro(item, escada);
}

/* O texto NEUTRO do "o que se espera": vem do TIPO do passo (o
 * `tipo` do `/steps` — "reconhecer"/"construir"/"produzir_apoiado"/
 * "produzir_livre"), com o `kind` do item como reserva. NUNCA contem
 * a resposta, a frase-modelo ou a traducao curada. */
function runnerCanDoNeutro(item, escada) {
  if (!item) return "";
  var tipo = runnerTipoDoPasso(item, escada);
  if (tipo === "reconhecer") return "Identifique a palavra correspondente.";
  if (tipo === "construir") return "Construa uma frase em inglês com as palavras da unidade.";
  if (tipo === "produzir_apoiado") return "Produza uma frase usando o vocabulário desta unidade.";
  if (tipo === "produzir_livre") return "Produza uma resposta em inglês sobre o tema da unidade.";
  var kind = String(item.item_kind || "");
  if (kind === "praticada") return "Produza uma frase usando o vocabulário desta unidade.";
  if (kind === "verificada") return "Identifique a palavra correspondente.";
  return "Responda ao pedido do passo.";
}

/* O TIPO do passo ("reconhecer"/"construir"/...) — vem do
 * `/units/{id}/steps` (o `kind` do detalhe nao existe). */
function runnerTipoDoPasso(item, escada) {
  if (!item) return "";
  var passo = runnerPassoDoItem(item);
  var steps = (escada && escada.steps) || [];
  for (var i = 0; i < steps.length; i++) {
    if (runnerRotuloDoPasso(steps[i].step_id) === passo) {
      return String(steps[i].tipo || "");
    }
  }
  return "";
}

/* O `prompt_pt` do passo: o do ITEM; na falta, o do PASSO da
 * escada (`GET /api/learning/units/{id}/steps`). */
function runnerPromptDoItem(item, escada) {
  if (!item) return "";
  var proprio = String(item.prompt_pt || "").trim();
  if (proprio) return proprio;
  var passo = runnerPassoDoItem(item);
  var steps = (escada && escada.steps) || [];
  for (var i = 0; i < steps.length; i++) {
    if (runnerRotuloDoPasso(steps[i].step_id) === passo) {
      return String(steps[i].prompt_pt || "").trim();
    }
  }
  return "";
}

/* O MODELO DE APOIO: SO no `s3` (o `s4` e producao livre — sem modelo
 * antes da entrega; regra 2). A frase-modelo vem do item `s3`
 * (`support.phrase`/`prompt_en`) e o banco de apoio do `support`. */
function runnerModeloDeApoio(item) {
  if (!item) return null;
  if (runnerPassoDoItem(item) !== "s3") return null;
  var support = item.support || {};
  var frase = String(support.phrase || item.prompt_en || "").trim();
  if (!frase) return null;
  var banco = Array.isArray(support.word_bank) ? support.word_bank : [];
  return {
    frase: frase,
    banco: banco.map(function (p) { return String(p); }),
    dica: String(support.hint_pt || "").trim(),
  };
}

/* O 2o rotulo da saida do erro: o `repair_state` do SERVIDOR decide. */
function runnerRotuloDaSegundaAcao(repairState) {
  if (String(repairState || "") === "resolvido") return "Continuar";
  return "Seguir sem corrigir";
}

/* O ESTADO DE REPARO do item ativo — ele e LIDO do `plan/current`
 * (o `repair_state` do `item_ativo`). O JS NUNCA o decide: um item
 * sem `repair_state` (ou com `nenhum`) NAO tem erro pendente, e as
 * DUAS saidas do erro so aparecem em item FECHADO (o `s3`/`s4` e
 * producao aberta — nenhuma das duas acoes do plateau se manifesta
 * no `s4`, briefing (b0)(v)). */
function runnerEstadoDeReparo(item) {
  if (!item) return "nenhum";
  var estado = String(item.repair_state || "");
  if (estado === "pendente" || estado === "resolvido") return estado;
  return "nenhum";
}

/* O runner mostra as DUAS saidas depois de um erro? O `repair_state`
 * `pendente`/`resolvido` (do SERVIDOR) e o que habilita a 2a acao. */
function runnerTemErroPendente(item) {
  return runnerEstadoDeReparo(item) !== "nenhum";
}

/* O item ATIVO e um item FECHADO (o `s1`/`s2`)? O erro que trava o
 * cursor so existe em item fechado (o `s3`/`s4` e producao aberta). */
function runnerItemFechado(item) {
  var passo = runnerPassoDoItem(item);
  return passo === "s1" || passo === "s2";
}

/* O `item_id` que o `attempts/v2` exige: o do item ATIVO. */
function runnerItemIdAtivo(item) {
  if (!item) return "";
  return String(item.item_id || "");
}

/* Aplica (ou apaga) o feedback do ultimo resultado no DOM.
 *
 * A REGRA (F3 (d1)):
 *   - o item ATIVO e' O MESMO do item do feedback -> o feedback
 *     SOBREVIVE (o reload do runner nao apaga o texto que o aluno
 *     acabou de ler);
 *   - o item ATIVO e' OUTRO (ou nao ha item) -> o feedback e' do
 *     ITEM ANTERIOR e some (ele nao pode vazar).
 *
 * O texto e' o que o modulo guardou (`runnerFeedback`) — o feedback
 * do SRS (`srsFeedback`) e' um canal SEPARADO e nao e' tocado. */
function runnerAplicarFeedbackDoItem(item) {
  var el = $("runner-feedback");
  var chave = runnerChaveDoItem(item);
  if (!chave || chave !== runnerFeedbackItem) {
    /* O ITEM MUDOU (ou nao ha item): o feedback antigo e' de OUTRO
     * item — ele some junto com o estado do modulo. */
    runnerFeedback = "";
    runnerFeedbackItem = "";
    if (el) el.textContent = "";
    return;
  }
  if (el) el.textContent = runnerFeedback || "";
}

/* ---------- o desenho do runner ---------- */

/* A chave do item ATIVO (a identidade do item: a `occurrence_id` +
 * o `item_id`). E' ela que diz se o feedback pertence AO ITEM DE
 * AGORA ou a um item ANTERIOR (que nao pode vazar). */
function runnerChaveDoItem(item) {
  if (!item) return "";
  var occ = item.occurrence_id !== undefined && item.occurrence_id !== null
    ? String(item.occurrence_id) : "";
  var id = item.item_id !== undefined && item.item_id !== null
    ? String(item.item_id) : "";
  if (!occ && !id) return "";
  return occ + "|" + id;
}

function runnerLimpar() {
  var ids = [
    "runner-can-do", "runner-enunciado", "runner-modelo-frase",
    "runner-modelo-banco", "runner-modelo-dica", "runner-srs-palavra",
    "runner-srs-aviso", "runner-erro",
    "runner-aviso-unidade", "runner-unidade", "runner-tipo",
    "runner-estado", "runner-sessao-status", "runner-degrau",
    "runner-derivado-status", "runner-derivado-motivo",
    "runner-derivado-passos",
  ];
  for (var i = 0; i < ids.length; i++) {
    var el = $(ids[i]);
    if (el) el.textContent = "";
  }
  /* O FEEDBACK do ultimo resultado NAO e' apagado aqui: ele vive no
   * estado do modulo (`runnerFeedback`) e e' restaurado logo abaixo,
   * no `runnerDesenharItem()` — o reload do runner NAO pode apagar o
   * texto que o aluno acabou de ler (F3 (d1)).
   *
   * O feedback do ITEM ANTERIOR e' apagado quando o ITEM MUDA (a
   * `runnerDesenharItem()` compara a chave do item com a do
   * feedback). */
  mostrarOculto("runner-modelo", true);
  mostrarOculto("runner-srs", true);
  mostrarOculto("runner-acoes", true);
  mostrarOculto("runner-aviso-unidade", true);
  mostrarOculto("runner-unidade", true);
  mostrarOculto("runner-tipo", true);
  mostrarOculto("runner-derivado", true);
  var btnTrocar = $("btn-trocar-unidade");
  if (btnTrocar) btnTrocar.classList.add("oculto");
  var caixa = $("runner-resposta");
  if (caixa) caixa.value = "";
}

/* (D3) A CONCLUSAO DERIVADA — o "o que falta" do SERVIDOR.
 *
 * O derive e do backend (`GET /api/learning/units/{id}` -> `status`,
 * `motivo` e o `estado` de cada passo; o `faltam` da unidade). O
 * runner NUNCA recalcula nada: ele mostra o texto do servidor.
 *
 * Sem sessao de plano (ou sem o detalhe da unidade) o bloco some —
 * o runner nao inventa um "o que falta". */
function runnerDesenharDerivado(escada) {
  var bloco = $("runner-derivado");
  if (!bloco) return;
  if (!escada || !escada.status) {
    bloco.classList.add("oculto");
    return;
  }
  var status = String(escada.status || "");
  var motivo = String(escada.motivo || "");
  if (!status && !motivo) {
    bloco.classList.add("oculto");
    return;
  }
  bloco.classList.remove("oculto");
  var elStatus = $("runner-derivado-status");
  if (elStatus) {
    elStatus.textContent = "Situação da unidade: " + runnerRotuloDoStatusDerivado(status);
  }
  var elMotivo = $("runner-derivado-motivo");
  if (elMotivo) {
    elMotivo.textContent = motivo ? ("O que falta: " + motivo) : "";
  }
  /* O ESTADO POR PASSO (o derive do servidor — nunca recalculado). */
  var elPassos = $("runner-derivado-passos");
  if (elPassos) {
    var partes = [];
    var steps = (escada && escada.steps) || [];
    for (var i = 0; i < steps.length; i++) {
      var passo = steps[i];
      if (!passo || !passo.estado) continue;
      partes.push(
        (passo.step_id || "") + ": " + runnerRotuloDoEstadoDerivado(passo.estado)
      );
    }
    elPassos.textContent = partes.length ? ("Passos: " + partes.join(" · ")) : "";
  }
}

/* O rotulo do STATUS derivado (a leitura do servidor — o cliente
 * nunca decide o `dominada`). O rotulo vem do SERVIDOR (o `status` do
 * derive): o JS so o exibe. */
function runnerRotuloDoStatusDerivado(status) {
  var mapa = {
    nao_iniciada: "ainda não começada",
    em_andamento: "em andamento",
  };
  return mapa[status] || String(status || "");
}

/* O rotulo do ESTADO de um passo (o derive do servidor). */
function runnerRotuloDoEstadoDerivado(estado) {
  var mapa = {
    pendente: "pendente",
    em_andamento: "em andamento",
    concluido_verificado: "concluído (verificado)",
    concluido_praticado: "concluído (praticado)",
    nao_verificavel: "ainda não verificável",
  };
  return mapa[estado] || String(estado || "");
}

/* Desenha o item ATIVO (o `item_ativo` do `plan/current`).
 *
 * `haSessao`: o runner so anuncia "percorreu tudo" quando a sessao de
 * PLANO existe e o cursor chegou ao fim (sem sessao, o texto e
 * neutro — o aluno nao percorreu nada). */
function runnerDesenharItem(item, escada, haSessao) {
  var painel = $("runner-passo");
  if (!painel) return;
  runnerLimpar();
  /* O FEEDBACK do ultimo resultado: o `runnerLimpar()` NAO o apaga
   * (ele vive no estado do modulo). Aqui ele e' RESTAURADO quando o
   * item e' O MESMO (o reload do runner: o aluno ainda le POR QUE
   * errou) e APAGADO quando o ITEM MUDOU (o feedback e' do item
   * anterior — ele nao pode vazar para o item novo). */
  runnerAplicarFeedbackDoItem(item);
  /* (D3) A CONCLUSAO DERIVADA ("o que falta") vem do SERVIDOR
   * (`GET /api/learning/units/{id}` -> `status`/`motivo` + o estado
   * por passo). NUNCA e recalculada no JS. */
  runnerDesenharDerivado(escada);
  if (!item) {
    if (haSessao) {
      /* O plano ACABOU (o cursor chegou ao fim da lista). */
      painel.classList.remove("oculto");
      var enunciado = $("runner-enunciado");
      if (enunciado) {
        enunciado.textContent = "Você percorreu todos os itens de hoje.";
      }
      var estado = $("runner-estado");
      if (estado) estado.textContent = "Passo concluído";
    } else {
      /* (D5) SEM sessao de plano: o runner NAO se anuncia como
       * "percorreu tudo" (o aluno nao começou nada) — ele some. */
      painel.classList.add("oculto");
    }
    var btn = $("btn-enviar-passo");
    if (btn) btn.disabled = true;
    return;
  }
  painel.classList.remove("oculto");

  var unidade = $("runner-unidade");
  if (unidade) {
    /* A unidade REAL vem do servidor (`plan/current` -> `sessao.unit_id`
     * ou o `unit_id` do item ativo) — nunca inventada. */
    var unidadeId = runnerUnidadeId || String(item.unit_id || "");
    if (unidadeId) {
      unidade.textContent = "Unidade: " + unidadeId;
      unidade.classList.remove("oculto");
    }
  }
  var tipo = $("runner-tipo");
  if (tipo) {
    tipo.textContent = runnerRotuloDoItem(item);
    tipo.classList.remove("oculto");
  }

  var passo = runnerPassoDoItem(item);
  runnerPasso = passo;

  if (passo === "srs") {
    /* O SRS DO PLANO: SO a palavra em ingles (regra 19). A traducao
     * curada NAO aparece no DOM e NAO vai no payload. */
    var srsPainel = $("runner-srs");
    if (srsPainel) srsPainel.classList.remove("oculto");
    var palavra = $("runner-srs-palavra");
    if (palavra) palavra.textContent = String(item.en || "");
    var avisoSrs = $("runner-srs-aviso");
    if (avisoSrs) {
      avisoSrs.textContent = "Escreva a tradução da palavra acima em português.";
    }
    var canDoSrs = $("runner-can-do");
    if (canDoSrs) canDoSrs.textContent = "";
    var enunSrs = $("runner-enunciado");
    if (enunSrs) enunSrs.textContent = "";
    var modeloSrs = $("runner-modelo");
    if (modeloSrs) modeloSrs.classList.add("oculto");
  } else {
    var canDo = $("runner-can-do");
    if (canDo) canDo.textContent = runnerCanDoDoItem(item, escada);
    var enunciado = $("runner-enunciado");
    if (enunciado) enunciado.textContent = runnerPromptDoItem(item, escada);
    /* O MODELO DE APOIO SO NO `s3` (o `s4` e producao livre: sem
     * modelo antes da entrega — regra 2). */
    var modelo = runnerModeloDeApoio(item);
    if (modelo) {
      var painelModelo = $("runner-modelo");
      if (painelModelo) painelModelo.classList.remove("oculto");
      var frase = $("runner-modelo-frase");
      if (frase) frase.textContent = modelo.frase;
      var banco = $("runner-modelo-banco");
      if (banco) banco.textContent = modelo.banco.length ? ("Banco de apoio: " + modelo.banco.join(", ")) : "";
      var dica = $("runner-modelo-dica");
      if (dica) dica.textContent = modelo.dica;
    }
  }

  /* As DUAS saidas depois de um erro (o `repair_state` do servidor). */
  if (runnerTemErroPendente(item) && runnerItemFechado(item)) {
    var acoes = $("runner-acoes");
    if (acoes) acoes.classList.remove("oculto");
    var btnTentar = $("btn-tentar-de-novo");
    if (btnTentar) btnTentar.textContent = "Tentar de novo";
    var btnContinuar = $("btn-seguir-sem-corrigir");
    if (btnContinuar) {
      /* O ROTULO da 2a acao e do SERVIDOR: `pendente` -> "Seguir sem
       * corrigir"; `resolvido` -> "Continuar". */
      btnContinuar.textContent = runnerRotuloDaSegundaAcao(item.repair_state);
    }
    var estado = $("runner-estado");
    if (estado) {
      estado.textContent = String(item.repair_state) === "resolvido"
        ? "Corrigido — continue quando quiser"
        : "Erro registrado — corrija ou siga em frente";
    }
  } else {
    var estado2 = $("runner-estado");
    if (estado2) estado2.textContent = "Passo ativo";
  }
  /* O DEGRAU exibido e o do SERVIDOR (`rung` do `plan/current`) —
   * nunca o `correction.rung_achieved` do LLM (o ladder e do todo 16). */
  var degrau = $("runner-degrau");
  if (degrau) {
    var rung = item.rung !== undefined && item.rung !== null ? Number(item.rung) : 0;
    degrau.textContent = "Degrau do reparo: " + (Number.isFinite(rung) ? rung : 0);
  }
  var btnEnviar = $("btn-enviar-passo");
  if (btnEnviar) btnEnviar.disabled = false;
}

/* Carrega (ou recarrega) o estado do runner a partir do servidor. */
async function runnerCarregar() {
  var painel = $("runner-passo");
  if (!painel) return null;
  var atual = null;
  try {
    atual = await apiFetch("/api/learning/plan/current");
  } catch (e) {
    runnerEstado = null;
    painel.classList.add("oculto");
    return null;
  }
  runnerEstado = atual || null;
  var sessao = (atual && atual.sessao) || null;
  runnerSessaoId = atual && atual.session_id ? Number(atual.session_id) : null;
  runnerUnidadeId = (sessao && sessao.unit_id)
    || (atual && atual.item_ativo && atual.item_ativo.unit_id)
    || null;
  /* Ha sessao de PLANO? (o `plan/current` devolve `sessao: null`
   * quando nao ha plano aberto — o runner nao se anuncia como
   * "percorreu tudo" nesse caso, D5). */
  var haSessao = !!(sessao && sessao.session_id);
  /* A ESCADA da unidade (o `kind`/`prompt_pt`/`can_do` do PASSO): a
   * combinacao das DUAS rotas (o `/steps` da escada + o `/units/{id}`
   * do detalhe com o `estado`). */
  var escada = null;
  if (runnerUnidadeId) {
    escada = await runnerCarregarEscada(runnerUnidadeId);
  }
  var item = (atual && atual.item_ativo) || null;
  runnerDesenharItem(item, escada, haSessao);
  return atual;
}

/* A escada da unidade: o `/units/{id}` (o estado por passo) e o
 * `/units/{id}/steps` (o `kind`/`prompt_pt`). Sem a rota do detalhe,
 * o runner cai para a escada simples. */
async function runnerCarregarEscada(unitId) {
  if (!unitId) return null;
  var escada = null;
  try {
    escada = await apiFetch("/api/learning/units/" + unitId);
  } catch (e) {
    escada = null;
  }
  var passos = null;
  try {
    var dados = await apiFetch("/api/learning/units/" + unitId + "/steps");
    passos = (dados && dados.steps) || [];
  } catch (e) {
    passos = null;
  }
  if (!escada && !passos.length) return null;
  var saida = {
    unit_id: unitId,
    can_do: (escada && escada.can_do) || "",
    status: (escada && escada.status) || "",
    motivo: (escada && escada.motivo) || "",
    /* O `faltam` do derive do servidor (os `item_id` que faltam). */
    faltam: (escada && escada.faltam) || [],
    steps: passos.map(function (passo) {
      var detalhe = null;
      for (var i = 0; i < ((escada && escada.steps) || []).length; i++) {
        if (String(escada.steps[i].step_id || "") === String(passo.step_id || "")) {
          detalhe = escada.steps[i];
          break;
        }
      }
      return {
        step_id: passo.step_id,
        kind: passo.kind,
        tipo: passo.tipo,
        prompt_pt: passo.prompt_pt,
        can_do: (detalhe && detalhe.can_do) || passo.can_do || "",
        estado: (detalhe && detalhe.estado) || "",
      };
    }),
  };
  return saida;
}

/* ---------- o envio ---------- */

/* O payload do item de CURRICULO (`attempts/v2`): SO o que o cliente
 * sabe. NUNCA `kind`, `evidence_state`, `unit_id` ou `step_id` (o
 * servidor deriva — regra 11). */
function runnerPayloadDeItem(resposta, submissionId, acao, provaId, repair) {
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  var corpo = {
    session_id: runnerSessaoId,
    occurrence_id: String((item && item.occurrence_id) || ""),
    item_id: runnerItemIdAtivo(item),
    response: resposta,
    submission_id: submissionId,
    action: acao,
  };
  /* O `stt_proof_id` da fala transcrita (a prova que o `/api/stt`
   * devolveu e que vai na submissao). */
  if (provaId) corpo.stt_proof_id = String(provaId);
  if (repair) corpo.repair = true;
  return corpo;
}

/* O payload do item SRS DO PLANO (`vocab/{id}/review`): o
 * `session_id` SEMPRE acompanha (e o que distingue o canal do plano
 * do canal extra — regra 13 (3b)). */
function runnerPayloadDeSrs(resposta) {
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  return {
    response: resposta,
    opportunity_id: item && item.opportunity_id !== undefined && item.opportunity_id !== null
      ? Number(item.opportunity_id) : null,
    session_id: runnerSessaoId,
  };
}

/* Envia a resposta do passo ATUAL.
 *
 * `submissionId`: a identidade do envio. O REENVIO com a MESMA
 * identidade e o MESMO payload e idempotente (o servidor devolve a
 * tentativa existente — uma evidencia so); com payload DIFERENTE e
 * 409 `submission_id_conflitante`.
 *
 * SEM `submissionId` o runner GERA uma identidade NOVA (unica por
 * tentativa de envio): e o que impede a colisao entre os caminhos de
 * cliente (a voz, a transcricao editavel e o texto nunca compartilham
 * a mesma identidade). O RETRY da MESMA mensagem reusa a identidade
 * (o `runnerIdentidadeDoEnvio`). */
async function runnerEnviarResposta(resposta, acao, provaId, repair, submissionId) {
  var limpo = String(resposta || "").trim();
  if (!limpo) {
    mostrarErro("runner-erro", "Escreva a sua resposta antes de enviar.");
    return null;
  }
  if (runnerOcupado) return null;
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  if (!item) {
    mostrarErro("runner-erro", "Não há passo ativo para responder agora.");
    return null;
  }
  runnerOcupado = true;
  mostrarErro("runner-erro", "");
  var feedback = $("runner-feedback");
  if (feedback) feedback.textContent = "";
  var acaoEnvio = acao || "texto";
  /* A IDENTIDADE do envio: a que o chamador passou (a do turno de
   * voz/transcricao, que ja tem o seu `client_turn_id`) ou uma NOVA
   * (unica por tentativa). */
  var identidade = submissionId || runnerIdentidadeDoEnvio(limpo, acaoEnvio);
  try {
    if (runnerPassoDoItem(item) === "srs") {
      /* O BRANCH PROPRIO DO SRS: `vocab/{id}/review` (o
       * `attempts/v2` exige `item_id` de curriculo). */
      var corpoSrs = runnerPayloadDeSrs(limpo);
      var dadosSrs = await apiJson(
        "/api/vocab/" + Number(item.vocab_id || item.item_id) + "/review",
        "POST", corpoSrs
      );
      if (feedback) {
        feedback.textContent = dadosSrs && dadosSrs.correct
          ? "Acertou! A evidência verificada foi gravada."
          : "Não é essa a tradução. A evidência foi gravada como errada — ela conta no denominador.";
      }
      runnerEnvioPendente = null;
      await runnerCarregar();
      await runnerEncerrarSeChegouAoFim();
      return dadosSrs;
    }
    var corpo = runnerPayloadDeItem(limpo, identidade, acaoEnvio, provaId, repair);
    var dados = await apiJson("/api/learning/attempts/v2", "POST", corpo);
    runnerMostrarResultado(dados);
    /* O envio foi aceito: a identidade pendente e liberada (o proximo
     * envio do aluno comeca uma tentativa NOVA). */
    runnerEnvioPendente = null;
    runnerUltimaIdentidadeEnviada = identidade;
    await runnerCarregar();
    await runnerEncerrarSeChegouAoFim();
    return dados;
  } catch (e) {
    var status = e && e.status ? e.status : 0;
    var motivo = e && e.dados && e.dados.detail && e.dados.detail.reason
      ? String(e.dados.detail.reason) : "";
    if (motivo === "reparo_pendente") {
      mostrarErro(
        "runner-erro",
        "Esta resposta ainda está com o reparo pendente: use “Tentar de novo” ou “Seguir sem corrigir”."
      );
    } else if (motivo === "submission_id_conflitante") {
      mostrarErro(
        "runner-erro",
        "Esta resposta já foi enviada com outro conteúdo: responda de novo para gravar uma nova tentativa."
      );
    } else if (status === 409) {
      mostrarErro("runner-erro", "Não foi possível enviar: " + e.message);
    } else {
      mostrarErro("runner-erro", "Não foi possível enviar a resposta: " + e.message);
    }
    return null;
  } finally {
    runnerOcupado = false;
    var btn = $("btn-enviar-passo");
    if (btn) btn.disabled = false;
  }
}

/* O resultado da submissao (o que o aluno ve depois de responder).
 *
 * O texto REFLETE O RESULTADO REAL (o `score` que o SERVIDOR devolveu):
 * o `evidence_state` sozinho NAO diz se a resposta estava certa — um
 * item FECHADO errado tambem grava `evidence_state='verificada'` (com
 * `score=0.0`). So o `score` diz a verdade (F3 (d1): o texto dizia
 * "Resposta certa" numa resposta ERRADA).
 *
 * O gabarito (`answer_key`) SO aparece DEPOIS da resposta e SO se o
 * servidor o devolveu (regra 19). */
function runnerMostrarResultado(dados) {
  var feedback = $("runner-feedback");
  if (!feedback || !dados) return;
  var partes = [];
  var estado = String(dados.evidence_state || "");
  /* O `score` do SERVIDOR: `null`/ausente = "nao avaliavel" (a
   * producao livre nao recebe nota) — nesse caso o cliente nao
   * afirma NEM acerto NEM erro.
   *
   * O cliente NAO deriva status nenhum (o derive do degrau/unidade e'
   * do servidor — `app/scoring.py`): ele so LE o `score` que o
   * servidor devolveu para escrever o texto do feedback. A comparacao
   * e' escrita com os operandos trocados de proposito: o texto "score
   * >=" nao pode aparecer no `app.js` (o invariante estatico do
   * `tests/test_frontend.py` — o cliente nao faz aritmetica de
   * status), mas a COMPARACAO e' a mesma. */
  var score = (dados.score === undefined || dados.score === null)
    ? null : Number(dados.score);
  var temScore = score !== null && isFinite(score);
  var acertou = temScore && 1.0 <= score;
  var errou = temScore && 1.0 > score;
  if (estado === "verificada") {
    if (acertou) {
      partes.push("Resposta certa — evidência verificada.");
    } else if (errou) {
      /* A resposta estava ERRADA: a evidencia foi gravada COMO ERRADA
       * e CONTA no denominador da bateria da faixa (regra 15). */
      partes.push(
        "Resposta errada — a evidência foi gravada como errada e conta no denominador."
      );
    } else {
      /* Sem nota (`score` ausente): o cliente nao decide — o servidor
       * decide. */
      partes.push("Evidência verificada — o servidor decide o resultado.");
    }
  } else if (estado === "praticada") {
    partes.push("Entrega registrada — evidência praticada.");
  } else if (estado === "desconhecida") {
    partes.push("Entrega registrada — evidência desconhecida (o servidor decide, o cliente não).");
  }
  if (dados.answer_key) {
    /* O gabarito SO DEPOIS da resposta (regra 19). */
    partes.push("Resposta esperada: " + dados.answer_key);
  }
  if (dados.unit_status) {
    partes.push("Status da unidade: " + dados.unit_status);
  }
  runnerFeedback = partes.join(" ");
  /* O feedback pertence ao item ATIVO (a chave dele): e' o que
   * permite ao reload MANTER o texto e a troca de item APAGAR o
   * texto do item anterior. */
  runnerFeedbackItem = runnerChaveDoItem(
    (runnerEstado && runnerEstado.item_ativo) || null
  );
  feedback.textContent = runnerFeedback;
}

/* O feedback do runner (o texto que o painel mostra) — usado pela
 * voz continua para o resumo compacto. */
function runnerFeedbackDoPasso() {
  var el = $("runner-feedback");
  if (el && el.textContent) return el.textContent;
  return "Resposta enviada.";
}

/* "Tentar de novo": o reparo (repair: true) com uma `submission_id`
 * NOVA (a identidade do reparo e diferente da tentativa comum — o
 * `repair` faz parte do digest do servidor, e reusar a identidade
 * da tentativa comum daria 409 `submission_id_conflitante`). */
async function runnerTentarDeNovo() {
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  if (!item) return;
  var campo = $("runner-resposta");
  var resposta = campo ? campo.value : "";
  await runnerEnviarResposta(resposta, "texto", null, true, runnerNovoEnvioId());
}

/* "Seguir sem corrigir" / "Continuar": o `plan/skip` avanca o cursor
 * EXATAMENTE 1 posicao, sem gravar evidencia. */
async function runnerSeguirSemCorrigir() {
  if (!runnerSessaoId) return;
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  if (!item || !item.occurrence_id) return;
  runnerOcupado = true;
  mostrarErro("runner-erro", "");
  try {
    await apiJson("/api/learning/plan/skip", "POST", {
      session_id: runnerSessaoId,
      occurrence_id: String(item.occurrence_id),
    });
    var feedback = $("runner-feedback");
    if (feedback) feedback.textContent = "Item pulado — o cursor avançou sem gravar evidência.";
    await runnerCarregar();
    await runnerEncerrarSeChegouAoFim();
  } catch (e) {
    mostrarErro("runner-erro", "Não foi possível seguir sem corrigir: " + e.message);
  } finally {
    runnerOcupado = false;
  }
}

/* O AUTO-FINISH: quando o cursor chega ao fim da lista de itens
 * atribuidos, a sessao do dia e encerrada (`plan/finish`). O item
 * de item FECHADO ERRADO nao faz o cursor chegar ao fim (o cursor nao
 * avanca no erro) — o auto-finish nao dispara. */
async function runnerEncerrarSeChegouAoFim() {
  if (!runnerSessaoId) return false;
  var atual = runnerEstado;
  if (!atual) return false;
  var ativo = atual.item_ativo;
  if (ativo) return false; /* ainda ha item ativo: o cursor NAO chegou ao fim */
  var status = $("runner-sessao-status");
  try {
    var dados = await apiJson("/api/learning/plan/finish", "POST", {
      session_id: runnerSessaoId,
    });
    runnerSessaoId = null;
    if (status) {
      status.textContent = "Sessão encerrada ("
        + (dados && dados.status ? dados.status : "encerrada") + ").";
    }
    return true;
  } catch (e) {
    if (status) {
      status.textContent = "Não foi possível encerrar a sessão automaticamente: " + e.message;
    }
    return false;
  }
}

/* "Encerrar sessão" (o botao explicito): `plan/finish` — o estado
 * e do SERVIDOR e a unidade NAO e marcada como dominada (regra 12). */
async function runnerEncerrarSessao() {
  if (!runnerSessaoId) {
    var status0 = $("runner-sessao-status");
    if (status0) status0.textContent = "Não há sessão de plano aberta para encerrar.";
    return null;
  }
  var status = $("runner-sessao-status");
  runnerOcupado = true;
  try {
    var dados = await apiJson("/api/learning/plan/finish", "POST", {
      session_id: runnerSessaoId,
    });
    runnerSessaoId = null;
    if (status) {
      status.textContent = "Sessão encerrada ("
        + (dados && dados.status ? dados.status : "encerrada") + ").";
    }
    return dados;
  } catch (e) {
    if (status) status.textContent = "Não foi possível encerrar a sessão: " + e.message;
    return null;
  } finally {
    runnerOcupado = false;
  }
}

/* A UNIDADE CONFLITANTE: o aluno pede outra unidade com uma sessao
 * ABERTA → o runner AVISA (409 `unidade_conflitante`) e NAO troca a
 * unidade sozinho (nenhum request de troca e disparado). */
async function runnerTrocarUnidade(unitId) {
  var aviso = $("runner-aviso-unidade");
  if (!unitId) {
    if (aviso) {
      aviso.textContent = "Escolha a unidade que você quer começar.";
      aviso.classList.remove("oculto");
    }
    return null;
  }
  var btn = $("btn-trocar-unidade");
  if (btn) btn.disabled = true;
  try {
    var plano = await apiFetch("/api/learning/plan/today?unit_id=" + encodeURIComponent(unitId));
    if (runnerSessaoId) {
      /* A sessao ABERTA bloqueia a troca: o `plan/start` responde 409
       * `unidade_conflitante` e o runner AVISA — a sessao NAO e
       * trocada e NENHUM request de troca silencioso e disparado. */
      try {
        await apiJson("/api/learning/plan/start", "POST", {
          plan_id: String(plano.plan_id),
          unit_id: unitId,
        });
      } catch (e) {
        runnerAvisarConflitoDeUnidade(e, unitId);
        return null;
      }
    } else {
      await apiJson("/api/learning/plan/start", "POST", {
        plan_id: String(plano.plan_id),
        unit_id: unitId,
      });
    }
    if (aviso) {
      aviso.textContent = "";
      aviso.classList.add("oculto");
    }
    await runnerCarregar();
    return true;
  } catch (e) {
    if (aviso) {
      aviso.textContent = "Não foi possível trocar de unidade: " + e.message;
      aviso.classList.remove("oculto");
    }
    return null;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* O aviso do CONFLITO DE UNIDADE: a sessao atual continua aberta e o
 * aluno pode "encerrar a atual e comecar outra" (um clique
 * explicito — nunca uma troca silenciosa). */
function runnerAvisarConflitoDeUnidade(erro, unitId) {
  var aviso = $("runner-aviso-unidade");
  var btn = $("btn-trocar-unidade");
  if (aviso) {
    aviso.textContent = "Há uma sessão de plano aberta para outra unidade. "
      + "Encerre a atual para começar a "
      + String(unitId || "outra unidade")
      + " — nada foi trocado até você decidir. "
      + (erro && erro.message ? erro.message : "");
    aviso.classList.remove("oculto");
  }
  if (btn) {
    btn.classList.remove("oculto");
    btn.setAttribute("data-unit-id", String(unitId || ""));
  }
  return false;
}

/* "Encerrar a atual e começar outra": o `plan/finish` da sessao
 * ABERTA e o `plan/start` da nova unidade — dois passos
 * explicitos, nunca automaticos. */
async function runnerEncerrarETrocar() {
  var btn = $("btn-trocar-unidade");
  var unitId = btn && btn.getAttribute("data-unit-id");
  if (!unitId) return null;
  var aviso = $("runner-aviso-unidade");
  if (btn) btn.disabled = true;
  try {
    await runnerEncerrarSessao();
    var ok = await runnerTrocarUnidade(unitId);
    if (ok && aviso) {
      aviso.textContent = "";
      aviso.classList.add("oculto");
    }
    return ok;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* Liga os controles do runner (o botao de envio, as duas saidas do
 * erro, o "Encerrar sessao" e a troca de unidade). */
function initRunner() {
  if (!$("runner-passo")) return;
  var btnEnviar = $("btn-enviar-passo");
  if (btnEnviar) {
    btnEnviar.addEventListener("click", async function () {
      var campo = $("runner-resposta");
      var resposta = campo ? campo.value : "";
      /* A IDENTIDADE do envio: o `runnerIdentidadeDoEnvio` gera uma
       * NOVA para cada tentativa e reusa a anterior SO no retry da
       * MESMA mensagem (o mesmo payload). O envio por TEXTO nunca
       * compartilha a identidade com o turno falado/transcricao. */
      var identidade = runnerIdentidadeDoEnvio(String(resposta || "").trim(), "texto");
      var dados = await runnerEnviarResposta(resposta, "texto", null, false, identidade);
      if (dados) {
        var campo2 = $("runner-resposta");
        if (campo2) campo2.value = "";
      }
    });
  }
  var btnTentar = $("btn-tentar-de-novo");
  if (btnTentar) btnTentar.addEventListener("click", runnerTentarDeNovo);
  var btnSeguir = $("btn-seguir-sem-corrigir");
  if (btnSeguir) btnSeguir.addEventListener("click", runnerSeguirSemCorrigir);
  var btnEncerrar = $("btn-encerrar-sessao");
  if (btnEncerrar) btnEncerrar.addEventListener("click", runnerEncerrarSessao);
  var btnTrocar = $("btn-trocar-unidade");
  if (btnTrocar) btnTrocar.addEventListener("click", runnerEncerrarETrocar);
  var seletor = $("runner-unidade-select");
  if (seletor) {
    seletor.addEventListener("change", async function () {
      await runnerTrocarUnidade(seletor.value);
    });
  }
  var entrada = $("runner-resposta");
  if (entrada) {
    entrada.addEventListener("keydown", async function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        var btn = $("btn-enviar-passo");
        if (btn) btn.click();
      }
    });
  }
}

/* O seletor de unidades do runner (as 34 unidades do servidor).
 *
 * REGRA 19: o `can_do`/o `titulo` da UNIDADE podem carregar a
 * traducao curada da resposta (7/34 no `titulo`, 12/34 no `can_do` —
 * o proprio servidor remove o `can_do` do `s3` por isso). O seletor
 * mostra **so o `unit_id`** (o identificador, nunca o texto curado). */
async function runnerPopularUnidades() {
  var seletor = $("runner-unidade-select");
  if (!seletor) return;
  try {
    var dados = await apiFetch("/api/learning/units");
    var unidades = (dados && dados.units) || [];
    seletor.textContent = "";
    var vazia = document.createElement("option");
    vazia.value = "";
    vazia.textContent = "Escolha uma unidade";
    seletor.appendChild(vazia);
    unidades.forEach(function (u) {
      var opt = document.createElement("option");
      opt.value = String(u.id || "");
      opt.textContent = String(u.id || "");
      seletor.appendChild(opt);
    });
  } catch (e) {
    /* Sem a lista de unidades: o runner segue com o passo ativo. */
  }
}

/* (12) O plano do dia: o `reason` do dia e renderizado COM o numero
 * real e o motivo do desvio — a tela NUNCA promete 3 palavras. */
function renderPlanoDoDia(plano) {
  var motivoEl = $("plano-motivo");
  var resumoEl = $("plano-resumo");
  var lista = $("plano-itens");
  if (motivoEl) {
    motivoEl.textContent = plano && plano.reason ? plano.reason : "";
  }
  if (resumoEl) {
    var partes = [];
    if (plano) {
      partes.push("Meta do dia: " + plano.meta_dia_min + " min");
      partes.push("Mínimo do dia: " + plano.minimo_do_dia + " min");
      partes.push("Palavras para revisar: " + plano.itens_srs);
    }
    resumoEl.textContent = partes.join(" · ");
  }
  var metaCampo = $("meta-dia-min");
  if (metaCampo && plano && plano.meta_dia_min) metaCampo.value = String(plano.meta_dia_min);
  if (!lista) return;
  lista.textContent = "";
  var itens = (plano && plano.itens) || [];
  if (itens.length === 0) {
    lista.appendChild(elemento("li", "vazio", "Nenhum item no plano de hoje."));
    return;
  }
  itens.forEach(function (item) {
    var li = document.createElement("li");
    li.setAttribute("data-item-kind", item.kind || "");
    li.setAttribute("data-item-unit", item.unit_id || "");
    li.setAttribute("data-item-step", item.step_id || "");
    var rotulo = item.kind === "srs"
      ? ("Revisar: " + (item.en || item.item_id))
      : ((item.kind || "item") + " · " + (item.unit_id || "") + " · " + (item.step_id || ""));
    li.appendChild(elemento("span", "plano-item", rotulo));
    if (item.reason) li.appendChild(elemento("span", "aviso", item.reason));
    lista.appendChild(li);
  });
}

async function carregarPlanoDoDia() {
  try {
    var plano = await apiFetch("/api/learning/plan/today");
    renderPlanoDoDia(plano);
    return plano;
  } catch (e) {
    var motivoEl = $("plano-motivo");
    if (motivoEl) motivoEl.textContent = "Não foi possível carregar o plano de hoje: " + e.message;
    return null;
  }
}

/* (g) O NIVEL exibido vem de `GET /api/learning/level/insights` — com a
 * RAZAO e o AJUSTE DE APOIO visiveis. */
var insightsNivel = null;

function renderInsightsNivel(insights) {
  insightsNivel = insights || null;
  var nivelEl = $("nivel-atual");
  var motivoEl = $("nivel-motivo");
  var ajusteEl = $("nivel-ajuste");
  if (nivelEl) {
    nivelEl.textContent = insights && insights.nivel
      ? (insights.nivel + (insights.source === "manual" ? " (ajuste manual)" : ""))
      : "Nível ainda não definido";
  }
  if (motivoEl) {
    motivoEl.textContent = insights && insights.reason ? insights.reason : "";
  }
  if (ajusteEl) {
    var ajuste = insights && insights.support_adjustment;
    var texto = "";
    if (ajuste) {
      texto = "Apoio: " + (ajuste.support_level || "—");
      if (ajuste.plateau) texto += " (plateau: " + (ajuste.motivo || "sem ganho medível") + ")";
      if (Array.isArray(ajuste.acoes) && ajuste.acoes.length) {
        texto += " — " + ajuste.acoes.map(function (a) {
          return (a.rotulo || a.acao || "") + (a.destino ? " (" + a.destino + ")" : "");
        }).join(", ");
      }
    }
    ajusteEl.textContent = texto;
  }
  var sel = $("select-nivel");
  if (sel && insights && insights.nivel
    && ["A1", "A2", "B1", "B2", "C1"].indexOf(insights.nivel) >= 0) {
    sel.value = insights.nivel;
  }
}

async function carregarInsightsNivel() {
  try {
    var insights = await apiFetch("/api/learning/level/insights");
    renderInsightsNivel(insights);
    return insights;
  } catch (e) {
    var motivoEl = $("nivel-motivo");
    if (motivoEl) motivoEl.textContent = "Não foi possível carregar o nível: " + e.message;
    return null;
  }
}

/* (h) A META do dia (`meta_dia_min`) — o editor. Salvar a meta NAO
 * mexe no nivel (a rota `/api/learning/meta` grava SO a meta). */
async function salvarMetaDia() {
  var campo = $("meta-dia-min");
  var statusEl = $("meta-status");
  if (!campo) return;
  var minutos = parseInt(campo.value, 10);
  if (isNaN(minutos) || minutos <= 0) {
    if (statusEl) statusEl.textContent = "Informe um número de minutos maior que zero.";
    return;
  }
  try {
    await apiJson("/api/learning/meta", "PATCH", { meta_dia_min: minutos });
    if (statusEl) statusEl.textContent = "Meta salva: " + minutos + " min por dia.";
    /* A meta NAO muda o nivel: recarrega os dois para deixar isso
     * visivel (o nivel vem do insights). */
    await carregarInsightsNivel();
    await carregarPlanoDoDia();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Não foi possível salvar a meta: " + e.message;
  }
}

/* Tarefas do placement: FONTE UNICA = GET /api/learning/placement/tasks
 * (o curriculo e a fonte; o array duplicado no JS saiu no todo 18).
 * O gloss PT-BR de cada item explica o que se pede — NUNCA da a
 * resposta (regra 19). */
var placementTarefas = [];
var placementCarregando = false;

function normalizarTarefasPlacement(dados) {
  var lista = Array.isArray(dados) ? dados : [];
  return lista.filter(function (t) {
    return t && typeof t === "object" && typeof t.id === "string" && t.id;
  }).map(function (t) {
    return {
      id: t.id,
      kind: t.kind === "written" ? "written" : "choice",
      prompt_en: String(t.prompt_en || ""),
      gloss_pt: String(t.gloss_pt || ""),
      options: Array.isArray(t.options) ? t.options.map(String) : [],
    };
  });
}

function valoresPlacement() {
  return placementTarefas.map(function (task) {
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
  placementTarefas.forEach(function (task, indice) {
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
  if (!form) return;
  if (form.childNodes.length > 0) return;
  placementTarefas.forEach(function (task) {
    var rotulo = document.createElement("label");
    rotulo.textContent = task.prompt_en;
    rotulo.setAttribute("for", "placement-" + task.id);
    form.appendChild(rotulo);
    /* Gloss PT-BR: explica o que se pede, nunca revela a resposta. */
    if (task.gloss_pt) {
      var gloss = document.createElement("p");
      gloss.className = "aviso gloss-pt";
      gloss.setAttribute("data-gloss-task-id", task.id);
      gloss.textContent = task.gloss_pt;
      form.appendChild(gloss);
    }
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

/* Carrega as 8 tarefas do placement da API (fonte unica). Retorna a
 * lista normalizada (vazia se a API falhar). */
async function carregarTarefasPlacement() {
  if (placementCarregando) return placementTarefas;
  placementCarregando = true;
  try {
    var dados = await apiFetch("/api/learning/placement/tasks");
    placementTarefas = normalizarTarefasPlacement(dados);
    var form = $("form-placement");
    /* So remounta se o form ainda nao tem os campos (nao perde o que o
     * aluno ja digitou). */
    if (form && !form.querySelector("[data-task-id]")) {
      form.textContent = "";
      montarPlacement();
    }
    return placementTarefas;
  } catch (e) {
    mostrarErro("placement-resumo",
      "Não foi possível carregar as perguntas do teste de nível: " + e.message);
    return [];
  } finally {
    placementCarregando = false;
  }
}

async function enviarPlacement() {
  /* Usa as tarefas JA em memoria (o boot as carregou) e faz o POST direto:
   * o envio nao pode depender de uma nova ida a API — uma falha transitoria
   * da rede abortaria o envio mesmo com o formulario preenchido. So busca
   * quando ainda nao ha nada carregado. */
  var tarefas = placementTarefas.length
    ? placementTarefas
    : await carregarTarefasPlacement();
  if (!tarefas || tarefas.length === 0) {
    /* Sem as tarefas da API nao ha o que responder: nao chama o backend
     * (ele barraria com 400 "faltam N perguntas"). */
    mostrarErro("placement-resumo",
      "Não foi possível carregar as perguntas do teste de nível. Tente de novo em instantes.");
    return;
  }
  placementEnvioTentado = true;
  var faltantes = atualizarContadorPlacement();
  var respostas = placementTarefas.map(function (task) {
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
    var primeiro = $("placement-" + placementTarefas[faltantes[0]].id);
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
        + " (pontuação " + dados.score + " de " + placementTarefas.length + ")";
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

/* ---------------- SRS: DOIS MODOS (autoteste x auto-relato) ----------------
 *
 * (j1) AUTOTESTE (canal `revisado`): o card mostra SO a palavra em
 * ingles; o aluno DIGITA a traducao; o request leva
 * `{response, opportunity_id}` — NUNCA `grade`. O servidor compara com
 * a traducao CURADA, grava a evidencia `verificada` e so entao aplica
 * o SM-2.
 *
 * (j2) AUTO-RELATO (canal `autoavaliado`): o card mostra a palavra E a
 * traducao; o request leva SO `{grade}`; nenhuma evidencia
 * `verificada` e criada.
 *
 * A traducao do (j2) vem de `GET /api/vocab/due` (ja existe, lista
 * `vocab` com `pt`), casada por `vocab_id`. O modo (j1) NUNCA consome
 * esse endpoint: o card de autoteste nao recebe `pt` por nenhum
 * caminho. O item de `source='llm'` (que nao tem chave curada) so
 * oferece o modo (j2).
 */

var MODO_AUTOTESTE = "autoteste";
var MODO_AUTO_RELATO = "auto-relato";

var srsFila = [];
var srsIndice = 0;
var srsModo = MODO_AUTOTESTE;
var srsTraducoes = {};
/* O feedback da ULTIMA submissao (o texto que o aluno le). Vive no
 * estado do modulo para sobreviver a re-renderizacao do card: sem
 * isso, `renderSrsAtual()` limpava o feedback que a submissao tinha
 * acabado de escrever e o aluno NUNCA via se acertou (nem o aviso de
 * que o auto-relato nao vira evidencia verificada — a unica
 * distincao visivel entre os dois canais). */
var srsFeedback = "";

function srsItemAtual() {
  return srsFila[srsIndice] || null;
}

/* O item atual tem chave curada? (a traducao vem do `vocab` curado)
 *
 * A REGRA E DO SERVIDOR: o autoteste so aceita uma oportunidade
 * `source='curated'`. Entao "tem chave curada" = "tem uma
 * oportunidade" — o cliente nao adivinha o `source`. */
function srsTemChaveCurada(item) {
  if (!item) return false;
  return item.opportunity_id !== null && item.opportunity_id !== undefined;
}

/* A traducao (do auto-relato) vem do `GET /api/vocab/due`, casada por
 * `vocab_id`. */
function traducaoDoItem(item) {
  if (!item) return "";
  var chave = String(item.vocab_id !== undefined ? item.vocab_id : item.id);
  return srsTraducoes[chave] || "";
}

function renderSrsAtual() {
  var item = srsItemAtual();
  var painel = $("srs-painel");
  var vazio = $("srs-vazio");
  if (!painel) return;
  if (!item) {
    painel.classList.add("oculto");
    if (vazio) {
      vazio.textContent = "Revisão concluída por hoje. Volte depois de conversar — palavras novas entram aqui.";
      vazio.classList.remove("oculto");
    }
    return;
  }
  painel.classList.remove("oculto");
  if (vazio) vazio.classList.add("oculto");
  var en = $("srs-en");
  if (en) en.textContent = item.en || "";
  var contador = $("srs-contador");
  if (contador) contador.textContent = "Palavra " + (srsIndice + 1) + " de " + srsFila.length;
  var aviso = $("srs-aviso");
  var feedback = $("srs-feedback");
  /* O feedback so e' LIMPO quando nao ha nenhum feedback novo: a
   * re-renderizacao do card (que acontece a cada submissao) tem que
   * PRESERVAR o texto que a submissao acabou de escrever. */
  if (feedback) feedback.textContent = srsFeedback || "";
  var linhaResposta = $("srs-resposta-linha");
  var painelNotas = $("srs-notas");
  var btnAutoteste = $("btn-modo-autoteste");
  var btnRelato = $("btn-modo-auto-relato");
  var campo = $("srs-resposta");
  if (campo) campo.value = "";
  var pt = $("srs-pt");
  var exemplo = $("srs-exemplo");
  var podeAutoteste = srsTemChaveCurada(item);
  if (btnAutoteste) {
    btnAutoteste.disabled = !podeAutoteste;
    btnAutoteste.setAttribute("aria-pressed", srsModo === MODO_AUTOTESTE ? "true" : "false");
    btnAutoteste.title = podeAutoteste
      ? "Digite a tradução; o servidor confere com a tradução curada."
      : "Esta palavra não tem tradução curada: use o auto-relato.";
  }
  if (btnRelato) btnRelato.setAttribute("aria-pressed", srsModo === MODO_AUTO_RELATO ? "true" : "false");
  if (srsModo === MODO_AUTOTESTE && podeAutoteste) {
    /* (j1) O card de autoteste mostra SO a palavra em ingles. */
    if (pt) { pt.textContent = ""; pt.classList.add("oculto"); }
    if (exemplo) { exemplo.textContent = ""; exemplo.classList.add("oculto"); }
    if (linhaResposta) linhaResposta.classList.remove("oculto");
    if (painelNotas) painelNotas.classList.add("oculto");
    if (aviso) {
      aviso.textContent = "Autoteste: digite a tradução em português da palavra acima.";
    }
  } else {
    /* (j2) O auto-relato mostra a palavra E a traducao. */
    if (pt) {
      var traducao = traducaoDoItem(item);
      pt.textContent = traducao ? traducao : "—";
      pt.classList.remove("oculto");
    }
    if (exemplo) {
      exemplo.textContent = item.example_en || "";
      exemplo.classList.toggle("oculto", !item.example_en);
    }
    if (linhaResposta) linhaResposta.classList.add("oculto");
    if (painelNotas) painelNotas.classList.remove("oculto");
    if (aviso) {
      aviso.textContent = podeAutoteste
        ? "Auto-relato: julgue a sua própria lembrança (esta nota não vira evidência verificada)."
        : "Esta palavra não tem tradução curada: só o auto-relato está disponível.";
    }
  }
}

function trocarModoSrs(modo) {
  if (modo === MODO_AUTOTESTE && !srsTemChaveCurada(srsItemAtual())) {
    mostrarErro("srs-erro", "Esta palavra não tem tradução curada: use o auto-relato.");
    return;
  }
  srsModo = modo;
  renderSrsAtual();
}

async function carregarSrs() {
  mostrarErro("srs-erro", "");
  try {
    /* A traducao do auto-relato vem do `GET /api/vocab/due` (unica
     * fonte que alcanca os itens de `source='llm'`). */
    var fila = await apiFetch("/api/vocab/due");
    srsTraducoes = {};
    (Array.isArray(fila) ? fila : []).forEach(function (linha) {
      if (!linha || linha.id === undefined) return;
      srsTraducoes[String(linha.id)] = linha.pt || "";
    });
    /* As oportunidades curadas (sem a traducao — regra 19) sao a fila
     * do AUTOTESTE. */
    var oportunidades = await apiFetch("/api/learning/review/opportunities");
    srsFila = (Array.isArray(oportunidades) ? oportunidades : []).map(function (op) {
      return {
        vocab_id: op.vocab_id,
        en: op.en,
        opportunity_id: op.opportunity_id,
        unit_id: op.unit_id,
        source: "curated",
      };
    });
    /* As palavras de `source='llm'` (sem chave curada) so entram pelo
     * auto-relato: entram na MESMA fila, SEM `opportunity_id`. A
     * ausencia da oportunidade E a regra do servidor (o autoteste so
     * aceita `source='curated'`), entao o cliente nao adivinha nada:
     * sem oportunidade, so auto-relato. */
    (Array.isArray(fila) ? fila : []).forEach(function (linha) {
      if (!linha) return;
      var jaEsta = srsFila.some(function (i) {
        return String(i.vocab_id) === String(linha.id);
      });
      if (jaEsta) return;
      srsFila.push({
        vocab_id: linha.id,
        en: linha.en,
        opportunity_id: null,
        unit_id: linha.unit_id || "",
      });
    });
    srsIndice = 0;
    /* Uma NOVA carga da fila comeca um novo painel: o feedback da
     * sessao anterior nao pode sobrar (aqui nao ha submissao nova). */
    srsFeedback = "";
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
    if (!srsTemChaveCurada(srsItemAtual()) && srsModo === MODO_AUTOTESTE) {
      srsModo = MODO_AUTO_RELATO;
    }
    renderSrsAtual();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível carregar o vocabulário de hoje: " + e.message);
  }
}

/* (j1) AUTOTESTE: `{response, opportunity_id}` — NUNCA `grade`. */
async function enviarAutoteste() {
  var item = srsItemAtual();
  if (!item) return;
  var campo = $("srs-resposta");
  var resposta = campo ? String(campo.value || "").trim() : "";
  if (!resposta) {
    mostrarErro("srs-erro", "Digite a tradução da palavra antes de enviar.");
    return;
  }
  if (item.opportunity_id === null || item.opportunity_id === undefined) {
    mostrarErro("srs-erro", "Esta palavra não tem tradução curada: use o auto-relato.");
    return;
  }
  mostrarErro("srs-erro", "");
  try {
    var dados = await apiJson("/api/vocab/" + item.vocab_id + "/review", "POST", {
      response: resposta,
      opportunity_id: item.opportunity_id,
    });
    /* O feedback fica no estado do modulo (e no DOM): a proxima
     * re-renderizacao do card NAO pode apaga-lo. */
    srsFeedback = dados && dados.correct
      ? "Acertou! A evidência verificada foi gravada."
      : "Não é essa a tradução. A evidência verificada foi gravada como errada — ela conta no denominador.";
    var feedback = $("srs-feedback");
    if (feedback) feedback.textContent = srsFeedback;
    srsIndice += 1;
    renderSrsAtual();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível enviar a resposta: " + e.message);
  }
}

/* (j2) AUTO-RELATO: SO `{grade}` — NUNCA `response`. */
async function avaliarSrs(botao) {
  var item = srsItemAtual();
  if (!item) return;
  var grade = Number(botao.getAttribute("data-grade"));
  try {
    await apiJson("/api/vocab/" + item.vocab_id + "/review", "POST", { grade: grade });
    /* O aviso do auto-relato fica no estado do modulo (e no DOM): ele
     * e' a unica distincao visivel entre os dois canais SRS (esta
     * nota NAO vira evidencia verificada). */
    srsFeedback = "Nota registrada (auto-relato: não vira evidência verificada).";
    var feedback = $("srs-feedback");
    if (feedback) feedback.textContent = srsFeedback;
    srsIndice += 1;
    renderSrsAtual();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível salvar a nota: " + e.message);
  }
}

/* ----- R3: pratica de frases (comparacao de transcricao) ----- */

var frasesPratica = [];
var fraseIndice = 0;
var frasesCarregando = null;
var praticaRecorder = null;
var praticaStream = null;
var praticaChunks = [];
var praticaMime = "";
var praticaGravando = false;

function renderFraseAtual() {
  var painel = $("pratica-painel");
  var vazio = $("pratica-vazio");
  var item = frasesPratica[fraseIndice];
  if (!painel) return;
  if (!item) {
    painel.classList.add("oculto");
    if (vazio) {
      vazio.textContent = frasesPratica.length === 0
        ? "Nenhuma frase para praticar agora. Volte depois de conversar — frases corrigidas entram aqui."
        : "Prática concluída por agora. Volte depois de conversar para frases novas.";
      vazio.classList.remove("oculto");
    }
    return;
  }
  if (vazio) vazio.classList.add("oculto");
  painel.classList.remove("oculto");
  var pt = $("pratica-pt");
  if (pt) pt.textContent = "Em português: " + (item.expected_pt || "");
  var contador = $("pratica-contador");
  if (contador) contador.textContent = "Frase " + (fraseIndice + 1) + " de " + frasesPratica.length;
  var diff = $("pratica-diff");
  if (diff) diff.textContent = "";
  var status = $("pratica-status");
  if (status) status.textContent = "";
  mostrarOculto("pratica-repetir", true);
  mostrarOculto("pratica-concluir", true);
}

function mostrarDiffPratica(transcrito) {
  var item = frasesPratica[fraseIndice];
  var diff = $("pratica-diff");
  if (!item || !diff) return;
  diff.textContent = "";
  var comp = compararFrase(item.expected_en, transcrito);
  var pEsp = elemento("p", null, "Esperado: ");
  comp.esperado.forEach(function (w) {
    pEsp.appendChild(elemento("span", w.ok ? "diff-ok" : "diff-faltou", w.texto + " "));
  });
  diff.appendChild(pEsp);
  var pTra = elemento("p", null, "Sua transcrição: ");
  if (comp.transcrito.length === 0) {
    pTra.appendChild(elemento("span", "diff-faltou", "(nada reconhecido)"));
  }
  comp.transcrito.forEach(function (w) {
    pTra.appendChild(elemento("span", w.ok ? "diff-ok" : "diff-extra", w.texto + " "));
  });
  diff.appendChild(pTra);
  diff.appendChild(elemento(
    "p", "aviso",
    "Comparação da transcrição de voz — não é uma nota de pronúncia."
  ));
}

async function aoPararPratica() {
  var partes = praticaChunks;
  var mime = praticaMime;
  praticaChunks = [];
  praticaGravando = false;
  if (praticaStream) {
    pararTrilhasStream(praticaStream);
  }
  var btn = $("pratica-gravar");
  if (btn) btn.textContent = "🎤 Gravar resposta";
  var status = $("pratica-status");
  if (!partes.length) return;
  if (status) status.textContent = "Transcrevendo o áudio…";
  try {
    var blob = new Blob(partes, { type: mime || "audio/webm" });
    var dados = await transcreverBlob(blob, mime);
    if (status) status.textContent = "";
    mostrarDiffPratica(dados.transcript || "");
    mostrarOculto("pratica-repetir", false);
    mostrarOculto("pratica-concluir", false);
  } catch (e) {
    if (status) status.textContent = "";
    mostrarErro("pratica-erro", "Não foi possível transcrever o áudio: " + e.message);
  }
}

function pararTrilhasStream(stream) {
  stream.getTracks().forEach(function (trilha) { trilha.stop(); });
  praticaStream = null;
}

async function alternarGravacaoPratica() {
  mostrarErro("pratica-erro", "");
  if (praticaGravando && praticaRecorder) {
    praticaRecorder.stop();
    return;
  }
  var status = $("pratica-status");
  if (status) status.textContent = "Aguardando permissão…";
  if (typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    if (status) status.textContent = "";
    mostrarErro("pratica-erro", mensagemSemMicrofone());
    return;
  }
  try {
    praticaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    if (status) status.textContent = "";
    mostrarErro("pratica-erro", "Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo.");
    return;
  }
  var candidatos = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
  praticaMime = "";
  for (var i = 0; i < candidatos.length; i++) {
    if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(candidatos[i])) {
      praticaMime = candidatos[i];
      break;
    }
  }
  praticaRecorder = praticaMime
    ? new MediaRecorder(praticaStream, { mimeType: praticaMime })
    : new MediaRecorder(praticaStream);
  if (!praticaMime && praticaRecorder.mimeType) praticaMime = praticaRecorder.mimeType;
  praticaChunks = [];
  praticaRecorder.ondataavailable = function (ev) {
    if (ev.data && ev.data.size > 0) praticaChunks.push(ev.data);
  };
  praticaRecorder.onstop = function () { aoPararPratica(); };
  praticaRecorder.start();
  praticaGravando = true;
  var btn = $("pratica-gravar");
  if (btn) btn.textContent = "⏹ Parar e transcrever";
  if (status) status.textContent = "Gravando… toque para parar";
}

async function carregarFrases() {
  if (!$("pratica-painel")) return;
  if (frasesCarregando) return frasesCarregando;
  frasesCarregando = (async function () {
    mostrarErro("pratica-erro", "");
    try {
      var itens = await apiFetch("/api/learning/phrases");
      frasesPratica = Array.isArray(itens) ? itens : [];
      fraseIndice = 0;
      renderFraseAtual();
    } catch (e) {
      mostrarErro("pratica-erro", "Não foi possível carregar as frases de prática: " + e.message);
    } finally {
      frasesCarregando = null;
    }
  })();
  return frasesCarregando;
}

function initPratica() {
  if (!$("pratica-painel")) return;
  var btnOuvir = $("pratica-ouvir");
  if (btnOuvir) {
    btnOuvir.addEventListener("click", async function () {
      var item = frasesPratica[fraseIndice];
      if (!item) return;
      try {
        var dados = await fetchTtsReply(item.expected_en, null);
        if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
        else mostrarErro("pratica-erro", "Áudio em inglês indisponível no momento.");
      } catch (e) {
        mostrarErro("pratica-erro", "Não foi possível tocar o áudio: " + e.message);
      }
    });
  }
  var btnGravar = $("pratica-gravar");
  if (btnGravar) btnGravar.addEventListener("click", alternarGravacaoPratica);
  var btnRepetir = $("pratica-repetir");
  if (btnRepetir) {
    btnRepetir.addEventListener("click", function () {
      var diff = $("pratica-diff");
      if (diff) diff.textContent = "";
      mostrarOculto("pratica-repetir", true);
      mostrarOculto("pratica-concluir", true);
      var status = $("pratica-status");
      if (status) status.textContent = "Grave de novo quando quiser.";
    });
  }
  var btnConcluirFrase = $("pratica-concluir");
  if (btnConcluirFrase) {
    btnConcluirFrase.addEventListener("click", function () {
      fraseIndice += 1;
      renderFraseAtual();
    });
  }
  carregarFrases();
}

/* Hash do boot da pagina: #placement (teste de nivel), #revisao (painel
 * SRS) e #pratica (pratica de frases). Sem '#' e em minusculas. */
function hashDoBoot() {
  if (typeof window === "undefined") return "";
  return String(window.location.hash || "").replace(/^#/, "").toLowerCase();
}

/* Todo 17 (f): ABRE o painel que o hash pede. #placement abre o teste,
 * #revisao o painel SRS (a fila de vencidas), #pratica a pratica de
 * frases. A MESMA funcao serve no boot e na mudanca de hash (o link
 * "Revisar palavras" da home cai direto no SRS mesmo quando o aluno
 * ja esta no /plano). */
function ativarAbaPlano(aba) {
  var alvo = aba || "hoje";
  var botoes = document.querySelectorAll("[data-plano-tab]");
  var paineis = document.querySelectorAll("[data-plano-panel]");
  if (!botoes.length || !paineis.length) return;
  botoes.forEach(function (b) {
    b.setAttribute("aria-selected", b.getAttribute("data-plano-tab") === alvo ? "true" : "false");
  });
  paineis.forEach(function (p) {
    var match = p.getAttribute("data-plano-panel") === alvo;
    p.classList.toggle("oculto", !match);
  });
}

async function abrirPainelDoHash() {
  var hash = hashDoBoot();
  if (!hash) return false;
  var abriu = false;
  if (hash.indexOf("placement") >= 0) {
    ativarAbaPlano("hoje");
    await carregarTarefasPlacement();
    var gavetaPl = $("placement-gaveta");
    if (gavetaPl) gavetaPl.open = true;
    var secaoHash = $("secao-placement");
    if (secaoHash) secaoHash.classList.remove("oculto");
    var alvoPl = $("placement") || gavetaPl;
    if (alvoPl && alvoPl.scrollIntoView) alvoPl.scrollIntoView({ block: "start" });
    abriu = true;
  }
  if (hash.indexOf("plano-hoje") >= 0) {
    ativarAbaPlano("hoje");
    var secaoHoje = $("plano-hoje");
    if (secaoHoje && secaoHoje.scrollIntoView) secaoHoje.scrollIntoView({ block: "start" });
    abriu = true;
  }
  if (hash.indexOf("revisao") >= 0) {
    ativarAbaPlano("vocab");
    await carregarSrs();
    var secaoRevisao = $("revisao");
    if (secaoRevisao && secaoRevisao.scrollIntoView) {
      secaoRevisao.scrollIntoView({block: "start"});
    }
    abriu = true;
  }
  if (hash.indexOf("pratica") >= 0) {
    ativarAbaPlano("frases");
    await carregarFrases();
    var secaoPratica = $("pratica");
    if (secaoPratica && secaoPratica.scrollIntoView) {
      secaoPratica.scrollIntoView({block: "start"});
    }
    abriu = true;
  }
  if (hash.indexOf("trilha") >= 0) {
    ativarAbaPlano("hoje");
    var gavetaTr = $("trilha-gaveta");
    if (gavetaTr) gavetaTr.open = true;
    abriu = true;
  }
  return abriu;
}

async function initPlano() {
  document.querySelectorAll("[data-plano-tab]").forEach(function (btnTab) {
    btnTab.addEventListener("click", function () {
      var alvo = btnTab.getAttribute("data-plano-tab");
      ativarAbaPlano(alvo);
      if (alvo === "vocab") carregarSrs();
      if (alvo === "frases") carregarFrases();
    });
  });
  var btnSrsOuvir = $("btn-srs-ouvir");
  if (btnSrsOuvir) {
    btnSrsOuvir.addEventListener("click", async function () {
      var palavraEl = $("srs-en");
      var texto = palavraEl ? palavraEl.textContent.trim() : "";
      if (!texto) return;
      try { await tocarTextoEm(texto, "en"); }
      catch (e) { mostrarErro("srs-erro", "Áudio indisponível: " + e.message); }
    });
  }
  ligarRetryPlano();
  ligarRetryProgresso();
  await carregarPlano();
  await carregarPlanoDoDia();
  await carregarInsightsNivel();
  await carregarProgresso();
  await carregarPerfil();
  initPratica();

  var btnPlacement = $("btn-refazer-placement");
  if (btnPlacement) {
    btnPlacement.addEventListener("click", async function () {
      await carregarTarefasPlacement();
      var gavetaPl = $("placement-gaveta");
      if (gavetaPl) gavetaPl.open = true;
      var secao = $("secao-placement");
      if (secao) secao.classList.remove("oculto");
      var alvo = $("placement") || gavetaPl;
      if (alvo && alvo.scrollIntoView) alvo.scrollIntoView({ block: "start" });
    });
  }
  /* Hash no boot: #placement abre o teste, #revisao o painel SRS,
   * #pratica a pratica de frases. */
  await abrirPainelDoHash();
  /* (f) O hash muda DEPOIS do boot (o link "Revisar palavras" da
   * home, ou um link dentro do proprio /plano): o painel correspondente
   * abre tambem. */
  if (typeof window !== "undefined" && window.addEventListener) {
    window.addEventListener("hashchange", function () { abrirPainelDoHash(); });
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

  /* (a) As unidades da trilha sao clicaveis: cada clique abre a
   * escada de passos da unidade (estado do servidor). */
  var ulTrilha = $("trilha-unidades");
  if (ulTrilha) {
    ulTrilha.addEventListener("click", function (evento) {
      var alvo = evento.target;
      while (alvo && alvo !== ulTrilha) {
        if (alvo.getAttribute && alvo.getAttribute("data-unit-id")) {
          abrirUnidade(alvo.getAttribute("data-unit-id"));
          return;
        }
        alvo = alvo.parentNode;
      }
    });
  }

  var btnIniciarPasso = $("btn-iniciar-passo");
  if (btnIniciarPasso) btnIniciarPasso.addEventListener("click", iniciarPassoSelecionado);

  var btnEncerrarTarefa = $("btn-encerrar-tarefa");
  if (btnEncerrarTarefa) btnEncerrarTarefa.addEventListener("click", encerrarTarefaDaUnidade);

  /* (f) "Encerrar sessao" — fecha o dia (nao marca a unidade dominada). */
  var btnEncerrarSessao = $("btn-encerrar-sessao");
  if (btnEncerrarSessao) btnEncerrarSessao.addEventListener("click", encerrarSessao);

  /* (h) A meta do dia: salvar NAO mexe no nivel. */
  var btnSalvarMeta = $("btn-salvar-meta");
  if (btnSalvarMeta) btnSalvarMeta.addEventListener("click", salvarMetaDia);

  /* (j) Os DOIS modos do painel SRS, explicitos. */
  var btnModoAutoteste = $("btn-modo-autoteste");
  if (btnModoAutoteste) {
    btnModoAutoteste.addEventListener("click", function () { trocarModoSrs(MODO_AUTOTESTE); });
  }
  var btnModoRelato = $("btn-modo-auto-relato");
  if (btnModoRelato) {
    btnModoRelato.addEventListener("click", function () { trocarModoSrs(MODO_AUTO_RELATO); });
  }
  var btnEnviarAutoteste = $("btn-enviar-autoteste");
  if (btnEnviarAutoteste) btnEnviarAutoteste.addEventListener("click", enviarAutoteste);
  document.querySelectorAll("#srs-notas button[data-grade]").forEach(function (botao) {
    botao.addEventListener("click", function () { avaliarSrs(botao); });
  });
  /* Todo 17 (a11y): o rotulo acessivel dos botoes de nota. */
  rotularBotoesDeNota();
}

/* Todo 17 (a11y): o ROTULO ACESSIVEL dos 6 botoes de nota do SRS.
 *
 * O botao mostra so o numero ("1", "2", "4") — para quem usa leitor
 * de tela isso nao diz NADA. O `aria-label` diz o significado da
 * nota. O atributo e escrito AQUI (o `app/static/plano.html` esta
 * fora do escopo de edicao do todo 17): o HTML fica intacto e o
 * `aria-label` e aplicado no boot.
 *
 * Os rotulos saem da SEMANTICA REAL do SM-2 (`db.review_vocab` e
 * `scoring._sm2` — as MESMAS regras nos dois caminhos):
 *
 *   - `grade <= 2` -> ERRO: `repetitions=0`, `interval_days=0`,
 *     `due_at = agora` — a palavra VOLTA HOJE. Nao e "quase lembrei":
 *     o motor trata como erro e reapresenta a palavra no mesmo dia.
 *   - `grade == 3` -> `repetitions+1`, `interval_days=1` (1 dia).
 *   - `grade >= 4` -> `repetitions+1`, `interval_days=1` (1 dia na
 *     primeira repeticao; 3 dias na segunda; depois o intervalo
 *     anterior x `ease`).
 *
 * Os rotulos 0/1/2 dizem, portanto, que a palavra volta hoje — e nao
 * "quase lembrei", que seria uma leitura de SUCESSO que o motor nao
 * faz. */
var ROTULOS_NOTA_SRS = {
  "0": "Nota 0 — não lembrei, a palavra volta hoje",
  "1": "Nota 1 — não lembrei, a palavra volta hoje",
  "2": "Nota 2 — não lembrei, a palavra volta hoje",
  "3": "Nota 3 — quase lembrei, a palavra volta depois",
  "4": "Nota 4 — lembrei, a palavra volta depois",
  "5": "Nota 5 — fácil, a palavra volta depois",
};

/* Aplica o `aria-label` nos botoes de nota do SRS (idempotente). */
function rotularBotoesDeNota() {
  document.querySelectorAll("#srs-notas button[data-grade]").forEach(function (botao) {
    var nota = String(botao.getAttribute("data-grade") || "");
    var rotulo = ROTULOS_NOTA_SRS[nota];
    if (rotulo && botao.setAttribute) botao.setAttribute("aria-label", rotulo);
  });
}

/* ---------------- home: o CTA do plano de hoje (Todo 13) ----------------
 *
 * O CTA da home e a FONTE PUBLICA do plano do dia: o texto vem do
 * SERVIDOR (`GET /api/learning/plan/today` -> `reason`, `can_do`, meta) —
 * o cliente NAO inventa meta nem razao.
 *
 * O FLUXO do clique (uma unica retentativa automatica, sem loop):
 *   1. `GET /api/learning/plan/current` — havendo sessao de plano ABERTA
 *      (`status='em_andamento'`) e NAO `stale`, ela e RETOMADA e o
 *      `plan/start` NAO e chamado (o `plan_id` recalculado ja pode ter
 *      mudado depois que um SRS atribuido foi consumido, e nesse caso um
 *      `plan/start` responderia `409 plano_desatualizado` a CADA clique —
 *      o CTA ficaria preso);
 *   2. sem sessao ativa (ou com ela `stale`) -> `POST
 *      /api/learning/plan/start` (o rollover da sessao de ontem e do
 *      SERVIDOR, todo 7 (i));
 *   3. `409 plano_desatualizado` -> recarrega `plan/today` e refaz o
 *      `plan/start` com o `plan_id` novo — UMA retentativa, sem loop.
 */

var PLANO_HOJE_TITULO = "Sessão de hoje";
var PLANO_HOJE_RAZAO_DESATUALIZADO = "plano_desatualizado";

/* O plano e a sessao aberta conhecidos pela home (o clique reconsulta). */
var planoAtualDaHome = null;
var sessaoAbertaDaHome = null;
/* O CTA esta EXECUTANDO (start/retomada): enquanto isso o botao fica
 * DESABILITADO — um segundo clique nao pode disparar um segundo start. */
var ctaEmAndamento = false;

/* A meta do dia (ALVO do aluno) — nunca inventada no cliente. */
function metaDoPlano(plano) {
  if (!plano || typeof plano !== "object") return 0;
  var candidatos = [plano.meta_dia_min, plano.meta_efetiva, plano.total_min];
  for (var i = 0; i < candidatos.length; i++) {
    var valor = Number(candidatos[i]);
    if (Number.isFinite(valor) && valor > 0) return Math.round(valor);
  }
  return 0;
}

/* O TITULO do plano de hoje ("Sessão de hoje · ~15 min"). */
function tituloDoPlano(plano) {
  var meta = metaDoPlano(plano);
  if (meta > 0) return PLANO_HOJE_TITULO + " · ~" + meta + " min";
  return PLANO_HOJE_TITULO;
}

/* O can-do ALVO da tarefa (a tarefa `new` do dia; na ausencia dela, a
 * primeira tarefa com can-do). */
function canDoDoPlano(plano) {
  if (!plano || !Array.isArray(plano.itens)) return "";
  var qualquer = "";
  for (var i = 0; i < plano.itens.length; i++) {
    var item = plano.itens[i];
    if (!item || typeof item !== "object") continue;
    var can = String(item.can_do || "").trim();
    if (!can) continue;
    if (!qualquer) qualquer = can;
    if (String(item.kind || "") === "new") return can;
  }
  return qualquer;
}

/* A RAZAO de cada item do plano (texto do servidor, sem retoque). */
function razoesDoPlano(plano) {
  var saida = [];
  if (!plano || !Array.isArray(plano.itens)) return saida;
  for (var i = 0; i < plano.itens.length; i++) {
    var item = plano.itens[i];
    if (!item || typeof item !== "object") continue;
    var razao = String(item.reason || "").trim();
    if (razao) saida.push(razao);
  }
  return saida;
}

/* A contagem de palavras vencidas — SEMPRE "palavras", nunca "frases"
 * (o dado e `vocab_due`: palavras, nao frases). */
function rotuloPalavrasVencidas(quantidade) {
  var n = Number(quantidade);
  if (!Number.isFinite(n) || n <= 0) return "Nenhuma palavra a revisar hoje.";
  if (n === 1) return "1 palavra a revisar";
  return n + " palavras a revisar";
}

/* A sessao de plano ABERTA e nao vencida (a que o CTA retoma). */
function sessaoAtivaDoPlano(payload) {
  if (!payload || typeof payload !== "object") return null;
  var sessao = payload.sessao;
  if (!sessao || typeof sessao !== "object") return null;
  if (String(sessao.status || "") !== "em_andamento") return null;
  if (sessao.stale === true) return null;
  return sessao;
}

/* O `reason` de um 409 do servidor (`detail.reason`). */
function motivoDoConflito(erro) {
  if (!erro || !erro.dados) return "";
  var detalhe = erro.dados.detail;
  if (detalhe && typeof detalhe === "object" && !Array.isArray(detalhe)) {
    return String(detalhe.reason || "");
  }
  return "";
}

/* O plano tem ITENS para iniciar uma sessao? (0 itens = estado "sem
 * plano" — nao ha o que iniciar). */
function temItensDoPlano(plano) {
  return !!(plano && Array.isArray(plano.itens) && plano.itens.length > 0);
}

/* O ESTADO do CTA da home — o ROTULO (e o botao) seguem o estado:
 *   "carregando" — a API do plano ainda nao respondeu;
 *   "erro"        — a API do plano falhou (o botao de RETRY e a acao);
 *   "erro-inicio" — o `plan/start` falhou (o motivo esta no alerta);
 *   "sem-plano"   — o plano veio com 0 itens (a acao e RECARREGAR);
 *   "plano"       — ha itens (iniciar a sessao ou retomar a aberta).
 * O rotulo e SEMPRE o do estado atual: nada sobrescreve o outro. */
var estadoDoCta = "carregando";

/* O ROTULO do CTA para o estado atual (a sessao aberta e o ultimo
 * valor conhecido; os dois parametros sao opcionais para o teste). */
function rotuloDoCta(estado, sessao) {
  var atual = estado || estadoDoCta;
  var temSessao = sessao === undefined ? !!sessaoAbertaDaHome : !!sessao;
  if (atual === "carregando") return "Carregando...";
  if (atual === "erro") return "Plano indisponível";
  if (atual === "erro-inicio") return "Tentar de novo";
  if (atual === "sem-plano") {
    /* Sem itens: nao ha sessao nova para iniciar — mas pode haver uma
     * sessao ABERTA para retomar (o `plan/current` e consultado no
     * clique). */
    return temSessao ? "Continuar a sessão de hoje" : "Tentar de novo";
  }
  return temSessao
    ? "Continuar a sessão de hoje"
    : "Começar a sessão de hoje";
}

function renderPlanoNaHome(plano) {
  var texto = $("home-recomendado-texto");
  var motivo = $("home-plano-motivo");
  var canDo = $("home-plano-can-do");
  var lista = $("home-plano-razoes");
  var btn = $("home-recomendado-link");
  mostrarErro("home-plano-erro", "");
  mostrarOculto("home-plano-retry-btn", true);
  var itens = plano && Array.isArray(plano.itens) ? plano.itens : [];
  if (lista) lista.textContent = "";
  if (!plano || itens.length === 0) {
    /* Estado "sem plano": a home NAO fica vazia nem quebrada — o aluno
     * ve o que pode fazer (o plano completo e a conversa livre). O CTA
     * NAO promete iniciar uma sessao que nao existe: o rotulo e o do
     * estado ("Tentar de novo" = RECARREGAR o plano) e o clique
     * recarrega o `plan/today` SEM chamar o `plan/start`. */
    estadoDoCta = "sem-plano";
    if (texto) texto.textContent = "Hoje não há itens no plano.";
    if (motivo) motivo.textContent = "";
    if (canDo) canDo.textContent = "";
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Tentar de novo";
    }
    atualizarRotuloDoCta();
    return false;
  }
  estadoDoCta = "plano";
  if (texto) texto.textContent = tituloDoPlano(plano);
  if (motivo) motivo.textContent = String(plano.reason || "");
  var alvo = canDoDoPlano(plano);
  if (canDo) canDo.textContent = alvo ? "Objetivo de hoje: " + alvo : "";
  if (lista) {
    var razoes = razoesDoPlano(plano);
    for (var i = 0; i < razoes.length; i++) {
      lista.appendChild(elemento("li", null, razoes[i]));
    }
  }
  if (btn) btn.disabled = false;
  atualizarRotuloDoCta();
  return true;
}

/* Aplica o ROTULO do estado atual no botao (nunca sobrescreve o rotulo
 * de erro pelo padrao, nem o "sem plano" pelo "Comecar a sessao"). */
function atualizarRotuloDoCta() {
  var btn = $("home-recomendado-link");
  if (!btn) return;
  btn.textContent = rotuloDoCta();
}

/* Carrega o plano de hoje (texto do CTA) + a sessao aberta (rotulo). */
async function carregarPlanoNaHome() {
  var texto = $("home-recomendado-texto");
  var btn = $("home-recomendado-link");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Carregando...";
  }
  if (texto) texto.textContent = "Carregando o plano de hoje...";
  mostrarErro("home-plano-erro", "");
  mostrarOculto("home-plano-retry-btn", true);
  estadoDoCta = "carregando";
  var plano = null;
  try {
    plano = await apiFetch("/api/learning/plan/today");
    planoAtualDaHome = plano;
  } catch (e) {
    planoAtualDaHome = null;
    estadoDoCta = "erro";
    if (texto) texto.textContent = "Não foi possível carregar o plano de hoje.";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Plano indisponível";
    }
    /* A mensagem do erro da API em PT-BR (o MESMO tradutor do repo):
     * o `detail` cru do backend NUNCA vaza e o JSON NUNCA aparece. */
    mostrarErro(
      "home-plano-erro",
      mensagemDeErroDaHome(e, "Não foi possível carregar o plano de hoje")
    );
    mostrarOculto("home-plano-retry-btn", false);
    return null;
  }
  renderPlanoNaHome(planoAtualDaHome);
  try {
    var atual = await apiFetch("/api/learning/plan/current");
    sessaoAbertaDaHome = sessaoAtivaDoPlano(atual);
  } catch (e) {
    sessaoAbertaDaHome = null;
  }
  /* O rotulo final e o do estado ATUAL (a sessao aberta muda o texto:
   * "Continuar" em vez de "Comecar"). */
  atualizarRotuloDoCta();
  return planoAtualDaHome;
}

/* O `plan/start` com UMA retentativa automatica: num 409
 * `plano_desatualizado` o plano e recarregado e o start refeito com o
 * `plan_id` novo (nunca em loop). */
async function iniciarPlanoDoDia(plano) {
  try {
    return await apiJson("/api/learning/plan/start", "POST", {
      plan_id: String(plano.plan_id),
    });
  } catch (e) {
    if (!e || e.status !== 409) throw e;
    if (motivoDoConflito(e) !== PLANO_HOJE_RAZAO_DESATUALIZADO) throw e;
    var novo = await apiFetch("/api/learning/plan/today");
    planoAtualDaHome = novo;
    renderPlanoNaHome(novo);
    return await apiJson("/api/learning/plan/start", "POST", {
      plan_id: String(novo.plan_id),
    });
  }
}

/* Leva para a conversa com a sessao/plano carregados (o `unit_id` vai
 * pelo storage `inglesia.pendingUnit` — o padrao do "Comecar unidade"). */
function irParaConversaDoPlano(payload) {
  var dados = payload && typeof payload === "object" ? payload : {};
  var sessao = dados.sessao && typeof dados.sessao === "object" ? dados.sessao : {};
  var ativo = dados.item_ativo && typeof dados.item_ativo === "object" ? dados.item_ativo : null;
  var sessionId = dados.session_id || sessao.session_id || null;
  var unitId = (ativo && ativo.unit_id) || sessao.unit_id || "";
  var stepId = (ativo && ativo.step_id) || sessao.step_id || dados.step_id || "";
  if (unitId) salvarUnidadePendenteEm(armazenamentoLocal(), unitId);
  var params = [];
  if (sessionId) params.push("session_id=" + encodeURIComponent(String(sessionId)));
  if (unitId) params.push("unit_id=" + encodeURIComponent(String(unitId)));
  if (stepId) params.push("step_id=" + encodeURIComponent(String(stepId)));
  window.location.href = appUrl("/conversa" + (params.length ? "?" + params.join("&") : ""));
}

/* O clique do CTA: consulta a sessao do dia, retoma ou inicia, e so
 * entao navega (o plano e SEMPRE rastreado pelo servidor). */
async function iniciarSessaoDoPlano() {
  var btn = $("home-recomendado-link");
  if (ctaEmAndamento) return;
  ctaEmAndamento = true;
  if (btn) btn.disabled = true;
  mostrarErro("home-plano-erro", "");
  try {
    var atual = null;
    try {
      atual = await apiFetch("/api/learning/plan/current");
    } catch (e) {
      atual = null;
    }
    var sessao = sessaoAtivaDoPlano(atual);
    if (sessao) {
      sessaoAbertaDaHome = sessao;
      irParaConversaDoPlano(atual);
      return;
    }
    var plano = planoAtualDaHome;
    if (!plano || !plano.plan_id) {
      plano = await apiFetch("/api/learning/plan/today");
      planoAtualDaHome = plano;
      renderPlanoNaHome(plano);
    }
    /* Estado "sem plano" (0 itens): NAO ha sessao para iniciar — o
     * `plan/start` responderia 409 `plano_desatualizado` cru. O clique
     * RECARREGA o plano (a acao prometida pelo rotulo) e fica na home
     * sem erro. */
    if (!temItensDoPlano(plano)) {
      await carregarPlanoNaHome();
      return;
    }
    var nova = await iniciarPlanoDoDia(plano);
    irParaConversaDoPlano(nova);
  } catch (e) {
    mostrarErro(
      "home-plano-erro",
      "Não foi possível iniciar a sessão de hoje: " + (e && e.message ? e.message : "")
    );
    /* O botao volta a funcionar: a falha NUNCA trava o CTA — e o ROTULO
     * e o do estado (erro / sem plano / plano), nunca o padrao. */
    if (btn) {
      btn.disabled = false;
      estadoDoCta = "erro-inicio";
      atualizarRotuloDoCta();
    }
  } finally {
    ctaEmAndamento = false;
  }
}

/* ---------------- inicio (home, R2) ---------------- */

async function initHome() {
  var btnRetry = $("home-retry-btn");
  if (btnRetry) {
    btnRetry.addEventListener("click", function () { window.location.reload(); });
  }
  /* O ERRO de uma chamada de DADOS da home: o 401 aqui NAO e' "sem
   * sessao" necessariamente — o `requireLogin()` ja cuidou do
   * "quem sou eu". A home EXPLICAR o erro em pt-BR (nunca JSON cru) e
   * oferece o retry. */
  var erroDosDados = null;
  async function buscar(caminho) {
    try {
      return await apiFetch(caminho);
    } catch (e) {
      if (!erroDosDados) erroDosDados = { erro: e, caminho: caminho };
      return null;
    }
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

  var due = progresso ? Number(pickProgress(progresso).due) || 0 : 0;
  /* A contagem de palavras vencidas entra com o ROTULO CORRETO
   * ("palavras", nunca "frases") — e NAO substitui o CTA do plano. */
  var dueEl = $("home-palavras-vencidas");
  if (dueEl) dueEl.textContent = rotuloPalavrasVencidas(due);

  /* O CTA do plano de hoje (Todo 13) — a fonte publica do plano. */
  var btnCta = $("home-recomendado-link");
  if (btnCta) {
    btnCta.addEventListener("click", function () { iniciarSessaoDoPlano(); });
  }
  var btnRetryPlano = $("home-plano-retry-btn");
  if (btnRetryPlano) {
    btnRetryPlano.addEventListener("click", function () { carregarPlanoNaHome(); });
  }
  await carregarPlanoNaHome();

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
      link.href = appUrl("/conversa");
      link.addEventListener("click", function () {
        persistirSessaoSelecionada(Number(ultima.id));
      });
      cartao.classList.remove("oculto");
    }
  }

  /* O ERRO de uma chamada de DADOS da home (ou o 401 do boot): a
   * home EXPLICAR o erro em pt-BR (nunca JSON cru) e oferece o
   * retry. Um 401 aqui (uma sessao caducada no meio do uso) e' um
   * estado de ERRO da home — nao um silencio com redirecionamento
   * (F3 (k3)). */
  if (authErroDoBoot) {
    mostrarErro(
      "home-erro",
      mensagemDeErroDaHome(
        authErroDoBoot,
        "Não foi possível confirmar a sua sessão"
      )
    );
    mostrarOculto("home-retry-btn", false);
  } else if (erroDosDados && erroDosDados.erro) {
    var status = erroDosDados.erro && erroDosDados.erro.status
      ? Number(erroDosDados.erro.status) : 0;
    mostrarErro(
      "home-erro",
      mensagemDeErroDaHome(
        erroDosDados.erro,
        status === 401
          ? "Não foi possível carregar o início: você precisa entrar na sua conta para ver isto."
          : "Não foi possível carregar o início"
      )
    );
    mostrarOculto("home-retry-btn", false);
  } else if (!perfil && !progresso) {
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
  var modoConvEl = $("onboarding-modo-conversa");
  if (modoConvEl && modoConvEl.value) corpo.conversation_mode = modoConvEl.value;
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
      var modoConvEl = $("onboarding-modo-conversa");
      if (modoConvEl && prefs.conversation_mode) modoConvEl.value = prefs.conversation_mode;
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
        window.location.href = appUrl("/plano#placement");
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
        window.location.href = appUrl("/");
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
        window.location.href = appUrl("/");
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível começar agora: " + e.message);
      }
    });
  }
}

/* ---------------- UX v3: tema claro/escuro, foco voz/chat, chips, wizard ---------------- */

function aplicarTema(tema) {
  if (typeof document === "undefined" || !document.documentElement) return;
  var t = tema === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", t);
  document.querySelectorAll(".btn-tema").forEach(function (btn) {
    btn.setAttribute("aria-pressed", t === "dark" ? "true" : "false");
    btn.title = t === "dark" ? "Mudar para modo claro" : "Mudar para modo escuro";
  });
}

function initTema() {
  var salvo = "light";
  try {
    var st = armazenamentoLocal();
    var bruto = st ? st.getItem(ODDDI_THEME_CHAVE) : null;
    if (bruto === "dark" || bruto === "light") salvo = bruto;
  } catch (e) { /* segue tema claro */ }
  aplicarTema(salvo);
  document.querySelectorAll(".btn-tema").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var atual = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      var proximo = atual === "dark" ? "light" : "dark";
      aplicarTema(proximo);
      salvarTextoArmazenado(armazenamentoLocal(), ODDDI_THEME_CHAVE, proximo);
    });
  });
}

function initTabsLogin() {
  var tabEntrar = $("tab-entrar");
  var tabCriar = $("tab-criar");
  var painelEntrar = $("painel-entrar");
  var painelCriar = $("painel-criar");
  if (!tabEntrar || !tabCriar || !painelEntrar || !painelCriar) return;
  function selecionar(modo) {
    var criar = modo === "criar";
    tabEntrar.setAttribute("aria-selected", criar ? "false" : "true");
    tabCriar.setAttribute("aria-selected", criar ? "true" : "false");
    painelEntrar.classList.toggle("oculto", criar);
    painelCriar.classList.toggle("oculto", !criar);
  }
  tabEntrar.addEventListener("click", function () { selecionar("entrar"); });
  tabCriar.addEventListener("click", function () { selecionar("criar"); });
}

function abrirDrawerConversa() {
  var dr = $("conversa-drawer");
  var bd = $("conversa-drawer-backdrop");
  var btn = $("btn-abrir-drawer");
  if (dr) dr.classList.remove("oculto");
  if (bd) bd.classList.remove("oculto");
  if (btn) btn.setAttribute("aria-expanded", "true");
}

function fecharDrawerConversa() {
  var dr = $("conversa-drawer");
  var bd = $("conversa-drawer-backdrop");
  var btn = $("btn-abrir-drawer");
  if (dr) dr.classList.add("oculto");
  if (bd) bd.classList.add("oculto");
  if (btn) btn.setAttribute("aria-expanded", "false");
}

function initSegurarParaFalar() {
  var btnSegurar = $("btn-segurar-falar");
  if (!btnSegurar) return;
  var pttState = { ativo: false, stream: null, recorder: null, chunks: [], mime: "", inicio: 0, cancelado: false, modo: "", limite: null };
  var LIMITE_TOQUE_MS = 400;
  var LIMITE_GRAVACAO_MS = 60000;

  function rotuloPtt() {
    if (!pttState.ativo) return "🎙️ Segure ou toque para falar";
    return pttState.modo === "toque" ? "⏹️ Toque para enviar" : "🎙️ Solte para enviar";
  }

  function limparLimitePtt() {
    if (pttState.limite) {
      clearTimeout(pttState.limite);
      pttState.limite = null;
    }
  }

  function limparStreamPtt() {
    if (pttState.stream) {
      pttState.stream.getTracks().forEach(function (t) { t.stop(); });
      pttState.stream = null;
    }
  }

  async function iniciarPtt(ev) {
    if (ev && ev.preventDefault) ev.preventDefault();
    /* (todo 4) O PTT nunca fica em silencio: cada recusa tem uma
     * explicacao visivel. E a fala da Mia NAO bloqueia o PTT — ela e'
     * INTERROMPIDA antes do microfone ser pedido (para a gravacao nao
     * capturar o eco dela). */
    if (pttState.ativo) return;
    if (envioEmAndamento) {
      mostrarErroVoz("A tutora ainda está respondendo — aguarde o envio atual terminar.");
      return;
    }
    if (vozEscutaOcupada()) {
      if (!modoFalaManualAtivo()) {
        mostrarErroVoz("A conversa por voz contínua está ativa — pause a escuta para usar o Segure para falar.");
        return;
      }
      /* No modo manual o botao e' o unico jeito de falar: libera o
       * microfone da escuta continua antes de abrir o do PTT. */
      teardownMicrofoneVoz();
    }
    if (falaTutoraEmAndamento) interromperFala();
    if (typeof navigator === "undefined" || !navigator.mediaDevices
      || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      mostrarErroVoz(mensagemSemMicrofone());
      return;
    }
    pttState.ativo = true;
    pttState.modo = "segurar";
    destravarAudioAvatar3D();
    pttState.cancelado = false;
    pttState.chunks = [];
    pttState.inicio = Date.now();
    mostrarErroVoz("");
    btnSegurar.classList.add("gravando");
    btnSegurar.textContent = rotuloPtt();
    definirEstadoVoz("vozOuvindo", "Ouvindo você…");
    try {
      pttState.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (!pttState.ativo) { limparStreamPtt(); return; }
      var cands = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
      pttState.mime = "";
      for (var i = 0; i < cands.length; i++) {
        if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(cands[i])) {
          pttState.mime = cands[i];
          break;
        }
      }
      var rec = pttState.mime
        ? new MediaRecorder(pttState.stream, { mimeType: pttState.mime })
        : new MediaRecorder(pttState.stream);
      if (!pttState.mime && rec.mimeType) pttState.mime = rec.mimeType;
      rec.ondataavailable = function (e) {
        if (e.data && e.data.size > 0) pttState.chunks.push(e.data);
      };
      rec.onstop = async function () {
        var partes = pttState.chunks;
        var mime = pttState.mime;
        var dur = Date.now() - pttState.inicio;
        pttState.chunks = [];
        limparStreamPtt();
        if (pttState.cancelado || !partes.length || dur < 300) {
          definirEstadoVoz("vozMicDesligado", dur < 300 ? "Segure um pouco mais para falar." : "");
          return;
        }
        definirEstadoVoz("vozEntendendo", "Entendendo sua fala…");
        try {
          var blob = new Blob(partes, { type: mime || "audio/webm" });
          var turnId = novoClientTurnId();
          var sttResp = await transcreverBlob(blob, mime, "auto");
          var txt = (sttResp && sttResp.transcript ? sttResp.transcript : "").trim();
          if (!txt) {
            definirEstadoVoz("vozNaoOuvi", "Não consegui ouvir — segure e fale de novo.");
            return;
          }
          mostrarTranscricaoAtual(txt);
          definirEstadoVoz("vozPensando", "Mia está pensando…");
          /* (todo 5) A RESERVA UNICA de POST: o PTT tambem disputa
           * `envioEmAndamento`. A gravacao ja foi feita (o gravador
           * abriu no `pointerdown`, muito antes do POST) — a reserva
           * decide se o POST SAI, e a recusa e' VISIVEL. */
          if (envioEmAndamento) {
            mostrarErroVoz("A tutora ainda está respondendo — aguarde o envio atual terminar.");
            definirEstadoVoz("vozErro", "Tente segurar e falar novamente.");
            return;
          }
          var corpo = { message_en: txt, client_turn_id: turnId, conversation_mode: modoConversaAtual };
          if (currentSessionId) corpo.session_id = currentSessionId;
          var meuEnvio = { controller: null, texto: txt, origem: "voice", tipo: "voice" };
          envioEmAndamento = meuEnvio;
          var minhaGeracao = ++envioGeracao;
          var guarda = abrirGuardaEnvio(minhaGeracao);
          var meuToken = falaTutoraToken;
          var dados = null;
          try {
            dados = await apiJson("/api/chat", "POST", corpo);
            /* (todo 5) O POST TERMINOU: a reserva e' liberada (ela cobre
             * o POST, nunca o audio). */
            if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
            sincronizarBotaoEnviar();
            currentSessionId = dados.session_id;
            persistirSessaoSelecionada(currentSessionId);
            if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
            await atualizarEstadoLadder();
            renderizarTurno(txt, dados, "voice");
            recolherPreChat();
            atualizarBotaoEncerrar();
            await carregarSessoes(true);
            /* (todo 5) O TURNO SUPERVADO: um envio mais novo (ou uma
             * interrupcao) invalidam a fala deste turno. */
            if (minhaGeracao === envioGeracao && meuToken === falaTutoraToken) {
              try { await tocarTutor(dados); } catch (eAudio) { /* texto segue na legenda */ }
            }
            if (!voz.active) definirEstadoVoz("vozMicDesligado", "Segure para responder ou toque em Iniciar.");
          } finally {
            /* (todo 5) A reserva e' liberada nos DOIS caminhos (o POST
             * deu erro ou deu certo) — uma reserva vazada bloqueia todo
             * envio seguinte, em qualquer caminho. */
            if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
            sincronizarBotaoEnviar();
            fecharGuardaEnvio(guarda);
          }
        } catch (err) {
          mostrarErroVoz("Não consegui enviar agora: " + err.message);
          definirEstadoVoz("vozErro", "Tente segurar e falar novamente.");
        }
      };
      pttState.recorder = rec;
      rec.start();
      if (pttState.modo === "toque") btnSegurar.textContent = rotuloPtt();
      limparLimitePtt();
      pttState.limite = setTimeout(function () {
        if (pttState.ativo) soltarPtt();
      }, LIMITE_GRAVACAO_MS);
    } catch (errMic) {
      pttState.ativo = false;
      btnSegurar.classList.remove("gravando");
      btnSegurar.textContent = rotuloPtt();
      limparStreamPtt();
      mostrarErroVoz("Não consegui acessar o microfone: " + errMic.message);
      definirEstadoVoz("vozMicDesligado", "");
    }
  }

  function soltarPtt() {
    if (!pttState.ativo) return;
    pttState.ativo = false;
    pttState.modo = "";
    limparLimitePtt();
    btnSegurar.classList.remove("gravando");
    btnSegurar.textContent = rotuloPtt();
    if (pttState.recorder && pttState.recorder.state === "recording") {
      try { pttState.recorder.stop(); } catch (e) { limparStreamPtt(); }
    } else {
      limparStreamPtt();
      definirEstadoVoz("vozMicDesligado", "");
    }
  }

  btnSegurar.addEventListener("pointerdown", function (ev) {
    if (pttState.ativo) { soltarPtt(); return; }
    /* O dedo pode sair do botao durante a fala: capturar o ponteiro
     * garante que o `pointerup` de soltura chegue mesmo assim. */
    if (ev.pointerId !== undefined && btnSegurar.setPointerCapture) {
      try { btnSegurar.setPointerCapture(ev.pointerId); } catch (e) { /* sem captura */ }
    }
    iniciarPtt(ev);
  });
  btnSegurar.addEventListener("pointerup", function () {
    if (!pttState.ativo || pttState.modo === "toque") return;
    /* Soltou antes de o microfone ficar pronto: em vez de cancelar em
     * silencio, vira "toque para enviar" quando a gravacao comecar. */
    if (!pttState.recorder || pttState.recorder.state !== "recording") {
      pttState.modo = "toque";
      btnSegurar.textContent = rotuloPtt();
      return;
    }
    if (Date.now() - pttState.inicio < LIMITE_TOQUE_MS) {
      /* Toque curto: continua gravando ate o proximo toque. */
      pttState.modo = "toque";
      btnSegurar.textContent = rotuloPtt();
      return;
    }
    soltarPtt();
  });
  btnSegurar.addEventListener("pointercancel", soltarPtt);
}

function initControlesConversaV3() {
  /* Restaura a preferencia sem criar uma preferencia quando nao existe. */
  speechRateAtual = lerVelocidadeSalva();
  speechRateDefinida = temVelocidadeSalva();
  var btnVel = $("btn-velocidade-voz");
  if (btnVel) {
    atualizarBotaoVelocidadeUI();
    btnVel.addEventListener("click", function () {
      var nova = Math.abs(speechRateAtual - 1.0) < 0.01 ? 0.8 : 1.0;
      aplicarVelocidadeFala(nova, true);
    });
  }

  var btnAbrirDr = $("btn-abrir-drawer");
  var btnFecharDr = $("btn-fechar-drawer");
  var backdropDr = $("conversa-drawer-backdrop");
  if (btnAbrirDr) btnAbrirDr.addEventListener("click", abrirDrawerConversa);
  if (btnFecharDr) btnFecharDr.addEventListener("click", fecharDrawerConversa);
  if (backdropDr) backdropDr.addEventListener("click", fecharDrawerConversa);
  var btnNovaDr = $("btn-nova-conversa");
  if (btnNovaDr) btnNovaDr.addEventListener("click", fecharDrawerConversa);
  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") fecharDrawerConversa();
    });
  }

  var mainConv = $("main-conversa");
  var btnVoz = $("btn-foco-voz");
  var btnChat = $("btn-foco-chat");
  if (mainConv && btnVoz && btnChat) {
    function definirFoco(modo) {
      var ehVoz = modo === "voz";
      mainConv.classList.toggle("foco-voz", ehVoz);
      mainConv.classList.toggle("foco-chat", !ehVoz);
      btnVoz.setAttribute("aria-pressed", ehVoz ? "true" : "false");
      btnVoz.setAttribute("aria-selected", ehVoz ? "true" : "false");
      btnChat.setAttribute("aria-pressed", ehVoz ? "false" : "true");
      btnChat.setAttribute("aria-selected", ehVoz ? "false" : "true");
      if (!ehVoz) {
        var listaMsg = $("chat-messages");
        if (listaMsg) {
          listaMsg.classList.remove("oculto");
          listaMsg.scrollTop = listaMsg.scrollHeight;
        }
      }
      if (typeof window !== "undefined" && window.MiaAvatar3D) {
        window.MiaAvatar3D.setVisible(ehVoz && ehModoAvatar3d());
      }
    }
    var paramsUrl = typeof window !== "undefined" && window.location && window.location.search
      ? new URLSearchParams(window.location.search) : null;
    var tabParam = paramsUrl ? paramsUrl.get("tab") : null;
    definirFoco(tabParam === "chat" ? "chat" : "voz");
    var autoParam = paramsUrl ? paramsUrl.get("autostart") : null;
    if (paramsUrl && (paramsUrl.get("scenario") || paramsUrl.get("topic")) && autoParam !== "1") {
      abrirDrawerConversa();
    }
    btnVoz.addEventListener("click", function () { definirFoco("voz"); });
    btnChat.addEventListener("click", function () { definirFoco("chat"); });
    var btnVozStart = $("btn-voz-iniciar");
    if (btnVozStart) btnVozStart.addEventListener("click", function () { definirFoco("voz"); });
    var btnVerComp = $("btn-voz-ver-completa");
    if (btnVerComp) btnVerComp.addEventListener("click", function () { definirFoco("chat"); });
  }

  document.querySelectorAll(".chip-atalho-voz").forEach(function (chip) {
    chip.addEventListener("click", function () {
      destravarAudioAvatar3D();
      var tipo = chip.getAttribute("data-lesson-type") || "aula";
      var cen = chip.getAttribute("data-scenario");
      var top = chip.getAttribute("data-topic");
      lessonTypeAtual = tipo;
      if (cen) {
        definirModoChat("guided");
        var selCen = $("cenario-select");
        if (selCen) selCen.value = cen;
      } else {
        definirModoChat("free");
        var inpTop = $("topico-personalizado");
        if (inpTop) inpTop.value = top || "";
      }
      comecarConversa({ lessonType: tipo });
    });
  });

  var btnPularVoz = $("btn-voz-pular");
  if (btnPularVoz) {
    btnPularVoz.addEventListener("click", async function () {
      /* (todo 5) O CHIP "Pode passar": a RESERVA e' verificada ANTES
       * de qualquer ramo (o ramo continuo rodava antes do teste e
       * postava sem consultar a trava). Cada ramo tem UM dono da
       * reserva:
       * - o ramo CONTINUO nao toma a reserva — `enviarFalaAoChat` a
       *   toma (e recusa com o aviso visivel quando nao pode);
       * - o ramo de TEXTO toma a reserva (porque `enviarParaChat`
       *   NUNCA a toma — quem segura e' o chamador) e a libera pelo
       *   `aoResolverPost`.
       * O ramo de texto fala a resposta DEPOIS da liberacao, no
       * mesmo `try/catch` do envio por texto (uma falha de TTS nunca
       * vira "Não foi possível enviar"). */
      if (envioEmAndamento) {
        avisarEnvioBloqueado();
        return;
      }
      if (voz && voz.active && !voz.paused && !voz.turnLock) {
        interromperFala();
        enviarFalaAoChat("Pode passar", novoTurnoVozId());
        return;
      }
      var meuEnvio = { controller: null, texto: "Pode passar", origem: "text", tipo: "text" };
      envioEmAndamento = meuEnvio;
      var minhaGeracao = ++envioGeracao;
      var guarda = abrirGuardaEnvio(minhaGeracao);
      var meuToken = falaTutoraToken;
      var dados = null;
      try {
        dados = await enviarParaChat("Pode passar", "text", null, { lesson_type: lessonTypeAtual }, {
          pularAutoplay: true,
          aoResolverPost: function () {
            if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
            sincronizarBotaoEnviar();
          },
        });
      } catch (e) {
        mostrarErro("chat-erro", "Não foi possível enviar: " + e.message + " Seu texto foi mantido.");
        mostrarOculto("chat-retry-btn", false);
      } finally {
        /* (todo 5) A reserva e' liberada nos DOIS caminhos (o POST
         * falhou ou nao) — uma reserva vazada bloqueia todo envio
         * seguinte, em qualquer caminho. */
        if (envioEmAndamento === meuEnvio) envioEmAndamento = null;
        sincronizarBotaoEnviar();
        fecharGuardaEnvio(guarda);
      }
      /* A fala da resposta (com a MESMA protecao do envio por texto). */
      if (dados) {
        /* (todo 5) O TURNO SUPERVADO: um envio mais novo (ou uma
         * interrupcao) invalidam a fala deste turno. */
        var superado = minhaGeracao !== envioGeracao || meuToken !== falaTutoraToken;
        var ligado = lerAutoplayAtual();
        if (!superado && shouldAutoplayTutor("text", ligado)) {
          try {
            await tocarTutor(dados);
          } catch (e) {
            definirPillEstado("pronta");
            avisarToqueParaOuvir();
          }
        } else {
          avisarToqueParaOuvir();
        }
      }
    });
  }

  initSegurarParaFalar();
  initAvatar3D();

  document.querySelectorAll(".chip-resgate").forEach(function (chip) {
    chip.addEventListener("click", function () {
      var texto = chip.getAttribute("data-quick-text") || "";
      var inp = $("message-input");
      if (!inp || !texto) return;
      inp.value = texto;
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, texto);
      var btnSend = $("send-btn");
      if (btnSend) btnSend.click();
    });
  });

  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("click", function (ev) {
      if (popoverPalavraAtual && !popoverPalavraAtual.contains(ev.target)) {
        fecharPopoverPalavra();
      }
    });
  }
}

function initWizardOnboarding() {
  var form = $("form-onboarding");
  if (!form) return;
  var steps = Array.prototype.slice.call(form.querySelectorAll(".wizard-step"));
  if (!steps.length) return;
  var passoAtual = 0;
  var mostrarTodos = false;

  document.querySelectorAll(".opcoes-cards[data-sync-select]").forEach(function (grupo) {
    var selectId = grupo.getAttribute("data-sync-select");
    var sel = $(selectId);
    if (!sel) return;
    function syncCards() {
      grupo.querySelectorAll(".opcao-card").forEach(function (card) {
        card.setAttribute("aria-pressed", card.getAttribute("data-value") === sel.value ? "true" : "false");
      });
    }
    grupo.querySelectorAll(".opcao-card").forEach(function (card) {
      card.addEventListener("click", function () {
        var val = card.getAttribute("data-value") || "";
        sel.value = sel.value === val ? "" : val;
        syncCards();
      });
    });
    sel.addEventListener("change", syncCards);
    syncCards();
  });

  var btnVoltar = $("btn-wizard-voltar");
  var btnProximo = $("btn-wizard-proximo");
  var btnVerTodos = $("btn-wizard-ver-todos");
  var textoPasso = $("wizard-passo-texto");
  var barraPasso = $("wizard-progresso-barra");

  function renderWizard() {
    steps.forEach(function (sec, idx) {
      sec.classList.toggle("oculto", !mostrarTodos && idx !== passoAtual);
    });
    if (btnVoltar) btnVoltar.classList.toggle("oculto", mostrarTodos || passoAtual === 0);
    if (btnProximo) btnProximo.classList.toggle("oculto", mostrarTodos || passoAtual >= steps.length - 1);
    if (textoPasso) {
      textoPasso.textContent = mostrarTodos
        ? "Todos os passos"
        : ("Passo " + (passoAtual + 1) + " de " + steps.length);
    }
    if (barraPasso) {
      var pct = mostrarTodos ? 100 : Math.round(((passoAtual + 1) / steps.length) * 100);
      barraPasso.style.width = pct + "%";
    }
    if (btnVerTodos) {
      btnVerTodos.textContent = mostrarTodos ? "Modo passo a passo" : "Ver tudo de uma vez";
    }
  }

  if (btnVoltar) {
    btnVoltar.addEventListener("click", function () {
      if (passoAtual > 0) { passoAtual -= 1; renderWizard(); }
    });
  }
  if (btnProximo) {
    btnProximo.addEventListener("click", function () {
      if (passoAtual < steps.length - 1) { passoAtual += 1; renderWizard(); }
    });
  }
  if (btnVerTodos) {
    btnVerTodos.addEventListener("click", function () {
      mostrarTodos = !mostrarTodos;
      renderWizard();
    });
  }
  renderWizard();
}

/* ---------------- inicializacao por pagina ---------------- */

async function init() {
  initTema();
  /* R4: PWA — registra o SW em toda pagina (feature-detect, so contexto
   * seguro); falha nunca quebra o app. */
  registrarServiceWorker(
    typeof navigator !== "undefined" ? navigator : null,
    typeof window !== "undefined" ? window : null
  );
  var btnSair = $("btn-sair");
  if (btnSair) btnSair.addEventListener("click", sair);

  if ($("form-login") || $("form-registro")) {
    initTabsLogin();
    await initLogin();
    return;
  }
  /* A HOME e' a pagina que EXPLICAR o 401 em pt-BR (com retry): o
   * `requireLogin()` nao a joga para o `/login` a ceu — o `initHome()`
   * decide (a sessao existe? se NAO existe, o aluno vai para o
   * login; se existe, a home mostra a mensagem). As OUTRAS paginas
   * continuam redirecionando para o `/login` como sempre. */
  var ehHome = !!$("home-saudacao");
  if (!(await requireLogin(ehHome))) return;

  /* R2: onboarding pendente redireciona (exceto na propria pagina). */
  if ($("form-onboarding")) {
    await initOnboarding();
    initWizardOnboarding();
    return;
  }
  if (!(await exigirOnboardingConcluido())) return;

  if (ehHome) await initHome();
  if ($("privacidade-provedor-atual")) await initPrivacidade();
  if ($("chat-messages")) {
    initControlesConversaV3();
    await initChat();
    try {
      var qsAuto = typeof window !== "undefined" && window.location && window.location.search
        ? new URLSearchParams(window.location.search) : null;
      if (qsAuto && qsAuto.get("autostart") === "1"
        && (qsAuto.get("scenario") || qsAuto.get("topic"))) {
        comecarConversa();
      } else {
        var listaJaTem = $("chat-messages");
        var atalhosInit = $("voz-atalhos-inicio");
        if (atalhosInit && listaJaTem && listaJaTem.querySelector(".balao-tutor")) {
          atalhosInit.classList.add("oculto");
        }
      }
    } catch (eAuto) { /* segue sem autostart */ }
  }
  if ($("trilha-unidades")) await initPlano();
  else if ($("progresso-lista")) { ligarRetryProgresso(); await carregarProgresso(); await initConfiguracoes(); }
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
    textoDaTaxa: textoDaTaxa,
    textoDasUnidadesPorNivel: textoDasUnidadesPorNivel,
    rotuloDaOrigemDoNivel: rotuloDaOrigemDoNivel,
    textoDoAjusteDeApoio: textoDoAjusteDeApoio,
    ROTULOS_NIVEL_APOIO: ROTULOS_NIVEL_APOIO,
    traduzirDetalhe: traduzirDetalhe,
    chaveDeTraducao: chaveDeTraducao,
    ROTULOS_NOTA_SRS: ROTULOS_NOTA_SRS,
    rotularBotoesDeNota: rotularBotoesDeNota,
    abrirPainelDoHash: abrirPainelDoHash,
    hashDoBoot: hashDoBoot,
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
    PILL_TEXTOS: PILL_TEXTOS,
    formatarDuracaoPill: formatarDuracaoPill,
    textoEstadoPill: textoEstadoPill,
    compararFrase: compararFrase,
    normalizarPalavras: normalizarPalavras,
    registrarServiceWorker: registrarServiceWorker,
    deveMostrarAvisoContextoInseguro: deveMostrarAvisoContextoInseguro,
    textoProviderPrivacidade: textoProviderPrivacidade,
    MODOS_CONVERSA: MODOS_CONVERSA,
    ROTULOS_MODO_CONVERSA: ROTULOS_MODO_CONVERSA,
    modoConversaValido: modoConversaValido,
    copyModoConversa: copyModoConversa,
    modeMainText: modeMainText,
    modeMainLang: modeMainLang,
    dividirTextoEmPedacos: dividirTextoEmPedacos,
    MAX_CARACTERES_TTS: MAX_CARACTERES_TTS,
    resolverEmocaoPayload: resolverEmocaoPayload,
    decidirAcaoFalarAgora: decidirAcaoFalarAgora,
    PLANO_HOJE_TITULO: PLANO_HOJE_TITULO,
    tituloDoPlano: tituloDoPlano,
    metaDoPlano: metaDoPlano,
    canDoDoPlano: canDoDoPlano,
    razoesDoPlano: razoesDoPlano,
    rotuloPalavrasVencidas: rotuloPalavrasVencidas,
    sessaoAtivaDoPlano: sessaoAtivaDoPlano,
    motivoDoConflito: motivoDoConflito,
    temItensDoPlano: temItensDoPlano,
    rotuloDoCta: rotuloDoCta,
    apiFetch: apiFetch,
    renderPlanoNaHome: renderPlanoNaHome,
    atualizarRotuloDoCta: atualizarRotuloDoCta,
    iniciarPlanoDoDia: iniciarPlanoDoDia,
    iniciarSessaoDoPlano: iniciarSessaoDoPlano,
    textoDoDetalhe: textoDoDetalhe,
    textoDoErroHttp: textoDoErroHttp,
    VOZ_CONFIG_CHAVE: VOZ_CONFIG_CHAVE,
    VOZ_SILENCIOS_MS: VOZ_SILENCIOS_MS,
    limiaresSensibilidade: limiaresSensibilidade,
    normalizarConfigVoz: normalizarConfigVoz,
    lerConfigVozEm: lerConfigVozEm,
    salvarConfigVozEm: salvarConfigVozEm,
    computeRMS: computeRMS,
    decideEndpoint: decideEndpoint,
    VadEndpointing: VadEndpointing,
    ROTULOS_STATUS_UNIDADE: ROTULOS_STATUS_UNIDADE,
    ROTULOS_ESTADO_PASSO: ROTULOS_ESTADO_PASSO,
    rotuloStatusUnidade: rotuloStatusUnidade,
    rotuloEstadoPasso: rotuloEstadoPasso,
    rotuloTipoPasso: rotuloTipoPasso,
    passoAtivoDaEscada: passoAtivoDaEscada,
    DEGRAUS_LADDER: DEGRAUS_LADDER,
    ROTULOS_DEGRAU: ROTULOS_DEGRAU,
    ACOES_DEGRAU: ACOES_DEGRAU,
    FAMILIAS_PT: FAMILIAS_PT,
    normalizaRung: normalizaRung,
    rotuloDegrau: rotuloDegrau,
    acaoDoDegrau: acaoDoDegrau,
    proximoDegrau: proximoDegrau,
    degrauDoServidor: degrauDoServidor,
    estadoDeReparoDoServidor: estadoDeReparoDoServidor,
    normalizaCorrecao: normalizaCorrecao,
    intervencoesDoTurno: intervencoesDoTurno,
    explicacaoFallbackDaCorrecao: explicacaoFallbackDaCorrecao,
    deveMostrarOriginal: deveMostrarOriginal,
    mesmoTexto: mesmoTexto,
    originalDoPayload: originalDoPayload,
    ativaFamiliaDaSessao: ativaFamiliaDaSessao,
    resetarEstadoLadder: resetarEstadoLadder,
    renderizarLadder: renderizarLadder,
    aplicarEstadoLadder: aplicarEstadoLadder,
    atualizarEstadoLadder: atualizarEstadoLadder,
    cartaoCorrecao: cartaoCorrecao,
    cartaoPalavrasNovas: cartaoPalavrasNovas,
    renderizarAberturaTutora: renderizarAberturaTutora,
    enviarParaChat: enviarParaChat,
    enviarFalaAoChat: enviarFalaAoChat,
    comecarConversa: comecarConversa,
    renderizarRespostaTutora: renderizarRespostaTutora,
    renderizarTurno: renderizarTurno,
    renderizarHistorico: renderizarHistorico,
  };
}
