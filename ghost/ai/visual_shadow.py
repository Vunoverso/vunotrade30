"""Este módulo faz análise visual de gráfico via GPT-4 Vision e não participa do loop principal de execução.

Uso opcional: chamado fora do ciclo ao vivo para comparar o sinal estruturado com a leitura
visual do chart. Não envia ordens. Não persiste em banco externo.

Dependências externas: openai.
Dependências internas: ghost.config.secrets, ghost.config.settings.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ghost.config.settings import JSON_LOGGER_NAME, VISUAL_SHADOW_MODEL

LOGGER = logging.getLogger(JSON_LOGGER_NAME)


# ── Tipos de resultado ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class VisualShadowResult:
    """Resultado da análise visual de um gráfico por IA."""

    status: str
    """Indica se a análise foi processada ou apenas capturada ('processed' | 'capture_only')."""

    alignment: str
    """Relação entre sinal estruturado e sinal visual ('aligned' | 'divergent_high' | 'divergent_low' | 'not_applicable')."""

    visual_signal: str
    """Sinal identificado visualmente pela IA ('buy' | 'sell' | 'hold' | 'unknown')."""

    visual_confidence: float
    """Confiança da leitura visual normalizada entre 0.0 e 1.0."""

    summary: str
    """Frase curta descrevendo o que a IA observou no gráfico."""

    rationale: str
    """Explicação do sinal visual ou motivo do fallback."""

    model_version: str
    """Modelo utilizado na análise visual."""

    quality: dict[str, float] = field(default_factory=dict)
    """Métricas de qualidade da imagem analisada."""

    market_read: dict[str, str] = field(default_factory=dict)
    """Leitura estruturada do mercado extraída da imagem (trend, volatility, structure)."""

    warnings: list[str] = field(default_factory=list)
    """Avisos emitidos pela IA ou pelo pipeline de validação."""

    conflict_reason: str | None = None
    """Motivo do conflito entre sinal visual e estruturado, quando houver."""

    chart_hash: str = ""
    """SHA-256 da imagem analisada, para rastreabilidade."""


# ── Helpers privados de imagem ────────────────────────────────────────────────


def _decode_chart_image(image_base64: str) -> bytes:
    """Decodifica uma string base64 (com ou sem prefixo data URI) para bytes."""
    raw = image_base64.split(",", 1)[1] if image_base64.startswith("data:") and "," in image_base64 else image_base64
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("chart_image_base64 inválido") from exc


def _chart_hash(image_bytes: bytes) -> str:
    """Calcula o hash SHA-256 dos bytes da imagem para rastreabilidade."""
    return hashlib.sha256(image_bytes).hexdigest()


def _png_dimensions(image_bytes: bytes) -> tuple[int, int]:
    """Lê largura e altura de um PNG sem carregar a imagem completa em memória."""
    if len(image_bytes) < 24 or image_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("imagem não é um PNG válido")
    return struct.unpack(">II", image_bytes[16:24])


def _assess_image_quality(width: int, height: int, size_bytes: int) -> dict[str, float]:
    """Calcula métricas de qualidade da imagem com base em resolução e tamanho."""
    pixels = width * height
    size_kb = size_bytes / 1024
    image_clarity = min(1.0, max(0.2, pixels / float(1600 * 900)))
    chart_visibility = min(1.0, max(0.2, size_kb / 180.0))
    overlay_density = 0.35 if size_kb > 220 else 0.22 if size_kb > 120 else 0.12
    score = min(0.98, round(image_clarity * 0.55 + chart_visibility * 0.35 + (1.0 - overlay_density) * 0.10, 4))
    return {
        "score": score,
        "image_clarity": round(image_clarity, 4),
        "chart_visibility": round(chart_visibility, 4),
        "overlay_density": round(overlay_density, 4),
    }


def _normalize_signal(value: Any) -> str:
    """Normaliza o sinal textual retornado pela IA para o vocabulário canônico."""
    signal = str(value or "unknown").strip().lower()
    return signal if signal in {"buy", "sell", "hold"} else "unknown"


def _resolve_alignment(structured_signal: str, visual_signal: str, visual_confidence: float) -> str:
    """Determina o grau de alinhamento entre sinal estruturado e sinal visual."""
    structured = structured_signal.strip().lower()
    if visual_signal == "unknown":
        return "not_applicable"
    if structured == visual_signal:
        return "aligned"
    return "divergent_high" if visual_confidence >= 0.72 else "divergent_low"


# ── Chamada à API de visão ────────────────────────────────────────────────────


def _call_vision_api(api_key: str, model: str, symbol: str | None, timeframe: str | None, structured_signal: str, structured_confidence: float, image_base64: str) -> dict[str, Any]:
    """Envia a imagem e o contexto estruturado para o modelo de visão e retorna o payload JSON."""
    from openai import OpenAI  # importação local para não falhar quando openai não está instalado

    client = OpenAI(api_key=api_key)
    prompt = (
        "Você está em shadow mode do robô trader. Analise apenas a imagem do gráfico e retorne JSON puro com as chaves "
        "summary, setup_guess, signal_bias, confidence, market_read, evidence, warnings e rationale. "
        f"Contexto estruturado: symbol={symbol} timeframe={timeframe} "
        f"structured_signal={structured_signal} structured_confidence={structured_confidence}. "
        "signal_bias deve ser buy, sell, hold ou unknown. confidence deve ficar entre 0 e 1. "
        "market_read deve ter trend, volatility e structure. warnings deve ser array de strings."
    )
    response = client.chat.completions.create(
        model=model,
        temperature=0.1,
        max_tokens=350,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "Responda apenas JSON válido e não proponha execução direta de ordem."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_base64}"}},
                ],
            },
        ],
    )
    content = response.choices[0].message.content if response.choices else "{}"
    payload = json.loads(content or "{}")
    if not isinstance(payload, dict):
        raise ValueError("Resposta visual sem objeto JSON válido")
    return payload


# ── Função pública principal ──────────────────────────────────────────────────


def analyze_chart_image(
    *,
    image_base64: str,
    symbol: str | None = None,
    timeframe: str | None = None,
    structured_signal: str = "unknown",
    structured_confidence: float = 0.0,
    api_key: str | None = None,
) -> VisualShadowResult:
    """Analisa visualmente um gráfico via GPT-4 Vision e compara com o sinal estruturado.

    Parâmetros:
        image_base64: Screenshot do gráfico em base64 (com ou sem prefixo data URI).
        symbol: Símbolo do ativo exibido no gráfico, para contexto.
        timeframe: Timeframe do gráfico, para contexto.
        structured_signal: Sinal emitido pelo pipeline estruturado ('buy', 'sell', 'hold').
        structured_confidence: Confiança do sinal estruturado entre 0.0 e 1.0.
        api_key: Chave de API OpenAI. Se ausente, tenta ler de SecretSettings.

    Retorno:
        Um VisualShadowResult com alignment, sinal visual, rationale e métricas de qualidade.
        Em caso de falha (API indisponível, chave ausente, imagem inválida), retorna resultado
        em modo capture_only sem levantar exceção.
    """
    if not api_key:
        from ghost.config.secrets import SecretSettings
        api_key = (SecretSettings.from_env().openai_api_key or "").strip()

    try:
        image_bytes = _decode_chart_image(image_base64)
        width, height = _png_dimensions(image_bytes)
        quality = _assess_image_quality(width, height, len(image_bytes))
        img_hash = _chart_hash(image_bytes)
    except ValueError as exc:
        LOGGER.warning(
            "visual shadow: imagem inválida",
            extra={"context": {"symbol": symbol, "error": str(exc)}},
        )
        return VisualShadowResult(
            status="capture_only",
            alignment="not_applicable",
            visual_signal="unknown",
            visual_confidence=0.0,
            summary="Imagem inválida ou não processável.",
            rationale=str(exc),
            model_version="none",
            warnings=[str(exc)],
        )

    if not api_key or not VISUAL_SHADOW_MODEL:
        LOGGER.warning(
            "visual shadow: API ou modelo não configurado",
            extra={"context": {"symbol": symbol, "model": VISUAL_SHADOW_MODEL}},
        )
        return VisualShadowResult(
            status="capture_only",
            alignment="not_applicable",
            visual_signal="unknown",
            visual_confidence=0.0,
            summary="Análise visual indisponível: API ou modelo não configurado.",
            rationale="vision_api_unconfigured",
            model_version="none",
            quality=quality,
            chart_hash=img_hash,
            warnings=["vision_api_unconfigured"],
        )

    try:
        payload = _call_vision_api(
            api_key=api_key,
            model=VISUAL_SHADOW_MODEL,
            symbol=symbol,
            timeframe=timeframe,
            structured_signal=structured_signal,
            structured_confidence=structured_confidence,
            image_base64=image_base64,
        )
    except Exception as exc:
        LOGGER.warning(
            "visual shadow: erro na chamada à API de visão",
            extra={"context": {"symbol": symbol, "model": VISUAL_SHADOW_MODEL, "error": str(exc)}},
        )
        return VisualShadowResult(
            status="capture_only",
            alignment="not_applicable",
            visual_signal="unknown",
            visual_confidence=0.0,
            summary="Erro ao consultar a API de visão.",
            rationale=str(exc),
            model_version=VISUAL_SHADOW_MODEL,
            quality=quality,
            chart_hash=img_hash,
            warnings=[str(exc)],
        )

    visual_signal = _normalize_signal(payload.get("signal_bias"))
    visual_confidence = max(0.0, min(float(payload.get("confidence", 0.0) or 0.0), 1.0))
    alignment = _resolve_alignment(structured_signal, visual_signal, visual_confidence)
    conflict_reason = None if alignment == "aligned" else str(payload.get("rationale") or "visual_divergence")

    LOGGER.info(
        "visual shadow: análise concluída",
        extra={
            "context": {
                "symbol": symbol,
                "structured_signal": structured_signal,
                "visual_signal": visual_signal,
                "alignment": alignment,
                "visual_confidence": round(visual_confidence, 3),
                "quality_score": quality.get("score"),
                "chart_hash": img_hash[:16],
            }
        },
    )

    return VisualShadowResult(
        status="processed",
        alignment=alignment,
        visual_signal=visual_signal,
        visual_confidence=visual_confidence,
        summary=str(payload.get("summary") or "Leitura visual processada."),
        rationale=str(payload.get("rationale") or "Leitura visual concluída."),
        model_version=VISUAL_SHADOW_MODEL,
        quality=quality,
        market_read=dict(payload.get("market_read") or {"trend": "unknown", "volatility": "unknown", "structure": "unknown"}),
        warnings=list(payload.get("warnings") or []),
        conflict_reason=conflict_reason,
        chart_hash=img_hash,
    )


def analyze_chart_image_from_file(
    image_path: str,
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
    structured_signal: str = "unknown",
    structured_confidence: float = 0.0,
    api_key: str | None = None,
) -> VisualShadowResult:
    """Analisa visualmente um gráfico a partir de um arquivo PNG em disco.

    Parâmetros:
        image_path: Caminho absoluto ou relativo para o arquivo PNG.
        symbol: Símbolo do ativo exibido no gráfico.
        timeframe: Timeframe do gráfico.
        structured_signal: Sinal do pipeline estruturado.
        structured_confidence: Confiança do sinal estruturado entre 0.0 e 1.0.
        api_key: Chave de API OpenAI opcional.

    Retorno:
        Um VisualShadowResult com o resultado da análise visual.
    """
    try:
        with open(image_path, "rb") as fh:
            raw_bytes = fh.read()
        image_base64 = base64.b64encode(raw_bytes).decode("ascii")
    except OSError as exc:
        LOGGER.warning(
            "visual shadow: falha ao ler arquivo de imagem",
            extra={"context": {"path": image_path, "error": str(exc)}},
        )
        return VisualShadowResult(
            status="capture_only",
            alignment="not_applicable",
            visual_signal="unknown",
            visual_confidence=0.0,
            summary="Arquivo de imagem não encontrado ou inacessível.",
            rationale=str(exc),
            model_version="none",
            warnings=[str(exc)],
        )

    return analyze_chart_image(
        image_base64=image_base64,
        symbol=symbol,
        timeframe=timeframe,
        structured_signal=structured_signal,
        structured_confidence=structured_confidence,
        api_key=api_key,
    )


def result_as_dict(result: VisualShadowResult) -> dict[str, Any]:
    """Serializa um VisualShadowResult para dicionário compatível com JSON.

    Parâmetros:
        result: Resultado da análise visual a serializar.

    Retorno:
        Um dicionário com todos os campos do resultado.
    """
    return {
        "status": result.status,
        "alignment": result.alignment,
        "visual_signal": result.visual_signal,
        "visual_confidence": result.visual_confidence,
        "summary": result.summary,
        "rationale": result.rationale,
        "model_version": result.model_version,
        "quality": result.quality,
        "market_read": result.market_read,
        "warnings": result.warnings,
        "conflict_reason": result.conflict_reason,
        "chart_hash": result.chart_hash,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
    }
