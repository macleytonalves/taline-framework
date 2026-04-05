import time
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TALINE 2.2 — Servidor Principal FastAPI v2.2
Melhorias:
  - Transcrição de áudio salva no card do Notion (campo Resumo IA)
  - Alerta automático via WhatsApp para Fabrício e Macleyton quando lead é qualificado
"""
import os
import logging
import json
from datetime import datetime
from typing import Optional, Dict, Any
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse
import asyncio
import pytz
BELEM_TZ = pytz.timezone("America/Belem")
import random
import uvicorn
from dotenv import load_dotenv

load_dotenv("/root/taline-sdr/.env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("/root/taline-sdr/logs/taline.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("taline.main")

from integrations.notion_sync import registrar_interacao_timeline, buscar_lead_por_telefone, criar_lead_novo, atualizar_lead, marcar_lead_qualificado, marcar_lead_aborrecido, ler_configuracoes_cabine
from integrations.botconversa import (
    processar_webhook,
    enviar_mensagem_texto,
    enviar_audio_tts,
    formatar_nome
)
from agents.taline import (
    processar_mensagem,
    transcrever_audio,
    analisar_foto_ambiente,
    detectar_aborrecimento,
    gerar_resumo_conversa
)
from scheduler import iniciar_scheduler, parar_scheduler, status_scheduler, executar_lote_envio

# ============================================================
# CONFIGURAÇÕES DE ALERTA — GERENTE E CEO
# ============================================================
GERENTE_FABRICIO = os.environ.get("GERENTE_TELEFONE", "559198177261")
CEO_MACLEYTON    = os.environ.get("CEO_TELEFONE",     "5591984070470")

# ============================================================
# ARMAZENAMENTO DE HISTÓRICO (em memória)
# ============================================================
historicos: Dict[str, list] = {}
MAX_HISTORICO = 20

def obter_historico(telefone: str) -> list:
    return historicos.get(telefone, [])

def adicionar_ao_historico(telefone: str, role: str, content: str):
    if telefone not in historicos:
        historicos[telefone] = []
    historicos[telefone].append({"role": role, "content": content})
    if len(historicos[telefone]) > MAX_HISTORICO:
        historicos[telefone] = historicos[telefone][-MAX_HISTORICO:]

# ============================================================
# LIFECYCLE
# ============================================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🛸 TALINE 2.0 iniciando...")
    scheduler_enabled = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"
    if scheduler_enabled:
        iniciar_scheduler()
        logger.info("✅ Scheduler de campanhas ativo")
    else:
        logger.info("⏸️ Scheduler SUSPENSO por configuração (SCHEDULER_ENABLED=false)")
    yield
    logger.info("🛑 TALINE 2.0 encerrando...")
    if scheduler_enabled:
        parar_scheduler()

app = FastAPI(
    title="Taline 2.0 — SDR Autônomo",
    description="Agente SDR autônomo para reativação de leads Italinea via WhatsApp",
    version="2.1.0",
    lifespan=lifespan
)

# ============================================================
# ALERTA DE LEAD QUALIFICADO — FABRÍCIO + MACLEYTON
# ============================================================
def disparar_alerta_lead_qualificado(
    nome_lead: str,
    telefone_lead: str,
    resumo: str,
    score: int,
    page_id: str
):
    """
    Envia alerta via WhatsApp para o Gerente Fabrício e cópia para Macleyton
    quando a Taline identifica um lead com perfil para avançar.
    """
    # Montar link direto do card no Notion
    page_id_clean = page_id.replace("-", "")
    link_notion = f"https://www.notion.so/{page_id_clean}"

    mensagem_fabricio = (
        f"🎯 *LEAD QUALIFICADO — AÇÃO NECESSÁRIA*\n\n"
        f"👤 *Lead:* {nome_lead}\n"
        f"📱 *WhatsApp:* {telefone_lead}\n"
        f"⭐ *Score IA:* {score}/100\n\n"
        f"📋 *Resumo da conversa:*\n{resumo}\n\n"
        f"🔗 *Card no Notion:*\n{link_notion}\n\n"
        f"_Taline identificou perfil de compra. Entre em contato agora!_ 🚀"
    )

    mensagem_macleyton = (
        f"📊 *[CÓPIA] Lead Qualificado — Taline 2.0*\n\n"
        f"👤 *Lead:* {nome_lead} | Score: {score}/100\n"
        f"📱 *Tel:* {telefone_lead}\n"
        f"👔 *Gerente acionado:* Fabrício\n\n"
        f"🔗 {link_notion}"
    )

    try:
        resultado_f = enviar_mensagem_texto(GERENTE_FABRICIO, mensagem_fabricio)
        logger.info(f"[ALERTA] ✅ Alerta enviado para Fabrício ({GERENTE_FABRICIO}): {resultado_f}")
    except Exception as e:
        logger.error(f"[ALERTA] ❌ Erro ao alertar Fabrício: {e}")

    try:
        resultado_m = enviar_mensagem_texto(CEO_MACLEYTON, mensagem_macleyton)
        logger.info(f"[ALERTA] ✅ Cópia enviada para Macleyton ({CEO_MACLEYTON}): {resultado_m}")
    except Exception as e:
        logger.error(f"[ALERTA] ❌ Erro ao enviar cópia para Macleyton: {e}")

# ============================================================
# WEBHOOK PRINCIPAL
# ============================================================
@app.post("/webhook/botconversa")
async def webhook_botconversa(request: Request, background_tasks: BackgroundTasks):
    try:
        # Aceitar body vazio ou null (BotConversa de mídia não envia body JSON)
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip() and raw_body.strip() not in [b'null', b'{}', b'']:
                payload = await request.json()
            else:
                payload = {}
        except Exception:
            payload = {}
        if payload is None:
            payload = {}
        logger.info(f"[WEBHOOK] HEADERS COMPLETOS: {dict(request.headers)}")
        logger.info(f"[WEBHOOK] Payload recebido: {json.dumps(payload)[:200]}")
        # ── PATCH: enriquecer payload com headers quando BotConversa nao interpola variaveis ──
        headers = dict(request.headers)
        sub_id_header  = headers.get("x-subscriber-id", "")
        phone_header   = headers.get("x-subscriber-phone", "")
        name_header    = headers.get("x-subscriber-name", "")
        message_header = headers.get("x-last-message", "")
        media_url_header = headers.get("x-last-media-url", "")
        # Detectar variaveis literais nao interpoladas no payload e substituir pelos headers
        telefone_payload = payload.get("telefone", "")
        if "{{" in str(telefone_payload) or not telefone_payload:
            if phone_header and "{{" not in phone_header:
                payload["telefone"] = phone_header
                logger.info(f"[WEBHOOK] Telefone extraido do header: {phone_header}")
        nome_payload = payload.get("nome", "")
        if "{{" in str(nome_payload) or not nome_payload:
            if name_header and "{{" not in name_header:
                payload["nome"] = name_header
        sub_id_payload = payload.get("subscriber_id", "")
        if "{{" in str(sub_id_payload) or not sub_id_payload:
            if sub_id_header and "{{" not in sub_id_header:
                payload["subscriber_id"] = sub_id_header
        mensagem_payload = payload.get("mensagem", "")
        if "{{" in str(mensagem_payload) or not mensagem_payload:
            if message_header and "{{" not in message_header:
                payload["mensagem"] = message_header
                payload["body"] = message_header
                logger.info(f"[WEBHOOK] Mensagem extraida do header: {message_header[:80]}")
        # Detectar URL de mídia no header (imagem enviada pelo lead)
        if media_url_header and "{{" not in media_url_header:
            payload["image_url"] = media_url_header
            payload["tipo"] = "imagem"
            logger.info(f"[WEBHOOK] Imagem detectada via header: {media_url_header[:100]}")
        # Fallback: ler query parameters da URL (BotConversa substitui variaveis na URL)
        query_params = dict(request.query_params)
        if query_params:
            if (not payload.get("telefone") or "{{" in str(payload.get("telefone", ""))) and query_params.get("phone"):
                payload["telefone"] = query_params["phone"]
                logger.info(f"[WEBHOOK] Telefone extraido da URL: {query_params['phone']}")
            if (not payload.get("mensagem") or "{{" in str(payload.get("mensagem", ""))) and query_params.get("msg"):
                payload["mensagem"] = query_params["msg"]
                payload["body"] = query_params["msg"]
                logger.info(f"[WEBHOOK] Mensagem extraida da URL: {query_params['msg'][:80]}")
            if (not payload.get("subscriber_id") or "{{" in str(payload.get("subscriber_id", ""))) and query_params.get("sub_id"):
                payload["subscriber_id"] = query_params["sub_id"]
            if (not payload.get("nome") or "{{" in str(payload.get("nome", ""))) and query_params.get("name"):
                payload["nome"] = query_params["name"]
                # Fallback: ler query parameters da URL (BotConversa substitui variaveis na URL)
        query_params = dict(request.query_params)
        if query_params:
            if (not payload.get("telefone") or "{{" in str(payload.get("telefone", ""))) and query_params.get("phone"):
                payload["telefone"] = query_params["phone"]
                logger.info(f"[WEBHOOK] Telefone extraido da URL: {query_params['phone']}")
            if (not payload.get("mensagem") or "{{" in str(payload.get("mensagem", ""))) and query_params.get("msg"):
                payload["mensagem"] = query_params["msg"]
                payload["body"] = query_params["msg"]
            if (not payload.get("subscriber_id") or "{{" in str(payload.get("subscriber_id", ""))) and query_params.get("sub_id"):
                payload["subscriber_id"] = query_params["sub_id"]
            if (not payload.get("nome") or "{{" in str(payload.get("nome", ""))) and query_params.get("name"):
                payload["nome"] = query_params["name"]
                # ÚLTIMO FALLBACK: buscar subscriber mais recente via API do BotConversa
        telefone_atual = payload.get("telefone", "")
        if not telefone_atual or "{{" in str(telefone_atual):
            try:
                import httpx as _httpx
                _bc_key = os.getenv("BOTCONVERSA_API_KEY", "")
                if _bc_key:
                    _r = _httpx.get(
                        "https://backend.botconversa.com.br/api/v1/webhook/subscribers/?ordering=-last_contact&page_size=1",
                        headers={"api-key": _bc_key},
                        timeout=5
                    )
                    if _r.status_code == 200:
                        _all_subs = _r.json().get("results", [])
                        # Prefere subscriber com tag "aguardando_ia"; senao pega quem respondemos ha mais tempo
                        _subs_pendentes = [s for s in _all_subs if any((t.get("name") if isinstance(t, dict) else str(t)) == "aguardando_ia" for t in s.get("tags", []))]
                        _subs = _subs_pendentes if _subs_pendentes else _all_subs
                        if _subs:
                            _s = _subs[0]
                            _phone = _s.get("phone", "").replace("+", "")
                            payload["telefone"] = _phone
                            if not payload.get("nome") or "{{" in str(payload.get("nome", "")):
                                payload["nome"] = _s.get("first_name", "")
                            if not payload.get("subscriber_id") or "{{" in str(payload.get("subscriber_id", "")):
                                payload["subscriber_id"] = str(_s.get("id", ""))
                            _vars = _s.get("variables", {})
                            if _vars.get("ultima_msg") and "{{" not in str(_vars.get("ultima_msg", "")):
                                payload["mensagem"] = _vars["ultima_msg"]
                            logger.info(f"[WEBHOOK] BC API fallback: tel={_phone}, nome={payload.get('nome')}")
                            # Remove tag aguardando_ia imediatamente apos identificar
                            try:
                                _httpx.delete(
                                    f"https://backend.botconversa.com.br/api/v1/webhook/subscriber/{_s['id']}/tags/16941399/",
                                    headers={"api-key": _bc_key}, timeout=5
                                )
                                logger.info(f"[WEBHOOK] Tag aguardando_ia removida do subscriber {_s['id']}")
                            except Exception:
                                pass
            except Exception as _e:
                logger.error(f"[WEBHOOK] Erro BC API fallback: {_e}")
                logger.info(f"[WEBHOOK] Payload enriquecido: tel={payload.get('telefone')}, nome={payload.get('nome')}, msg={str(payload.get('mensagem',''))[:60]}, img={str(payload.get('image_url',''))[:60]}")
        background_tasks.add_task(processar_mensagem_webhook, payload)
        return JSONResponse({"status": "ok", "message": "Processando"}, status_code=200)
    except Exception as e:
        logger.error(f"[WEBHOOK] Erro ao receber payload: {e}")
        return JSONResponse({"status": "erro", "message": str(e)}, status_code=200)

async def processar_mensagem_webhook(payload: Dict):
    """Processa mensagem recebida do BotConversa de forma assíncrona."""
    try:
        msg_info = processar_webhook(payload)
        telefone = msg_info.get("telefone", "")
        tipo     = msg_info.get("tipo", "")
        conteudo = msg_info.get("conteudo", "")
        nome     = msg_info.get("nome", "")

        if not telefone:
            logger.warning("[WEBHOOK] Mensagem sem telefone — ignorando")
            return

        logger.info(f"[WEBHOOK] Mensagem de {telefone} ({nome}): tipo={tipo}, conteudo={conteudo[:80]}")

        # ── CONFIRMAÇÃO IMEDIATA: lead percebe que foi lido ───────────────
        confirmacoes = ["👀", "✍️", "🔍"]
        # [FIX2] DESATIVADO: envio duplo pre-GPT
        # enviar_mensagem_texto(telefone, random.choice(confirmacoes), nome)

        dados_lead = buscar_lead_por_telefone(telefone)

        # ── AUTO-CRIAÇÃO: lead não está na base → criar card no Notion ───
        if not dados_lead:
            logger.info(f"[WEBHOOK] Lead {telefone} não encontrado na base — criando card...")
            novo_page_id = criar_lead_novo(telefone=telefone, nome=nome or "Lead Orgânico")
            if novo_page_id:
                logger.info(f"[WEBHOOK] ✅ Card criado no Notion para {telefone}: {novo_page_id}")
                dados_lead = buscar_lead_por_telefone(telefone)
            else:
                logger.warning(f"[WEBHOOK] ⚠️ Não foi possível criar card para {telefone}")

        texto_para_processar = conteudo

        # ── ÁUDIO: transcrever e salvar no Notion ──────────────────────────
        if tipo == "audio" and conteudo:
            logger.info(f"[WEBHOOK] Transcrevendo áudio de {telefone}...")
            texto_transcrito = transcrever_audio(conteudo)

            if texto_transcrito:
                texto_para_processar = f"[Áudio transcrito]: {texto_transcrito}"
        # [FIX2] DESATIVADO: confirmacao pre-audio
        # await enviar_confirmacao_audio(telefone, nome)

                # ✅ NOVO: Salvar transcrição no card do Notion
                if dados_lead:
                    timestamp = datetime.now(BELEM_TZ).strftime("%d/%m/%Y %H:%M")
                    resumo_audio = f"[Áudio {timestamp}]: {texto_transcrito[:500]}"
                    atualizar_lead(dados_lead["page_id"], {
                        "resumo_ia": resumo_audio,
                        "ultimo_contato": datetime.now(BELEM_TZ).strftime("%Y-%m-%d"),
                    })
                    logger.info(f"[WEBHOOK] 🎙️ Transcrição salva no Notion para {nome}")
            else:
                texto_para_processar = "[Áudio não transcrito]"

        # ── IMAGEM: analisar e atualizar Notion ───────────────────────────
        elif tipo == "imagem" and conteudo:
            logger.info(f"[WEBHOOK] Analisando imagem de {telefone}...")
            analise_img = analisar_foto_ambiente(conteudo, nome)
            score_img   = analise_img.get("score_potencial", 50)
            ambiente_img = analise_img.get("ambiente", "ambiente")

            if dados_lead:
                atualizar_lead(dados_lead["page_id"], {
                    "score_ia": score_img,
                    "palavras_chave": f"Foto: {ambiente_img} | Padrão: {analise_img.get('padrao_socioeconomico', 'N/A')}"
                })
            texto_para_processar = f"[Foto do ambiente enviada]: {analise_img.get('observacoes', 'Imagem recebida')}"

        # ── DETECÇÃO DE ABORRECIMENTO ─────────────────────────────────────
        if texto_para_processar and detectar_aborrecimento(texto_para_processar):
            await tratar_lead_aborrecido(telefone, dados_lead, nome)
            return

        # ── PROCESSAR COM GPT-4o ──────────────────────────────────────────
        adicionar_ao_historico(telefone, "user", texto_para_processar)
        historico = obter_historico(telefone)

        resposta, analise = processar_mensagem(
            telefone=telefone,
            mensagem=texto_para_processar,
            historico=historico[:-1],
            dados_lead=dados_lead
        )

        adicionar_ao_historico(telefone, "assistant", resposta)
        # ── ESPELHAMENTO DE CANAL: áudio→áudio, texto→texto ──────────────
        canal = msg_info.get("canal_entrada", "texto")
        if canal == "audio":
            logger.info(f"[WEBHOOK] 🎙️ Respondendo em áudio (TTS) para {nome}")
            enviar_audio_tts(telefone, resposta, nome)
        else:
            enviar_mensagem_texto(telefone, resposta, nome)

        # ── ATUALIZAR NOTION ──────────────────────────────────────────────
        if dados_lead and analise:
            updates = {"ultimo_contato": datetime.now(BELEM_TZ).strftime("%Y-%m-%d")}

            if analise.get("score"):
                updates["score_ia"] = analise["score"]
            if analise.get("perfil_disc"):
                updates["perfil_disc"] = analise["perfil_disc"]
            if analise.get("acao_comercial"):
                updates["acao_comercial"] = analise["acao_comercial"]
            if analise.get("palavras_chave"):
                updates["palavras_chave"] = ", ".join(analise["palavras_chave"])
            if analise.get("fase_atual"):
                updates["fase_lead"] = f"Fase {analise['fase_atual']}"

            # ✅ LEAD QUALIFICADO: registrar + disparar alerta
            if analise.get("status_sugerido") == "Qualificado":
                resumo = gerar_resumo_conversa(historico, dados_lead)
                marcar_lead_qualificado(
                    page_id=dados_lead["page_id"],
                    resumo=resumo,
                    score=analise.get("score", 70)
                )
                logger.info(f"[WEBHOOK] 🎯 Lead {nome} ({telefone}) QUALIFICADO!")

                # ✅ NOVO: Disparar alerta para Fabrício e Macleyton
                disparar_alerta_lead_qualificado(
                    nome_lead=nome,
                    telefone_lead=telefone,
                    resumo=resumo,
                    score=analise.get("score", 70),
                    page_id=dados_lead["page_id"]
                )

            elif analise.get("status_sugerido") and analise["status_sugerido"] != dados_lead.get("status"):
                updates["status"] = analise["status_sugerido"]
                atualizar_lead(dados_lead["page_id"], updates)
            else:
                atualizar_lead(dados_lead["page_id"], updates)

        logger.info(f"[WEBHOOK] ✅ Resposta enviada para {nome} ({telefone})")

    except Exception as e:
        logger.error(f"[WEBHOOK] Erro ao processar mensagem: {e}", exc_info=True)


async def enviar_confirmacao_audio(telefone: str, nome: str):
    primeiro_nome = formatar_nome(nome)
    msg = f"Recebi seu áudio, {primeiro_nome}! Deixa eu ouvir aqui... 🎧"
    enviar_mensagem_texto(telefone, msg)


async def tratar_lead_aborrecido(telefone: str, dados_lead: Optional[Dict], nome: str):
    primeiro_nome = formatar_nome(nome)
    mensagem_empatia = (
        f"Oi {primeiro_nome}, entendo completamente e peço desculpas por qualquer inconveniente.\n"
        f"Vou acionar nosso gerente agora para te dar atenção personalizada. "
        f"Ele vai entrar em contato em breve.\nObrigada pela sua paciência! 🙏"
    )
    enviar_mensagem_texto(telefone, mensagem_empatia)
    if dados_lead:
        marcar_lead_aborrecido(dados_lead["page_id"])
    logger.warning(f"[WEBHOOK] 🚨 ESCALAÇÃO: Lead {nome} ({telefone}) aborrecido — gerente notificado")

# ============================================================
# ENDPOINTS DE CONTROLE
# ============================================================
@app.get("/health")
async def health_check():
    return {
        "status": "online",
        "versao": "2.2.0",
        "timestamp": datetime.now(BELEM_TZ).isoformat(),
        "scheduler": status_scheduler()
    }

@app.get("/status")
async def status():
    config = ler_configuracoes_cabine()
    sched  = status_scheduler()
    return {
        "taline": "2.2",
        "status": "operacional",
        "configuracoes": config,
        "scheduler": sched,
        "conversas_ativas": len(historicos),
        "timestamp": datetime.now(BELEM_TZ).isoformat()
    }

@app.post("/disparar-lote")
async def disparar_lote_manual(background_tasks: BackgroundTasks):
    background_tasks.add_task(executar_lote_envio, "manual")
    return {"status": "iniciado", "message": "Lote manual iniciado em background"}

@app.post("/enviar-teste")
async def enviar_mensagem_teste(request: Request):
    try:
        body = await request.json()
        telefone = body.get("telefone")
        mensagem = body.get("mensagem", "Olá! Esta é uma mensagem de teste da Taline 2.0 🛸")
        if not telefone:
            raise HTTPException(status_code=400, detail="Telefone obrigatório")
        resultado = enviar_mensagem_texto(telefone, mensagem)
        return resultado
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/leads/buscar/{telefone}")
async def buscar_lead(telefone: str):
    lead = buscar_lead_por_telefone(telefone)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    return lead

@app.get("/scheduler/status")
async def scheduler_status():
    return status_scheduler()

# ============================================================
# INICIALIZAÇÃO
# ============================================================
if __name__ == "__main__":
    port = int(os.environ.get("WEBHOOK_PORT", 8001))
    logger.info(f"🛸 Iniciando Taline 2.2 na porta {port}")
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False, log_level="info")

@app.post('/webhook/debug')
async def webhook_debug(request: Request):
    """Endpoint de debug para capturar payload e headers reais do BotConversa"""
    headers = dict(request.headers)
    body_bytes = await request.body()
    body_str = body_bytes.decode('utf-8', errors='replace')
    try:
        import json as _json
        payload = _json.loads(body_str)
    except Exception:
        payload = body_str
    logger.info(f'[DEBUG] === PAYLOAD RECEBIDO ===')
    logger.info(f'[DEBUG] Headers: {dict(headers)}')
    logger.info(f'[DEBUG] Body raw: {body_str[:2000]}')
    logger.info(f'[DEBUG] Body parsed: {payload}')
    logger.info(f'[DEBUG] === FIM PAYLOAD ===')
    return JSONResponse({'status': 'ok', 'headers': dict(headers), 'body': payload}, status_code=200)
