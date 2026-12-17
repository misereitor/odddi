"""Testes do TODO 3 (plano `avatar-audio-bargein`, l.215-241): o controle
"Falar agora" nas DUAS abas da conversa.

O que estes testes provam (contrato estatico sobre o texto-fonte, o
padrao ja usado pelo repo — nao ha navegador headless aqui):

- (1) o botao da aba Voz existe com o id, o type, o title/aria-label e as
  classes `secundario btn-falar-agora oculto` exatos do plano;
- (2) o botao da aba Texto existe com o MESMO conjunto de atributos;
- (3) o CSS tem a regra `.btn-falar-agora` e NAO quebrou o
  `button.bloqueado-fala` (travado por tests/test_frontend.py:229);
- (4) **alcancabilidade**: o `#btn-falar-agora-texto` NAO e descendente do
  `<details id="voz-ou-digite">` — o compositor e colapsado durante a
  conversa continua (`iniciarConversaVoz` remove o atributo `open`), entao
  um botao dentro dele ficaria invisivel exatamente quando o aluno precisa
  dele (GAP-5 / IS-4);
- (5) **vinculo**: CADA um dos dois botoes carrega a classe
  `btn-falar-agora` — nao basta a string existir em algum lugar do arquivo;
- (6) as MUTACOES do HTML falham: remover o botao do Texto, devolver o
  botao do Texto para dentro do `<details>` e tirar a classe
  `btn-falar-agora` de um dos botoes — cada mutacao precisa fazer o
  contrato falhar (o teste e provado capaz de pegar o defeito).

Os ids (`#btn-falar-agora-voz` e `#btn-falar-agora-texto`) sao FIXOS: o
TODO 4 liga o mesmo handler nos dois.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"
CONVERSA_HTML = STATIC_DIR / "conversa.html"
STYLE_CSS = STATIC_DIR / "style.css"

# O title/aria-label fixo do plano: a palavra "Interromper" precisa
# sobreviver no HTML (tests/test_redesign3.py:447 trava o literal em
# `conversa.html`).
ROTULO = "Interromper a fala da Mia e falar agora"

# Atributos que o plano exige em CADA um dos dois botoes.
ESPERADO_ATRIBUTOS = {
    "type": "button",
    "title": ROTULO,
    "aria-label": ROTULO,
}

CLASSES_ESPERADAS = {"secundario", "btn-falar-agora", "oculto"}

ALVOS = ("btn-falar-agora-voz", "btn-falar-agora-texto")

# Tags que nunca recebem filhos (o HTML do repo e bem formado).
VAZIAS = frozenset(
    ("meta", "link", "br", "hr", "img", "input", "source", "area", "base",
     "col", "embed", "param", "track", "wbr")
)


# ------------------------------------------------------------------
# Parser: uma arvore minima de elementos (o repo nao tem dependencia
# de HTML parser e nao vamos adicionar uma).
# ------------------------------------------------------------------

class _No:
    """No da arvore: tag, atributos, filhos e pai."""

    def __init__(self, tag, attrs):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []
        self.parent = None

    def get(self, nome, padrao=None):
        return self.attrs.get(nome, padrao)

    @property
    def classes(self):
        return set(self.attrs.get("class", "").split())

    def iter_descendants(self):
        for filho in self.children:
            yield filho
            yield from filho.iter_descendants()

    def find_by_id(self, alvo):
        for no in self.iter_descendants():
            if no.get("id") == alvo:
                return no
        return None

    def ancestors(self):
        no = self.parent
        while no is not None:
            yield no
            no = no.parent

    def ids_dos_ancestrais(self):
        return [a.get("id") for a in self.ancestors()]

    def __repr__(self):  # pragma: no cover - so para depurar
        return "<%s id=%r>" % (self.tag, self.attrs.get("id"))


class _Coletor(HTMLParser):
    """Monta a arvore de elementos (ignora conteudo textual)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _No("#raiz", [])
        self.atual = self.root

    def handle_starttag(self, tag, attrs):
        no = _No(tag, attrs)
        no.parent = self.atual
        self.atual.children.append(no)
        if tag not in VAZIAS:
            self.atual = no

    def handle_startendtag(self, tag, attrs):
        no = _No(tag, attrs)
        no.parent = self.atual
        self.atual.children.append(no)

    def handle_endtag(self, tag):
        # Sobe ate fechar a tag correspondente (o HTML do repo e bem formado).
        no = self.atual
        while no is not None and no.tag != tag:
            no = no.parent
        if no is not None and no.parent is not None:
            self.atual = no.parent


