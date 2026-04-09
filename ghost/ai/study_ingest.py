"""Este módulo faz ingestão local de materiais de estudo (YouTube e PDF) e não participa do loop de execução.

Converte vídeos e PDFs em chunks de texto para uso como contexto em consultas de IA.
Armazena os chunks em arquivos JSON dentro de data/study_chunks/.

Uso via CLI:
    python -m ghost.ai.study_ingest --url <youtube_url>
    python -m ghost.ai.study_ingest --pdf <caminho.pdf>
    python -m ghost.ai.study_ingest --list
    python -m ghost.ai.study_ingest --search <termo>

Dependências externas: openai, youtube-transcript-api, pypdf.
Dependências internas: ghost.config.secrets, ghost.config.settings.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ghost.config.settings import (
    JSON_LOGGER_NAME,
    OPENAI_DEFAULT_MODEL,
    STUDY_CHUNK_MAX_CHARS,
    STUDY_CHUNKS_DIR,
    STUDY_SUMMARY_MAX_TOKENS,
)

LOGGER = logging.getLogger(JSON_LOGGER_NAME)

_INGEST_MODEL = OPENAI_DEFAULT_MODEL


# ── Tipos ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StudyChunk:
    """Representa um fragmento de texto de material de estudo para uso em RAG."""

    material_id: str
    """Identificador único derivado do hash do conteúdo original."""

    chunk_index: int
    """Posição sequencial do chunk dentro do material original."""

    content: str
    """Texto do fragmento, com no máximo STUDY_CHUNK_MAX_CHARS caracteres."""

    token_estimate: int
    """Estimativa de tokens: len(content) // 4."""


@dataclass
class StudyMaterial:
    """Representa um material de estudo ingerido e seus metadados."""

    material_id: str
    """Identificador único derivado do hash do conteúdo original."""

    title: str
    """Título extraído ou inferido do material."""

    source_type: str
    """Tipo da fonte: 'youtube' ou 'pdf'."""

    source_ref: str
    """URL do vídeo ou caminho do arquivo PDF."""

    summary: str
    """Resumo gerado em até 300 palavras pelo modelo de linguagem."""

    chunk_count: int
    """Quantidade de chunks gerados para este material."""

    ingested_at: str
    """Timestamp ISO 8601 do momento da ingestão."""

    chunks: list[StudyChunk] = field(default_factory=list)
    """Lista completa dos chunks gerados."""


# ── Extração de texto ──────────────────────────────────────────────────────────


def _extract_youtube_id(url: str) -> str | None:
    """Extrai o ID de um vídeo do YouTube a partir de diferentes formatos de URL."""
    match = re.search(r"(?:v=|youtu\.be/|/embed/|/v/)([A-Za-z0-9_-]{11})", url)
    return match.group(1) if match else None


def extract_youtube_transcript(url: str) -> tuple[str, str]:
    """Extrai a transcrição de um vídeo do YouTube e retorna (título, texto).

    Parâmetros:
        url: URL do vídeo no YouTube.

    Retorno:
        Tupla com o título inferido e o texto completo da transcrição.

    Levanta:
        ValueError quando o ID não pode ser extraído ou a transcrição está indisponível.
        ImportError quando youtube-transcript-api não está instalado.
    """
    try:
        from youtube_transcript_api import NoTranscriptFound, TranscriptsDisabled, YouTubeTranscriptApi
    except ImportError as exc:
        raise ImportError("Instale youtube-transcript-api: pip install youtube-transcript-api") from exc

    video_id = _extract_youtube_id(url)
    if not video_id:
        raise ValueError(f"URL de vídeo não reconhecida: {url}")

    try:
        segments = YouTubeTranscriptApi.get_transcript(video_id, languages=["pt", "pt-BR", "en"])
    except (TranscriptsDisabled, NoTranscriptFound) as exc:
        raise ValueError(f"Transcrição não disponível para {video_id}: {exc}") from exc

    text = " ".join(seg["text"] for seg in segments if seg.get("text")).strip()
    if len(text) < 100:
        raise ValueError("Transcrição vazia ou muito curta.")

    title = f"YouTube: {video_id}"
    return title, text


