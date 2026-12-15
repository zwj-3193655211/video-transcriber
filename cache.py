"""
缓存管理 - 按稳定 key 缓存音频与转写结果

key 由来源决定（B 站 BV 号 / 抖音 aweme_id / 本地路径或 URL 的 md5），
同一输入重复调用直接命中，不再重复下载或重复转写。

目录结构：
    <cache>/audio/<key>.m4a        下载/提取出的音频
    <cache>/text/<key>.json        结构化结果（标题、全文、segments、时长、来源）
    <cache>/text/<短key>-<标题>.txt 人类可读的纯文本
"""
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional


class CacheManager:
    def __init__(self, cache_dir: str):
        self.root = Path(cache_dir)
        self.audio_dir = self.root / "audio"
        self.text_dir = self.root / "text"
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.text_dir.mkdir(parents=True, exist_ok=True)

    # ---------- key ----------

    @staticmethod
    def key(scope: str) -> str:
        """把任意来源标识压成稳定 key（B 站传 bv:<id>，本地传 path:<resolve>）"""
        return hashlib.md5((scope or "").encode("utf-8")).hexdigest()

    # ---------- 音频 ----------

    def audio_path(self, key: str, suffix: str = ".m4a") -> Path:
        return self.audio_dir / f"{key}{suffix}"

    def has_audio(self, key: str, suffix: str = ".m4a") -> bool:
        p = self.audio_path(key, suffix)
        return p.exists() and p.stat().st_size > 0

    # ---------- 结果 ----------

    @staticmethod
    def _safe_title(title: str) -> str:
        safe = re.sub(r'[\\/:*?"<>|]', "_", title or "").strip()
        return (safe[:60] or "untitled")

    def text_path(self, key: str, title: str = "") -> Path:
        return self.text_dir / f"{key[:8]}-{self._safe_title(title)}.txt"

    def result_path(self, key: str) -> Path:
        return self.text_dir / f"{key}.json"

    def save_result(self, key: str, payload: Dict[str, Any]) -> Dict[str, str]:
        """写入 <key>.json（结构化）+ 人类可读 txt，返回两个路径"""
        record = dict(payload)
        record["cache_key"] = key
        record["saved_at"] = int(time.time())
        txt_path = self.text_path(key, payload.get("title", ""))
        txt_path.write_text(payload.get("transcription", ""), encoding="utf-8")
        record["transcription_path"] = str(txt_path)
        self.result_path(key).write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8"
        )
        return {"result": str(self.result_path(key)), "text": str(txt_path)}

    def load_result(self, key: str) -> Optional[Dict[str, Any]]:
        """命中则返回完整结果（含 transcription / segments），否则 None"""
        p = self.result_path(key)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not data.get("transcription"):
            return None
        return data

    # ---------- 维护 ----------

    def clear_all(self) -> Dict[str, Any]:
        cleared = 0
        freed = 0
        for d in (self.audio_dir, self.text_dir):
            if not d.exists():
                continue
            for f in d.glob("*"):
                if not f.is_file():
                    continue
                try:
                    freed += f.stat().st_size
                    f.unlink()
                    cleared += 1
                except Exception:
                    pass
        return {
            "status": "success",
            "cleared_files": cleared,
            "freed_mb": round(freed / 1024 / 1024, 2),
        }

    def info(self) -> Dict[str, Any]:
        def stat(d: Path) -> Dict[str, Any]:
            if not d.exists():
                return {"files": 0, "size_mb": 0.0}
            files = [f for f in d.glob("*") if f.is_file()]
            size = sum(f.stat().st_size for f in files)
            return {"files": len(files), "size_mb": round(size / 1024 / 1024, 2)}
        return {
            "audio": stat(self.audio_dir),
            "text": stat(self.text_dir),
            "total_mb": round(
                (sum(f.stat().st_size for f in self.audio_dir.glob("*") if f.is_file())
                 + sum(f.stat().st_size for f in self.text_dir.glob("*") if f.is_file()))
                / 1024 / 1024, 2
            ) if (self.audio_dir.exists() and self.text_dir.exists()) else 0.0,
        }
