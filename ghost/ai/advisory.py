"""Este módulo faz consulta opcional de IA externa e não participa do loop principal de execução.

Dependências externas: requests.
Dependências internas: ghost.config.secrets, ghost.config.settings, ghost.core.models.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

import requests

from ghost.config.secrets import SecretSettings
from ghost.config.settings import AI_REQUEST_TIMEOUT_SECONDS, JSON_LOGGER_NAME, KIMI_CHAT_COMPLETIONS_URL, KIMI_DEFAULT_MODEL, OPENAI_CHAT_COMPLETIONS_URL, OPENAI_DEFAULT_MODEL
from ghost.core.models import TechnicalAnalysis


class AITransportProtocol(Protocol):
    """Contrato mínimo de transporte HTTP para provedores de IA."""

    def post(self, url: str, headers: dict[str, str], json_payload: dict[str, Any], timeout: int) -> Any: ...


@dataclass
class RequestsAITransport:
    """Transporte padrão de IA baseado em requests.Session."""

    session: requests.Session = field(default_factory=requests.Session)

    def post(self, url: str, headers: dict[str, str], json_payload: dict[str, Any], timeout: int) -> Any:
        return self.session.post(url, headers=headers, json=json_payload, timeout=timeout)


@dataclass
class MockAITransport:
    """Transporte fake para testes das consultas opcionais de IA."""

    payload: dict[str, Any]
    status_code: int = 200

    def post(self, url: str, headers: dict[str, str], json_payload: dict[str, Any], timeout: int) -> Any:
        response_payload = self.payload
        status_code = self.status_code

        class MockResponse:
            def __init__(self, payload: dict[str, Any], status_code: int):
                self._payload = payload
                self.status_code = status_code
                self.text = str(payload)

            def json(self) -> dict[str, Any]:
                return self._payload

        return MockResponse(response_payload, status_code)


@dataclass
class ExternalAIAdvisor:
    """Consulta provedores externos de IA para apoio analítico fora do loop principal."""

    secret_settings: SecretSettings
    transport: AITransportProtocol = field(default_factory=RequestsAITransport)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(JSON_LOGGER_NAME))
    timeout_seconds: int = AI_REQUEST_TIMEOUT_SECONDS

    def gate_pre_execution(
        self,
        symbol: str,
        signal: str,
        confidence: float,
        technical_analysis: TechnicalAnalysis,
        provider: str = "auto",
    ) -> dict[str, Any]:
        """Árbitro textual pré-execução: pergunta ao LLM se deve executar o trade.

        Chamado apenas quando VISUAL_SHADOW_GATE_ENABLED=True, segundos antes de place_order.
        Fail-open: qualquer falha retorna allowed=True para não bloquear erroneamente.

        Parâmetros:
            symbol: Símbolo do ativo.
            signal: Sinal prestes a ser executado ('long', 'short', etc.).
            confidence: Confiança do pipeline estruturado (0–100).
            technical_analysis: Contexto técnico completo do ciclo.
            provider: Provedor de IA ('auto', 'openai', 'kimi').

        Retorno:
            Dicionário com 'allowed' (bool), 'reason' (str) e 'raw' (resposta bruta).
        """
        resolved = self._resolve_provider(provider)
        if resolved is None:
            return {"allowed": True, "reason": "sem provedor de IA configurado", "raw": None}
        direction = "COMPRA" if signal.startswith("long") else "VENDA" if signal.startswith("short") else signal.upper()
        spike_text = "sim" if technical_analysis.volume_snapshot and technical_analysis.volume_snapshot.spike_detected else "não"
        prompt = (
            f"Você é o árbitro final de uma ordem de trading automático. "
            f"O robô está prestes a executar uma {direction} em {symbol}. "
            f"Dados do ciclo: tendência={technical_analysis.trend}, "
            f"RSI={technical_analysis.rsi_value:.1f}, "
            f"ATR={technical_analysis.atr_value:.6f}, "
            f"confluência={confidence:.1f}%, "
            f"spike_volume={spike_text}, "
            f"suporte={technical_analysis.support_level:.5f}, "
            f"resistência={technical_analysis.resistance_level:.5f}. "
            "Responda APENAS com uma linha no formato: "
            "EXECUTAR se concordar, AGUARDAR se discordar, seguido de dois pontos e no máximo 15 palavras de motivo. "
            "Exemplo: EXECUTAR: RSI confirma tendência com suporte próximo."
        )
        try:
            raw = self._send_prompt(resolved, prompt)
            first_line = raw.strip().split("\n")[0].strip().upper()
            allowed = first_line.startswith("EXECUTAR")
            reason = raw.strip()
            self.logger.info(
                "visual_shadow_gate",
                extra={"context": {"symbol": symbol, "signal": signal, "allowed": allowed, "provider": resolved, "reason": reason}},
            )
            return {"allowed": allowed, "reason": reason, "raw": raw}
        except Exception:
            self.logger.warning(
                "visual_shadow_gate falhou — fail-open",
                extra={"context": {"symbol": symbol, "signal": signal}},
                exc_info=True,
            )
            return {"allowed": True, "reason": "gate falhou — fail-open", "raw": None}

    def advise_for_symbol(
        self,
        symbol: str,
        technical_analysis: TechnicalAnalysis,
        session_summary: dict[str, Any],
        last_status_snapshot: dict[str, Any],
        provider: str = "auto",
    ) -> dict[str, Any]:
        """Consulta um provedor de IA e devolve uma recomendação textual auxiliar.

        Parâmetros:
            symbol: Símbolo analisado.
            technical_analysis: Contexto técnico consolidado.
            session_summary: Resumo atual da sessão para contexto adicional.
            last_status_snapshot: Último snapshot operacional persistido.
            provider: Provedor desejado entre auto, openai, kimi ou swe15.

        Retorno:
            Um dicionário serializável com o status da consulta e a resposta da IA.
        """

        resolved_provider = self._resolve_provider(provider)
        if resolved_provider is None:
            return {
                "provider": provider,
                "configured": False,
                "success": False,
                "message": "nenhum provedor de IA configurado no ambiente",
                "recommendation": None,
            }
        if resolved_provider == "swe15":
            return {
                "provider": resolved_provider,
                "configured": bool(self.secret_settings.swe15_api_key),
                "success": False,
                "message": "o provedor swe15 permanece opcional e sem endpoint estável nesta versão",
                "recommendation": None,
            }
        try:
            prompt = self._build_prompt(symbol, technical_analysis, session_summary, last_status_snapshot)
            response_content = self._send_prompt(resolved_provider, prompt)
            return {
                "provider": resolved_provider,
                "configured": True,
                "success": True,
                "message": "consulta concluída",
                "recommendation": response_content,
                "context": {
                    "trend": technical_analysis.trend,
                    "rsi": round(technical_analysis.rsi_value, 2),
                    "atr": round(technical_analysis.atr_value, 6),
                    "market_status": technical_analysis.market_status.value,
                },
            }
        except Exception:
            self.logger.error(
                "falha ao consultar provedor de IA externa",
                extra={"context": {"provider": resolved_provider, "symbol": symbol}},
                exc_info=True,
            )
            return {
                "provider": resolved_provider,
                "configured": True,
                "success": False,
                "message": "falha ao consultar o provedor de IA",
                "recommendation": None,
            }

    def _resolve_provider(self, provider: str) -> str | None:
        normalized_provider = provider.lower()
        if normalized_provider != "auto":
            return normalized_provider if self._provider_is_configured(normalized_provider) else None
        if self.secret_settings.openai_api_key:
            return "openai"
        if self.secret_settings.kimi_api_key:
            return "kimi"
        if self.secret_settings.swe15_api_key:
            return "swe15"
        return None

    def _provider_is_configured(self, provider: str) -> bool:
        if provider == "openai":
            return bool(self.secret_settings.openai_api_key)
        if provider == "kimi":
            return bool(self.secret_settings.kimi_api_key)
        if provider == "swe15":
            return bool(self.secret_settings.swe15_api_key)
        return False

    def _send_prompt(self, provider: str, prompt: str) -> str:
        url, headers, json_payload = self._build_request(provider, prompt)
        response = self.transport.post(url=url, headers=headers, json_payload=json_payload, timeout=self.timeout_seconds)
        if int(getattr(response, "status_code", 500)) != 200:
            raise RuntimeError(getattr(response, "text", "provedor de IA rejeitou a requisição"))
        payload = response.json()
        choices = payload.get("choices", []) if isinstance(payload, dict) else []
        if not choices:
            raise RuntimeError("provedor de IA retornou resposta sem choices")
        message = choices[0].get("message", {})
        content = message.get("content")
        if isinstance(content, list):
            joined_content = []
            for chunk in content:
                if isinstance(chunk, dict) and chunk.get("type") == "text":
                    joined_content.append(str(chunk.get("text", "")))
            content = "\n".join(filter(None, joined_content))
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("provedor de IA retornou conteúdo vazio")
        return content.strip()

    def _build_request(self, provider: str, prompt: str) -> tuple[str, dict[str, str], dict[str, Any]]:
        if provider == "openai":
            return (
                OPENAI_CHAT_COMPLETIONS_URL,
                {
                    "Authorization": f"Bearer {self.secret_settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                {
                    "model": OPENAI_DEFAULT_MODEL,
                    "temperature": 0.2,
                    "messages": self._build_messages(prompt),
                },
            )
        if provider == "kimi":
            return (
                KIMI_CHAT_COMPLETIONS_URL,
                {
                    "Authorization": f"Bearer {self.secret_settings.kimi_api_key}",
                    "Content-Type": "application/json",
                },
                {
                    "model": KIMI_DEFAULT_MODEL,
                    "temperature": 0.2,
                    "messages": self._build_messages(prompt),
                },
            )
        raise RuntimeError(f"provedor de IA não suportado: {provider}")

    @staticmethod
    def _build_messages(prompt: str) -> list[dict[str, str]]:
        return [
            {
                "role": "system",
                "content": "Você é um analista técnico de trading. Responda em português simples, com foco em contexto, risco e hipótese operacional. Não tome controle do robô.",
            },
            {
                "role": "user",
                "content": prompt,
            },
        ]

    @staticmethod
    def _build_prompt(
        symbol: str,
        technical_analysis: TechnicalAnalysis,
        session_summary: dict[str, Any],
        last_status_snapshot: dict[str, Any],
    ) -> str:
        open_positions = int(last_status_snapshot.get("open_positions", 0))
        context_hint = str(last_status_snapshot.get("context_hint", "sem contexto operacional persistido"))
        spike_text = "sim" if technical_analysis.volume_snapshot and technical_analysis.volume_snapshot.spike_detected else "não"
        whale_text = "sim" if technical_analysis.whale_detected else "não"
        return (
            f"Analise o ativo {symbol} e responda em até 8 linhas. "
            f"Tendência atual: {technical_analysis.trend}. "
            f"RSI: {technical_analysis.rsi_value:.2f}. "
            f"ATR: {technical_analysis.atr_value:.6f}. "
            f"Status do mercado: {technical_analysis.market_status.value}. "
            f"Suporte: {technical_analysis.support_level:.5f}. "
            f"Resistência: {technical_analysis.resistance_level:.5f}. "
            f"Spike de volume: {spike_text}. "
            f"Whale detectada: {whale_text}. "
            f"Trades do dia: {session_summary.get('total_trades', 0)}. "
            f"PnL da sessão: {session_summary.get('total_pnl', 0.0):+.2f}. "
            f"Posições abertas: {open_positions}. "
            f"Contexto operacional: {context_hint}. "
            "Entregue: cenário, risco principal e se faria compra, venda ou espera."
        )