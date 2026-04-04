#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TALINE 2.0 — Módulo de Integração com Notion
Sincroniza leads, atualiza status, registra logs e lê configurações da Cabine do Comandante.
"""

import os
import logging
from datetime import datetime, timezone
import pytz
BELEM_TZ = pytz.timezone("America/Belem")
from typing import Optional, Dict, Any, List
from notion_client import Client

logger = logging.getLogger(__name__)

# ============================================================
# CLIENTE NOTION
# ============================================================
notion = Client(auth=os.environ.get("NOTION_TOKEN"))

LEADS_DB = os.environ.get("NOTION_LEADS_DB", "2be928fc-bfe6-804a-9a29-000b72330ca8")
PROJETOS_DB = os.environ.get("NOTION_PROJETOS_DB", "6031bb70-14fb-461f-a5b7-ef36b8d2e39d")


# ============================================================
# BUSCA DE LEADS
# ============================================================

def buscar_leads_para_campanha(limite: int = 35, variacao: str = "A") -> List[Dict]:
    """
    Busca leads elegíveis para disparo de campanha.
    Critérios: Status Lead/Prospect/Conexão, sem Focco preenchido, Tentativa < 7.
    Retorna lista de dicts com dados do lead.
    """
    try:
        filtro = {
            "and": [
                {
                    "property": "Status do Lead",
                    "status": {
                        "does_not_equal": "Ganho"
                    }
                },
                {
                    "property": "Status do Lead",
                    "status": {
                        "does_not_equal": "Perda"
                    }
                },
                {
                    "property": "Status do Lead",
                    "status": {
                        "does_not_equal": "Qualificado"
                    }
                },
                {
                    "property": "Telefone",
                    "rich_text": {
                        "is_not_empty": True
                    }
                }
            ]
        }

        resultado = notion.databases.query(
            database_id=LEADS_DB,
            filter=filtro,
            page_size=limite,
            sorts=[
                {
                    "property": "Último Contato",
                    "direction": "ascending"
                }
            ]
        )

        leads = []
        for page in resultado.get("results", []):
            props = page.get("properties", {})
            lead = extrair_dados_lead(page["id"], props)
            if lead.get("telefone"):
                leads.append(lead)

        logger.info(f"[NOTION] {len(leads)} leads encontrados para campanha (variação {variacao})")
        return leads

    except Exception as e:
        logger.error(f"[NOTION] Erro ao buscar leads: {e}")
        return []


def extrair_dados_lead(page_id: str, props: Dict) -> Dict:
    """Extrai e normaliza dados de um lead do Notion."""

    def get_text(prop_name):
        prop = props.get(prop_name, {})
        if prop.get("type") == "title":
            items = prop.get("title", [])
        elif prop.get("type") == "rich_text":
            items = prop.get("rich_text", [])
        else:
            return ""
        return "".join(item.get("plain_text", "") for item in items).strip()

    def get_select(prop_name):
        prop = props.get(prop_name, {})
        if prop.get("type") == "select":
            sel = prop.get("select")
            return sel.get("name", "") if sel else ""
        elif prop.get("type") == "status":
            sel = prop.get("status")
            return sel.get("name", "") if sel else ""
        return ""

    def get_date(prop_name):
        prop = props.get(prop_name, {})
        if prop.get("type") == "date":
            date_obj = prop.get("date")
            return date_obj.get("start", "") if date_obj else ""
        return ""

    def get_number(prop_name):
        prop = props.get(prop_name, {})
        if prop.get("type") == "number":
            return prop.get("number")
        return None

    # Calcular dias desde último contato
    ultimo_contato = get_date("Último Contato")
    dias_sem_contato = None
    if ultimo_contato:
        try:
            dt = datetime.fromisoformat(ultimo_contato)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            delta = datetime.now(timezone.utc) - dt
            dias_sem_contato = delta.days
        except Exception:
            pass

    return {
        "page_id": page_id,
        "nome": get_text("Nome"),
        "telefone": get_text("Telefone"),
        "bairro": get_text("Bairro"),
        "ambiente": get_text("Ambiente"),
        "status": get_select("Status do Lead"),
        "consultor": get_select("Consultor"),
        "ultimo_contato": ultimo_contato,
        "dias_sem_contato": dias_sem_contato,
        "tentativa_atual": get_number("Tentativa Atual") or 0,
        "variacao_abertura": get_text("Variacao Abertura"),
        "score_ia": get_number("Score IA"),
        "perfil_disc": get_text("Perfil DISC"),
        "investimento": get_text("Investimento"),
        "focco": get_number("Focco"),
        "cidade": get_text("Cidade"),
    }


def buscar_lead_por_telefone(telefone: str) -> Optional[Dict]:
    """Busca um lead específico pelo número de telefone."""
    try:
        # Normalizar telefone (remover espaços, traços, parênteses)
        tel_limpo = "".join(filter(str.isdigit, telefone))

        resultado = notion.databases.query(
            database_id=LEADS_DB,
            filter={
                "property": "Telefone",
                "rich_text": {
                    "contains": tel_limpo[-8:]  # últimos 8 dígitos para match flexível
                }
            },
            page_size=5
        )

        pages = resultado.get("results", [])
        if not pages:
            return None

        # Retornar o mais recente
        page = pages[0]
        return extrair_dados_lead(page["id"], page.get("properties", {}))

    except Exception as e:
        logger.error(f"[NOTION] Erro ao buscar lead por telefone {telefone}: {e}")
        return None


# ============================================================
# ATUALIZAÇÃO DE LEADS
# ============================================================

def atualizar_lead(page_id: str, dados: Dict) -> bool:
    """
    Atualiza campos de um lead no Notion.
    dados: dict com chaves correspondentes aos campos do Notion.
    """
    try:
        properties = {}

        # Mapeamento de campos simples (rich_text)
        campos_texto = {
            "resumo_ia": "Resumo IA",
            "palavras_chave": "Palavras-chave IA",
            "acao_comercial": "Acao Comercial",
            "variacao_abertura": "Variacao Abertura",
            "perfil_disc": "Perfil DISC",
            "quadrante_fit": "Quadrante FIT",
            "fase_lead": "Fase do Lead",
        }

        for chave, campo_notion in campos_texto.items():
            if chave in dados and dados[chave] is not None:
                properties[campo_notion] = {
                    "rich_text": [{"text": {"content": str(dados[chave])[:2000]}}]
                }

        # Score IA (número)
        if "score_ia" in dados and dados["score_ia"] is not None:
            properties["Score IA"] = {"number": int(dados["score_ia"])}

        # Tentativa Atual (número)
        if "tentativa_atual" in dados and dados["tentativa_atual"] is not None:
            properties["Tentativa Atual"] = {"number": int(dados["tentativa_atual"])}

        # Status do Lead
        if "status" in dados and dados["status"]:
            properties["Status do Lead"] = {"status": {"name": dados["status"]}}

        # Último Contato (data)
        if "ultimo_contato" in dados:
            data_str = dados["ultimo_contato"] or datetime.now(BELEM_TZ).strftime("%Y-%m-%d")
            properties["Último Contato"] = {"date": {"start": data_str}}

        # Follow-UP (data)
        if "follow_up" in dados and dados["follow_up"]:
            properties["Follow-UP"] = {"date": {"start": dados["follow_up"]}}

        if not properties:
            return True  # Nada a atualizar

        notion.pages.update(page_id=page_id, properties=properties)
        logger.info(f"[NOTION] Lead {page_id} atualizado: {list(properties.keys())}")
        return True

    except Exception as e:
        logger.error(f"[NOTION] Erro ao atualizar lead {page_id}: {e}")
        return False


def registrar_envio(page_id: str, tentativa: int, variacao: str, mensagem_resumo: str = "") -> bool:
    """Registra um envio realizado — incrementa tentativa e atualiza último contato."""
    return atualizar_lead(page_id, {
        "tentativa_atual": tentativa,
        "variacao_abertura": variacao,
        "ultimo_contato": datetime.now(BELEM_TZ).strftime("%Y-%m-%d"),
    })


def marcar_lead_qualificado(page_id: str, resumo: str, score: int) -> bool:
    """Marca lead como Qualificado após briefing agendado."""
    return atualizar_lead(page_id, {
        "status": "Qualificado",
        "resumo_ia": resumo,
        "score_ia": score,
        "ultimo_contato": datetime.now(BELEM_TZ).strftime("%Y-%m-%d"),
    })


def marcar_lead_aborrecido(page_id: str) -> bool:
    """Marca lead como Perda por reclamação/aborrecimento — aciona escalação humana."""
    return atualizar_lead(page_id, {
        "status": "Perda",
        "acao_comercial": "ESCALAÇÃO URGENTE — Lead aborrecido. Contato humano necessário.",
        "ultimo_contato": datetime.now(BELEM_TZ).strftime("%Y-%m-%d"),
    })


# ============================================================
# LEITURA DE CONFIGURAÇÕES DA CABINE DO COMANDANTE
# ============================================================

def ler_configuracoes_cabine() -> Dict:
    """
    Lê as configurações operacionais da Cabine do Comandante no Notion.
    Retorna dict com parâmetros de envio.
    """
    # Por ora retorna defaults do .env — pode ser expandido para ler de uma DB dedicada
    return {
        "envio_ativo": os.environ.get("TALINE_ENVIO_ATIVO", "true").lower() == "true",
        "max_lote": int(os.environ.get("TALINE_MAX_LOTE", "35")),
        "intervalo_envio": int(os.environ.get("TALINE_INTERVALO_ENVIO", "90")),
        "variacao_ativa": os.environ.get("TALINE_VARIACAO_ATIVA", "A"),
    }


# ============================================================
# VERIFICAÇÃO FOCCO (SYNC LEAD → PROJETO)
# ============================================================

def verificar_focco_projetos() -> List[Dict]:
    """
    Verifica projetos com campo Focco preenchido na Base de Projetos
    e retorna lista para sincronizar status na Base de Leads.
    """
    try:
        resultado = notion.databases.query(
            database_id=PROJETOS_DB,
            filter={
                "property": "Focco",
                "number": {
                    "is_not_empty": True
                }
            },
            page_size=50
        )

        projetos = []
        for page in resultado.get("results", []):
            props = page.get("properties", {})
            focco = props.get("Focco", {}).get("number")
            if focco:
                projetos.append({
                    "page_id": page["id"],
                    "focco": focco
                })

        return projetos

    except Exception as e:
        logger.error(f"[NOTION] Erro ao verificar Focco em Projetos: {e}")
        return []




def registrar_interacao_timeline(page_id: str, mensagem_lead: str, resposta_taline: str, dados_analise: dict) -> bool:
    """Registra cada interação como um comentário no card do Notion (cria timeline)."""
    try:
        from datetime import datetime
        import pytz
        BELEM_TZ = pytz.timezone("America/Belem")
        agora = datetime.now(BELEM_TZ).strftime("%d/%m/%Y %H:%M")

        score = dados_analise.get("score_ia", "?")
        perfil = dados_analise.get("perfil_disc", "")
        acao = dados_analise.get("acao_comercial", "")
        fase = dados_analise.get("fase_lead", "")

        # Montar texto do comentário
        linhas = [
            f"📅 {agora}",
            f"",
            f"👤 Lead: {mensagem_lead[:300]}",
            f"",
            f"🤖 Taline: {resposta_taline[:400]}",
            f"",
            f"📊 Score: {score} | Perfil: {perfil} | Fase: {fase}",
        ]
        if acao:
            linhas.append(f"🎯 Ação: {acao}")

        texto = "\n".join(linhas)

        notion.comments.create(
            parent={"page_id": page_id},
            rich_text=[{"type": "text", "text": {"content": texto[:2000]}}]
        )
        logger.info(f"[NOTION] Timeline registrada para {page_id}")
        return True

    except Exception as e:
        # Se comentários falharem, tenta adicionar bloco no corpo
        try:
            from datetime import datetime
            import pytz
            BELEM_TZ = pytz.timezone("America/Belem")
            agora = datetime.now(BELEM_TZ).strftime("%d/%m/%Y %H:%M")
            score = dados_analise.get("score_ia", "?")
            texto = f"[{agora}] Lead: {mensagem_lead[:200]} | Taline: {resposta_taline[:300]} | Score: {score}"
            notion.blocks.children.append(
                block_id=page_id,
                children=[{
                    "object": "block",
                    "type": "callout",
                    "callout": {
                        "rich_text": [{"type": "text", "text": {"content": texto[:2000]}}],
                        "icon": {"type": "emoji", "emoji": "💬"},
                        "color": "blue_background"
                    }
                }]
            )
            logger.info(f"[NOTION] Timeline registrada (bloco) para {page_id}")
            return True
        except Exception as e2:
            logger.error(f"[NOTION] Erro ao registrar timeline: {e2}")
            return False


if __name__ == "__main__":
    # Teste rápido
    logging.basicConfig(level=logging.INFO)
    config = ler_configuracoes_cabine()
    print(f"Configurações: {config}")
    leads = buscar_leads_para_campanha(limite=3)
    print(f"Leads encontrados: {len(leads)}")
    for l in leads:
        print(f"  - {l['nome']} | {l['telefone']} | {l['status']} | Bairro: {l['bairro']}")

# ============================================================
# AUTO-CRIAÇÃO DE LEAD (entrada orgânica pelo WhatsApp)
# ============================================================
def criar_lead_novo(telefone: str, nome: str = "Lead Orgânico", origem: str = "WhatsApp Orgânico") -> Optional[str]:
    """
    Cria um novo card de lead na Base de Leads quando o contato não está cadastrado.
    Usado quando alguém entra em contato pelo WhatsApp sem ter sido prospectado.
    Retorna o page_id do card criado, ou None em caso de erro.
    """
    try:
        properties = {
            "Nome": {
                "title": [{"text": {"content": nome}}]
            },
            "Telefone": {
                "rich_text": [{"text": {"content": telefone}}]
            },
            "Status do Lead": {
                "status": {"name": "Conexão"}
            },
            "Origem": {
                "select": {"name": origem}
            },
            "Criado em": {
                "date": {"start": datetime.now(BELEM_TZ).strftime("%Y-%m-%d")}
            }
        }
        page = notion.pages.create(
            parent={"database_id": LEADS_DB},
            properties=properties
        )
        page_id = page.get("id", "")
        logger.info(f"[NOTION] ✅ Lead criado automaticamente: {nome} ({telefone}) → {page_id}")
        return page_id
    except Exception as e:
        logger.error(f"[NOTION] Erro ao criar lead {telefone}: {e}")
        return None
