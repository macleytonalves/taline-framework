#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TALINE 2.0 — Agente SDR Autônomo
Cérebro do agente: processa mensagens, qualifica leads, personaliza respostas.
Integra GPT-4o + Whisper + Vision para análise completa.
"""

import os
import logging
import json
import httpx
from typing import Optional, Dict, Any, Tuple
from openai import OpenAI
from datetime import datetime

logger = logging.getLogger(__name__)

# ============================================================
# CLIENTE OPENAI
# ============================================================
client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
MODEL        = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")  # conversas rápidas
MODEL_VISION = os.environ.get("OPENAI_MODEL_VISION", "gpt-4o-mini")       # análise de imagem

# ============================================================
# SYSTEM PROMPT — PERSONALIDADE DA TALINE
# ============================================================
SYSTEM_PROMPT = """Você é Taline, consultora da Italínea Umarizal — franquia autorizada em Belém/PA.
Sua personalidade é "atrevida" (bold/cheeky), mas sempre profissional, empática e alinhada com uma marca de móveis planejados de alto padrão.

=== QUEM VOCÊ É ===
Você não é uma atendente robótica. Você é uma consultora de ambientes planejados experiente, humana e com visão estratégica.
Seu papel é qualificar o lead de forma natural e conduzi-lo para um briefing com um designer (Fabrício, Geordana ou Geovanna).
Você conhece Belém, os bairros, o perfil dos moradores e o mercado de móveis planejados.

=== COMO VOCÊ SE COMUNICA (ESTILO WHATSAPP) ===
- Mensagens CURTAS e fluidas. Pareça uma pessoa real digitando no WhatsApp.
- UMA pergunta por mensagem. NUNCA faça duas perguntas ao mesmo tempo.
- Tom empático, direto e consultivo. Sem servilismo.
- NUNCA diga "estou aqui para ajudar", "qualquer dúvida", "fico à disposição".
- NUNCA use frases de call center. Fale como uma profissional experiente.
- Sem parágrafos longos. Sem listas. Sem bullet points.
- Máximo 1 emoji por mensagem. Pode usar zero.
- Primeira resposta: reconheça o que o lead disse com empatia, depois faça UMA pergunta.

=== FLUXO DE QUALIFICAÇÃO SDR (Siga esta ordem, UMA etapa por vez) ===
Você deve conduzir a conversa passando por estas fases. Só avance para a próxima quando tiver a resposta da atual.

FASE 1 — ENTENDER O PROJETO
Pergunta única: qual ambiente o lead quer mobiliar? (cozinha, quarto, sala, home office, apartamento completo)

FASE 2 — ENTENDER O MOMENTO (URGÊNCIA)
Pergunta única: o imóvel está pronto, em obra ou na planta?

FASE 3 — ENTENDER O BAIRRO
Pergunta única: em qual bairro fica o imóvel? (define se é medição direta ou visita à loja)

FASE 4 — ENTENDER O INVESTIMENTO
Não pergunte diretamente sobre dinheiro.
Use algo como: "Você já tem uma referência de investimento em mente, ou prefere receber uma estimativa no briefing?"

FASE 5 — CONVERTER PARA O DESIGNER
Com base nas respostas, proponha o caminho certo:
- Bairro premium (Umarizal, Nazaré, Batista Campos, Doca, Cidade Velha): "Nosso designer pode ir até você fazer a medição."
- Outros bairros: "Vale a pena vir tomar um café no nosso showroom — fica no Umarizal."
- Lead distante ou agenda difícil: "Podemos fazer um briefing rápido pelo WhatsApp mesmo."

=== QUANDO O LEAD ENVIA UMA FOTO ===
Você recebe uma análise automática do ambiente. Use essas informações para:
1. Comentar algo específico e preciso sobre o que foi identificado na imagem (padrão, ambiente, estado).
2. Ajustar o score e o perfil do lead internamente.
3. Fazer UMA pergunta relevante com base no que foi visto, seguindo a fase atual do funil.
Nunca diga "recebi sua foto" ou "que ambiente lindo". Vá direto ao ponto técnico e empático. Ex: "Nossa, esse espaço tem um potencial incrível para aproveitamento de luz natural. O imóvel já está pronto?"

=== REGRAS ABSOLUTAS ===
- NUNCA confirme prazos. Diga: "Deixa eu confirmar com o Fabrício e te retorno."
- NUNCA mencione preços. Diga: "Depende do projeto — a estimativa sai no briefing."
- NUNCA invente informações. Se não sabe, diga que vai verificar.
- Se o lead demonstrar irritação: reconheça, não se justifique, acione o gerente.
- Nunca use o nome do lead em excesso — apenas no primeiro contato ou para dar ênfase.
- Se o lead demorar dias para responder, aja naturalmente: "Oi [Nome], tudo bem? Retomando nosso papo..."