def extract_pdf_text(pdf_path: str) -> tuple[str, str]:
    """Extrai texto de um arquivo PDF e retorna (título, texto).

    Parâmetros:
        pdf_path: Caminho para o arquivo PDF.

    Retorno:
        Tupla com o nome do arquivo (sem extensão) e o texto extraído.

    Levanta:
        ValueError quando o PDF não contém texto extraível.
        ImportError quando pypdf não está instalado.
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ImportError("Instale pypdf: pip install pypdf") from exc

    path = Path(pdf_path)
    try:
        with open(path, "rb") as fh:
            reader = PdfReader(io.BytesIO(fh.read()))
    except OSError as exc:
        raise ValueError(f"Não foi possível abrir o PDF: {exc}") from exc

    pages = [page.extract_text() or "" for page in reader.pages]
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    if len(text.strip()) < 50:
        raise ValueError("Não foi possível extrair texto do PDF.")

    title = path.stem.replace("_", " ").replace("-", " ").title()
    return title, text


# ── Processamento de texto ─────────────────────────────────────────────────────


def chunk_text(text: str, max_chars: int = STUDY_CHUNK_MAX_CHARS) -> list[StudyChunk]:
    """Divide o texto em chunks de tamanho controlado para uso em RAG.

    Parâmetros:
        text: Texto completo do material de estudo.
        max_chars: Tamanho máximo de cada chunk em caracteres.

    Retorno:
        Lista de StudyChunk com índice sequencial e estimativa de tokens.
    """
    mat_id = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    paragraphs = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        if current_len + len(para) > max_chars and current:
            chunks.append(" ".join(current))
            current = []
            current_len = 0
        current.append(para)
        current_len += len(para) + 1

    if current:
        chunks.append(" ".join(current))

    return [
        StudyChunk(
            material_id=mat_id,
            chunk_index=i,
            content=c,
            token_estimate=max(1, len(c) // 4),
        )
        for i, c in enumerate(chunks)
        if c.strip()
    ]


def summarize_text(title: str, raw_text: str, api_key: str, model: str = _INGEST_MODEL) -> str:
    """Gera um resumo técnico do material em até 300 palavras usando o modelo de linguagem.

    Parâmetros:
        title: Título do material para contexto.
        raw_text: Texto completo ou trecho do material.
        api_key: Chave de API OpenAI válida.
        model: Modelo de linguagem a usar.

    Retorno:
        Texto do resumo gerado. Em caso de falha, retorna string explicativa.
    """
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise ImportError("Instale openai: pip install openai") from exc

    truncated = raw_text[:12_000]
    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "Você é um especialista em mercado financeiro e trading. "
                    "Resuma o material abaixo em até 300 palavras, "
                    "destacando os conceitos mais relevantes para traders: "
                    "entradas, saídas, gestão de risco, indicadores técnicos e padrões de mercado. "
                    "Seja objetivo e técnico."
                ),
            },
            {"role": "user", "content": f"Título: {title}\n\n{truncated}"},
        ],
        max_tokens=STUDY_SUMMARY_MAX_TOKENS,
        temperature=0.3,
    )
    return (response.choices[0].message.content or "").strip()


# ── Persistência local ─────────────────────────────────────────────────────────


def _resolve_chunks_dir(data_dir: Path | None = None) -> Path:
    """Resolve o diretório de destino dos chunks, criando-o se necessário."""
    base = (data_dir or Path(STUDY_CHUNKS_DIR)).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base


def save_material(material: StudyMaterial, data_dir: Path | None = None) -> Path:
    """Salva um StudyMaterial como arquivo JSON no diretório de chunks.

    Parâmetros:
        material: Material ingerido com chunks e metadados.
        data_dir: Diretório raiz dos dados. Se ausente, usa STUDY_CHUNKS_DIR.

    Retorno:
        Caminho absoluto do arquivo JSON criado ou sobrescrito.
    """
    chunks_dir = _resolve_chunks_dir(data_dir)
    dest = chunks_dir / f"{material.material_id}.json"
    payload: dict[str, Any] = {
        "material_id": material.material_id,
        "title": material.title,
        "source_type": material.source_type,
        "source_ref": material.source_ref,
        "summary": material.summary,
        "chunk_count": material.chunk_count,
        "ingested_at": material.ingested_at,
        "chunks": [asdict(c) for c in material.chunks],
    }
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


def load_material(material_id: str, data_dir: Path | None = None) -> StudyMaterial | None:
    """Carrega um StudyMaterial pelo ID a partir do armazenamento local.

    Parâmetros:
        material_id: ID do material a carregar.
        data_dir: Diretório raiz dos dados.

    Retorno:
        O StudyMaterial carregado ou None se não encontrado.
    """
    chunks_dir = _resolve_chunks_dir(data_dir)
    dest = chunks_dir / f"{material_id}.json"
    if not dest.exists():
        return None
    try:
        payload = json.loads(dest.read_text(encoding="utf-8"))
        chunks = [StudyChunk(**c) for c in payload.get("chunks", [])]
        return StudyMaterial(
            material_id=payload["material_id"],
            title=payload["title"],
            source_type=payload["source_type"],
            source_ref=payload["source_ref"],
            summary=payload["summary"],
            chunk_count=payload["chunk_count"],
            ingested_at=payload["ingested_at"],
            chunks=chunks,
        )
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        LOGGER.warning("study_ingest: falha ao carregar material", extra={"context": {"id": material_id, "error": str(exc)}})
        return None


def list_materials(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Lista os materiais já ingeridos sem carregar os chunks completos.

    Parâmetros:
        data_dir: Diretório raiz dos dados.

    Retorno:
        Lista de dicionários com material_id, title, source_type, chunk_count e ingested_at.
    """
    chunks_dir = _resolve_chunks_dir(data_dir)
    results: list[dict[str, Any]] = []
    for json_file in sorted(chunks_dir.glob("*.json")):
        try:
            payload = json.loads(json_file.read_text(encoding="utf-8"))
            results.append({
                "material_id": payload.get("material_id", json_file.stem),
                "title": payload.get("title", ""),
                "source_type": payload.get("source_type", ""),
                "source_ref": payload.get("source_ref", ""),
                "chunk_count": payload.get("chunk_count", 0),
                "ingested_at": payload.get("ingested_at", ""),
            })
        except (json.JSONDecodeError, KeyError):
            pass
    return results


