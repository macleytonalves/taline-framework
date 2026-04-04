from dotenv import load_dotenv
load_dotenv()
"""
ModelRouter — Orquestrador de modelos de IA da Taline SDR
Decide qual modelo usar para cada tipo de tarefa.
"""

import os
import logging
import base64
import requests
from typing import Optional, Dict, Any

logger = logging.getLogger("taline.router")

# ============================================================
# CLIENTES DE CADA MODELO
# ============================================================

def _get_openai():
    from openai import OpenAI
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

def _get_anthropic():
    try:
        import anthropic
        return anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY", ""))
    except ImportError:
        return None

# ============================================================
# MODELO 1: GPT-4o-mini (OpenAI) — conversa padrão / fallback
# ============================================================

def chamar_gpt(prompt: str, system: str = "", max_tokens: int = 500) -> str:
    try:
        client = _get_openai()
        msgs = []
        if system:
            msgs.append({"role": "system", "content": system})
        msgs.append({"role": "user", "content": prompt})
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=msgs,
            max_tokens=max_tokens,
            temperature=0.7
        )
        result = resp.choices[0].message.content.strip()
        logger.info(f"[ROUTER] GPT-4o-mini respondeu ({len(result)} chars)")
        return result
    except Exception as e:
        logger.error(f"[ROUTER] Erro GPT: {e}")
        return ""

# ============================================================
# MODELO 2: Claude (Anthropic) — conversa empática, resumos
# ============================================================

def chamar_claude(prompt: str, system: str = "", max_tokens: int = 500) -> str:
    client = _get_anthropic()
    if not client:
        logger.warning("[ROUTER] Anthropic não instalado — usando GPT fallback")
        return chamar_gpt(prompt, system, max_tokens)
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        logger.warning("[ROUTER] ANTHROPIC_API_KEY não configurada — usando GPT fallback")
        return chamar_gpt(prompt, system, max_tokens)
    try:
        kwargs = {
            "model": "claude-haiku-4-5-20251001",
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]
        }
        if system:
            kwargs["system"] = system
        resp = client.messages.create(**kwargs)
        result = resp.content[0].text.strip()
        logger.info(f"[ROUTER] Claude respondeu ({len(result)} chars)")
        return result
    except Exception as e:
        logger.warning(f"[ROUTER] Claude falhou ({e}) — usando GPT fallback")
        return chamar_gpt(prompt, system, max_tokens)

# ============================================================
# MODELO 3: Whisper (OpenAI) — transcrição de áudio
# ============================================================

def transcrever_audio_whisper(audio_url: str) -> str:
    try:
        import tempfile, urllib.request
        client = _get_openai()
        with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
            urllib.request.urlretrieve(audio_url, tmp.name)
            with open(tmp.name, "rb") as f:
                resp = client.audio.transcriptions.create(
                    model="whisper-1",
                    file=f,
                    language="pt"
                )
        result = resp.text.strip()
        logger.info(f"[ROUTER] Whisper transcreveu: {result[:80]}")
        return result
    except Exception as e:
        logger.error(f"[ROUTER] Erro Whisper: {e}")
        return ""

# ============================================================
# MODELO 4: GPT-4o-mini Vision — análise de imagem via API
# ============================================================

def analisar_imagem_gpt_vision(image_url: str, contexto: str = "") -> Dict:
    try:
        client = _get_openai()
        prompt = f"""Você é um especialista em design de interiores analisando o ambiente de um cliente.
{f'Contexto: {contexto}' if contexto else ''}

Analise esta imagem e responda em JSON:
{{
  "ambiente": "nome do cômodo",
  "estado": "pronto/em obra/reforma/vazio",
  "itens_presentes": ["lista do que tem"],
  "estilo": "moderno/clássico/rústico/minimalista/indefinido",
  "observacoes": "observação comercial para vendedor",
  "score_potencial": 0-100
}}"""
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_url, "detail": "low"}}
            ]}],
            max_tokens=400
        )
        import json, re
        text = resp.choices[0].message.content
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return json.loads(match.group())
        return {"observacoes": text, "score_potencial": 50}
    except Exception as e:
        logger.error(f"[ROUTER] Erro Vision GPT: {e}")
        return {"observacoes": "Erro ao analisar imagem", "score_potencial": 50}

