"""
BotConversa Integration v2.2 — Taline SDR
- Endpoint correto: /subscriber/{id}/send_message/
- TTS com voz OpenAI (espelhamento de canal: áudio→áudio)
- Busca subscriber_id pelo telefone antes de enviar
- Auto-criação de subscriber para leads novos
"""

import os
import logging
import httpx
import tempfile
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# ============================================================
# CONFIGURAÇÃO
# ============================================================
API_KEY     = os.environ.get("BOTCONVERSA_API_KEY", "")
COMPANY_ID  = os.environ.get("BOTCONVERSA_COMPANY_ID", "95369")
BASE_URL    = "https://backend.botconversa.com.br/api/v1/webhook"
TIMEOUT     = 30

HEADERS = {
    "api-key": API_KEY,
    "Content-Type": "application/json"
}

# OpenAI para TTS
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
TTS_VOZ = os.environ.get("TTS_VOZ", "nova")  # nova = voz feminina calorosa; trocar por ID clonado em 06/04

# ============================================================
# SUBSCRIBER: BUSCAR / CRIAR
# ============================================================

def buscar_subscriber_id(telefone: str) -> Optional[str]:
    """Busca o subscriber_id pelo telefone. Retorna None se não encontrado."""
    tel = normalizar_telefone(telefone)
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.get(
                f"{BASE_URL}/subscriber/get_by_phone/{tel}/",
                headers=HEADERS
            )
            if resp.status_code == 200:
                data = resp.json()
                sub_id = data.get("id") or data.get("subscriber_id")
                if sub_id:
                    logger.info(f"[BOTCONVERSA] Subscriber encontrado: {tel} → {sub_id}")
                    return str(sub_id)
            logger.warning(f"[BOTCONVERSA] Subscriber não encontrado para {tel}: HTTP {resp.status_code}")
            return None
    except Exception as e:
        logger.error(f"[BOTCONVERSA] Erro ao buscar subscriber {tel}: {e}")
        return None


def criar_subscriber(telefone: str, nome: str) -> Optional[str]:
    """Cria um novo subscriber no BotConversa. Retorna subscriber_id."""
    tel = normalizar_telefone(telefone)
    payload = {
        "phone": tel,
        "name": nome or "Lead",
    }
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.post(
                f"{BASE_URL}/subscriber/",
                headers=HEADERS,
                json=payload
            )
            if resp.status_code in (200, 201):
                data = resp.json()
                sub_id = data.get("id") or data.get("subscriber_id")
                logger.info(f"[BOTCONVERSA] Subscriber criado: {tel} → {sub_id}")
                return str(sub_id) if sub_id else None
            logger.warning(f"[BOTCONVERSA] Erro ao criar subscriber {tel}: HTTP {resp.status_code} — {resp.text}")
            return None
    except Exception as e:
        logger.error(f"[BOTCONVERSA] Erro ao criar subscriber {tel}: {e}")
        return None


def obter_ou_criar_subscriber_id(telefone: str, nome: str = "Lead") -> Optional[str]:
    """Busca o subscriber_id; se não existir, cria."""
    sub_id = buscar_subscriber_id(telefone)
    if not sub_id:
        logger.info(f"[BOTCONVERSA] Criando novo subscriber para {telefone}...")
        sub_id = criar_subscriber(telefone, nome)
    return sub_id


# ============================================================
# ENVIO DE MENSAGENS
# ============================================================

def enviar_mensagem_texto(telefone: str, mensagem: str, nome: str = "Lead") -> Dict:
    """
    Envia mensagem de texto via BotConversa.
    Usa o endpoint correto: POST /subscriber/{id}/send_message/
    """
    tel = normalizar_telefone(telefone)
    sub_id = obter_ou_criar_subscriber_id(tel, nome)

    if not sub_id:
        logger.error(f"[BOTCONVERSA] Não foi possível obter subscriber_id para {tel}")
        return {"sucesso": False, "erro": "subscriber_id não encontrado", "telefone": tel}

    payload = {
        "type": "text",
        "value": mensagem
    }
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.post(
                f"{BASE_URL}/subscriber/{sub_id}/send_message/",
                headers=HEADERS,
                json=payload
            )
            if resp.status_code in (200, 201):
                logger.info(f"[BOTCONVERSA] ✅ Texto enviado para {tel} (sub_id={sub_id})")
                return {"sucesso": True, "telefone": tel, "subscriber_id": sub_id}
            else:
                logger.error(f"[BOTCONVERSA] Erro HTTP {resp.status_code} ao enviar texto para {tel}: {resp.text}")
                return {"sucesso": False, "erro": resp.text, "telefone": tel}
    except Exception as e:
        logger.error(f"[BOTCONVERSA] Exceção ao enviar texto para {tel}: {e}")
        return {"sucesso": False, "erro": str(e), "telefone": tel}