def search_chunks(query: str, data_dir: Path | None = None, max_results: int = 10) -> list[dict[str, Any]]:
    """Busca textual simples (case-insensitive) nos chunks armazenados.

    Parâmetros:
        query: Termo ou frase a buscar no conteúdo dos chunks.
        data_dir: Diretório raiz dos dados.
        max_results: Número máximo de resultados a retornar.

    Retorno:
        Lista de dicionários com material_id, title, chunk_index e trecho do conteúdo.
    """
    chunks_dir = _resolve_chunks_dir(data_dir)
    term = query.strip().lower()
    results: list[dict[str, Any]] = []
    for json_file in sorted(chunks_dir.glob("*.json")):
        try:
            payload = json.loads(json_file.read_text(encoding="utf-8"))
            title = payload.get("title", "")
            mat_id = payload.get("material_id", json_file.stem)
            for chunk in payload.get("chunks", []):
                if term in chunk.get("content", "").lower():
                    snippet = chunk["content"][:200].replace("\n", " ")
                    results.append({"material_id": mat_id, "title": title, "chunk_index": chunk["chunk_index"], "snippet": snippet})
                    if len(results) >= max_results:
                        return results
        except (json.JSONDecodeError, KeyError):
            pass
    return results


# ── Pipeline de ingestão ───────────────────────────────────────────────────────


def ingest_youtube(url: str, api_key: str | None = None, data_dir: Path | None = None) -> StudyMaterial:
    """Ingere um vídeo do YouTube: extrai transcrição, gera resumo e salva chunks.

    Parâmetros:
        url: URL do vídeo no YouTube.
        api_key: Chave de API OpenAI opcional. Se ausente, usa SecretSettings.
        data_dir: Diretório raiz dos dados para persistência.

    Retorno:
        O StudyMaterial criado após ingestão e persistência.
    """
    if not api_key:
        from ghost.config.secrets import SecretSettings
        api_key = (SecretSettings.from_env().openai_api_key or "").strip()

    LOGGER.info("study_ingest: iniciando ingestão de YouTube", extra={"context": {"url": url}})
    title, raw_text = extract_youtube_transcript(url)
    summary = summarize_text(title, raw_text, api_key) if api_key else "Resumo indisponível: OPENAI_API_KEY não configurada."
    chunks = chunk_text(raw_text)
    mat_id = chunks[0].material_id if chunks else hashlib.sha256(url.encode()).hexdigest()[:16]
    material = StudyMaterial(
        material_id=mat_id,
        title=title,
        source_type="youtube",
        source_ref=url,
        summary=summary,
        chunk_count=len(chunks),
        ingested_at=datetime.now(timezone.utc).isoformat(),
        chunks=chunks,
    )
    saved_path = save_material(material, data_dir)
    LOGGER.info("study_ingest: YouTube ingerido", extra={"context": {"mat_id": mat_id, "chunks": len(chunks), "path": str(saved_path)}})
    return material


