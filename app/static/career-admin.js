(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var catalog = { levels: [], units: [], lessons: [] };
  var revisions = [];
  var status = $("carreira-admin-status");
  var type = $("carreira-tipo"), existing = $("carreira-existente");
  var lesson = $("carreira-aula"), version = $("carreira-versao");

  async function request(path, options) {
    var response = await fetch("/api/admin/career" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" }
    }, options || {}));
    var data = await response.json().catch(function () { return {}; });
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Não foi possível concluir a operação.");
    return data;
  }
  function message(text) { status.textContent = text; }
  function option(value, label) {
    var node = document.createElement("option");
    node.value = value; node.textContent = label; return node;
  }
  function selectItems(select, items, placeholder, selected) {
    select.textContent = "";
    select.appendChild(option("", placeholder));
    items.forEach(function (item) { select.appendChild(option(item.id, item.title + " (" + item.id + ")" + (item.archived ? " — arquivado" : ""))); });
    select.value = selected || "";
  }
  function fillExisting() {
    var item = catalog[type.value].find(function (entry) { return entry.id === existing.value; });
    $("carreira-id").value = item ? item.id : "";
    $("carreira-id").readOnly = !!item;
    $("carreira-pai").value = item ? (item.level_id || item.unit_id || "") : "";
    $("carreira-pai").disabled = type.value === "levels";
    $("carreira-nome").value = item ? item.title : "";
    $("carreira-ordem").value = item ? item.position : 0;
    $("carreira-arquivado").checked = item ? !!item.archived : false;
  }
  async function refresh() {
    var oldEntity = existing.value, oldLesson = lesson.value;
    catalog = await request("");
    selectItems(existing, catalog[type.value], "Novo item", oldEntity);
    selectItems(lesson, catalog.lessons, "Selecione", oldLesson);
    fillExisting();
  }
  async function loadVersions(selected) {
    revisions = lesson.value ? await request("/lessons/" + encodeURIComponent(lesson.value) + "/revisions") : [];
    version.textContent = "";
    version.appendChild(option("", "Novo rascunho"));
    var item = catalog.lessons.find(function (entry) { return entry.id === lesson.value; });
    revisions.forEach(function (rev) {
      version.appendChild(option(String(rev.id), "#" + rev.id + " — " + rev.created_at +
        (item && item.published_revision_id === rev.id ? " — publicada" : " — salva")));
    });
    version.value = selected ? String(selected) : "";
    if (version.value) showVersion();
  }
  function showVersion() {
    var selected = revisions.find(function (entry) { return String(entry.id) === version.value; });
    if (selected) $("carreira-conteudo").value = JSON.stringify(selected.content, null, 2);
  }
  function fail(error) { message(error.message || "Erro ao carregar a carreira."); }
  type.addEventListener("change", function () {
    selectItems(existing, catalog[type.value], "Novo item", "");
    fillExisting();
  });
  existing.addEventListener("change", fillExisting);
  lesson.addEventListener("change", function () { loadVersions().catch(fail); });
  version.addEventListener("change", showVersion);
  $("carreira-entidade-form").addEventListener("submit", async function (event) {
    event.preventDefault();
    try {
      var id = $("carreira-id").value.trim();
      await request("/" + type.value + "/" + encodeURIComponent(id), {
        method: "PUT", body: JSON.stringify({
          title: $("carreira-nome").value, position: Number($("carreira-ordem").value),
          parent_id: type.value === "levels" ? null : $("carreira-pai").value.trim(),
          archived: $("carreira-arquivado").checked
        })
      });
      await refresh();
      existing.value = id; fillExisting();
      message("Item salvo.");
    } catch (error) { fail(error); }
  });
  $("carreira-salvar-versao").addEventListener("click", async function () {
    try {
      if (!lesson.value) throw new Error("Selecione uma aula.");
      var content;
      try { content = JSON.parse($("carreira-conteudo").value); }
      catch (_) { throw new Error("O conteúdo deve ser um JSON válido."); }
      var result = await request("/lessons/" + encodeURIComponent(lesson.value) + "/revisions", {
        method: "POST", body: JSON.stringify({ content: content })
      });
      await loadVersions(result.id);
      message("Rascunho salvo como versão #" + result.id + ".");
    } catch (error) { fail(error); }
  });
  $("carreira-publicar").addEventListener("click", async function () {
    try {
      if (!lesson.value || !version.value) throw new Error("Selecione uma aula e uma versão salva.");
      await request("/lessons/" + encodeURIComponent(lesson.value) + "/revisions/" + encodeURIComponent(version.value) + "/publish", { method: "POST" });
      var selected = version.value;
      await refresh(); await loadVersions(selected);
      message("Versão publicada.");
    } catch (error) { fail(error); }
  });
  refresh().catch(fail);
})();
