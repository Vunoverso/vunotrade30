"""Este módulo faz preparação, envio e encerramento de ordens e não decide se um ativo deve ser operado.

Dependências externas: nenhuma.
Dependências internas: ghost.config.settings, ghost.core.market, ghost.core.models.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from ghost.config import settings as _cfg
from ghost.config.settings import (
    DEFAULT_SL_MIN_DISTANCE,
    DEFAULT_TP_MIN_DISTANCE,
    HIGH_VOLATILITY_ATR,
    HIGH_VOLATILITY_SL_MULTIPLIER,
    HIGH_VOLATILITY_TP_MULTIPLIER,
    JSON_LOGGER_NAME,
    LOW_VOLATILITY_ATR,
    LOW_VOLATILITY_SL_MULTIPLIER,
    LOW_VOLATILITY_TP_MULTIPLIER,
    MAGIC_NUMBER,
    MID_VOLATILITY_SL_MULTIPLIER,
    MID_VOLATILITY_TP_MULTIPLIER,
    SUPPORT_BREAK_LOT_MULTIPLIER,
    SUPPORT_BREAK_SL_MULTIPLIER,
    SUPPORT_BREAK_TP_MULTIPLIER,
)
from ghost.core.market import MarketDataService
from ghost.core.models import ExitReason, OrderRequest, OrderResult, OrderSide, OrderStatus, PositionSnapshot, Signal, SignalDecision, SizingResult, TechnicalAnalysis, signal_to_order_side


@dataclass
class OrderExecutionService:
    """Centraliza preparação e envio de ordens com logs estruturados."""

    market_data_service: MarketDataService
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(JSON_LOGGER_NAME))
    dry_run: bool = False

    def calculate_dynamic_stop_distances(self, atr_value: float, signal: Signal) -> tuple[float, float]:
        """Calcula as distâncias de stop e alvo a partir do ATR.

        Parâmetros:
            atr_value: ATR consolidado do ativo.
            signal: Sinal final aprovado para o trade.

        Retorno:
            Uma tupla contendo distância de stop loss e take profit.
        """

        if atr_value > HIGH_VOLATILITY_ATR:
            stop_distance = atr_value * HIGH_VOLATILITY_SL_MULTIPLIER
            take_profit_distance = atr_value * HIGH_VOLATILITY_TP_MULTIPLIER
        elif atr_value > LOW_VOLATILITY_ATR:
            stop_distance = atr_value * MID_VOLATILITY_SL_MULTIPLIER
            take_profit_distance = atr_value * MID_VOLATILITY_TP_MULTIPLIER
        else:
            stop_distance = atr_value * LOW_VOLATILITY_SL_MULTIPLIER
            take_profit_distance = atr_value * LOW_VOLATILITY_TP_MULTIPLIER

        if signal in {Signal.LONG_SUPPORT_BREAK, Signal.SHORT_SUPPORT_BREAK}:
            stop_distance *= SUPPORT_BREAK_SL_MULTIPLIER
            take_profit_distance *= SUPPORT_BREAK_TP_MULTIPLIER

        return max(stop_distance, DEFAULT_SL_MIN_DISTANCE), max(take_profit_distance, DEFAULT_TP_MIN_DISTANCE)

    def prepare_order_request(
        self,
        signal_decision: SignalDecision,
        technical_analysis: TechnicalAnalysis,
        sizing_result: SizingResult,
        cycle_id: str,
        reentry_count: int = 0,
    ) -> OrderRequest | None:
        """Monta uma ordem pronta para envio com preços e stops válidos.

        Parâmetros:
            signal_decision: Sinal final aprovado pelo pipeline.
            technical_analysis: Análise técnica consolidada do ativo.
            sizing_result: Resultado final do cálculo de lote.
            cycle_id: Identificador do ciclo corrente.
            reentry_count: Número de reentradas já realizadas no setup atual.

        Retorno:
            Um OrderRequest pronto para envio ou None quando o sinal é neutro ou o tick não existe.
        """

        order_side = signal_to_order_side(signal_decision.signal)
        if order_side is None:
            return None
        tick_snapshot = self.market_data_service.fetch_tick(technical_analysis.symbol)
        if tick_snapshot is None:
            self.logger.warning(
                "tick ausente ao preparar ordem",
                extra={"context": {"symbol": technical_analysis.symbol, "cycle_id": cycle_id}},
            )
            return None
        price = tick_snapshot.ask if order_side == OrderSide.BUY else tick_snapshot.bid
        stop_distance, take_profit_distance = self.calculate_dynamic_stop_distances(
            atr_value=technical_analysis.atr_value,
            signal=signal_decision.signal,
        )
        # Pontos fixos configurados pelo usuário sobrescrevem o cálculo ATR
        # Scalper M1 tem SL/TP próprios (mais curtos)
        is_scalper = str(signal_decision.metadata.get("strategy_family", "")).upper() == "FOREX_SCALPER_M1"
        sl_points = _cfg.FOREX_SCALPER_M1_FIXED_SL_POINTS if is_scalper else _cfg.FIXED_SL_POINTS
        tp_points = _cfg.FOREX_SCALPER_M1_FIXED_TP_POINTS if is_scalper else _cfg.FIXED_TP_POINTS
        if sl_points > 0 or tp_points > 0:
            if self.dry_run:
                # Em dry-run: estima o point sem chamar o MT5 (evita travamento)
                point = 0.001 if price > 10.0 else 0.00001
            else:
                symbol_info = self.market_data_service.gateway.symbol_info(technical_analysis.symbol)
                point = symbol_info.point if symbol_info is not None else (0.001 if price > 10.0 else 0.00001)
            if sl_points > 0:
                stop_distance = sl_points * point
            if tp_points > 0:
                take_profit_distance = tp_points * point
        execution_profile = self._resolve_execution_profile(signal_decision)
        stop_distance *= execution_profile["stop_loss_multiplier"]
        take_profit_distance *= execution_profile["take_profit_multiplier"]
        if order_side == OrderSide.BUY:
            stop_loss_price = price - stop_distance
            take_profit_price = price + take_profit_distance
        else:
            stop_loss_price = price + stop_distance
            take_profit_price = price - take_profit_distance
        adjusted_lot = sizing_result.lot_size * execution_profile["lot_multiplier"]
        # Scalper M1: lote fixo configurável (ignora progressive tiers)
        if is_scalper and _cfg.FOREX_SCALPER_M1_FIXED_LOT > 0:
            adjusted_lot = _cfg.FOREX_SCALPER_M1_FIXED_LOT
        if signal_decision.signal in {Signal.LONG_SUPPORT_BREAK, Signal.SHORT_SUPPORT_BREAK}:
            adjusted_lot *= SUPPORT_BREAK_LOT_MULTIPLIER
        # Hard cap: nunca exceder MAX_ASSET_LOT após todos os multiplicadores
        adjusted_lot = min(adjusted_lot, _cfg.MAX_ASSET_LOT)
        return OrderRequest(
            symbol=technical_analysis.symbol,
            side=order_side,
            lot_size=adjusted_lot,
            price=price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            reason=signal_decision.reason,
            cycle_id=cycle_id,
            signal=signal_decision.signal,
            comment=self._build_order_comment(execution_profile, reentry_count),
        )

    def place_order(self, order_request: OrderRequest) -> OrderResult:
        """Envia uma ordem ao terminal respeitando volume mínimo, máximo e step.

        Parâmetros:
            order_request: Ordem já preparada para envio.

        Retorno:
            Um OrderResult contendo o status final da tentativa.
        """

        # dry-run: retorna imediatamente sem nenhuma chamada ao MT5
        if self.dry_run:
            return OrderResult(
                status=OrderStatus.SKIPPED,
                message="ordem não enviada por dry-run",
                symbol=order_request.symbol,
                side=order_request.side,
                lot_size=order_request.lot_size,
                price=order_request.price,
                stop_loss_price=order_request.stop_loss_price,
                take_profit_price=order_request.take_profit_price,
                reason=order_request.reason,
                cycle_id=order_request.cycle_id,
                raw_response={},
            )

        symbol_info = self.market_data_service.gateway.symbol_info(order_request.symbol)
        if symbol_info is None:
            return self._order_result_from_failure(order_request, message="símbolo indisponível no terminal")

        normalized_lot = self._normalize_lot(order_request.lot_size, symbol_info)
        if normalized_lot <= 0:
            return self._order_result_from_failure(order_request, message="lote inválido após normalização")

        stop_loss_price, take_profit_price = self._normalize_stop_levels(
            order_request=order_request,
            symbol_info=symbol_info,
        )

        request_payload = {
            "action": self._get_mt5_constant("TRADE_ACTION_DEAL", 1),
            "symbol": order_request.symbol,
            "volume": normalized_lot,
            "type": self._order_type(order_request.side),
            "price": order_request.price,
            "sl": stop_loss_price,
            "tp": take_profit_price,
            "deviation": 20,
            "magic": MAGIC_NUMBER,
            "comment": order_request.comment,
            "type_time": self._get_mt5_constant("ORDER_TIME_GTC", 0),
            "type_filling": self._get_filling_mode(symbol_info),
        }
        self.logger.info(
            "tentando enviar ordem",
            extra={
                "context": {
                    "symbol": order_request.symbol,
                    "cycle_id": order_request.cycle_id,
                    "direction": order_request.side.value,
                    "lot": normalized_lot,
                    "price": order_request.price,
                    "sl": stop_loss_price,
                    "tp": take_profit_price,
                    "reason": order_request.reason,
                }
            },
        )
        INVALID_FILL_RETCODE = self._get_mt5_constant("TRADE_RETCODE_INVALID_FILL", 10038)
        filling_candidates = [
            request_payload["type_filling"],
            self._get_mt5_constant("ORDER_FILLING_FOK", 0),
            self._get_mt5_constant("ORDER_FILLING_IOC", 1),
            self._get_mt5_constant("ORDER_FILLING_RETURN", 2),
        ]
        seen_fills: set[int] = set()
        raw_response = None
        for fill_val in filling_candidates:
            if fill_val in seen_fills:
                continue
            seen_fills.add(fill_val)
            request_payload["type_filling"] = fill_val
            try:
                raw_response = self.market_data_service.gateway.order_send(request_payload)
            except Exception:
                continue
            if int(getattr(raw_response, "retcode", -1)) != INVALID_FILL_RETCODE:
                break
        try:
            retcode = int(getattr(raw_response, "retcode", -1))
            order_id = getattr(raw_response, "order", None)
            if retcode == self._get_mt5_constant("TRADE_RETCODE_DONE", 10009):
                return OrderResult(
                    status=OrderStatus.EXECUTED,
                    message="ordem executada com sucesso",
                    symbol=order_request.symbol,
                    side=order_request.side,
                    lot_size=normalized_lot,
                    price=order_request.price,
                    stop_loss_price=stop_loss_price,
                    take_profit_price=take_profit_price,
                    reason=order_request.reason,
                    cycle_id=order_request.cycle_id,
                    order_id=int(order_id) if order_id is not None else None,
                    raw_response=self._serialize_mt5_response(raw_response),
                )
            return self._order_result_from_failure(
                order_request,
                message=str(getattr(raw_response, "comment", "ordem rejeitada pelo terminal")),
                status=OrderStatus.REJECTED,
                lot_size=normalized_lot,
                stop_loss_price=stop_loss_price,
                take_profit_price=take_profit_price,
                raw_response=self._serialize_mt5_response(raw_response),
            )
        except Exception:
            self.logger.error(
                "erro ao enviar ordem",
                extra={"context": {"symbol": order_request.symbol, "cycle_id": order_request.cycle_id}},
                exc_info=True,
            )
            return self._order_result_from_failure(order_request, message="erro inesperado ao enviar ordem")

    def close_position(self, position_snapshot: PositionSnapshot, exit_reason: ExitReason, cycle_id: str) -> OrderResult:
        """Fecha uma posição aberta enviando a ordem contrária a mercado.

        Parâmetros:
            position_snapshot: Posição aberta a ser encerrada.
            exit_reason: Motivo estruturado do fechamento.
            cycle_id: Identificador do ciclo corrente.

        Retorno:
            Um OrderResult com o resultado da tentativa de encerramento.
        """

        closing_side = OrderSide.SELL if position_snapshot.side == OrderSide.BUY else OrderSide.BUY
        tick_snapshot = self.market_data_service.fetch_tick(position_snapshot.symbol)
        if tick_snapshot is None:
            return OrderResult(
                status=OrderStatus.FAILED,
                message="tick indisponível para fechamento",
                symbol=position_snapshot.symbol,
                side=closing_side,
                lot_size=position_snapshot.volume,
                price=position_snapshot.current_price,
                stop_loss_price=position_snapshot.stop_loss_price or 0.0,
                take_profit_price=position_snapshot.take_profit_price or 0.0,
                reason=exit_reason.value,
                cycle_id=cycle_id,
            )
        symbol_info = self.market_data_service.gateway.symbol_info(position_snapshot.symbol)
        closing_price = tick_snapshot.bid if closing_side == OrderSide.SELL else tick_snapshot.ask
        # symbol_info pode ser None em ambientes de teste; _get_filling_mode aceita None
        _filling = self._get_filling_mode(symbol_info) if symbol_info is not None else self._get_mt5_constant("ORDER_FILLING_RETURN", 2)
        request_payload = {
            "action": self._get_mt5_constant("TRADE_ACTION_DEAL", 1),
            "symbol": position_snapshot.symbol,
            "volume": position_snapshot.volume,
            "type": self._order_type(closing_side),
            "price": closing_price,
            "position": position_snapshot.ticket,
            "deviation": 20,
            "magic": position_snapshot.magic_number or MAGIC_NUMBER,
            "comment": f"GHOST_CLOSE_{exit_reason.value}",
            "type_time": self._get_mt5_constant("ORDER_TIME_GTC", 0),
            "type_filling": _filling,
        }
        try:
            raw_response = self.market_data_service.gateway.order_send(request_payload)
            if int(getattr(raw_response, "retcode", -1)) == self._get_mt5_constant("TRADE_RETCODE_DONE", 10009):
                return OrderResult(
                    status=OrderStatus.EXECUTED,
                    message="posição encerrada com sucesso",
                    symbol=position_snapshot.symbol,
                    side=closing_side,
                    lot_size=position_snapshot.volume,
                    price=closing_price,
                    stop_loss_price=position_snapshot.stop_loss_price or 0.0,
                    take_profit_price=position_snapshot.take_profit_price or 0.0,
                    reason=exit_reason.value,
                    cycle_id=cycle_id,
                    order_id=int(getattr(raw_response, "order", 0) or 0),
                    raw_response=self._serialize_mt5_response(raw_response),
                )
            return OrderResult(
                status=OrderStatus.REJECTED,
                message=str(getattr(raw_response, "comment", "falha ao fechar posição")),
                symbol=position_snapshot.symbol,
                side=closing_side,
                lot_size=position_snapshot.volume,
                price=closing_price,
                stop_loss_price=position_snapshot.stop_loss_price or 0.0,
                take_profit_price=position_snapshot.take_profit_price or 0.0,
                reason=exit_reason.value,
                cycle_id=cycle_id,
                raw_response=self._serialize_mt5_response(raw_response),
            )
        except Exception:
            self.logger.error(
                "erro ao fechar posição",
                extra={"context": {"symbol": position_snapshot.symbol, "cycle_id": cycle_id, "ticket": position_snapshot.ticket}},
                exc_info=True,
            )
            return OrderResult(
                status=OrderStatus.FAILED,
                message="erro inesperado ao fechar posição",
                symbol=position_snapshot.symbol,
                side=closing_side,
                lot_size=position_snapshot.volume,
                price=closing_price,
                stop_loss_price=position_snapshot.stop_loss_price or 0.0,
                take_profit_price=position_snapshot.take_profit_price or 0.0,
                reason=exit_reason.value,
                cycle_id=cycle_id,
            )

    def update_position_stops(self, position_snapshot: PositionSnapshot, stop_loss_price: float | None, take_profit_price: float | None, cycle_id: str) -> bool:
        """Atualiza stop loss e take profit de uma posição existente.

        Parâmetros:
            position_snapshot: Posição que receberá novos níveis.
            stop_loss_price: Novo nível de stop loss.
            take_profit_price: Novo nível de take profit.
            cycle_id: Identificador do ciclo corrente.

        Retorno:
            True quando a atualização é aceita pelo terminal; False caso contrário.
        """

        request_payload = {
            "action": self._get_mt5_constant("TRADE_ACTION_SLTP", 6),
            "position": position_snapshot.ticket,
            "symbol": position_snapshot.symbol,
            "sl": stop_loss_price,
            "tp": take_profit_price,
            "magic": position_snapshot.magic_number or MAGIC_NUMBER,
        }
        try:
            raw_response = self.market_data_service.gateway.order_send(request_payload)
            success = int(getattr(raw_response, "retcode", -1)) == self._get_mt5_constant("TRADE_RETCODE_DONE", 10009)
            if success:
                self.logger.info(
                    "stops da posição atualizados",
                    extra={"context": {"symbol": position_snapshot.symbol, "cycle_id": cycle_id, "ticket": position_snapshot.ticket}},
                )
            else:
                self.logger.warning(
                    "terminal rejeitou atualização de stops",
                    extra={"context": {"symbol": position_snapshot.symbol, "cycle_id": cycle_id, "ticket": position_snapshot.ticket}},
                )
            return success
        except Exception:
            self.logger.error(
                "erro ao atualizar stops da posição",
                extra={"context": {"symbol": position_snapshot.symbol, "cycle_id": cycle_id, "ticket": position_snapshot.ticket}},
                exc_info=True,
            )
            return False

    def _normalize_lot(self, lot_size: float, symbol_info: Any) -> float:
        min_lot = float(getattr(symbol_info, "volume_min", 0.01) or 0.01)
        max_lot = float(getattr(symbol_info, "volume_max", lot_size) or lot_size)
        lot_step = float(getattr(symbol_info, "volume_step", 0.01) or 0.01)
        normalized_lot = max(min(lot_size, max_lot), min_lot)
        steps = round(normalized_lot / lot_step)
        return round(steps * lot_step, 4)

    def _normalize_stop_levels(self, order_request: OrderRequest, symbol_info: Any) -> tuple[float, float]:
        point_value = float(getattr(symbol_info, "point", 0.0001) or 0.0001)
        stop_level_points = float(getattr(symbol_info, "stops_level", 0) or 0)
        min_distance = max(stop_level_points * point_value, DEFAULT_SL_MIN_DISTANCE)
        stop_loss_price = order_request.stop_loss_price
        take_profit_price = order_request.take_profit_price
        if order_request.side == OrderSide.BUY:
            if abs(order_request.price - stop_loss_price) < min_distance:
                stop_loss_price = order_request.price - min_distance
            if abs(take_profit_price - order_request.price) < min_distance:
                take_profit_price = order_request.price + min_distance
        else:
            if abs(stop_loss_price - order_request.price) < min_distance:
                stop_loss_price = order_request.price + min_distance
            if abs(order_request.price - take_profit_price) < min_distance:
                take_profit_price = order_request.price - min_distance
        return stop_loss_price, take_profit_price

    def _order_result_from_failure(
        self,
        order_request: OrderRequest,
        message: str,
        status: OrderStatus = OrderStatus.FAILED,
        lot_size: float | None = None,
        stop_loss_price: float | None = None,
        take_profit_price: float | None = None,
        raw_response: dict[str, Any] | None = None,
    ) -> OrderResult:
        return OrderResult(
            status=status,
            message=message,
            symbol=order_request.symbol,
            side=order_request.side,
            lot_size=lot_size if lot_size is not None else order_request.lot_size,
            price=order_request.price,
            stop_loss_price=stop_loss_price if stop_loss_price is not None else order_request.stop_loss_price,
            take_profit_price=take_profit_price if take_profit_price is not None else order_request.take_profit_price,
            reason=order_request.reason,
            cycle_id=order_request.cycle_id,
            raw_response=raw_response or {},
        )

    def _order_type(self, side: OrderSide) -> int:
        return self._get_mt5_constant("ORDER_TYPE_BUY", 0) if side == OrderSide.BUY else self._get_mt5_constant("ORDER_TYPE_SELL", 1)

    def _get_filling_mode(self, symbol_info) -> int:
        """Retorna o filling mode compatível com o símbolo.

        Prioridade: RETURN → IOC → FOK, de acordo com o campo filling_mode
        do symbol_info (bitmask). Se não identificável, usa RETURN (2) como
        padrão seguro para servidores MetaQuotes Demo.
        """
        filling_flags = int(getattr(symbol_info, "filling_mode", 0) or 0)
        RETURN = self._get_mt5_constant("ORDER_FILLING_RETURN", 2)
        IOC = self._get_mt5_constant("ORDER_FILLING_IOC", 1)
        FOK = self._get_mt5_constant("ORDER_FILLING_FOK", 0)
        # filling_mode é bitmask: bit 0 = FOK, bit 1 = IOC, bit 2 = RETURN
        if filling_flags & 4:  # bit 2 → RETURN suportado
            return RETURN
        if filling_flags & 2:  # bit 1 → IOC suportado
            return IOC
        if filling_flags & 1:  # bit 0 → FOK suportado
            return FOK
        return RETURN  # fallback seguro para MetaQuotes Demo

    def _get_mt5_constant(self, name: str, default: int) -> int:
        gateway_module = getattr(self.market_data_service.gateway, "module", None)
        if gateway_module is None:
            return default
        return int(getattr(gateway_module, name, default))

    @staticmethod
    def _resolve_execution_profile(signal_decision: SignalDecision) -> dict[str, float | str]:
        execution_profile = signal_decision.metadata.get("execution_profile", {})
        if not isinstance(execution_profile, dict):
            execution_profile = {}
        return {
            "strategy_name": str(execution_profile.get("strategy_name", signal_decision.metadata.get("strategy_name", "BASE"))),
            "lot_multiplier": float(execution_profile.get("lot_multiplier", 1.0)),
            "stop_loss_multiplier": float(execution_profile.get("stop_loss_multiplier", 1.0)),
            "take_profit_multiplier": float(execution_profile.get("take_profit_multiplier", 1.0)),
        }

    @staticmethod
    def _build_order_comment(execution_profile: dict[str, float | str], reentry_count: int) -> str:
        raw_strategy_name = str(execution_profile.get("strategy_name", "BASE")).upper()
        sanitized_strategy_name = "".join(character for character in raw_strategy_name if character.isalnum())[:12] or "BASE"
        return f"GHOST_{sanitized_strategy_name}_{reentry_count}"[:31]

    @staticmethod
    def _serialize_mt5_response(raw_response: Any) -> dict[str, Any]:
        if hasattr(raw_response, "_asdict"):
            return dict(raw_response._asdict())
        serialized_response: dict[str, Any] = {}
        for attribute_name in dir(raw_response):
            if attribute_name.startswith("_"):
                continue
            attribute_value = getattr(raw_response, attribute_name)
            if callable(attribute_value):
                continue
            serialized_response[attribute_name] = attribute_value
        return serialized_response
