from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import re
import subprocess
import shutil
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult
from app.modules.system.storage import ensure_storage_dirs
from app.modules.system.storage import get_temp_dir


NO_SUBTITLE_PATTERNS = (
    "no subtitle",
    "no subtitles",
    "no visible subtitle",
    "no visible subtitles",
    "no readable subtitle",
    "no readable subtitles",
    "没有字幕",
    "无字幕",
    "看不到字幕",
)


class VideoParser(BaseParser):
    name = "video"
    version = "1"
    supported_extensions = {"mp4", "m4v", "mov", "webm", "mkv", "avi"}

    def parse(
        self,
        context: ParserContext,
        *,
        db: Session | None = None,
        settings: Settings | None = None,
        probe_reader: Callable[[Path], dict[str, Any]] | None = None,
        transcript_reader: Callable[..., dict[str, Any] | None] | None = None,
    ) -> ParserResult:
        try:
            probe = (probe_reader or probe_video_info)(context.path)
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                title=Path(context.file_name).stem,
                error_message=str(exc),
            )

        warnings: list[ParseWarning] = []
        transcript: dict[str, Any] | None = None
        try:
            transcript_result = (transcript_reader or extract_video_transcript)(
                context=context,
                probe=probe,
                db=db,
                settings=settings,
            )
            if isinstance(transcript_result, tuple):
                transcript, transcript_warnings = transcript_result
                warnings.extend(transcript_warnings)
            else:
                transcript = transcript_result
        except LLMProviderError as exc:
            warnings.append(ParseWarning(code=exc.code, message=exc.message))
        except Exception as exc:
            warnings.append(ParseWarning(code="video_subtitle_extraction_failed", message=str(exc)))

        title = Path(context.file_name).stem
        metadata = build_video_metadata(context=context, probe=probe)
        if transcript and transcript.get("text"):
            lines = normalize_transcript_lines(transcript.get("lines") or [])
            full_text = transcript["text"].strip()
            chunk_content = "\n".join(lines) if lines else full_text
            transcript_source = str(transcript.get("source") or "unknown")
            metadata = {
                **metadata,
                "subtitle_source": transcript_source,
                "subtitle_segment_count": len(lines) or 1,
                "ocr_provider": transcript.get("provider"),
                "ocr_model": transcript.get("model"),
            }
            summary_text = ""
            if transcript_source == "audio_whisper" and db is not None and settings is not None:
                try:
                    summary_text = summarize_video_transcript(
                        context=context,
                        transcript_text=full_text,
                        db=db,
                        settings=settings,
                    )
                except LLMProviderError as exc:
                    warnings.append(ParseWarning(code=exc.code, message=exc.message))
                except Exception as exc:
                    warnings.append(ParseWarning(code="video_summary_failed", message=str(exc)))
            chunks = []
            if summary_text:
                chunks.append(
                    ParserChunk(
                        chunk_type="video_summary",
                        title_path=title,
                        content=summary_text,
                        quality="normal",
                        metadata={
                            **metadata,
                            "summary_source": "llm",
                        },
                    )
                )
            chunks.append(
                ParserChunk(
                    chunk_type="video_transcript" if transcript_source == "audio_whisper" else "video_subtitle",
                    title_path=title,
                    content=chunk_content,
                    quality="normal",
                    metadata=metadata,
                )
            )
            if summary_text:
                full_text = f"Summary:\n{summary_text}\n\nTranscript:\n{full_text}"
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="succeeded",
                text_extractable=True,
                title=title,
                full_text=full_text,
                warnings=warnings,
                chunks=chunks,
            )

        summary = format_video_summary(context=context, probe=probe)
        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=False,
            title=title,
            full_text=summary,
            warnings=warnings,
            chunks=[
                ParserChunk(
                    chunk_type="video_summary",
                    title_path=title,
                    content=summary,
                    quality="normal",
                    metadata={
                        **metadata,
                        "subtitle_source": "none",
                    },
                )
            ],
        )


