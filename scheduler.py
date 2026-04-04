#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TALINE 2.0 — Scheduler de Campanhas
Dispara mensagens de reativação automaticamente nos horários configurados.
Grade: Seg-Sex 08:30 e 14:00 (35 leads cada), Sáb 08:15 (35 leads).
Bloqueio: 22:00-06:00. Sem envios no Domingo.
"""

import os
import time
import logging
from datetime import datetime, timedelta
import pytz

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

# Importar módulos internos
from integrations.notion_sync import (
    buscar_leads_para_campanha,
    registrar_envio,
    ler_configuracoes_cabine
)
from integrations.botconversa import enviar_mensagem_texto
from agents.taline import gerar_mensagem_abertura

logger = logging.getLogger(__name__)

TIMEZONE = pytz.timezone(os.environ.get("TALINE_TIMEZONE", "America/Belem"))


# ============================================================
# VERIFICAÇÕES DE SEGURANÇA
# ============================================================

def horario_permitido() -> bool:
    """Verifica se o horário atual permite envios (06:00-22:00)."""
    agora = datetime.now(TIMEZONE)
    hora = agora.hour
    return 6 <= hora < 22


def dia_permitido() -> bool:
    """Verifica se o dia atual permite envios (Seg-Sáb, sem Domingo)."""
    agora = datetime.now(TIMEZONE)
    return agora.weekday() != 6  # 6 = Domingo


# ============================================================
# EXECUÇÃO DO LOTE DE ENVIOS
# ============================================================

def executar_lote_envio(lote_id: str = "manual"):
    """
    Executa um lote de envios de campanha.
    Lê configurações da Cabine do Comandante antes de cada execução.
    """
    logger.info(f"[SCHEDULER] Iniciando lote '{lote_id}' — {datetime.now(TIMEZONE).strftime('%d/%m/%Y %H:%M')}")

    # Verificações de segurança
    if not horario_permitido():
        logger.warning("[SCHEDULER] Envio bloqueado: fora do horário permitido (06:00-22:00)")
        return

    if not dia_permitido():
        logger.warning("[SCHEDULER] Envio bloqueado: domingo não tem envios")
        return

    # Ler configurações da Cabine
    config = ler_configuracoes_cabine()

    if not config.get("envio_ativo", True):
        logger.info("[SCHEDULER] Envios pausados pela Cabine do Comandante")
        return

    max_lote = config.get("max_lote", 35)
    intervalo = config.get("intervalo_envio", 90)
    variacao = config.get("variacao_ativa", "A")

    logger.info(f"[SCHEDULER] Config: max={max_lote}, intervalo={intervalo}s, variação={variacao}")

    # Buscar leads elegíveis
    leads = buscar_leads_para_campanha(limite=max_lote, variacao=variacao)

    if not leads:
        logger.info("[SCHEDULER] Nenhum lead elegível para este lote")
        return

    enviados = 0
    erros = 0

    for lead in leads:
        try:
            # Verificar horário a cada envio (proteção extra)
            if not horario_permitido():
                logger.warning("[SCHEDULER] Horário bloqueado durante lote — interrompendo")
                break

            telefone = lead.get("telefone", "")
            if not telefone:
                continue

            # Verificar tentativas (máximo 7)
            tentativa_atual = lead.get("tentativa_atual", 0)
            if tentativa_atual >= 7:
                logger.debug(f"[SCHEDULER] Lead {lead.get('nome')} já atingiu 7 tentativas — pulando")
                continue

            # Gerar mensagem personalizada
            proxima_tentativa = tentativa_atual + 1
            mensagem = gerar_mensagem_abertura(lead, variacao)

            # Enviar via BotConversa
            resultado = enviar_mensagem_texto(telefone, mensagem)

            if resultado.get("sucesso"):
                # Registrar envio no Notion
                registrar_envio(
                    page_id=lead["page_id"],
                    tentativa=proxima_tentativa,
                    variacao=variacao,
                    mensagem_resumo=mensagem[:100]
                )
                enviados += 1
                logger.info(f"[SCHEDULER] ✅ Enviado para {lead.get('nome')} ({telefone}) — Tentativa {proxima_tentativa}/7")
            else:
                erros += 1
                logger.warning(f"[SCHEDULER] ❌ Falha ao enviar para {lead.get('nome')} ({telefone}): {resultado.get('erro')}")

            # Aguardar intervalo entre envios
            if enviados < len(leads):
                time.sleep(intervalo)

        except Exception as e:
            erros += 1
            logger.error(f"[SCHEDULER] Erro no lead {lead.get('nome', 'N/A')}: {e}")

    logger.info(f"[SCHEDULER] Lote '{lote_id}' concluído: {enviados} enviados, {erros} erros")
    return {"enviados": enviados, "erros": erros, "total": len(leads)}


# ============================================================
# CONFIGURAÇÃO DO SCHEDULER
# ============================================================

def criar_scheduler() -> BackgroundScheduler:
    """Cria e configura o scheduler com os horários da grade de envios."""
    scheduler = BackgroundScheduler(timezone=TIMEZONE)

    # Segunda a Sexta — 08:30 (lote manhã)
    scheduler.add_job(
        func=lambda: executar_lote_envio("manha"),
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=8,
            minute=30,
            timezone=TIMEZONE
        ),
        id="lote_manha",
        name="Lote Manhã (Seg-Sex 08:30)",
        replace_existing=True
    )

    # Segunda a Sexta — 14:00 (lote tarde)
    scheduler.add_job(
        func=lambda: executar_lote_envio("tarde"),
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=14,
            minute=0,
            timezone=TIMEZONE
        ),
        id="lote_tarde",
        name="Lote Tarde (Seg-Sex 14:00)",
        replace_existing=True
    )

    # Sábado — 08:15 (lote único)
    scheduler.add_job(
        func=lambda: executar_lote_envio("sabado"),
        trigger=CronTrigger(
            day_of_week="sat",
            hour=8,
            minute=15,
            timezone=TIMEZONE
        ),
        id="lote_sabado",
        name="Lote Sábado (08:15)",
        replace_existing=True
    )

    return scheduler


# ============================================================
# INICIALIZAÇÃO
# ============================================================

_scheduler = None


def iniciar_scheduler():
    """Inicia o scheduler em background."""
    global _scheduler
    if _scheduler and _scheduler.running:
        logger.info("[SCHEDULER] Scheduler já está rodando")
        return _scheduler

    _scheduler = criar_scheduler()
    _scheduler.start()

    jobs = _scheduler.get_jobs()
    logger.info(f"[SCHEDULER] Iniciado com {len(jobs)} jobs:")
    for job in jobs:
        logger.info(f"  - {job.name}: próximo disparo em {job.next_run_time}")

    return _scheduler


def parar_scheduler():
    """Para o scheduler graciosamente."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("[SCHEDULER] Scheduler parado")


def status_scheduler() -> dict:
    """Retorna status atual do scheduler."""
    global _scheduler
    if not _scheduler:
        return {"rodando": False, "jobs": []}

    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "nome": job.name,
            "proximo_disparo": str(job.next_run_time) if job.next_run_time else "N/A"
        })

    return {
        "rodando": _scheduler.running,
        "jobs": jobs,
        "horario_atual": datetime.now(TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        "envio_permitido": horario_permitido() and dia_permitido()
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Testando scheduler...")
    print(f"Horário permitido: {horario_permitido()}")
    print(f"Dia permitido: {dia_permitido()}")
    sched = iniciar_scheduler()
    print(f"Jobs configurados: {len(sched.get_jobs())}")
    for job in sched.get_jobs():
        print(f"  - {job.name}: {job.next_run_time}")
    parar_scheduler()
