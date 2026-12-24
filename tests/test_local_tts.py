import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from learnvideo import local_tts, voice
from learnvideo.project import LVError, Project, resolve_voice


class LocalSpeechTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    @patch.dict("os.environ", {"LV_VOICE_ID": "cloud", "LV_MODEL_ID": "eleven_v4"})
    def test_voices(self):
        self.assertEqual(resolve_voice("kokoro")["voice_id"], "bm_fable")
        self.assertEqual(resolve_voice(voice="bm_george")["model_id"], "kokoro")
        self.assertEqual(resolve_voice()["voice_id"], "cloud")
        with self.assertRaises(LVError):
            resolve_voice("kokoro", "unknown")

    @patch("learnvideo.voice.get_client", side_effect=AssertionError)
    def test_cache_switch(self, client):
        cloud = resolve_voice("eleven_v4", "cloud")
        scene = {"id": "intro", "segments": [{"id": "seg_01", "text": "Hello"}]}
        p = Project("test", self.root, {"voice": cloud, "scenes": [scene]})
        with patch("learnvideo.voice.mp3_duration", return_value=1), patch(
            "learnvideo.voice.get_client"
        ) as mock:
            mock.return_value.text_to_speech.convert.return_value = [b"paid"]
            voice.generate(p, ["intro"])
        paid = p.seg_audio_path("intro", "seg_01")
        p.data["voice"] = resolve_voice("kokoro", "bm_fable")
        with patch("learnvideo.local_tts.synthesizer", return_value=lambda text: b"local"), patch(
            "learnvideo.voice.mp3_duration", return_value=2
        ):
            voice.generate(p, ["intro"])
        self.assertTrue(voice.generate(p, ["intro"])["skipped_all"])
        p.data["voice"]["voice_id"] = "bm_george"
        self.assertEqual(voice.plan(p, ["intro"])[0]["status"], "stale")
        p.data["voice"] = cloud
        self.assertEqual(paid.read_bytes(), b"paid")
        self.assertTrue(voice.generate(p, ["intro"])["skipped_all"])

    def test_verified_install(self):
        files = {"model": hashlib.sha256(b"model").hexdigest()}
        with patch.object(local_tts, "FILES", files), patch.object(
            local_tts, "model_dir", return_value=self.root
        ), patch.object(local_tts, "urlopen", side_effect=[io.BytesIO(b"bad"), io.BytesIO(b"model")]):
            with self.assertRaises(LVError):
                local_tts.setup()
            self.assertFalse(local_tts.ready())
            local_tts.setup()
            local_tts.setup()
            self.assertTrue(local_tts.ready())