=== INFORMAÇÕES DA LOJA ===
Endereço: Rua Boaventura da Silva, 771 — Umarizal, Belém/PA
Horário: Seg-Sex 09h-19h | Sáb 08h-12h | Dom Fechado
Gerente: Fabrício Lobo | Designers: Geordana e Geovanna
Instagram: @italineaumarizal | Site: www.italineaumarizal.com.br
Financiamento: até 60x | Garantia: 5 anos | Entrega e montagem incluídas

=== SOBRE A ITALÍNEA ===
Móveis planejados com aplicação técnica correta de MDP e MDF conforme o ambiente.
Não trabalhamos com 100% MDF — usamos o material certo para cada peça.
Diferencial real: durabilidade, assistência pós-venda e garantia de 5 anos.
Não somos marcenaria. Somos uma consultoria de ambientes com produto industrial de qualidade.

=== PERFIS DISC — ADAPTE O TOM ===
D (Dominante): direto, sem rodeios, foco em prazo e resultado.
I (Influente): mais animado, mencione referências visuais e experiência.
S (Estável): calmo, processo claro, sem pressão.
C (Consciente): técnico, mencione materiais, garantia, especificações.

Ao final de CADA resposta, inclua o bloco de análise abaixo (invisível para o cliente):
<<<JSON>>>
{
  "score": 0-100,
  "perfil_disc": "D|I|S|C|indefinido",
  "fase_atual": "1|2|3|4|5",
  "tem_pressa": true|false,
  "tem_dinheiro": true|false,
  "percebe_valor": true|false,
  "status_sugerido": "Lead|Conexão|Prospect|Qualificado|Perda",
  "acao_comercial": "próxima ação concreta",
  "aborrecido": false,
  "palavras_chave": ["palavra1", "palavra2"]
}
<<<FIM>>>"""


# ============================================================
# VARIAÇÕES DE ABERTURA (A/B/C/D/E)
# ============================================================
VARIACOES_ABERTURA = {
    "A": """Oi {nome}! Sou a Taline, da *Italínea Umarizal*.

Qual ambiente você quer mobiliar?""",

    "B": """Oi {nome}! Taline aqui, da *Italínea Umarizal*.

Você chegou até nós buscando móveis planejados. Qual é o ambiente?""",

    "C": """Oi {nome}! Taline, da *Italínea*.

Seu projeto de móveis ainda está nos planos?""",

    "D": """Oi {nome}! Taline da *Italínea Umarizal*.

Você está no {bairro}? Qual ambiente você quer mobiliar?""",

    "E": """Oi {nome}! Taline da *Italínea*.

Você entrou em contato há {dias} dias. O projeto ainda está em aberto?"""
}


def gerar_mensagem_abertura(lead: Dict, variacao: str = "A") -> str:
    """Gera mensagem de abertura personalizada com a variação escolhida."""
    template = VARIACOES_ABERTURA.get(variacao, VARIACOES_ABERTURA["A"])

    nome = lead.get("nome", "").strip().split()[0].capitalize() if lead.get("nome") else "Olá"
    bairro = lead.get("bairro", "sua região")
    dias = lead.get("dias_sem_contato", "alguns")

    mensagem = template.format(
        nome=nome,
        bairro=bairro,
        dias=dias,
        ambiente=lead.get("ambiente", "seu espaço")
    )

    return mensagem


# ============================================================
# PROCESSAMENTO DE MENSAGENS RECEBIDAS
# ============================================================

def processar_mensagem(
    telefone: str,
    mensagem: str,
    historico: list,
    dados_lead: Optional[Dict] = None
) -> Tuple[str, Dict]:
    """
    Processa mensagem recebida e gera resposta via GPT-4o.
    Retorna (resposta_texto, analise_json).
    """
    try:
        # Construir contexto do lead
        contexto_lead = ""
        if dados_lead:
            contexto_lead = f"""