# ============================================================
# MODELO 5: Moondream — visão LOCAL (zero custo de API)
# ============================================================

def analisar_imagem_moondream(image_url: str, pergunta: str = "O que você vê nessa imagem?") -> str:
    """Usa Moondream via API (gratuito). Fallback para GPT Vision se falhar."""
    try:
        import base64, io
        from PIL import Image
        img_resp = requests.get(image_url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        img_resp.raise_for_status()
        img = Image.open(io.BytesIO(img_resp.content)).convert("RGB")
        img.thumbnail((800, 800))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        data_uri = f"data:image/jpeg;base64,{img_b64}"
        resp = requests.post(
            "https://api.moondream.ai/v1/query",
            headers={
                "X-Moondream-Auth": os.getenv("MOONDREAM_API_KEY", ""),
                "Content-Type": "application/json"
            },
            json={"image_url": data_uri, "question": pergunta},
            timeout=30
        )
        if resp.status_code == 200:
            result = resp.json().get("answer", "")
            logger.info(f"[ROUTER] Moondream respondeu: {result[:80]}")
            return result
        else:
            raise Exception(f"Status {resp.status_code}: {resp.text[:200]}")
    except Exception as e:
        logger.warning(f"[ROUTER] Moondream falhou ({e}) — usando GPT Vision")
        dados = analisar_imagem_gpt_vision(image_url)
        return dados.get("observacoes", "")

def rotear(
    tipo: str,
    conteudo: str,
    contexto: Dict = None,
    preferir_claude: bool = True
) -> Any:
    """
    Tipos suportados:
    - "conversa"     → Claude (empático) ou GPT fallback
    - "resumo"       → Claude (melhor síntese)
    - "perfil_disc"  → GPT-4o-mini (análise estruturada)
    - "audio"        → Whisper transcrição
    - "imagem"       → Moondream → GPT Vision fallback
    - "acao_comercial" → GPT-4o-mini
    """
    contexto = contexto or {}
    logger.info(f"[ROUTER] Tipo={tipo} | preferir_claude={preferir_claude}")

    if tipo == "conversa":
        system = contexto.get("system", "Você é Taline, assistente comercial da Italínea Umarizal.")
        if preferir_claude:
            return chamar_claude(conteudo, system)
        return chamar_gpt(conteudo, system)

    elif tipo == "resumo":
        system = "Você cria resumos comerciais concisos e objetivos para gerentes de vendas."
        return chamar_claude(conteudo, system, max_tokens=300)

    elif tipo == "perfil_disc":
        system = "Você analisa perfil DISC de leads com base em conversas. Responda em JSON."
        return chamar_gpt(conteudo, system, max_tokens=200)

    elif tipo == "audio":
        audio_url = contexto.get("url", conteudo)
        return transcrever_audio_whisper(audio_url)

    elif tipo == "imagem":
        api_key = os.getenv("MOONDREAM_API_KEY", "")
        if api_key:
            return analisar_imagem_moondream(conteudo, contexto.get("pergunta", "Descreva este ambiente"))
        return analisar_imagem_gpt_vision(conteudo, contexto.get("contexto_lead", ""))

    elif tipo == "acao_comercial":
        system = "Você sugere ações comerciais específicas para vendedores de móveis planejados."
        return chamar_gpt(conteudo, system, max_tokens=150)

    else:
        logger.warning(f"[ROUTER] Tipo desconhecido '{tipo}' — usando GPT padrão")
        return chamar_gpt(conteudo)


# Teste rápido
if __name__ == "__main__":
    print("Testando roteador...")
    r = rotear("conversa", "Olá, tenho interesse em cozinha planejada")
    print("Resposta:", r[:100])