def enviar_audio_tts(telefone: str, texto: str, nome: str = "Lead") -> Dict:
    """
    Converte texto em áudio via OpenAI TTS e envia via BotConversa.
    Espelhamento de canal: usado quando o lead enviou áudio.
    Voz padrão: 'nova' (feminina, calorosa). Trocar por voz clonada em 06/04.
    """
    tel = normalizar_telefone(telefone)
    sub_id = obter_ou_criar_subscriber_id(tel, nome)

    if not sub_id:
        # Fallback: enviar como texto
        logger.warning(f"[BOTCONVERSA] TTS fallback para texto: subscriber_id não encontrado para {tel}")
        return enviar_mensagem_texto(telefone, texto, nome)

    try:
        # 1. Gerar áudio via OpenAI TTS
        import openai
        client_oai = openai.OpenAI(api_key=OPENAI_API_KEY)

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            audio_path = tmp.name

        with client_oai.audio.speech.with_streaming_response.create(
            model="tts-1",
            voice=TTS_VOZ,
            input=texto,
            response_format="mp3"
        ) as response:
            response.stream_to_file(audio_path)

        logger.info(f"[TTS] Áudio gerado: {audio_path} ({len(texto)} chars)")

        # 2. Upload do áudio para URL pública (usar servidor Vultr como host temporário)
        import uuid, shutil
        audio_filename = f"{uuid.uuid4().hex}.mp3"
        audio_dest = f"/var/www/html/audio/{audio_filename}"
        os.makedirs("/var/www/html/audio", exist_ok=True)
        shutil.copy(audio_path, audio_dest)
        os.chmod(audio_dest, 0o644)

        servidor_ip = os.environ.get("SERVIDOR_IP", "216.238.123.50")
        audio_url = f"https://taline.{servidor_ip.replace('.', '-')}.nip.io/audio/{audio_filename}"

        # 3. Enviar áudio via BotConversa
        payload = {
            "type": "audio",
            "value": audio_url
        }
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.post(
                f"{BASE_URL}/subscriber/{sub_id}/send_message/",
                headers=HEADERS,
                json=payload
            )
            if resp.status_code in (200, 201):
                logger.info(f"[BOTCONVERSA] ✅ Áudio TTS enviado para {tel}")
                return {"sucesso": True, "telefone": tel, "tipo": "audio", "url": audio_url}
            else:
                logger.warning(f"[BOTCONVERSA] Erro ao enviar áudio {resp.status_code}, fallback para texto")
                return enviar_mensagem_texto(telefone, texto, nome)

    except Exception as e:
        logger.error(f"[BOTCONVERSA] Erro no TTS para {tel}: {e}")
        # Fallback: enviar como texto
        return enviar_mensagem_texto(telefone, texto, nome)


def enviar_imagem(telefone: str, url_imagem: str, legenda: str = "", nome: str = "Lead") -> Dict:
    """Envia imagem via BotConversa."""
    tel = normalizar_telefone(telefone)
    sub_id = obter_ou_criar_subscriber_id(tel, nome)

    if not sub_id:
        return {"sucesso": False, "erro": "subscriber_id não encontrado"}

    payload = {
        "type": "image",
        "value": url_imagem,
        "caption": legenda
    }
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.post(
                f"{BASE_URL}/subscriber/{sub_id}/send_message/",
                headers=HEADERS,
                json=payload
            )
            if resp.status_code in (200, 201):
                return {"sucesso": True, "telefone": tel}
            return {"sucesso": False, "erro": resp.text}
    except Exception as e:
        logger.error(f"[BOTCONVERSA] Erro ao enviar imagem para {tel}: {e}")
        return {"sucesso": False, "erro": str(e)}


# ============================================================
# PROCESSAMENTO DE WEBHOOK
# ============================================================