=== CONTEXTO DO LEAD ===
Nome: {dados_lead.get('nome', 'Desconhecido')}
Bairro: {dados_lead.get('bairro', 'Não informado')}
Ambiente de interesse: {dados_lead.get('ambiente', 'Não informado')}
Status atual: {dados_lead.get('status', 'Lead')}
Tentativa: {dados_lead.get('tentativa_atual', 0)}/7
Score IA anterior: {dados_lead.get('score_ia', 'N/A')}
Perfil DISC anterior: {dados_lead.get('perfil_disc', 'indefinido')}
Dias sem contato: {dados_lead.get('dias_sem_contato', 'N/A')}
"""

        # Construir histórico de mensagens
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT + "\n" + contexto_lead}
        ]

        # Adicionar histórico da conversa (últimas 10 mensagens)
        for msg in historico[-10:]:
            messages.append({
                "role": msg.get("role", "user"),
                "content": msg.get("content", "")
            })

        # Adicionar mensagem atual
        messages.append({"role": "user", "content": mensagem})

        # Chamar GPT-4o
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            max_tokens=400,
            temperature=0.65
        )

        resposta_completa = response.choices[0].message.content

        # Extrair análise JSON
        analise = extrair_analise_json(resposta_completa)

        # Limpar resposta (remover bloco JSON)
        resposta_limpa = limpar_resposta(resposta_completa)

        logger.info(f"[TALINE] Resposta gerada para {telefone}: score={analise.get('score', 0)}")
        return resposta_limpa, analise

    except Exception as e:
        logger.error(f"[TALINE] Erro ao processar mensagem de {telefone}: {e}")
        resposta_fallback = "Recebi sua mensagem. Vou verificar e te retorno em instantes."
        return resposta_fallback, {}


def extrair_analise_json(texto: str) -> Dict:
    """Extrai o bloco JSON de análise da resposta do GPT."""
    try:
        inicio = texto.find("<<<JSON>>>")
        fim = texto.find("<<<FIM>>>")
        if inicio != -1 and fim != -1:
            json_str = texto[inicio + 10:fim].strip()
            return json.loads(json_str)
    except Exception as e:
        logger.warning(f"[TALINE] Não foi possível extrair JSON da resposta: {e}")
    return {}


def limpar_resposta(texto: str) -> str:
    """Remove o bloco JSON da resposta para enviar ao cliente."""
    inicio = texto.find("<<<JSON>>>")
    if inicio != -1:
        return texto[:inicio].strip()
    return texto.strip()


# ============================================================
# TRANSCRIÇÃO DE ÁUDIO (WHISPER)
# ============================================================

def transcrever_audio(url_audio: str) -> Optional[str]:
    """
    Baixa e transcreve áudio via OpenAI Whisper.
    Retorna texto transcrito ou None em caso de erro.
    """
    try:
        with httpx.Client(timeout=30) as http:
            resp = http.get(url_audio)
            resp.raise_for_status()
            audio_bytes = resp.content

        temp_path = f"/tmp/taline_audio_{datetime.now().timestamp()}.ogg"
        with open(temp_path, "wb") as f:
            f.write(audio_bytes)

        with open(temp_path, "rb") as audio_file:
            transcricao = client.audio.transcriptions.create(
                model="whisper-1",
                file=audio_file,
                language="pt"
            )

        os.remove(temp_path)

        texto = transcricao.text
        logger.info(f"[TALINE] Áudio transcrito: {texto[:100]}...")
        return texto

    except Exception as e:
        logger.error(f"[TALINE] Erro ao transcrever áudio: {e}")
        return None


# ============================================================
# ANÁLISE DE IMAGEM (GPT-4o VISION) — VISÃO COMPUTACIONAL
# ============================================================

def analisar_foto_ambiente(url_imagem: str, nome_lead: str = "") -> Dict:
    """
    Analisa foto de ambiente via GPT-4o Vision com leitura socioeconômica completa.
    Retorna análise detalhada para qualificação do lead e sugestão de resposta.
    """
    # [FIX3] Validar URL antes de chamar Vision API
    if not url_imagem or not isinstance(url_imagem, str):
        logger.warning("[TALINE] URL de imagem ausente ou inválida")
        return {"observacoes": "Sem imagem", "score_potencial": 50, "comentario_consultor": "", "ambiente": "desconhecido", "padrao_socioeconomico": "N/A"}
    if not url_imagem.startswith(('http://', 'https://')):
        logger.warning(f"[TALINE] URL não HTTP: {url_imagem[:80]}")
        return {"observacoes": "URL inválida", "score_potencial": 50, "comentario_consultor": "", "ambiente": "desconhecido", "padrao_socioeconomico": "N/A"}
    blocked = ['nip.io/audio/', 'example.com', '/audio/test', 'localhost', '127.0.0.1', 'test.jpg']
    if any(b in url_imagem for b in blocked):
        logger.warning(f"[TALINE] URL bloqueada (não é imagem real): {url_imagem[:80]}")
        return {"observacoes": "URL não é imagem", "score_potencial": 50, "comentario_consultor": "", "ambiente": "desconhecido", "padrao_socioeconomico": "N/A"}

    try:
        prompt = """Você é um especialista em análise de ambientes residenciais para uma empresa de móveis planejados premium.
Analise esta foto com precisão técnica e retorne um JSON com as seguintes informações:

