"""Testes da fundação do currículo por módulos (Master English Fast)."""

from app import apostila as c


def test_modulo_1_da_apostila_existe_com_teoria_e_pratica():
    m = c.modulo_por_id("1")
    assert m is not None
    assert m.titulo == "Indefinite Articles"
    assert m.nivel == 1
    assert m.teoria and m.regras and m.exemplos
    assert len(m.pratica) >= 5
    assert sum(1 for p in m.pratica if p.resposta) >= 5


def test_mapa_tem_os_32_modulos_na_ordem_da_apostila():
    assert len(c.MAPA) == 32
    assert c.MAPA[0][1] == "Indefinite Articles"
    assert c.MAPA[-1][1] == "Possessive Nouns"


def test_niveis_seguem_a_ordem_do_duolingo():
    assert c.nivel_do_modulo("1") == 1
    assert c.nivel_do_modulo(str(c.NIVEL_MODULOS)) == 1
    assert c.nivel_do_modulo(str(c.NIVEL_MODULOS + 1)) == 2


def test_prompt_do_modulo_inclui_teoria_regras_e_pratica():
    p = c.prompt_do_modulo("1")
    assert "Indefinite Articles" in p
    assert "an" in p and "a" in p
    assert "prática" in p.lower() or "pratique" in p.lower()
    assert c.prompt_do_modulo("999") == ""
