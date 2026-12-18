"""Run standalone: python -m unittest discover -s tests -p test_cpu_lite.py."""
import io
from pathlib import Path
import tempfile
import threading
import unittest
import wave
from unittest.mock import patch

from fastapi.testclient import TestClient
from fastapi import HTTPException
from src import lite


class Backend:
    def load(self):
        pass

    def unload(self):
        pass

    def transcribe(self, pcm):
        return {"text": "测试文字", "sentence_info": []}


def wav(seconds):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * int(16000 * seconds))
    return output.getvalue()


class LiteTests(unittest.TestCase):
    def test_readiness_and_page(self):
        app = lite.create_app(Backend())
        with TestClient(app) as client:
            self.assertEqual(client.get("/health").json()["device"], "cpu")
            self.assertEqual(client.get("/api/v1/backend").json()["backend"], "whisper")
        self.assertFalse(app.state.ready)

    def test_invalid_and_additional_options(self):
        with TestClient(lite.create_app(Backend())) as client:
            self.assertEqual(client.post("/api/transcribe", files={"file": ("bad.wav", b"bad")}).status_code, 422)
            self.assertEqual(client.post("/api/transcribe", files={"file": ("x.wav", wav(1))}, data={"apply_llm": "true"}).status_code, 400)
            response = client.post("/api/transcribe", files={"file": ("x.wav", wav(1))})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["text"], "测试文字")
            response = client.post("/api/v1/transcribe", files={"file": ("x.wav", wav(1))})
            self.assertEqual(response.json()["code"], 0)
            self.assertEqual(response.json()["sentences"], [])

    def test_duration_and_size_limits(self):
        with TestClient(lite.create_app(Backend())) as client:
            self.assertEqual(client.post("/api/transcribe", files={"file": ("long.wav", wav(301))}).status_code, 413)
            with patch.object(lite, "MAX_UPLOAD", 100):
                self.assertEqual(client.post("/api/transcribe", files={"file": ("big", b"a" * 101)}).status_code, 413)
                self.assertEqual(client.post("/api/transcribe", files={"file": ("big", b"a" * 70000)}).status_code, 413)

    def test_single_inference(self):
        entered, release = threading.Event(), threading.Event()
        backend = Backend()
        def transcribe(pcm):
            entered.set()
            release.wait(5)
            return {"text": "ok"}
        backend.transcribe = transcribe
        with TestClient(lite.create_app(backend)) as client:
            responses = []
            first = threading.Thread(target=lambda: responses.append(client.post("/api/transcribe", files={"file": ("x.wav", wav(1))})))
            first.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(client.post("/api/transcribe", files={"file": ("x.wav", wav(1))}).status_code, 429)
            finally:
                release.set()
                first.join(5)
            self.assertEqual(responses[0].status_code, 200)

    def test_decoder_does_not_accept_network_playlists(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "input"
            source.write_text("#EXTM3U\nhttp://127.0.0.1/private.wav\n")
            with self.assertRaises(HTTPException) as error:
                lite.decode_audio(source, Path(folder) / "output.wav")
            self.assertEqual(error.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