def processar_webhook(payload: Dict) -> Dict:
    """
    Processa payload recebido do webhook BotConversa.
    Retorna dict normalizado com tipo de mensagem e conteúdo.
    Suporta múltiplos formatos de payload do BotConversa.
    """
    resultado = {
        "tipo": "desconhecido",
        "telefone": "",
        "nome": "",
        "conteudo": "",
        "subscriber_id": "",
        "canal_entrada": "texto",  # "texto" ou "audio" — para espelhamento
        "raw": payload
    }

    try:
        # ── Extrair subscriber ──────────────────────────────────────────
        subscriber = payload.get("subscriber") or payload.get("contact") or {}
        if isinstance(subscriber, dict):
            telefone_raw = subscriber.get("phone", "") or subscriber.get("telephone", "")
            nome_raw     = subscriber.get("name", "") or subscriber.get("first_name", "")
            sub_id       = subscriber.get("id", "") or subscriber.get("subscriber_id", "")
        else:
            telefone_raw = ""
            nome_raw     = ""
            sub_id       = ""

        # Fallbacks diretos no payload raiz
        if not telefone_raw:
            telefone_raw = payload.get("phone", "") or payload.get("telephone", "") or payload.get("from", "")
        if not nome_raw:
            nome_raw = payload.get("name", "") or payload.get("contact_name", "")
        if not sub_id:
            sub_id = payload.get("subscriber_id", "") or payload.get("id", "")

        # Limpar variáveis literais do BotConversa ({{subscriber.phone}})
        if telefone_raw and "{{" in str(telefone_raw):
            telefone_raw = ""
        if nome_raw and "{{" in str(nome_raw):
            nome_raw = ""

        resultado["telefone"]      = normalizar_telefone(telefone_raw) if telefone_raw else ""
        resultado["nome"]          = nome_raw
        resultado["subscriber_id"] = str(sub_id)

        # ── Extrair mensagem ────────────────────────────────────────────
        msg = payload.get("message") or payload.get("last_message") or payload
        msg_type = ""

        if isinstance(msg, dict):
            msg_type = msg.get("type", "") or msg.get("message_type", "")

        # Texto
        if msg_type in ("text", "chat") or payload.get("text") or payload.get("body"):
            resultado["tipo"] = "texto"
            resultado["canal_entrada"] = "texto"
            if isinstance(msg, dict):
                texto = msg.get("text", "")
                if isinstance(texto, dict):
                    texto = texto.get("body", "")
                resultado["conteudo"] = texto or msg.get("body", "") or payload.get("text", "") or payload.get("body", "")
            else:
                resultado["conteudo"] = payload.get("text", "") or payload.get("body", "")

        # Áudio
        elif msg_type in ("audio", "voice", "ptt") or payload.get("audio_url"):
            resultado["tipo"] = "audio"
            resultado["canal_entrada"] = "audio"
            if isinstance(msg, dict):
                audio = msg.get("audio", {})
                resultado["conteudo"] = (audio.get("url", "") if isinstance(audio, dict) else audio) or \
                                        msg.get("audio_url", "") or payload.get("audio_url", "")
            else:
                resultado["conteudo"] = payload.get("audio_url", "")

        # Imagem
        elif msg_type in ("image", "photo") or payload.get("image_url"):
            resultado["tipo"] = "imagem"
            resultado["canal_entrada"] = "texto"
            if isinstance(msg, dict):
                image = msg.get("image", {})
                resultado["conteudo"] = (image.get("url", "") if isinstance(image, dict) else image) or \
                                        msg.get("image_url", "") or payload.get("image_url", "")
            else:
                resultado["conteudo"] = payload.get("image_url", "")

        # Botão interativo
        elif msg_type == "interactive":
            resultado["tipo"] = "botao"
            resultado["canal_entrada"] = "texto"
            if isinstance(msg, dict):
                btn = msg.get("interactive", {})
                resultado["conteudo"] = btn.get("button_reply", {}).get("title", "") or \
                                        btn.get("list_reply", {}).get("title", "")

        # Fallback: qualquer texto no payload (incluindo campo "mensagem" do BotConversa)
        if not resultado["conteudo"]:
            for campo in ["mensagem", "body", "text", "message", "content", "value"]:
                val = payload.get(campo, "")
                if val and isinstance(val, str) and "{{" not in val:
                    resultado["tipo"] = "texto"
                    resultado["canal_entrada"] = "texto"
                    resultado["conteudo"] = val
                    break
        # Fallback extra: extrair telefone/nome direto do payload raiz (campos em portugues)
        if not resultado["telefone"]:
            for campo in ["telefone", "phone", "from", "numero"]:
                val = payload.get(campo, "")
                if val and isinstance(val, str) and "{{" not in val:
                    resultado["telefone"] = normalizar_telefone(val)
                    break
        if not resultado["nome"]:
            for campo in ["nome", "name", "first_name", "contact_name"]:
                val = payload.get(campo, "")
                if val and isinstance(val, str) and "{{" not in val:
                    resultado["nome"] = val
                    break

        logger.info(f"[BOTCONVERSA] Webhook processado: tipo={resultado['tipo']}, "
                    f"tel={resultado['telefone']}, sub_id={resultado['subscriber_id']}, "
                    f"canal={resultado['canal_entrada']}, conteudo={resultado['conteudo'][:60]}")

    except Exception as e:
        logger.error(f"[BOTCONVERSA] Erro ao processar webhook: {e}", exc_info=True)

    return resultado


# ============================================================
# UTILITÁRIOS
# ============================================================

def normalizar_telefone(telefone: str) -> str:
    """Normaliza telefone para formato internacional brasileiro (55DDXXXXXXXXX)."""
    if not telefone:
        return ""
    tel = "".join(filter(str.isdigit, str(telefone)))
    if not tel:
        return ""
    if not tel.startswith("55"):
        tel = "55" + tel
    # Garantir 9 dígito em celulares (11 dígitos após DDI)
    if len(tel) == 12 and tel[4] != "9":
        tel = tel[:4] + "9" + tel[4:]
    return tel


def formatar_nome(nome: str) -> str:
    """Extrai e formata o primeiro nome."""
    if not nome:
        return "você"
    primeiro = nome.strip().split()[0]
    return primeiro.capitalize()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(f"BotConversa v2.2 configurado")
    print(f"  API_KEY: {API_KEY[:10]}..." if API_KEY else "  API_KEY: NÃO CONFIGURADA")
    print(f"  COMPANY_ID: {COMPANY_ID}")
    print(f"  TTS_VOZ: {TTS_VOZ}")
    print(f"  Teste normalização: {normalizar_telefone('91 98177-2611')}")