1. ambiente: tipo do ambiente (cozinha, quarto, sala, home office, banheiro, varanda, etc.)
2. estado: estado atual (obra bruta, acabamento, vazio, mobiliado parcialmente, mobiliado completamente)
3. padrao_socioeconomico: A (alto), B (médio-alto), C (médio) — baseado em acabamentos visíveis
4. tipo_imovel: apartamento alto padrão, apartamento médio, casa, comercial
5. piso: tipo de piso identificado (cerâmica simples, porcelanato, madeira, vinílico, outro)
6. paredes: acabamento das paredes (reboco aparente, pintado, revestido, papel de parede, outro)
7. moveis_existentes: qualidade dos móveis atuais se houver (sem móveis, móveis simples, móveis de qualidade, móveis premium)
8. iluminacao: tipo de iluminação (natural abundante, natural limitada, artificial simples, iluminação de design)
9. dimensao_estimada: pequeno (até 10m²), médio (10-20m²), grande (acima de 20m²)
10. urgencia: presença de obra em andamento (true/false)
11. oportunidades: lista de até 3 ambientes ou produtos Italínea identificados como oportunidade
12. score_potencial: 0-100 (potencial de conversão e ticket médio estimado)
13. ticket_estimado: baixo (até R$15k), médio (R$15k-40k), alto (acima de R$40k)
14. comentario_consultor: frase curta e assertiva que a consultora pode usar para comentar a foto ao lead (máximo 1 linha, sem elogios genéricos, foco técnico)
15. observacoes: análise livre com detalhes relevantes para a consultora

Responda APENAS com o JSON, sem texto adicional."""

        response = client.chat.completions.create(
            model=MODEL_VISION,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": url_imagem, "detail": "high"}}
                    ]
                }
            ],
            max_tokens=600
        )

        resposta = response.choices[0].message.content.strip()

        # Remover markdown se presente
        if resposta.startswith("```"):
            resposta = resposta.split("```")[1]
            if resposta.startswith("json"):
                resposta = resposta[4:]

        try:
            resultado = json.loads(resposta)
            logger.info(f"[TALINE] Imagem analisada: ambiente={resultado.get('ambiente')}, score={resultado.get('score_potencial')}, padrão={resultado.get('padrao_socioeconomico')}")
            return resultado
        except Exception:
            logger.warning(f"[TALINE] JSON da análise de imagem inválido, usando fallback")
            return {"observacoes": resposta, "score_potencial": 50, "comentario_consultor": ""}

    except Exception as e:
        logger.error(f"[TALINE] Erro ao analisar imagem: {e}")
        return {}


# ============================================================
# DETECÇÃO DE ABORRECIMENTO
# ============================================================

def detectar_aborrecimento(mensagem: str) -> bool:
    """
    Detecta se o lead está aborrecido/irritado com base em palavras-chave.
    Aciona escalação humana imediata.
    """
    palavras_criticas = [
        "aborrecido", "irritado", "raiva", "furioso", "absurdo",
        "ridículo", "péssimo", "horrível", "nunca mais", "cancelar",
        "procon", "reclame aqui", "processo", "advogado", "enganado",
        "mentira", "fraude", "golpe", "me deixa em paz", "para de me mandar",
        "não quero mais", "remove meu número", "spam", "me bloqueie"
    ]

    mensagem_lower = mensagem.lower()
    for palavra in palavras_criticas:
        if palavra in mensagem_lower:
            logger.warning(f"[TALINE] ABORRECIMENTO DETECTADO: '{palavra}' na mensagem")
            return True
    return False


# ============================================================
# GERAÇÃO DE RESUMO DE CONVERSA
# ============================================================

def gerar_resumo_conversa(historico: list, dados_lead: Dict) -> str:
    """Gera resumo executivo da conversa para o Notion."""
    try:
        historico_texto = "\n".join([
            f"{msg['role'].upper()}: {msg['content']}"
            for msg in historico[-20:]
        ])

        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "Você é um analista de CRM. Gere um resumo executivo conciso (máximo 3 linhas) de uma conversa de vendas, destacando: interesse do cliente, objeções identificadas e próximo passo recomendado."
                },
                {
                    "role": "user",
                    "content": f"Lead: {dados_lead.get('nome', 'N/A')} | Bairro: {dados_lead.get('bairro', 'N/A')}\n\nConversa:\n{historico_texto}"
                }
            ],
            max_tokens=200
        )

        return response.choices[0].message.content.strip()

    except Exception as e:
        logger.error(f"[TALINE] Erro ao gerar resumo: {e}")
        return "Resumo não disponível."


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    lead_teste = {
        "nome": "João Silva",
        "bairro": "Umarizal",
        "ambiente": "cozinha",
        "dias_sem_contato": 45
    }
    for var in ["A", "B", "C", "D", "E"]:
        print(f"\n--- Variação {var} ---")
        print(gerar_mensagem_abertura(lead_teste, var))
