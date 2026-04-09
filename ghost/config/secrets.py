"""Este módulo faz a leitura de segredos do ambiente e não faz persistência nem hardcode de credenciais.

Dependências externas: python-dotenv.
Dependências internas: nenhuma.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Mt5Credentials:
    """Agrupa as credenciais do MetaTrader 5 lidas do ambiente."""

    login: int | None
    password: str | None
    server: str | None


@dataclass(frozen=True)
class SecretSettings:
    """Agrupa os segredos e integrações opcionais do ambiente."""

    mt5_credentials: Mt5Credentials
    telegram_bot_token: str | None
    telegram_chat_id: str | None
    kimi_api_key: str | None
    swe15_api_key: str | None
    environment: str
    mt5_terminal_path: str | None = None
    openai_api_key: str | None = None


def _load_environment(env_file: str | Path | None = None) -> None:
    """Carrega o arquivo .env em desenvolvimento sem falhar em produção.

    Parâmetros:
        env_file: Caminho opcional do arquivo .env.

    Retorno:
        Nenhum. As variáveis são carregadas no ambiente do processo.
    """

    load_dotenv(dotenv_path=env_file, override=env_file is not None)


def _read_optional_int(variable_name: str) -> int | None:
    """Lê um inteiro opcional do ambiente.

    Parâmetros:
        variable_name: Nome da variável de ambiente.

    Retorno:
        O inteiro convertido ou None quando ausente.
    """

    raw_value = os.getenv(variable_name)
    if raw_value in {None, ""}:
        return None
    return int(raw_value)


def load_secret_settings(env_file: str | Path | None = None) -> SecretSettings:
    """Carrega todos os segredos necessários do ambiente.

    Parâmetros:
        env_file: Caminho opcional do arquivo .env em ambiente local.

    Retorno:
        Um objeto imutável contendo os segredos disponíveis.
    """

    _load_environment(env_file=env_file)
    mt5_credentials = Mt5Credentials(
        login=_read_optional_int("MT5_LOGIN"),
        password=os.getenv("MT5_PASSWORD"),
        server=os.getenv("MT5_SERVER"),
    )
    return SecretSettings(
        mt5_credentials=mt5_credentials,
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN"),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID"),
        kimi_api_key=os.getenv("KIMI_API_KEY"),
        swe15_api_key=os.getenv("SWE15_API_KEY"),
        environment=os.getenv("GHOST_ENV", "development"),
        mt5_terminal_path=os.getenv("MT5_TERMINAL_PATH"),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
    )


def has_mt5_credentials(secret_settings: SecretSettings) -> bool:
    """Informa se as credenciais mínimas de MT5 estão disponíveis.

    Parâmetros:
        secret_settings: Segredos carregados do ambiente.

    Retorno:
        True quando login, senha e servidor estão preenchidos; False caso contrário.
    """

    credentials = secret_settings.mt5_credentials
    return all([credentials.login, credentials.password, credentials.server])