def probe_video_info(path: Path) -> dict[str, Any]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    payload = json.loads(result.stdout or "{}")
    if not isinstance(payload, dict):
        raise ValueError("ffprobe did not return valid JSON.")
    return payload


def extract_video_transcript(
    *,
    context: ParserContext,
    probe: dict[str, Any],
    db: Session | None,
    settings: Settings | None,
) -> tuple[dict[str, Any] | None, list[ParseWarning]]:
    warnings: list[ParseWarning] = []
    embedded = extract_embedded_subtitles(context.path, probe=probe)
    if embedded and embedded.get("text"):
        return embedded, warnings
    if db is None or settings is None:
        return None, warnings
    ocr = ocr_video_subtitles(context=context, probe=probe, db=db, settings=settings)
    if ocr and ocr.get("text"):
        return ocr, warnings
    audio_transcript, audio_warning = transcribe_video_audio(context=context, settings=settings)
    if audio_warning is not None:
        warnings.append(audio_warning)
    return audio_transcript, warnings


def extract_embedded_subtitles(path: Path, *, probe: dict[str, Any]) -> dict[str, Any] | None:
    streams = [stream for stream in probe.get("streams") or [] if isinstance(stream, dict) and stream.get("codec_type") == "subtitle"]
    for stream in streams:
        index = stream.get("index")
        if index is None:
            continue
        output = run_subtitle_dump(path, stream_index=int(index))
        lines = parse_subtitle_lines(output)
        if lines:
            return {
                "source": "embedded_subtitle",
                "lines": lines,
                "text": "\n".join(lines),
            }
    return None


def run_subtitle_dump(path: Path, *, stream_index: int) -> str:
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        f"0:{stream_index}",
        "-f",
        "srt",
        "-",
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="ignore", check=True)
    return result.stdout


