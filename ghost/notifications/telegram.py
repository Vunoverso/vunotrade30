"""Este módulo faz envio assíncrono para Telegram e não contém token hardcoded nem lógica de negócio do robô.

Dependências externas: requests.
Dependências internas: ghost.config.secrets, ghost.config.settings, ghost.notifications.formatter.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import requests

from ghost.config.secrets import SecretSettings
from ghost.config.settings import JSON_LOGGER_NAME, TELEGRAM_CONTEXT_THROTTLE_SECONDS, TELEGRAM_MARKET_CLOSED_THROTTLE_SECONDS, TELEGRAM_MARKET_OPENING_SOON_THROTTLE_SECONDS
from ghost.notifications.formatter import format_notification


class TelegramTransportProtocol(Protocol):
    """Contrato mínimo do transporte HTTP do Telegram."""

    def post(self, url: str, data: dict[str, Any], timeout: int) -> Any: ...


@dataclass
class RequestsTelegramTransport:
    """Transporte HTTP padrão usando requests.Session."""

    session: requests.Session = field(default_factory=requests.Session)

    def post(self, url: str, data: dict[str, Any], timeout: int) -> Any:
        return self.session.post(url, data=data, timeout=timeout)


@dataclass
class MockTelegramTransport:
    """Transporte fake para testes e execução local sem rede."""

    sent_messages: list[dict[str, Any]] = field(default_factory=list)

    def post(self, url: str, data: dict[str, Any], timeout: int) -> Any:
        self.sent_messages.append({"url": url, "data": data, "timeout": timeout})
        return type("MockResponse", (), {"status_code": 200, "text": "ok", "json": lambda self: {"ok": True}})()


@dataclass
class TelegramNotifier:
    """Enfileira e envia mensagens para o Telegram sem bloquear o ciclo principal."""

    secret_settings: SecretSettings
    transport: TelegramTransportProtocol = field(default_factory=RequestsTelegramTransport)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(JSON_LOGGER_NAME))
    timeout_seconds: int = 5
    message_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = field(default_factory=queue.Queue)
    running: bool = False
    worker: threading.Thread | None = None
    last_error: str | None = None
    throttle_registry: dict[str, float] = field(default_factory=dict)

    def start(self) -> None:
        """Inicia a thread de envio assíncrono.

        Parâmetros:
            Nenhum.

        Retorno:
            Nenhum.
        """

        if self.running:
            return
        self.running = True
        self.worker = threading.Thread(target=self._worker_loop, name="telegram-notifier", daemon=True)
        self.worker.start()

    def stop(self) -> None:
        """Para a thread de envio assíncrono.

        Parâmetros:
            Nenhum.

        Retorno:
            Nenhum.
        """

        if not self.running:
            return
        self.running = False
        self.message_queue.put(None)
        if self.worker is not None:
            self.worker.join(timeout=1)

    def notify(self, event_type: str, payload: dict[str, Any]) -> None:
        """Enfileira um evento para envio ao Telegram quando a integração está habilitada.

        Parâmetros:
            event_type: Tipo textual do evento.
            payload: Estrutura serializável do evento.

        Retorno:
            Nenhum.
        """

        if not self.is_enabled:
            self.logger.info("telegram desabilitado; evento ignorado", extra={"context": {"event_type": event_type}})
            return
        if self._should_skip_due_to_throttle(event_type, payload):
            return
        if not self.running:
            self.start()
        self.message_queue.put((event_type, payload))

    def notify_sync(self, event_type: str, payload: dict[str, Any]) -> bool:
        """Envia um evento de forma síncrona para validações e smoke tests controlados.

        Parâmetros:
            event_type: Tipo textual do evento.
            payload: Estrutura serializável do evento.

        Retorno:
            True quando a API do Telegram responde com sucesso; False caso contrário.
        """

        if not self.is_enabled:
            self.last_error = "telegram não configurado"
            self.logger.info("telegram desabilitado; envio síncrono ignorado", extra={"context": {"event_type": event_type}})
            return False
        if self._should_skip_due_to_throttle(event_type, payload):
            return True
        try:
            return self._send_event(event_type, payload)
        except Exception:
            self.last_error = "erro inesperado ao enviar mensagem"
            self.logger.error("erro ao enviar mensagem síncrona para telegram", extra={"context": {"event_type": event_type}}, exc_info=True)
            return False

    @property
    def is_enabled(self) -> bool:
        return bool(self.secret_settings.telegram_bot_token and self.secret_settings.telegram_chat_id)

    def _worker_loop(self) -> None:
        while self.running:
            queued_item = self.message_queue.get()
            if queued_item is None:
                break
            event_type, payload = queued_item
            try:
                self._send_event(event_type, payload)
            except Exception:
                self.logger.error("erro ao enviar mensagem para telegram", extra={"context": {"event_type": event_type}}, exc_info=True)

    def _send_event(self, event_type: str, payload: dict[str, Any]) -> bool:
        self.last_error = None
        message = format_notification(event_type, payload)
        # Formatter retornou vazio (ex: ordem SKIPPED em dry-run) — não enviar
        if not message.strip():
            return True
        response = self.transport.post(
            url=f"https://api.telegram.org/bot{self.secret_settings.telegram_bot_token}/sendMessage",
            data={
                "chat_id": self.secret_settings.telegram_chat_id,
                "text": message,
            },
            timeout=self.timeout_seconds,
        )
        status_code = int(getattr(response, "status_code", 500))
        response_payload = self._extract_response_payload(response)
        success = status_code == 200 and bool(response_payload and response_payload.get("ok") is True)
        if not success:
            self.last_error = self._resolve_error_message(status_code, response_payload, getattr(response, "text", None))
            self.logger.warning(
                "telegram rejeitou a mensagem",
                extra={
                    "context": {
                        "event_type": event_type,
                        "status_code": status_code,
                        "error": self.last_error,
                    }
                },
            )
        return success

    def _extract_response_payload(self, response: Any) -> dict[str, Any] | None:
        if not hasattr(response, "json"):
            return None
        try:
            payload = response.json()
        except Exception:
            return None
        if isinstance(payload, dict):
            return payload
        return None

    def _resolve_error_message(
        self,
        status_code: int,
        response_payload: dict[str, Any] | None,
        response_text: str | None,
    ) -> str:
        if response_payload is not None:
            description = response_payload.get("description")
            if isinstance(description, str) and description.strip():
                return description.strip()
        if isinstance(response_text, str) and response_text.strip():
            return response_text.strip()
        if status_code == 400:
            return "chat_id inválido ou bot sem acesso ao chat"
        if status_code == 401:
            return "token inválido ou revogado"
        return f"status HTTP {status_code}"

    def _should_skip_due_to_throttle(self, event_type: str, payload: dict[str, Any]) -> bool:
        if event_type not in self._ALLOWED_EVENT_TYPES:
            return True
        throttle_seconds = self._resolve_throttle_seconds(event_type)
        if throttle_seconds <= 0:
            return False
        fingerprint = self._build_throttle_fingerprint(event_type, payload)
        current_time = time.monotonic()
        last_sent_at = self.throttle_registry.get(fingerprint)
        if last_sent_at is not None and current_time - last_sent_at < throttle_seconds:
            self.logger.info(
                "evento do telegram suprimido por throttle",
                extra={"context": {"event_type": event_type, "fingerprint": fingerprint}},
            )
            return True
        self.throttle_registry[fingerprint] = current_time
        return False

    # Apenas estes tipos são enviados ao Telegram. Qualquer outro é ignorado.
    _ALLOWED_EVENT_TYPES: frozenset[str] = frozenset({
        "order_result",
        "trade_closed",
    })

    @staticmethod
    def _resolve_throttle_seconds(event_type: str) -> int:
        if event_type == "market_closed":
            return TELEGRAM_MARKET_CLOSED_THROTTLE_SECONDS
        if event_type == "market_opening_soon":
            return TELEGRAM_MARKET_OPENING_SOON_THROTTLE_SECONDS
        return 0

    @staticmethod
    def _build_throttle_fingerprint(event_type: str, payload: dict[str, Any]) -> str:
        payload_fingerprint = payload.get("fingerprint")
        if isinstance(payload_fingerprint, str) and payload_fingerprint.strip():
            return f"{event_type}:{payload_fingerprint.strip()}"
        return f"{event_type}:{json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)}"