def _arvore(texto):
    coletor = _Coletor()
    coletor.feed(texto)
    coletor.close()
    return coletor.root


def _html():
    return CONVERSA_HTML.read_text(encoding="utf-8")


def _css():
    return STYLE_CSS.read_text(encoding="utf-8")


def _botao(html, alvo):
    """Devolve o elemento <button> com o id pedido (ou None)."""
    no = _arvore(html).find_by_id(alvo)
    assert no is not None, "elemento #%s nao encontrado" % alvo
    assert no.tag == "button", "#%s deveria ser <button>, veio <%s>" % (alvo, no.tag)
    return no


def _afirmar_fora_do_compositor(html):
    """O contrato de alcancabilidade (usado no arquivo real e nas mutacoes)."""
    botao = _botao(html, "btn-falar-agora-texto")
    ids_dos_ancestrais = botao.ids_dos_ancestrais()
    assert "voz-ou-digite" not in ids_dos_ancestrais, (
        "#btn-falar-agora-texto nao pode estar dentro de <details "
        "id=\"voz-ou-digite\">: no modo continuo o compositor e colapsado e "
        "o botao ficaria invisivel. Ancestrais: %r" % ids_dos_ancestrais
    )
    assert "aba-texto-wrap" in ids_dos_ancestrais, (
        "#btn-falar-agora-texto precisa estar dentro de #aba-texto-wrap "
        "(ancestrais: %r)" % ids_dos_ancestrais
    )


# ------------------------------------------------------------------
# (1) Contrato de markup dos dois botoes
# ------------------------------------------------------------------

@pytest.mark.parametrize("alvo", ALVOS)
def test_botao_falar_agora_tem_o_contrato_do_plano(alvo):
    """Cada botao tem type, title, aria-label e as tres classes."""
    botao = _botao(_html(), alvo)
    for nome, valor in ESPERADO_ATRIBUTOS.items():
        assert botao.get(nome) == valor, (
            "#%s precisa de %s=%r (veio %r)" % (alvo, nome, valor, botao.get(nome))
        )
    assert CLASSES_ESPERADAS <= botao.classes, (
        "#%s precisa das classes %s (veio %s)"
        % (alvo, sorted(CLASSES_ESPERADAS), sorted(botao.classes))
    )


@pytest.mark.parametrize("alvo", ALVOS)
def test_botao_falar_agora_mostra_o_texto_visivel_e_a_aria_label(alvo):
    """O texto visivel e "🎙️ Falar agora" e a aria-label anuncia a acao."""
    html = _html()
    botao = _botao(html, alvo)
    assert botao.get("aria-label") == ROTULO
    achado = re.search(
        r'<button[^>]*id="%s"[^>]*>(.*?)</button>' % re.escape(alvo),
        html,
        re.DOTALL,
    )
    assert achado, "markup do botao #%s nao encontrado no texto" % alvo
    visivel = re.sub(r"<[^>]+>", "", achado.group(1)).strip()
    assert visivel == "🎙️ Falar agora", (
        "#%s deveria mostrar '🎙️ Falar agora' (veio %r)" % (alvo, visivel)
    )


def test_o_html_tem_os_marcadores_do_plano():
    """Presenca literal dos marcadores exigidos pelo plano."""
    html = _html()
    for marcador in (
        'id="btn-falar-agora-voz"',
        'id="btn-falar-agora-texto"',
        "Falar agora",
        'type="button"',
        'aria-label="Interromper a fala da Mia e falar agora"',
        "btn-falar-agora",
        "oculto",
    ):
        assert marcador in html, marcador


def test_o_antigo_botao_interromper_fala_saiu_do_html():
    """O id antigo sai (o TODO 4 troca o binding no app.js)."""
    assert 'id="btn-interromper-fala"' not in _html()


def test_a_palavra_interromper_sobrevive_no_html():
    """tests/test_redesign3.py:447 trava o literal "Interromper" no HTML."""
    assert "Interromper" in _html()


# ------------------------------------------------------------------
# (2) Contrato do CSS
# ------------------------------------------------------------------