def parse_subtitle_lines(text: str) -> list[str]:
    lines: list[str] = []
    buffer: list[str] = []
    for raw_line in text.replace("\r\n", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            if buffer:
                merged = " ".join(part for part in buffer if part)
                if merged:
                    lines.append(merged)
                buffer = []
            continue
        if line.isdigit() or "-->" in line:
            continue
        buffer.append(line)
    if buffer:
        merged = " ".join(part for part in buffer if part)
        if merged:
            lines.append(merged)
    return dedupe_subtitle_lines(lines)


def ocr_video_subtitles(
    *,
    context: ParserContext,
    probe: dict[str, Any],
    db: Session,
    settings: Settings,
) -> dict[str, Any] | None:
    ensure_storage_dirs(settings)
    duration = video_duration_seconds(probe)
    timestamps = choose_frame_timestamps(duration, settings=settings)
    if not timestamps:
        return None

    temp_root = get_temp_dir(settings) / f"video-frames-{uuid4()}"
    temp_root.mkdir(parents=True, exist_ok=True)
    collected: list[str] = []
    try:
        for index, timestamp in enumerate(timestamps):
            frame_path = temp_root / f"frame-{index:03d}.png"
            extract_video_frame(context.path, timestamp=timestamp, output_path=frame_path)
            if not frame_path.exists():
                continue
            subtitle_text = read_subtitle_text_from_frame(frame_path, db=db, settings=settings)
            if not subtitle_text:
                continue
            collected.append(f"[{format_timestamp(timestamp)}] {subtitle_text}")
    finally:
        for item in temp_root.glob("*"):
            if item.is_file():
                item.unlink()
        if temp_root.exists():
            temp_root.rmdir()

    lines = dedupe_subtitle_lines(collected)
    if not lines:
        return None
    config = llm_service.get_active_model_config(db)
    return {
        "source": "vision_ocr",
        "lines": lines,
        "text": "\n".join(lines),
        "provider": config.provider if config else None,
        "model": config.model_name if config else None,
    }


def transcribe_video_audio(
    *,
    context: ParserContext,
    settings: Settings,
) -> tuple[dict[str, Any] | None, ParseWarning | None]:
    model_name = (settings.video_audio_whisper_model or "").strip()
    if not model_name:
        return (
            None,
            ParseWarning(
                code="audio_transcription_not_configured",
                message="Video audio transcription is not configured. Set RECOLLO_VIDEO_AUDIO_WHISPER_MODEL to a faster-whisper model name or local model directory.",
            ),
        )
    model_path = Path(model_name).expanduser()
    if is_local_model_reference(model_name) and not model_path.exists():
        return (
            None,
            ParseWarning(
                code="audio_transcription_model_missing",
                message=f"Configured faster-whisper model path was not found: {model_path}",
            ),
        )
    if shutil.which("ffmpeg") is None:
        return (
            None,
            ParseWarning(
                code="audio_transcription_dependency_missing",
                message="ffmpeg is required for video audio transcription.",
            ),
        )

    try:
        transcript = run_faster_whisper_transcription(
            video_path=context.path,
            model_name=model_name,
            language=settings.video_audio_whisper_language,
            device=settings.video_audio_whisper_device,
            compute_type=settings.video_audio_whisper_compute_type,
        )
        lines = normalize_transcript_lines(transcript.get("lines") or [])
        if not lines:
            return None, None
        return (
            {
                "source": "audio_whisper",
                "lines": lines,
                "text": transcript.get("text") or "\n".join(lines),
            },
            None,
        )
    except ImportError:
        return (
            None,
            ParseWarning(
                code="audio_transcription_dependency_missing",
                message="faster-whisper is not installed.",
            ),
        )
    except Exception as exc:
        return (
            None,
            ParseWarning(
                code="audio_transcription_failed",
                message=str(exc),
            ),
        )


def run_faster_whisper_transcription(
    *,
    video_path: Path,
    model_name: str,
    language: str,
    device: str,
    compute_type: str,
) -> dict[str, Any]:
    from faster_whisper import WhisperModel

    model = WhisperModel(
        model_name,
        device=normalize_whisper_device(device),
        compute_type=normalize_whisper_compute_type(compute_type),
    )
    result_segments, info = model.transcribe(
        str(video_path),
        language=None if (language or "auto").strip().lower() == "auto" else language.strip(),
        vad_filter=True,
    )
    lines: list[str] = []
    for segment in result_segments:
        text = re.sub(r"\s+", " ", str(getattr(segment, "text", "") or "")).strip()
        if text:
            lines.append(text)
    return {
        "text": "\n".join(lines),
        "lines": lines,
        "language": getattr(info, "language", None),
    }


def is_local_model_reference(value: str) -> bool:
    return any(token in value for token in ("\\", "/", ":")) or value.startswith(".")


def normalize_whisper_device(value: str) -> str:
    normalized = (value or "auto").strip().lower()
    if normalized in {"auto", "cuda", "cpu"}:
        return normalized
    return "auto"


def normalize_whisper_compute_type(value: str) -> str:
    normalized = (value or "default").strip().lower()
    if not normalized:
        return "default"
    return normalized


def extract_video_frame(path: Path, *, timestamp: int, output_path: Path) -> None:
    command = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-ss",
        str(timestamp),
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        "crop=iw:ih*0.35:0:ih*0.65",
        str(output_path),
    ]
    subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="ignore", check=True)


def read_subtitle_text_from_frame(frame_path: Path, *, db: Session, settings: Settings) -> str:
    config = llm_service.get_active_model_config(db)
    if not config:
        return ""
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You extract only visible subtitle text from video frames. "
                "Return only the subtitle text. If there is no subtitle text, return exactly: NO_SUBTITLE"
            ),
        },
        {
            "role": "user",
            "content": (
                "Read this video frame crop and extract the subtitle text only. "
                "Do not describe the scene. Do not summarize. Keep original language. "
                "If no subtitle is visible, return exactly NO_SUBTITLE."
            ),
            "image_bytes": frame_path.read_bytes(),
            "image_mime_type": "image/png",
        },
    ]
    result = llm_service.call_chat_completion(
        config=config,
        messages=messages,
        settings=settings,
        max_tokens=200,
    )
    text = normalize_frame_subtitle(result.content)
    if not text:
        return ""
    lowered = text.lower()
    if lowered == "no_subtitle" or any(pattern in lowered for pattern in NO_SUBTITLE_PATTERNS):
        return ""
    return text


