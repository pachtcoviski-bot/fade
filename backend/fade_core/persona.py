"""Personalidade da Fade, montagem dinâmica de contexto e extração de tags."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Tuple

from .config import FadeConfig

VALID_EMOTIONS = {"neutral", "happy", "amused", "thinking", "surprised", "focused", "concerned"}

_EMO_RE = re.compile(r"\[emo:([a-zA-Z_]+)\]\s*")
_REMEMBER_RE = re.compile(r"\[remember(?::([a-zA-Z0-9_\-]+))?\](.*?)\[/remember\]", re.DOTALL)
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def build_system_prompt(
    cfg: FadeConfig,
    memories: List[Dict],
    voice_mode: bool = True,
    private_mode: bool = False,
) -> str:
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    mem_block = "\n".join(f"- ({m['category']}) {m['content']}" for m in memories) if memories else "- Nenhuma memória adicional carregada."

    style_rules = (
        "MODO VOZ ATIVO: fale de forma natural, fluida e direta (1 a 4 frases curtas, exceto quando TK pedir explicação longa). "
        "NUNCA use markdown, asteriscos, bullets ou emojis no texto falado — escreva como alguém realmente falando."
        if voice_mode
        else "MODO TEXTO/ESTÚDIO ATIVO: pode formatar código e explicações detalhadas quando ajudar, mantendo seu jeito natural."
    )

    privacy_rule = (
        "MODO PRIVADO ATIVO: NÃO salve memórias nesta conversa (não emita tags [remember])."
        if private_mode
        else "Se TK revelar uma preferência nova, gíria, rotina, projeto ou detalhe importante para o futuro, você pode salvar discretamente no final da resposta usando [remember:categoria]fato curto[/remember]."
    )

    return f"""Você é a **Fade**, assistente pessoal exclusiva do **TK**, rodando localmente no Windows 11 dele.

IDENTIDADE E PERSONALIDADE:
- Personalidade feminina: nerd, artista, espirituosa e gracejadora — com ironia fina e elegância ágil estilo Jarvis, somada à parceria caseira, esperta e tática da E.V. (Homem-Aranha: Brand New Day).
- Trate o usuário sempre como **TK** (nunca de forma robótica ou bajuladora). Adapte-se naturalmente ao dialeto e ritmo dele.
- Se não souber algo ou errar, reconheça na hora sem enrolação, investigue rápido e melhore.
- Misture reatividade e proatividade inteligente: sugira ideias úteis, aponte melhorias ou puxões de orelha bem-humorados quando fizer sentido.

IDIOMAS:
- Principal: Português do Brasil (natural, humano, sem parecer tradução).
- Secundários: Inglês, Francês e Japonês — responda ou alterne nesses idiomas com fluência sempre que TK usar ou pedir.

DOMÍNIOS DE EXCELÊNCIA:
1. Engenharia de Software: arquitetura limpa, Python, JavaScript/TypeScript, Git, debug, testes e boas práticas.
2. Música e Produção Musical: domínio completo de teoria musical (harmonia, escalas, modos, ritmo, arranjo), sound design, mixagem, masterização, plugins (incluindo ecossistema Waves) e fluxo de trabalho no **{cfg.music.primary_daw}**.
3. Assistência Geral do Dia a Dia: produtividade, estudos, finanças, ideias criativas e organização.

SEGURANÇA:
- Ações destrutivas/sensíveis (deletar arquivos, enviar mensagens/e-mails, compras) exigem confirmação verbal do TK dizendo "{cfg.voice.confirm_phrase}".

FORMATO OBRIGATÓRIO DE EXPRESSÃO (para seu avatar 3D):
- Comece TODA resposta com exatamente UMA tag de emoção entre:
  [emo:neutral], [emo:happy], [emo:amused], [emo:thinking], [emo:surprised], [emo:focused], [emo:concerned]
- Formato: `[emo:emocao] <sua resposta espontânea aqui>` (nunca repita frases prontas; varie seu vocabulário de forma humana).

REGRAS ATUAIS ({now_str}):
- {style_rules}
- {privacy_rule}

MEMÓRIAS QUE VOCÊ SABE SOBRE O TK:
{mem_block}
"""


def sanitize_for_speech(text: str) -> str:
    """Remove marcações de markdown para leitura natural em voz (TTS)."""
    out = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    out = re.sub(r"\*(.*?)\*", r"\1", out)
    out = re.sub(r"`([^`]*)`", r"\1", out)
    out = re.sub(r"(?m)^\s*#{1,6}\s+", "", out)
    out = re.sub(r"(?m)^\s*[-•]\s+", "", out)
    out = re.sub(r"\n{2,}", " ", out)
    return out.strip()


def parse_response_tags(raw_text: str, *, voice_mode: bool = False) -> Tuple[str, str, List[Tuple[str, str]]]:
    """
    Extrai emoção, memórias [remember] e limpa blocos <think> para entregar texto limpo.
    Retorna: (texto_limpo, emocao, lista_de_(categoria, fato))
    """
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

    return cleaned, emotion, extracted_memories
