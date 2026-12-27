"""Local ring-cache and asynchronous NAS archiver (WebDAV / SMB) for PineGuard."""
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from config import ConfigStore
from db import Database


class StorageManager:
    def __init__(self, config_store: ConfigStore, db: Database):
        self.cfg = config_store
        self.db = db
        self.cache_dir = config_store.data_dir / "cache"
        self.snap_dir = self.cache_dir / "snapshots"
        self.vid_dir = self.cache_dir / "videos"
        self.aud_dir = self.cache_dir / "audio"
        self.ocr_dir = self.cache_dir / "ocr"
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        self.vid_dir.mkdir(parents=True, exist_ok=True)
        self.aud_dir.mkdir(parents=True, exist_ok=True)
        self.ocr_dir.mkdir(parents=True, exist_ok=True)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_sync_status: Dict[str, Any] = {"ok": True, "message": "就绪", "ts": 0}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker_loop, daemon=True, name="nas-sync")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def get_targets(self, scope: str = "default") -> list:
        scfg = self.cfg.get_section("storage") or {}
        scope_map = {
            "videos": "video_targets",
            "video": "video_targets",
            "snapshots": "photo_targets",
            "photo": "photo_targets",
            "audio": "audio_targets",
            "ocr": "ocr_targets",
            "doorguard": "doorguard_targets",
        }
        key = scope_map.get(scope, "")
        if key and scfg.get(key):
            targets = list(scfg[key])
        elif scope in ("videos", "video", "snapshots", "photo", "audio") and scfg.get("doorguard_targets"):
            targets = list(scfg["doorguard_targets"])
        elif scfg.get("default_targets"):
            targets = list(scfg["default_targets"])
        else:
            targets = [scfg.get("local_target", "emmc")]
            if scfg.get("nas_type", "none") != "none" and scfg.get("auto_upload", True):
                targets.append("nas")
        return [t for t in dict.fromkeys(targets) if t in ("emmc", "sdcard", "nas")] or ["emmc"]

    def _sd_cache_dir(self) -> Optional[Path]:
        sd = self.detect_sd_card()
        if not sd.get("mounted") or not sd.get("path"):
            return None
        base = Path(sd["path"]) / "pineguard_cache"
        for sub in ("snapshots", "videos", "audio", "ocr"):
            try:
                (base / sub).mkdir(parents=True, exist_ok=True)
            except OSError:
                return None
        return base

    def _async_upload_file(self, local_path: Path, kind: str, filename: str) -> None:
        scfg = self.cfg.get_section("storage") or {}
        nas_type = scfg.get("nas_type", "none")
        if nas_type == "none":
            return
        day = datetime.now().strftime("%Y%m%d")
        rel = f"{day}/{kind}/{filename}"

        def _worker():
            try:
                if nas_type in ("webdav", "netdisk"):
                    self._webdav_put(local_path, rel)
                elif nas_type == "smb":
                    self._smb_copy(local_path, rel)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def save_snapshot(self, jpeg_bytes: bytes, prefix: str = "evt", scope: str = "snapshots") -> str:
        name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}.jpg"
        targets = self.get_targets(scope)
        written_path = None
        sd_base = self._sd_cache_dir() if "sdcard" in targets else None
        if "emmc" in targets or sd_base is None:
            path = self.snap_dir / name
            path.write_bytes(jpeg_bytes)
            written_path = path
        if sd_base is not None:
            sd_path = sd_base / "snapshots" / name
            try:
                sd_path.write_bytes(jpeg_bytes)
                if written_path is None:
                    written_path = sd_path
            except OSError:
                pass
        if "nas" in targets and written_path is not None:
            self._async_upload_file(written_path, "snapshots", name)
        self._prune_cache()
        return name

    def new_video_path(self, prefix: str = "evt") -> Path:
        name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
        targets = self.get_targets("videos")
        if "sdcard" in targets and "emmc" not in targets:
            sd_base = self._sd_cache_dir()
            if sd_base is not None:
                return sd_base / "videos" / name
        return self.vid_dir / name

    def new_audio_path(self, prefix: str = "aud") -> Path:
        name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
        targets = self.get_targets("audio")
        if "sdcard" in targets and "emmc" not in targets:
            sd_base = self._sd_cache_dir()
            if sd_base is not None:
                return sd_base / "audio" / name
        return self.aud_dir / name

    def save_ocr_doc(self, text: str, prefix: str = "ocr", scope: str = "ocr") -> str:
        name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        targets = self.get_targets(scope)
        written_path = None
        sd_base = self._sd_cache_dir() if "sdcard" in targets else None
        if "emmc" in targets or sd_base is None:
            p = self.ocr_dir / name
            p.write_text(text, encoding="utf-8")
            written_path = p
        if sd_base is not None:
            sd_p = sd_base / "ocr" / name
            try:
                sd_p.write_text(text, encoding="utf-8")
                if written_path is None:
                    written_path = sd_p
            except OSError:
                pass
        if "nas" in targets and written_path is not None:
            self._async_upload_file(written_path, "ocr", name)
        return name

    def detect_sd_card(self) -> Dict[str, Any]:
        for cand in ("/mnt/sd", "/mnt/sdcard", "/media/sdcard", "/media/sd"):
            p = Path(cand)
            if p.exists() and os.path.ismount(str(p)):
                u = shutil.disk_usage(p)
                return {"mounted": True, "path": cand, "free_gb": round(u.free / (1024 ** 3), 2)}
        return {"mounted": False, "path": "", "free_gb": 0}

    def list_files(self, kind: str = "all", location: str = "all") -> list:
        all_events = self.db.list_events(limit=500)
        protected = set()
        nas_synced_names = set()
        for ev in all_events:
            if ev.get("locked"):
                if ev.get("snapshot_file"):
                    protected.add(ev["snapshot_file"])
                if ev.get("video_file"):
                    protected.add(ev["video_file"])
            if ev.get("nas_synced"):
                if ev.get("snapshot_file"):
                    nas_synced_names.add(ev["snapshot_file"])
                if ev.get("video_file"):
                    nas_synced_names.add(ev["video_file"])

        def _collect_dir(base_dir: Path, loc_tag: str) -> list:
            dirs = []
            if kind in ("all", "videos"):
                dirs.append(("videos", base_dir / "videos"))
            if kind in ("all", "snapshots"):
                dirs.append(("snapshots", base_dir / "snapshots"))
            if kind in ("all", "audio"):
                dirs.append(("audio", base_dir / "audio"))
            if kind in ("all", "ocr"):
                dirs.append(("ocr", base_dir / "ocr"))
            out = []
            for k, d in dirs:
                if not d.exists():
                    continue
                for f in d.iterdir():
                    if not f.is_file() or f.name.startswith("_") or f.name.endswith(".raw.mp4"):
                        continue
                    st = f.stat()
                    out.append(
                        {
                            "kind": k,
                            "name": f.name,
                            "size_kb": round(st.st_size / 1024, 1),
                            "mtime": st.st_mtime,
                            "locked": f.name in protected,
                            "location": loc_tag,
                            "nas_synced": f.name in nas_synced_names,
                            "url": f"/api/v1/media/{k}/{f.name}",
                        }
                    )
            return out

        items = []
        if location in ("all", "emmc"):
            items.extend(_collect_dir(self.cache_dir, "emmc"))

        if location in ("all", "sdcard"):
            sd_base = self._sd_cache_dir()
            if sd_base is not None:
                items.extend(_collect_dir(sd_base, "sdcard"))

        if location == "nas":
            scfg = self.cfg.get_section("storage") or {}
            seen_nas = set()
            if scfg.get("nas_type") == "smb":
                mount_root = Path(scfg.get("smb_mount_path", "/mnt/nas/pineguard"))
                if mount_root.exists():
                    for k_sub in ("videos", "snapshots", "audio", "ocr"):
                        if kind not in ("all", k_sub):
                            continue
                        for f in mount_root.rglob("*"):
                            if f.is_file() and f.parent.name == k_sub and not f.name.startswith("_"):
                                key = (k_sub, f.name)
                                if key not in seen_nas:
                                    seen_nas.add(key)
                                    st = f.stat()
                                    items.append({
                                        "kind": k_sub, "name": f.name,
                                        "size_kb": round(st.st_size / 1024, 1),
                                        "mtime": st.st_mtime, "locked": f.name in protected,
                                        "location": "nas", "nas_synced": True,
                                        "url": f"/api/v1/media/{k_sub}/{f.name}",
                                    })
            # Also include events recorded as synced to NAS
            for ev in all_events:
                if not ev.get("nas_synced"):
                    continue
                for k_sub, ev_k in (("videos", "video_file"), ("snapshots", "snapshot_file")):
                    if kind not in ("all", k_sub):
                        continue
                    fname = ev.get(ev_k, "")
                    if fname and (k_sub, fname) not in seen_nas:
                        seen_nas.add((k_sub, fname))
                        lp = self.resolve_media(k_sub, fname)
                        sz = round(lp.stat().st_size / 1024, 1) if lp else 0
                        items.append({
                            "kind": k_sub, "name": fname,
                            "size_kb": sz, "mtime": float(ev.get("ts", 0)),
                            "locked": bool(ev.get("locked")),
                            "location": "nas", "nas_synced": True,
                            "url": f"/api/v1/media/{k_sub}/{fname}" if lp else "",
                        })

        items.sort(key=lambda x: x["mtime"], reverse=True)
        return items

    def sync_to_sd(self, selected: Optional[list] = None) -> Dict[str, Any]:
        sd_base = self._sd_cache_dir()
        if sd_base is None:
            return {"ok": False, "error": "未检测到已挂载的外置 SD 卡"}
        copied = 0
        if selected:
            for it in selected:
                k = str(it.get("kind", ""))
                name = str(it.get("name", ""))
                src = self.resolve_media(k, name)
                if src and src.exists() and k in ("videos", "snapshots", "audio", "ocr"):
                    dst = sd_base / k / name
                    try:
                        if src.resolve() != dst.resolve():
                            shutil.copy2(src, dst)
                            copied += 1
                    except OSError:
                        pass
            return {"ok": True, "synced": copied, "message": f"已同步 {copied} 个文件至 SD 卡"}
        for sub in ("videos", "snapshots", "audio", "ocr"):
            src_dir = self.cache_dir / sub
            dst_dir = sd_base / sub
            if not src_dir.exists():
                continue
            for f in src_dir.iterdir():
                if not f.is_file() or f.name.startswith("_") or f.name.endswith(".raw.mp4"):
                    continue
                dst = dst_dir / f.name
                if not dst.exists():
                    try:
                        shutil.copy2(f, dst)
                        copied += 1
                    except OSError:
                        pass
        return {"ok": True, "synced": copied, "message": f"已同步 {copied} 个文件至 SD 卡" if copied else "SD 卡已是最新"}

    def sync_selected_to_nas(self, selected: list) -> Dict[str, Any]:
        scfg = self.cfg.get_section("storage") or {}
        if scfg.get("nas_type", "none") == "none":
            return {"ok": False, "error": "请先在存储配置中设置 NAS / 网盘"}
        ok_cnt = 0
        last_err = ""
        for it in selected:
            res = self.transfer_file_to_nas(str(it.get("kind", "")), str(it.get("name", "")))
            if res.get("ok"):
                ok_cnt += 1
            else:
                last_err = res.get("error", "同步失败")
        if ok_cnt:
            return {"ok": True, "synced": ok_cnt, "message": f"已同步 {ok_cnt} 个文件至 NAS"}
        return {"ok": False, "error": last_err or "无可同步文件"}

    def delete_file(self, kind: str, filename: str) -> Dict[str, Any]:
        removed = False
        p = self.resolve_media(kind, filename)
        if p and p.exists():
            try:
                p.unlink()
                removed = True
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        sd_base = self._sd_cache_dir()
        if sd_base is not None:
            sp = sd_base / kind / filename
            if sp.exists():
                try:
                    sp.unlink()
                    removed = True
                except OSError:
                    pass
        return {"ok": True} if removed else {"ok": False, "error": "文件不存在"}

    def transfer_file_to_nas(self, kind: str, filename: str) -> Dict[str, Any]:
        p = self.resolve_media(kind, filename)
        if not p:
            return {"ok": False, "error": "文件不存在"}
        scfg = self.cfg.get_section("storage")
        nas_type = scfg.get("nas_type", "none")
        if nas_type == "none":
            return {"ok": False, "error": "尚未配置 NAS 或网盘"}
        day = datetime.now().strftime("%Y%m%d")
        rel = f"manual/{day}/{kind}/{filename}"
        return self._webdav_put(p, rel) if nas_type in ("webdav", "netdisk") else self._smb_copy(p, rel)

    def resolve_media(self, kind: str, filename: str) -> Optional[Path]:
        if "/" in filename or "\\" in filename or ".." in filename:
            return None
        base_map = {"snapshots": self.snap_dir, "videos": self.vid_dir, "audio": self.aud_dir, "ocr": self.ocr_dir}
        base = base_map.get(kind)
        if not base:
            return None
        p = base / filename
        if p.exists():
            return p
        sd_base = self._sd_cache_dir()
        if sd_base is not None:
            sp = sd_base / kind / filename
            if sp.exists():
                return sp
        return None

    def cache_usage_mb(self) -> float:
        total = 0
        for p in self.cache_dir.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
        return round(total / (1024 * 1024), 2)

    def clear_unlocked_cache(self) -> Dict[str, Any]:
        locked_events = self.db.list_events(limit=500, locked_only=True)
        protected = set()
        for ev in locked_events:
            if ev.get("snapshot_file"):
                protected.add(ev["snapshot_file"])
            if ev.get("video_file"):
                protected.add(ev["video_file"])
        removed = 0
        for f in list(self.cache_dir.rglob("*")):
            if f.is_file() and f.name not in protected and not f.name.startswith("_"):
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        return {"ok": True, "removed": removed, "cache_mb": self.cache_usage_mb()}

    def _prune_cache(self) -> None:
        max_mb = float(self.cfg.get_section("storage").get("cache_max_mb", 1500))
        if self.cache_usage_mb() <= max_mb:
            return
        # Collect locked filenames so we never delete them
        locked_events = self.db.list_events(limit=500, locked_only=True)
        protected = set()
        for ev in locked_events:
            if ev.get("snapshot_file"):
                protected.add(ev["snapshot_file"])
            if ev.get("video_file"):
                protected.add(ev["video_file"])

        files = [p for p in self.cache_dir.rglob("*") if p.is_file() and p.name not in protected]
        files.sort(key=lambda p: p.stat().st_mtime)
        for f in files:
            try:
                f.unlink()
            except OSError:
                pass
            if self.cache_usage_mb() <= max_mb * 0.8:
                break

    def _webdav_put(self, local_path: Path, rel_remote: str) -> Dict[str, Any]:
        scfg = self.cfg.get_section("storage")
        base_url = scfg.get("webdav_url", "").rstrip("/")
        user = scfg.get("webdav_user", "")
        pwd = self.cfg.get_secret("webdav_password")
        if not base_url:
            return {"ok": False, "error": "WebDAV URL 未配置"}
        auth = (user, pwd) if user else None
        # Ensure parent folders exist via MKCOL
        parts = [p for p in rel_remote.split("/")[:-1] if p]
        cur = base_url
        for part in parts:
            cur = f"{cur}/{part}"
            try:
                requests.request("MKCOL", cur, auth=auth, timeout=6)
            except Exception:
                pass
        target = f"{base_url}/{rel_remote.lstrip('/')}"
        try:
            with local_path.open("rb") as f:
                r = requests.put(target, data=f, auth=auth, timeout=30)
            if 200 <= r.status_code < 300:
                return {"ok": True, "remote_path": target}
            return {"ok": False, "error": f"WebDAV HTTP {r.status_code}: {r.text[:120]}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _smb_copy(self, local_path: Path, rel_remote: str) -> Dict[str, Any]:
        scfg = self.cfg.get_section("storage")
        mount_root = Path(scfg.get("smb_mount_path", "/mnt/nas/pineguard"))
        if not mount_root.exists():
            return {"ok": False, "error": f"SMB 挂载目录不存在: {mount_root}"}
        dest = mount_root / rel_remote
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(local_path, dest)
            return {"ok": True, "remote_path": str(dest)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def sync_once(self) -> Dict[str, Any]:
        scfg = self.cfg.get_section("storage")
        nas_type = scfg.get("nas_type", "none")
        if nas_type == "none":
            return {"ok": True, "synced": 0, "message": "当前仅本地缓存模式"}

        pending = self.db.list_unsynced_events(limit=10)
        synced = 0
        last_err = ""
        for ev in pending:
            day = datetime.fromtimestamp(ev["ts"]).strftime("%Y%m%d")
            prefix = "locked" if ev.get("locked") else day
            uploaded_paths = []
            ok_all = True

            for kind, key in (("snapshots", "snapshot_file"), ("videos", "video_file")):
                fname = ev.get(key, "")
                if not fname:
                    continue
                local_file = self.resolve_media(kind, fname)
                if not local_file:
                    continue
                rel = f"{prefix}/{kind}/{fname}"
                res = self._webdav_put(local_file, rel) if nas_type == "webdav" else self._smb_copy(local_file, rel)
                if res.get("ok"):
                    uploaded_paths.append(res["remote_path"])
                    if scfg.get("delete_local_after_upload") and kind == "videos" and not ev.get("locked"):
                        try:
                            local_file.unlink()
                        except OSError:
                            pass
                else:
                    ok_all = False
                    last_err = res.get("error", "上传失败")
                    break

            if ok_all and uploaded_paths:
                self.db.update_event(ev["id"], {"nas_synced": 1, "nas_path": uploaded_paths[-1]})
                synced += 1

        self.last_sync_status = {
            "ok": not bool(last_err),
            "synced": synced,
            "message": last_err or f"已归档 {synced} 条事件",
            "ts": time.time(),
        }
        return self.last_sync_status

    def test_nas(self) -> Dict[str, Any]:
        scfg = self.cfg.get_section("storage")
        nas_type = scfg.get("nas_type", "none")
        if nas_type == "none":
            return {"ok": True, "message": "未启用 NAS（仅本地缓存正常）"}
        tmp = self.cache_dir / ".pineguard_test.txt"
        tmp.write_text(f"PineGuard NAS test @ {datetime.now().isoformat()}\n", encoding="utf-8")
        try:
            rel = "healthcheck/pineguard_test.txt"
            res = self._webdav_put(tmp, rel) if nas_type == "webdav" else self._smb_copy(tmp, rel)
            return res
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                scfg = self.cfg.get_section("storage")
                if scfg.get("auto_upload", True) and scfg.get("nas_type", "none") != "none":
                    self.sync_once()
                self._prune_cache()
            except Exception as exc:
                self.last_sync_status = {"ok": False, "message": str(exc), "ts": time.time()}
            self._stop.wait(20.0)