def summarize_video_transcript(
    *,
    context: ParserContext,
    transcript_text: str,
    db: Session,
    settings: Settings,
) -> str:
    clean_text = transcript_text.strip()
    if not clean_text:
        return ""
    config = llm_service.get_active_model_config(db)
    if not config:
        return ""
    prompt = build_video_summary_prompt(context=context, transcript_text=clean_text)
    result = llm_service.call_chat_completion(
        config=config,
        messages=prompt,
        settings=settings,
        max_tokens=240,
    )
    return normalize_summary_text(result.content)


def build_video_summary_prompt(*, context: ParserContext, transcript_text: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "You summarize video audio transcripts for retrieval. "
                "Write a concise factual summary in the transcript language. "
                "Do not invent details. Mention the main topic, speakers or roles if obvious, and key actions or decisions."
            ),
        },
        {
            "role": "user",
            "content": (
                f"File: {context.file_name}\n"
                "Create a short summary of this video transcript in 3-5 sentences.\n\n"
                f"Transcript:\n{transcript_text}"
            ),
        },
    ]


def normalize_summary_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").strip()
    normalized = re.sub(r"^```(?:text|markdown)?\s*", "", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\s*```$", "", normalized)
    return normalized.strip()


def normalize_frame_subtitle(text: str) -> str:
    normalized = text.replace("\r\n", "\n").strip()
    normalized = re.sub(r"^```(?:text)?\s*", "", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\s*```$", "", normalized)
    lines = [line.strip() for line in normalized.split("\n") if line.strip()]
    if not lines:
        return ""
    return " ".join(lines)


def dedupe_subtitle_lines(lines: list[str]) -> list[str]:
    deduped: list[str] = []
    previous_norm = ""
    for line in lines:
        cleaned = re.sub(r"\s+", " ", str(line or "")).strip()
        if not cleaned:
            continue
        norm = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s*", "", cleaned).casefold()
        if norm == previous_norm:
            continue
        deduped.append(cleaned)
        previous_norm = norm
    return deduped


def normalize_transcript_lines(lines: list[str]) -> list[str]:
    return [line for line in dedupe_subtitle_lines(lines) if line]


def choose_frame_timestamps(duration_seconds: int, *, settings: Settings) -> list[int]:
    if duration_seconds <= 0:
        return [0]
    interval = max(int(settings.video_subtitle_frame_interval_seconds), 1)
    max_frames = max(int(settings.video_subtitle_max_frames), 1)
    timestamps = list(range(0, duration_seconds + 1, interval))
    if len(timestamps) > max_frames:
        step = max(len(timestamps) // max_frames, 1)
        timestamps = timestamps[::step][:max_frames]
    if 0 not in timestamps:
        timestamps.insert(0, 0)
    return sorted(set(timestamps))


def build_video_metadata(*, context: ParserContext, probe: dict[str, Any]) -> dict[str, Any]:
    width = None
    height = None
    for stream in probe.get("streams") or []:
        if isinstance(stream, dict) and stream.get("codec_type") == "video":
            width = stream.get("width")
            height = stream.get("height")
            break
    return {
        "mime_type": context.mime_type,
        "duration_seconds": video_duration_seconds(probe),
        "width": width,
        "height": height,
    }


def format_video_summary(*, context: ParserContext, probe: dict[str, Any]) -> str:
    metadata = build_video_metadata(context=context, probe=probe)
    duration = metadata.get("duration_seconds") or 0
    width = metadata.get("width") or "?"
    height = metadata.get("height") or "?"
    return f"{Path(context.file_name).name} (video, {width}x{height}, {duration}s)"


def video_duration_seconds(probe: dict[str, Any]) -> int:
    format_info = probe.get("format") if isinstance(probe.get("format"), dict) else {}
    duration = format_info.get("duration")
    try:
        return max(int(float(duration)), 0)
    except (TypeError, ValueError):
        return 0


def format_timestamp(seconds: int) -> str:
    total = max(int(seconds), 0)
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"
