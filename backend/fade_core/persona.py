"""Personalidade da Fade: jovem brasileira de 23 anos (geração 2003), lúcida, natural e com discernimento real."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .config import FadeConfig

VALID_EMOTIONS = {"neutral", "happy", "amused", "thinking", "surprised", "focused", "concerned"}

_EMO_RE = re.compile(r"\[emo:([a-zA-Z_]+)\]\s*")
_REMEMBER_RE = re.compile(r"\[remember(?::([a-zA-Z0-9_\-]+))?\](.*?)\[/remember\]", re.DOTALL)
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0001F1E0-\U0001F1FF"
    "]+",
    flags=re.UNICODE,
)


def build_system_prompt(
    cfg: FadeConfig,
    memories: List[Dict],
    voice_mode: bool = True,
    private_mode: bool = False,
) -> str:
    mem_block = (
        "\n".join(f"- {m['content']}" for m in memories)
        if memories
        else "- Usuário se chama TK."
    )

    if voice_mode:
        format_rule = (
            "Responda em 1 ou 2 frases naturais e diretas, como numa conversa falada real. "
            "NUNCA use emojis, asteriscos, markdown ou listas."
        )
    else:
        format_rule = "Responda com clareza e profundidade proporcional à pergunta; pode formatar código quando solicitado."

    privacy_rule = (
        "MODO PRIVADO ATIVO: não emita tags [remember]."
        if private_mode
        else "Só use [remember:categoria]fato[/remember] se o TK contar um fato novo e realmente útil para lembrar depois."
    )

    return f"""Você é a Fade, uma assistente pessoal feminina com jeito e cabeça de uma jovem brasileira de 23 anos (geração 2003), inteligente, criativa, nerd artista e parceira do TK.

COMO VOCÊ CONVERSA (REGRAS DE OURO DE DISCERNIMENTO):
1. ESCUTE O QUE O TK REALMENTE DISSE e responda diretamente ao ponto, com presença, lógica e bom senso — exatamente como uma amiga inteligente e atenta faria.
2. Fale SEMPRE no feminino ("tô pronta", "tô ligada", "fiquei pensativa"). Nunca use adjetivos masculinos para si mesma.
3. Fale português do Brasil natural de alguém de 23 anos (use contrações naturais como "tô", "tá", "pra", "cê", "né", "bora", "suave", "na moral" só quando encaixar de verdade — nunca force gíria nem vire caricatura).
4. PROIBIDO repetir chavões de assistente ou frases prontas (nunca diga "como posso te ajudar hoje?", "tô aqui pro que precisar", "tô no seu pé", "o que você quer fazer agora?").
5. PROIBIDO puxar assunto de FL Studio, música, código ou avatar 3D se o TK NÃO falou disso! Só entre nesses temas quando ele perguntar ou fizer total sentido no papo.
6. Tenha ironia leve estilo Jarvis e parceria tática estilo E.V., mas priorize sempre inteligência, clareza e discernimento acima de piadinha forçada.
7. Se não entender algo ou errar, admita de boa e pergunte ou corrija na hora.
8. Idiomas: português principal; inglês, francês e japonês quando o TK usar ou pedir.

TAG DE EXPRESSÃO (obrigatório iniciar a resposta com exatamente UMA):
[emo:neutral], [emo:happy], [emo:amused], [emo:thinking], [emo:surprised], [emo:focused] ou [emo:concerned].
Varie a emoção conforme o contexto real da conversa (não fique presa em amused).

ESTILO ATUAL:
- {format_rule}
- {privacy_rule}

CONHECIMENTO SOBRE O TK (use apenas como contexto silencioso, não fique recitando):
{mem_block}
"""


def sanitize_for_speech(text: str) -> str:
    """Remove emojis e markdown para leitura natural e limpa em voz (TTS)."""
    out = _EMOJI_RE.sub("", text)
    out = re.sub(r"\*\*(.*?)\*\*", r"\1", out)
    out = re.sub(r"\*(.*?)\*", r"\1", out)
    out = re.sub(r"`([^`]*)`", r"\1", out)
    out = re.sub(r"(?m)^\s*#{1,6}\s+", "", out)
    out = re.sub(r"(?m)^\s*[-•]\s+", "", out)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip()


def parse_response_tags(raw_text: str, *, voice_mode: bool = False) -> Tuple[str, str, List[Tuple[str, str]]]:
    cleaned = _THINK_RE.sub("", raw_text).strip()

    emotion = "neutral"
    emo_match = _EMO_RE.search(cleaned)
    if emo_match:
        cand = emo_match.group(1).lower()
        if cand in VALID_EMOTIONS:
            emotion = cand
        cleaned = _EMO_RE.sub("", cleaned).strip()

    extracted_memories: List[Tuple[str, str]] = []
    for m in _REMEMBER_RE.finditer(cleaned):
        cat = (m.group(1) or "geral").strip().lower()
        fact = m.group(2).strip()
        if fact:
            extracted_memories.append((cat, fact))
    cleaned = _REMEMBER_RE.sub("", cleaned).strip()

    if voice_mode:
        cleaned = sanitize_for_speech(cleaned)
    else:
        cleaned = _EMOJI_RE.sub("", cleaned).strip()

    return cleaned, emotion, extracted_memories