def test_css_tem_a_regra_btn_falar_agora():
    css = _css()
    achado = re.search(
        r"(^|[,{\s])button\.btn-falar-agora\s*\{([^}]*)\}", css, re.MULTILINE | re.DOTALL
    )
    assert achado, "style.css precisa de uma regra para .btn-falar-agora"
    corpo = achado.group(2)
    assert "border-color" in corpo or "font-weight" in corpo, (
        "a regra .btn-falar-agora precisa priorizar o controle: %r" % corpo
    )


def test_css_preserva_o_bloqueio_de_fala():
    """tests/test_frontend.py:229 trava `button.bloqueado-fala`."""
    assert "button.bloqueado-fala" in _css()
    assert re.search(r"button\.bloqueado-fala\s*\{[^}]*opacity", _css(), re.DOTALL)


def test_css_preserva_a_regra_de_oculto():
    """`.oculto { display: none !important; }` e como o botao e escondido."""
    assert re.search(r"\.oculto\s*\{[^}]*display:\s*none\s*!important", _css(), re.DOTALL)


# ------------------------------------------------------------------
# (3) ALCANCABILIDADE: o botao do Texto nao pode estar dentro do
#     <details id="voz-ou-digite"> (que fica colapsado na conversa continua)
# ------------------------------------------------------------------

def test_botao_do_texto_nao_e_descendente_do_compositor_colapsado():
    _afirmar_fora_do_compositor(_html())


def _fim_correspondente(html, pos_abertura, tag):
    """Posicao do `</tag>` que fecha o elemento aberto em `pos_abertura`.

    Contabiliza a profundidade: `#aba-texto-wrap` tem `<section>` aninhados
    dentro dele, entao o primeiro `</section>` do arquivo NAO e o que fecha
    a aba de Texto.
    """
    abre = re.compile(r"<%s\b" % re.escape(tag))
    fecha = re.compile(r"</%s>" % re.escape(tag))
    profundidade = 0
    pos = pos_abertura
    while pos < len(html):
        proximo_abre = abre.search(html, pos)
        proximo_fecha = fecha.search(html, pos)
        if proximo_fecha is None:
            break
        if proximo_abre is not None and proximo_abre.start() < proximo_fecha.start():
            profundidade += 1
            pos = proximo_abre.end()
            continue
        profundidade -= 1
        if profundidade == 0:
            return proximo_fecha.start()
        pos = proximo_fecha.end()
    raise AssertionError("nao achei o </%s> que fecha a pos %d" % (tag, pos_abertura))


def test_botao_do_texto_vem_apos_o_details_e_antes_do_fim_da_aba_texto():
    """Posicao textual: depois do `</details>` e antes do `</section>`."""
    html = _html()
    pos_botao = html.index('id="btn-falar-agora-texto"')
    pos_details = html.index('<details class="cartao composer" id="voz-ou-digite"')
    pos_fim_details = _fim_correspondente(html, pos_details, "details")
    pos_aba = html.index('<section class="aba-texto-wrap" id="aba-texto-wrap"')
    pos_fim_aba = _fim_correspondente(html, pos_aba, "section")
    assert pos_fim_details < pos_botao < pos_fim_aba, (
        "#btn-falar-agora-texto deve ficar entre o </details> do compositor "
        "(pos %d) e o </section> de #aba-texto-wrap (pos %d); botao na pos %d"
        % (pos_fim_details, pos_fim_aba, pos_botao)
    )


def test_botao_do_voz_mora_no_dock_da_aba_voz():
    html = _html()
    botao = _botao(html, "btn-falar-agora-voz")
    ancestrais = botao.ids_dos_ancestrais()
    assert "voz-painel" in ancestrais, (
        "#btn-falar-agora-voz precisa morar na aba Voz (#voz-painel); "
        "ancestrais: %r" % ancestrais
    )
    assert "voz-ou-digite" not in ancestrais


# ------------------------------------------------------------------
# (4) VINCULO: CADA botao carrega a classe `btn-falar-agora`
# ------------------------------------------------------------------

@pytest.mark.parametrize("alvo", ALVOS)
def test_cada_botao_carrega_a_classe_btn_falar_agora(alvo):
    botao = _botao(_html(), alvo)
    assert "btn-falar-agora" in botao.classes, (
        "#%s precisa da classe btn-falar-agora (tem %r)" % (alvo, sorted(botao.classes))
    )


