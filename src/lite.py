"""Bounded CPU upload transcription, isolated from optional GPU pipelines."""
import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import subprocess
import tempfile
import time
import wave

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from src.models.backends.whisper import WhisperBackend

MAX_UPLOAD = 25 * 1024 * 1024
MAX_DURATION = 300
logger = logging.getLogger(__name__)


def decode_audio(source: Path, target: Path) -> bytes:
    try:
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
            "-format_whitelist", "wav,mp3,ogg,flac,mov,matroska,webm,aac",
            "-i", str(source), "-t", str(MAX_DURATION + 1), "-vn", "-ac", "1",
            "-ar", "16000", "-c:a", "pcm_s16le", "-y", str(target),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
        with wave.open(str(target), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
            if duration > MAX_DURATION:
                raise HTTPException(413, "音频最长支持 5 分钟，请裁剪后重试。")
            if duration < 0.1:
                raise HTTPException(422, "音频过短或没有可读取的声音。")
            return audio.readframes(audio.getnframes())
    except (subprocess.SubprocessError, wave.Error, OSError):
        raise HTTPException(422, "无法读取音频，请使用 WAV、MP3、M4A、FLAC 或 OGG。") from None


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        size = 0

        async def limited_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_UPLOAD + 65536:
                raise HTTPException(413, "上传文件不能超过 25 MB。")
            return message

        await self.app(scope, limited_receive, send)


def create_app(backend=None):
    backend = backend or WhisperBackend(model="base", device="cpu", compute_type="int8",
                                       cpu_threads=2, num_workers=1, beam_size=1, best_of=1,
                                       download_root="/models", language="zh")
    busy = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app):
        app.state.ready = False
        await asyncio.to_thread(backend.load)
        app.state.ready = True
        yield
        app.state.ready = False
        backend.unload()

    app = FastAPI(title="Xiyu CPU", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)

    @app.get("/health")
    async def health():
        ready = getattr(app.state, "ready", False)
        return JSONResponse({"status": "healthy" if ready else "loading", "model": "whisper-base",
                             "device": "cpu", "compute_type": "int8", "busy": busy.locked()},
                            status_code=200 if ready else 503)

    @app.get("/")
    async def index():
        return FileResponse(Path(__file__).parent / "lite.html", headers={"Cache-Control": "no-cache"})

    @app.post("/api/transcribe")
    async def transcribe(request: Request):
        if not getattr(app.state, "ready", False):
            raise HTTPException(503, "模型正在加载，请稍后重试。")
        if busy.locked():
            raise HTTPException(429, "正在处理另一段音频，请稍后重试。")
        async with busy:
            started = time.monotonic()
            async with request.form(max_files=1, max_fields=0) as form:
                if list(form.keys()) != ["file"] or not hasattr(form["file"], "read"):
                    raise HTTPException(422, "请选择一个音频文件。")
                upload = form["file"]
                with tempfile.TemporaryDirectory(prefix="xiyu-") as folder:
                    source, target = Path(folder) / "upload", Path(folder) / "audio.wav"
                    with source.open("wb") as output:
                        total = 0
                        while chunk := await upload.read(65536):
                            total += len(chunk)
                            if total > MAX_UPLOAD:
                                raise HTTPException(413, "上传文件不能超过 25 MB。")
                            output.write(chunk)
                    # Shield the worker so a disconnected request never releases the
                    # lock or deletes temporary files while inference is still running.
                    def work():
                        pcm = decode_audio(source, target)
                        result = backend.transcribe(pcm)
                        return {"text": result["text"], "segments": result.get("sentence_info", []),
                                "duration": len(pcm) / 32000,
                                "elapsed": round(time.monotonic() - started, 2)}
                    task = asyncio.create_task(asyncio.to_thread(work))
                    try:
                        return await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await task
                        raise
                    except HTTPException:
                        raise
                    except Exception:
                        logger.exception("CPU transcription failed")
                        raise HTTPException(500, "转写失败，请稍后重试。") from None

    return app


app = create_app()
