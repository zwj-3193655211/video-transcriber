"""核心逻辑单测：不依赖 funasr / torch / 网络，普通 python 即可跑。

    python -m unittest discover -s tests -v
"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cache  # noqa: E402
import config  # noqa: E402
import video_transcriber as vt  # noqa: E402


class TestCacheKey(unittest.TestCase):
    def test_key_stable_and_distinct(self):
        self.assertEqual(cache.CacheManager.key("bilibili:BV1a"),
                         cache.CacheManager.key("bilibili:BV1a"))
        self.assertNotEqual(cache.CacheManager.key("bilibili:BV1a"),
                            cache.CacheManager.key("bilibili:BV1b"))

    def test_audio_path_is_keyed(self):
        c = cache.CacheManager(tempfile.mkdtemp())
        k = c.key("bilibili:BV1a")
        self.assertEqual(c.audio_path(k).name, f"{k}.m4a")
        self.assertFalse(c.has_audio(k))


class TestCacheResult(unittest.TestCase):
    def setUp(self):
        self.c = cache.CacheManager(tempfile.mkdtemp())
        self.k = self.c.key("bilibili:BV1xx411c7mD")

    def test_roundtrip(self):
        payload = {
            "status": "success", "title": "测试/视频:标题", "transcription": "甲乙丙。",
            "segments": [{"start": 0.0, "end": 1.0, "text": "甲乙丙。"}],
            "duration": 1.0, "type": "bilibili",
        }
        paths = self.c.save_result(self.k, payload)
        hit = self.c.load_result(self.k)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["transcription"], "甲乙丙。")
        self.assertEqual(hit["cache_key"], self.k)
        self.assertTrue(Path(paths["text"]).exists())
        self.assertEqual(Path(paths["text"]).read_text(encoding="utf-8"), "甲乙丙。")

    def test_empty_or_broken_json_misses(self):
        self.assertIsNone(self.c.load_result(self.k))
        self.c.result_path(self.k).write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.c.load_result(self.k))
        self.c.result_path(self.k).write_text(json.dumps({"transcription": ""}), encoding="utf-8")
        self.assertIsNone(self.c.load_result(self.k))

    def test_title_sanitized(self):
        name = self.c.text_path(self.k, 'a/b\\c:d*e?f"g<h>i|j').name
        for ch in '/\\:*?"<>|':
            self.assertNotIn(ch, name)

    def test_clear_and_info(self):
        self.c.save_result(self.k, {"status": "success", "title": "t", "transcription": "x"})
        self.assertEqual(self.c.info()["text"]["files"], 2)  # <key>.json + <key>-<title>.txt
        self.c.clear_all()
        self.assertEqual(self.c.info()["text"]["files"], 0)


class TestShapeOutput(unittest.TestCase):
    def _result(self, text, segments=()):
        return {"status": "success", "transcription": text,
                "segments": list(segments), "transcription_path": "/tmp/a.txt"}

    def test_short_text_passthrough(self):
        out = vt._shape_output(self._result("短"), False, False, 100)
        self.assertNotIn("truncated", out)
        self.assertEqual(out["transcription_chars"], 1)

    def test_long_text_truncated(self):
        out = vt._shape_output(self._result("字" * 500), False, False, 100)
        self.assertTrue(out["truncated"])
        self.assertEqual(len(out["transcription"]), 100)
        self.assertEqual(out["transcription_chars"], 500)
        self.assertIn("hint", out)

    def test_segments_dropped_by_default(self):
        out = vt._shape_output(self._result("x", [{"start": 0, "end": 1, "text": "x"}]), False, False, 100)
        self.assertNotIn("segments", out)
        self.assertEqual(out["segments_count"], 1)

    def test_include_flags(self):
        text = "字" * 500
        out = vt._shape_output(self._result(text, [{"start": 0, "end": 1, "text": "x"}]),
                               True, True, 100)
        self.assertNotIn("truncated", out)
        self.assertEqual(out["transcription"], text)
        self.assertEqual(len(out["segments"]), 1)

    def test_error_passthrough(self):
        out = vt._shape_output({"status": "error", "message": "boom"}, False, False, 10)
        self.assertEqual(out, {"status": "error", "message": "boom"})


class TestCloudDurationCap(unittest.TestCase):
    def test_over_cap_rejected_before_request(self):
        c = cache.CacheManager(tempfile.mkdtemp())
        cfg = dict(config.DEFAULT_CONFIG)
        cfg.update({"asr_backend": "cloud", "asr_api_key": "dummy", "asr_max_minutes": 60})
        r = asyncio.run(vt._transcribe_audio("t", "nope.wav", "local_audio", {},
                                             3700.0, cfg, c, c.key("path:nope")))
        self.assertEqual(r["status"], "error")
        self.assertEqual(r["error"], "duration_exceeded")

    def test_cap_disabled_allows(self):
        c = cache.CacheManager(tempfile.mkdtemp())
        cfg = dict(config.DEFAULT_CONFIG)
        cfg.update({"asr_backend": "cloud", "asr_api_key": "", "asr_max_minutes": 0})
        r = asyncio.run(vt._transcribe_audio("t", "nope.wav", "local_audio", {},
                                             3700.0, cfg, c, c.key("path:nope")))
        # 没有 key 时应先报 asr_unavailable，而不是 duration_exceeded
        self.assertEqual(r.get("error"), "asr_unavailable")


class TestIdentifyInput(unittest.TestCase):
    def test_local_file(self):
        d = Path(tempfile.mkdtemp())
        f = d / "demo.mp4"
        f.write_bytes(b"0")
        self.assertEqual(vt.identify_input(str(f))["type"], "local_video")

    def test_urls(self):
        self.assertEqual(vt.identify_input("https://www.bilibili.com/video/BV1xx411c7mD")["type"], "bilibili")
        self.assertEqual(vt.identify_input("v.douyin.com/abcdef/")["type"], "douyin")
        self.assertEqual(vt.identify_input("https://youtu.be/xxx")["type"], "generic_url")

    def test_unknown(self):
        self.assertEqual(vt.identify_input("随便一句话")["type"], "unknown")


if __name__ == "__main__":
    unittest.main()