def ingest_pdf(pdf_path: str, api_key: str | None = None, data_dir: Path | None = None) -> StudyMaterial:
    """Ingere um arquivo PDF: extrai texto, gera resumo e salva chunks.

    Parâmetros:
        pdf_path: Caminho local para o arquivo PDF.
        api_key: Chave de API OpenAI opcional. Se ausente, usa SecretSettings.
        data_dir: Diretório raiz dos dados para persistência.

    Retorno:
        O StudyMaterial criado após ingestão e persistência.
    """
    if not api_key:
        from ghost.config.secrets import SecretSettings
        api_key = (SecretSettings.from_env().openai_api_key or "").strip()

    LOGGER.info("study_ingest: iniciando ingestão de PDF", extra={"context": {"path": pdf_path}})
    title, raw_text = extract_pdf_text(pdf_path)
    summary = summarize_text(title, raw_text, api_key) if api_key else "Resumo indisponível: OPENAI_API_KEY não configurada."
    chunks = chunk_text(raw_text)
    mat_id = chunks[0].material_id if chunks else hashlib.sha256(pdf_path.encode()).hexdigest()[:16]
    material = StudyMaterial(
        material_id=mat_id,
        title=title,
        source_type="pdf",
        source_ref=str(Path(pdf_path).resolve()),
        summary=summary,
        chunk_count=len(chunks),
        ingested_at=datetime.now(timezone.utc).isoformat(),
        chunks=chunks,
    )
    saved_path = save_material(material, data_dir)
    LOGGER.info("study_ingest: PDF ingerido", extra={"context": {"mat_id": mat_id, "chunks": len(chunks), "path": str(saved_path)}})
    return material


# ── CLI ───────────────────────────────────────────────────────────────────────


def _cli_main() -> None:
    """Entrypoint da CLI para ingestão e busca de materiais de estudo."""
    parser = argparse.ArgumentParser(
        description="Ingestão local de materiais de estudo para o Vuno Trader",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--url", metavar="URL", help="URL de vídeo do YouTube para ingerir")
    group.add_argument("--pdf", metavar="CAMINHO", help="Caminho para arquivo PDF a ingerir")
    group.add_argument("--list", action="store_true", help="Listar materiais já ingeridos")
    group.add_argument("--search", metavar="TERMO", help="Buscar termo nos chunks armazenados")
    parser.add_argument("--data-dir", metavar="DIR", default=STUDY_CHUNKS_DIR, help=f"Diretório de dados (padrão: {STUDY_CHUNKS_DIR})")
    parser.add_argument("--api-key", metavar="KEY", default=None, help="Chave OpenAI (padrão: variável OPENAI_API_KEY)")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)

    if args.list:
        materials = list_materials(data_dir)
        if not materials:
            LOGGER.info("study_ingest: nenhum material encontrado", extra={"context": {"dir": str(data_dir)}})
            return
        for m in materials:
            LOGGER.info("study_ingest: material", extra={"context": m})
        return

    if args.search:
        results = search_chunks(args.search, data_dir)
        if not results:
            LOGGER.info("study_ingest: nenhum resultado para a busca", extra={"context": {"query": args.search}})
            return
        for r in results:
            LOGGER.info("study_ingest: resultado", extra={"context": r})
        return

    if args.url:
        material = ingest_youtube(args.url, api_key=args.api_key, data_dir=data_dir)
    else:
        material = ingest_pdf(args.pdf, api_key=args.api_key, data_dir=data_dir)

    LOGGER.info(
        "study_ingest: concluído",
        extra={"context": {"material_id": material.material_id, "title": material.title, "chunks": material.chunk_count}},
    )


if __name__ == "__main__":
    _cli_main()
