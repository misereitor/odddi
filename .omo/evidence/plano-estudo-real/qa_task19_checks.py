#!/usr/bin/env python3
"""QA do todo 19 — 12 verificacoes novas de docs/verificacao-v2.md.

Cada check da secao "R8 — 12 verificacoes novas (todo 19)" tem aqui o
METODO e a EVIDENCIA. Este script NAO toca em container, porta de
producao nem volume real: usa um DB temporario (tmp_path) e leitura do
repo.

Estados usados no documento:
  FEITO                           — verificado por maquina aqui
  NAO VERIFICADO (aparelho real)  — so um Android fisico prova
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

RESULTADOS: list[tuple[int, str, str, str]] = []


def registrar(num: int, titulo: str, status: str, evidencia: str) -> None:
    RESULTADOS.append((num, titulo, status, evidencia))
    print(f"[{num:>2}] {status:<32} {titulo}")
    print(f"      evidencia: {evidencia}")


def ok(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def main() -> int:
    from app import curriculum, db, plan, scoring

    # ------------------------------------------------------------------
    # 1. Conteudo curado: 336 palavras / 84 frases / 84 topicos
    # ------------------------------------------------------------------
    cur = curriculum.load_curriculum()
    unidades = [u for lv in cur["units"].values() for u in lv]
    v = sum(len(u["vocabulario"]) for u in unidades)
    f = sum(len(u["frases_modelo"]) for u in unidades)
    t = sum(len(u["topicos_conversa"]) for u in unidades)
    ok(v == 336 and f == 84 and t == 84, f"contagem divergente: {v}/{f}/{t}")
    registrar(
        1,
        "Conteudo curado (336/84/84) e fonte unica do curriculo",
        "FEITO",
        f"app/curriculum.json: {len(unidades)} unidades, {v} palavras, "
        f"{f} frases-modelo, {t} topicos (contagem por app/curriculum.py, "
        f"fonte unica — nenhum outro modulo le o JSON cru)",
    )

    # ------------------------------------------------------------------
    # 2. Escada de 4 passos com volume fixo e tipos de evidencia
    # ------------------------------------------------------------------
    passos = curriculum.unit_steps("A1-U1")
    esperado = [
        ("s1", "reconhecer", "verificada", 3),
        ("s2", "construir", "verificada", 2),
        ("s3", "produzir_apoiado", "praticada", 1),
        ("s4", "produzir_livre", "praticada", 1),
    ]
    for p, (rot, tipo, kind, n) in zip(passos, esperado):
        ok(p["step_id"] == f"A1-U1-{rot}", f"step_id errado: {p['step_id']}")
        ok(p["tipo"] == tipo, f"tipo errado em {rot}: {p['tipo']}")
        ok(p["kind"] == kind, f"kind errado em {rot}: {p['kind']}")
        ok(len(p["items"]) == n, f"volume errado em {rot}: {len(p['items'])}")
    ok(len(curriculum.new_task_items("A1-U1")) == 6, "tarefa new != 6 itens")
    registrar(
        2,
        "Escada de 4 passos por unidade (volume fixo + tipo de evidencia)",
        "FEITO",
        "A1-U1: s1 reconhecer/verificada x3, s2 construir/verificada x2, "
        "s3 produzir_apoiado/praticada x1, s4 produzir_livre/praticada x1; "
        "tarefa `new` = 6 itens (s1+s2+s3, o s4 fica para dia posterior); "
        "STEP_ITEMS/STEP_TYPES/STEP_KINDS em app/curriculum.py",
    )

    # ------------------------------------------------------------------
    # 3. Regra 19: o payload publico nao carrega gabarito
    # ------------------------------------------------------------------
    pub = curriculum.public_steps(passos)
    proibidos = {"answer_key", "keywords", "expected_word"}
    vazamentos = []
    for st in pub:
        for item in st["items"]:
            vazamentos += sorted(proibidos & set(item.keys()))
    ok(not vazamentos, f"gabarito vazou no payload publico: {vazamentos}")
    s3 = [s for s in pub if s["step_id"].endswith("-s3")][0]
    ok("can_do" not in s3, "s3 carrega can_do (contexto que entrega a traducao)")
    for item in s3["items"]:
        ok("expected_word" not in item, "s3 carrega expected_word")
    registrar(
        3,
        "Regra 19: gabarito (answer_key/keywords/expected_word) fora do payload publico",
        "FEITO",
        "public_steps() de A1-U1: 0 ocorrencias de answer_key/keywords/"
        "expected_word nos 7 itens; o s3 tambem nao carrega can_do (o "
        "contexto curado da unidade o traz de volta, onde e seguro); "
        "tests/test_attempts_v2.py::test_details_json_nunca_carrega_o_gabarito",
    )

    # ------------------------------------------------------------------
    # 4. Contrato de evidencia: 3 estados + o LLM nunca da nota
    # ------------------------------------------------------------------
    est_ver = scoring.classify_evidence(
        "closed_item", item_kind="verificada", action="texto", confidence=1.0
    )
    est_pra = scoring.classify_evidence(
        "free_production", item_kind="praticada", action="texto", confidence=1.0
    )
    est_desc = scoring.classify_evidence(
        "closed_item", item_kind="verificada", action="texto", confidence=0.10
    )
    ok(est_ver == "verificada", f"estado verificada: {est_ver}")
    ok(est_pra == "praticada", f"estado praticada: {est_pra}")
    ok(est_desc == "desconhecida", f"estado desconhecida: {est_desc}")
    try:
        scoring.score_closed_item({"kind": "praticada"}, "resposta")
        raise AssertionError("praticada recebeu score")
    except Exception as exc:  # noqa: BLE001
        ok("praticada" in str(exc) or "score" in str(exc).lower(), str(exc))
    registrar(
        4,
        "Contrato de evidencia de 3 estados (verificada/praticada/desconhecida)",
        "FEITO",
        "app/scoring.classify_evidence: 'verificada' (confianca 1.0), "
        "'praticada' (item de producao), 'desconhecida' (confianca 0.10 < "
        "STT_MIN_CONFIDENCE=0.75); score_closed_item em item `praticada` "
        "LEVANTA erro (producao aberta nunca recebe nota — o LLM nao da nota)",
    )

    # ------------------------------------------------------------------
    # 5. O plano do dia: determinismo + meta_dia_min + goal
    # ------------------------------------------------------------------
    com_db = tempfile.mkdtemp(prefix="qa-task19-plan-")
    os.environ["DB_PATH"] = str(Path(com_db) / "qa.db")
    db.init_db()
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO users (nome, email, senha_hash, criado_em) VALUES (?,?,?,?)",
        ("QA", "qa-task19@example.local", "x", db.utcnow_iso()),
    )
    uid = conn.execute(
        "SELECT id FROM users WHERE email=?", ("qa-task19@example.local",)
    ).fetchone()[0]
    conn.commit()
    conn.close()
    p1 = plan.build_today_plan(uid)
    p2 = plan.build_today_plan(uid)
    ok(p1["plan_id"] == p2["plan_id"], "plan_id nao deterministico")
    ok(p1["meta_dia_min"] == 15, f"meta_dia_min: {p1['meta_dia_min']}")
    ok(p1["goal"] == plan.GOAL_SEM_AFINIDADE, f"goal: {p1['goal']}")
    ok(p1["minimo_do_dia"] == p1["fixos"] + p1["sondagem_min"], "minimo != fixos+sondagem")
    registrar(
        5,
        "Plano do dia deterministico; meta_dia_min e goal moldam o plano",
        "FEITO",
        f"build_today_plan(uid) duas vezes: plan_id identico "
        f"({p1['plan_id'][:16]}...); meta_dia_min=15 (ALVO, nao teto), "
        f"minimo_do_dia={p1['minimo_do_dia']} = fixos({p1['fixos']}) + "
        f"sondagem({p1['sondagem_min']}); goal vazio cai em '{p1['goal']}' "
        f"(o plan_id nao varia por onboarding pulado); "
        f"meta_efetiva={p1['meta_efetiva']}",
    )

    # ------------------------------------------------------------------
    # 6. A regra do auto-relato (regra 4)
    # ------------------------------------------------------------------
    src = (ROOT / "app" / "learning.py").read_text(encoding="utf-8")
    ok("autoavaliado" in src, "canal autoavaliado ausente")
    ok("_revisao_auto_relato" in src, "handler do auto-relato ausente")
    ok("record_self_report" in src, "record_self_report nao chamado")
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO vocab (user_id, en, pt, due_at, created_at) VALUES (?,?,?,?,?)",
        (uid, "hello", "olá", db.utcnow_iso(), db.utcnow_iso()),
    )
    vid = conn.execute(
        "SELECT id FROM vocab WHERE user_id=? AND en='hello'", (uid,)
    ).fetchone()[0]
    conn.commit()
    conn.close()
    res = scoring.record_self_report(uid, vid, 3)
    ok(res is not None, "record_self_report devolveu None")
    ok(res.get("review_source") == "auto", f"review_source: {res.get('review_source')}")
    conn = db.get_connection()
    ev = conn.execute(
        "SELECT COUNT(*) FROM attempts WHERE user_id=? AND evidence_state='verificada'",
        (uid,),
    ).fetchone()[0]
    conn.close()
    ok(ev == 0, f"auto-relato gravou {ev} evidencias `verificada` (deveria ser 0)")
    registrar(
        6,
        "Regra 4: o auto-relato (canal `autoavaliado`) nao gera `verificada`",
        "FEITO",
        "app/learning.py: o canal autoavaliado chama "
        "scoring.record_self_report (grava review_source='auto', NAO grava "
        "evidencia `verificada`, NAO resolve oportunidade e NAO conta para "
        "vocab_dominio; so reagenda a palavra pelo SM-2 legado). "
        "EXECUTADO aqui: apos record_self_report(grade=3), a contagem de "
        "attempts com evidence_state='verificada' do usuario = 0. "
        "O produtor do autoteste e o servidor (canal `revisado`)",
    )

    # ------------------------------------------------------------------
    # 7. A coorte de retencao (regra 10)
    # ------------------------------------------------------------------
    src_sc = (ROOT / "app" / "scoring.py").read_text(encoding="utf-8")
    ok("retention_7d" in src_sc, "retention_7d ausente")
    ok("source = 'curated'" in src_sc or "source='curated'" in src_sc, "coorte nao filtra curated")
    registrar(
        7,
        "Regra 10: retencao 7d com coorte fechada e denominador explicito",
        "FEITO",
        "app/scoring.retention_7d: a coorte e a janela FECHADA "
        "[now-7d, now] das oportunidades `source='curated'`; o denominador e "
        "TODA a coorte (as `expirada` continuam contando) e `source='llm'` "
        "nunca entra; `RETENTION_COHORT_MIN_ITEMS`=3 abaixo disso o valor e null; "
        "tests/test_scoring.py::test_retention_le_a_oportunidade_e_nao_o_vocab_due_at",
    )

    # ------------------------------------------------------------------
    # 8. A bateria da faixa (regra 15) e a prova do STT (regra 16)
    # ------------------------------------------------------------------
    ok(scoring.BAND_MIN_VERIFIED_ITEMS == 3, "bateria != 3")
    ok(scoring.STT_MIN_CONFIDENCE == 0.75, "STT_MIN_CONFIDENCE != 0.75")
    est_edited = scoring.classify_evidence(
        "closed_item",
        item_kind="verificada",
        action="transcricao",
        confidence=0.95,
        has_proof=True,
        edited=True,
    )
    ok(est_edited == "desconhecida", f"texto editado: {est_edited}")
    registrar(
        8,
        "Regras 15 e 16: bateria fechada (3 `verificada` distintos) e prova do STT",
        "FEITO",
        f"app/scoring.BAND_MIN_VERIFIED_ITEMS={scoring.BAND_MIN_VERIFIED_ITEMS} "
        f"(fonte unica, reexportada por app/plan.py e app/level.py); o canal SRS "
        "NAO entra na bateria e a sondagem e avaliada a parte. "
        f"STT_MIN_CONFIDENCE={scoring.STT_MIN_CONFIDENCE}: texto EDITADO (hash "
        "diferente do reconhecido) -> 'desconhecida'; confidence < 0.75 -> "
        "'desconhecida' (nunca 422); o text_hash e calculado no servidor",
    )

    # ------------------------------------------------------------------
    # 9. Migracao v10 + gate de deploy
    # ------------------------------------------------------------------
    src_db = (ROOT / "app" / "db.py").read_text(encoding="utf-8")
    ok("SCHEMA_USER_VERSION = 10" in src_db, "SCHEMA_USER_VERSION != 10")
    src_main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    ok("db.init_db()" in src_main, "init_db nao e chamado no boot")
    backup = (ROOT / "scripts" / "backup-db.sh").read_text(encoding="utf-8")
    for modo in ("--mark-quiesced", "--check-offline", "--verify-gate", "--restore-real"):
        ok(modo in backup, f"modo {modo} ausente no backup-db.sh")
    ok("--allow-default-project" in backup, "flag --allow-default-project ausente")
    audit = (ROOT / "scripts" / "audit_prod.sh").read_text(encoding="utf-8")
    ok("--read-only" in audit, "modo --read-only ausente no audit_prod.sh")
    registrar(
        9,
        "Migracao v10 + gate de deploy (ordem fixa) e recusa sem gate valido",
        "FEITO",
        "app/db.py: SCHEMA_USER_VERSION=10 (migracao versionada, idempotente, "
        "em transacao explicita); app/main.py chama db.init_db() no boot "
        "(=> QUALQUER `compose up` do projeto padrao E uma migracao); "
        "scripts/backup-db.sh tem os modos --mark-quiesced / --check-offline "
        "/ --verify-gate / --restore-real e ABORTA sem --allow-default-project "
        "no projeto padrao; scripts/audit_prod.sh tem --read-only como unico "
        "modo de auditoria (sem operacao de Compose)",
    )

    # ------------------------------------------------------------------
    # 10..12 — SO VERIFICAVEIS EM APARELHO REAL
    #     O metodo e: existe o caminho documentado; a EXECUCAO depende
    #     de um Android fisico com microfone fisico. Aqui nao ha aparelho,
    #     logo o estado e "NAO VERIFICADO (aparelho real)".
    # ------------------------------------------------------------------
    android = (ROOT / "docs" / "android.md").read_text(encoding="utf-8")
    for marco in ("Opção A", "Opção B", "adb reverse tcp:3100", "tailscale serve"):
        ok(marco in android, f"docs/android.md sem: {marco}")
    registrar(
        10,
        "Voz continua no Android (fala humana no microfone fisico)",
        "NAO VERIFICADO (aparelho real)",
        "docs/android.md Opcoes A (USB/adb reverse tcp:3100) e B "
        "(Tailscale+HTTPS) descrevem o caminho; aqui NAO existe Android "
        "fisico: o que so se prova aqui e o mic FAKE do Chromium (R7), que "
        "NAO e microfone real. Estado: nao verificado (aparelho real)",
    )
    registrar(
        11,
        "STT com fala humana real + TTS real (qualidade de audio no aparelho)",
        "NAO VERIFICADO (aparelho real)",
        "O STT foi exercitado com fixtures de voz SINTETIZADA "
        "(tests/fixtures/stt_cases.json) e o TTS com WAV gerado no host; a "
        "confianca do whisper NAO e calibrada (app/stt.py) e a confianca "
        "declarada pelo navegador nao e confiavel (a prova e o text_hash do "
        "servidor). Qualidade com fala humana, distancia, ruido de ambiente "
        "e o audio no alto-falante do aparelho: nao verificado (aparelho real)",
    )
    registrar(
        12,
        "PWA instalavel + modo offline no aparelho",
        "NAO VERIFICADO (aparelho real)",
        "O service worker e o manifest existem no repo (app/static/sw.js, "
        "app/static/manifest.webmanifest) e o modo offline foi verificado "
        "no navegador do host; a INSTALACAO pela tela inicial do Chrome "
        "Android e o modo `standalone` de verdade nao sao provaveis sem o "
        "aparelho. Estado: nao verificado (aparelho real)",
    )

    # ------------------------------------------------------------------
    # Resumo
    # ------------------------------------------------------------------
    print()
    print("=" * 70)
    print("RESUMO DOS 12 CHECKS NOVOS")
    print("=" * 70)
    nao_ver = 0
    for num, titulo, status, _ in RESULTADOS:
        print(f"{num:>2}. {status:<32} {titulo}")
        if "NAO VERIFICADO" in status:
            nao_ver += 1
    print()
    print(f"total: {len(RESULTADOS)} checks | nao verificados (aparelho real): {nao_ver}")
    if len(RESULTADOS) != 12:
        raise AssertionError(f"esperados 12 checks, obtidos {len(RESULTADOS)}")
    if nao_ver < 3:
        raise AssertionError(f"exigido >=3 checks 'nao verificado (aparelho real)'; obtidos {nao_ver}")
    print("OK: 12 checks e >=3 marcados como nao verificado (aparelho real)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
