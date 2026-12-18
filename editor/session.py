"""In-memory editing sessions: source image, editable document, background engine."""

from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from editor.background import BackgroundEngine
from editor.corners import analyze_corners
from editor.document import VectorDocument, parse_svg_document
from editor.palette import palette_entries
from editor.topology import build_topology


@dataclass
class Session:
    id: str
    document: VectorDocument
    source_bytes: bytes
    source_mime: str
    filename: str
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    background: BackgroundEngine | None = None
    repetition_groups: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def touch(self) -> None:
        self.updated = time.time()

    def background_status(self) -> dict[str, Any]:
        if self.background is None:
            return {"available": False}
        st = self.background.status()
        st["available"] = True
        st["mask_url"] = st["mask_url"].replace("__SID__", self.id)
        st["cutout_url"] = st["cutout_url"].replace("__SID__", self.id)
        return st

    def snapshot(self, include_geometry: bool = False) -> dict[str, Any]:
        with self.lock:
            self.touch()
            payload = self.document.to_dict(include_path=True)
            payload.update(
                {
                    "session_id": self.id,
                    "palette": palette_entries(self.document),
                    "background": self.background_status(),
                    "repetitions": self.repetition_groups,
                    "source_url": f"/api/sessions/{self.id}/source",
                    "svg_url": f"/api/sessions/{self.id}/svg",
                    "filename": self.filename,
                    "source_mime": self.source_mime,
                    "corners": self._corners_summary() if include_geometry else {},
                }
            )
            return payload

    def _corners_summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for r in self.document.regions:
            try:
                res = analyze_corners(r)
                out[r.id] = {
                    "summary": res["summary"],
                    "corners": res["corners"],
                }
            except Exception:
                out[r.id] = {"summary": {"total": 0, "sharp": 0, "rounded": 0, "uncertain": 0, "smooth": 0}, "corners": []}
        return out

    def topology(self) -> dict[str, Any]:
        with self.lock:
            return build_topology(self.document.regions)

    def region_corners(self, region_id: str | None = None) -> dict[str, Any]:
        with self.lock:
            if region_id is not None:
                r = self.document.get(region_id)
                if r is None:
                    raise KeyError(region_id)
                return analyze_corners(r)
            return {r.id: analyze_corners(r) for r in self.document.regions}


DEFAULT_SESSION_TTL_SECONDS = float(os.environ.get("AVDESH_SESSION_TTL_SECONDS", 3600.0))


class SessionStore:
    def __init__(self, max_sessions: int = 16, ttl_seconds: float | None = None) -> None:
        self._sessions: dict[str, Session] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()
        self.max_sessions = max_sessions
        self.ttl_seconds = DEFAULT_SESSION_TTL_SECONDS if ttl_seconds is None else float(ttl_seconds)

    def _is_expired(self, sess: Session, now: float) -> bool:
        return self.ttl_seconds > 0 and (now - sess.updated) > self.ttl_seconds

    def cleanup_expired(self, now: float | None = None) -> int:
        now_ts = time.time() if now is None else now
        removed = 0
        with self._lock:
            if self.ttl_seconds <= 0:
                return 0
            expired_ids = [sid for sid, sess in self._sessions.items() if self._is_expired(sess, now_ts)]
            for sid in expired_ids:
                self._sessions.pop(sid, None)
                if sid in self._order:
                    self._order.remove(sid)
                removed += 1
        return removed

    def create(
        self,
        svg: str,
        source_bytes: bytes,
        source_mime: str = "image/png",
        filename: str = "upload",
    ) -> Session:
        self.cleanup_expired()
        doc = parse_svg_document(svg)
        sid = uuid.uuid4().hex[:12]
        try:
            bg = BackgroundEngine(source_bytes, doc.width, doc.height)
        except Exception:
            bg = None
        sess = Session(
            id=sid,
            document=doc,
            source_bytes=source_bytes,
            source_mime=source_mime,
            filename=filename,
            background=bg,
        )
        with self._lock:
            self._sessions[sid] = sess
            self._order.append(sid)
            while len(self._order) > self.max_sessions:
                old = self._order.pop(0)
                self._sessions.pop(old, None)
        return sess

    def get(self, sid: str) -> Session:
        now_ts = time.time()
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None:
                raise KeyError(sid)
            if self._is_expired(sess, now_ts):
                self._sessions.pop(sid, None)
                if sid in self._order:
                    self._order.remove(sid)
                raise KeyError(sid)
        return sess

    def delete(self, sid: str) -> None:
        with self._lock:
            self._sessions.pop(sid, None)
            if sid in self._order:
                self._order.remove(sid)


STORE = SessionStore()
