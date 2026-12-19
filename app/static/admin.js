/* Painel /admin: consumo de LLM/TTS/STT do usuario mestre. */
(function () {
  "use strict";

  var diasEl = document.getElementById("admin-dias");
  var erroEl = document.getElementById("admin-erro");

  function fmtTempo(segundos) {
    var s = Number(segundos) || 0;
    if (s < 60) return s.toFixed(1) + " s";
    var min = Math.floor(s / 60);
    if (min < 60) return min + " min " + Math.round(s % 60) + " s";
    return Math.floor(min / 60) + " h " + (min % 60) + " min";
  }

  function celula(texto, classe) {
    var td = document.createElement("td");
    td.textContent = texto;
    if (classe) td.className = classe;
    return td;
  }

  function preencher(id, itens, colunas) {
    var corpo = document.getElementById(id);
    if (!corpo) return;
    corpo.textContent = "";
    if (!itens.length) {
      var tr = document.createElement("tr");
      var td = celula("Nenhum registro no período.", "num");
      td.colSpan = colunas;
      tr.appendChild(td);
      corpo.appendChild(tr);
      return;
    }
    itens.forEach(function (item) {
      var tr = document.createElement("tr");
      tr.appendChild(celula(item.kind || item.dia || ""));
      if (id === "admin-modelo-linhas") {
        tr.appendChild(celula(item.provider || ""));
        tr.appendChild(celula(item.model || ""));
      }
      tr.appendChild(celula(String(item.chamadas), "num"));
      tr.appendChild(celula(fmtTempo(item.segundos), "num"));
      tr.appendChild(celula(String(item.falhas), "num"));
      corpo.appendChild(tr);
    });
  }

  function mostrarErro(msg) {
    if (!erroEl) return;
    erroEl.textContent = msg || "";
    erroEl.classList.toggle("oculto", !msg);
  }

  function carregar() {
    var dias = diasEl ? diasEl.value : "30";
    mostrarErro("");
    fetch("/api/admin/usage?days=" + encodeURIComponent(dias), { credentials: "same-origin" })
      .then(function (resp) {
        if (resp.status === 403) throw new Error("Acesso restrito ao usuário mestre.");
        if (resp.status === 401) {
          window.location.href = "/login";
          throw new Error("Faça login para continuar.");
        }
        if (!resp.ok) throw new Error("Não foi possível carregar o uso (" + resp.status + ").");
        return resp.json();
      })
      .then(function (dados) {
        var totais = dados.totais || {};
        document.getElementById("admin-total-chamadas").textContent = String(totais.chamadas || 0);
        document.getElementById("admin-total-tempo").textContent = fmtTempo(totais.segundos);
        document.getElementById("admin-total-falhas").textContent = String(totais.falhas || 0);
        document.getElementById("admin-mestre").textContent = dados.mestre || "";
        preencher("admin-tipo-linhas", dados.por_tipo || [], 4);
        preencher("admin-modelo-linhas", dados.por_modelo || [], 6);
        preencher("admin-dia-linhas", dados.por_dia || [], 4);
      })
      .catch(function (e) {
        mostrarErro(e.message);
      });
  }

  var sair = document.getElementById("btn-sair");
  if (sair) {
    sair.addEventListener("click", function () {
      fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" })
        .finally(function () { window.location.href = "/login"; });
    });
  }
  if (diasEl) diasEl.addEventListener("change", carregar);
  carregar();
})();