@pytest.mark.parametrize("alvo", ALVOS)
def test_cada_botao_carrega_a_classe_oculto(alvo):
    """Ambos nascem ocultos; o TODO 4 e quem liga/desliga."""
    botao = _botao(_html(), alvo)
    assert "oculto" in botao.classes, (
        "#%s precisa nascer com a classe oculto (tem %r)" % (alvo, sorted(botao.classes))
    )


# ------------------------------------------------------------------
# (5) MUTACOES: o contrato tem que pegar cada defeito
# ------------------------------------------------------------------

_LINHA_BOTAO_TEXTO = (
    '<div class="linha-acoes"><button type="button" id="btn-falar-agora-texto" '
    'class="secundario btn-falar-agora oculto" title="Interromper a fala da Mia e '
    'falar agora" aria-label="Interromper a fala da Mia e falar agora">'
    "🎙️ Falar agora</button></div>"
)

_BOTAO_HTML = (
    '<button type="button" id="btn-falar-agora-texto" class="secundario '
    'btn-falar-agora oculto" title="Interromper a fala da Mia e falar agora" '
    'aria-label="Interromper a fala da Mia e falar agora">'
    "🎙️ Falar agora</button>"
)


def test_mutacao_remover_o_botao_do_texto_faz_o_contrato_falhar():
    """QA de falha do plano: sem o botao do Texto o contrato NAO passa."""
    html = _html()
    assert _LINHA_BOTAO_TEXTO in html, "linha do botao do Texto nao encontrada"
    html_mutado = html.replace(_LINHA_BOTAO_TEXTO, "", 1)
    with pytest.raises(AssertionError):
        _botao(html_mutado, "btn-falar-agora-texto")
    with pytest.raises(AssertionError):
        _afirmar_fora_do_compositor(html_mutado)


def test_mutacao_botao_do_texto_dentro_do_details_faz_o_contrato_falhar():
    """O defeito exato: o botao de volta dentro do compositor colapsado."""
    html = _html()
    assert _LINHA_BOTAO_TEXTO in html, "linha do botao do Texto nao encontrada"
    html_mutado = html.replace(_LINHA_BOTAO_TEXTO, "", 1)
    pos_details = html_mutado.index('<details class="cartao composer" id="voz-ou-digite"')
    pos_fim_details = html_mutado.index("</details>", pos_details)
    html_mutado = (
        html_mutado[:pos_fim_details]
        + "      " + _BOTAO_HTML + "\n"
        + html_mutado[pos_fim_details:]
    )
    # A mutacao reproduz o defeito: o botao virou descendente do <details>.
    ancestrais = _botao(html_mutado, "btn-falar-agora-texto").ids_dos_ancestrais()
    assert "voz-ou-digite" in ancestrais, "a mutacao nao reproduziu o defeito"
    # ... e o contrato de alcancabilidade tem que falhar nela.
    with pytest.raises(AssertionError):
        _afirmar_fora_do_compositor(html_mutado)


def test_mutacao_tirar_a_classe_de_um_dos_botoes_faz_o_contrato_falhar():
    """O vinculo e por botao: tirar a classe de um deles tem de falhar."""
    for alvo in ALVOS:
        html = re.sub(
            r'(id="%s" class="secundario )btn-falar-agora( oculto")' % re.escape(alvo),
            r"\1\2",
            _html(),
            count=1,
        )
        assert html != _html(), "a mutacao nao mudou nada em #%s" % alvo
        botao = _botao(html, alvo)
        assert "btn-falar-agora" not in botao.classes
        with pytest.raises(AssertionError):
            assert "btn-falar-agora" in botao.classes


def test_mutacao_tirar_o_oculto_de_um_dos_botoes_faz_o_contrato_falhar():
    """O botao nasce oculto (a visibilidade e do TODO 4)."""
    for alvo in ALVOS:
        html = re.sub(
            r'(id="%s" class="secundario btn-falar-agora )oculto"' % re.escape(alvo),
            r"\1",
            _html(),
            count=1,
        )
        assert html != _html(), "a mutacao nao mudou nada em #%s" % alvo
        botao = _botao(html, alvo)
        assert "oculto" not in botao.classes
