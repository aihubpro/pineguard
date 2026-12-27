"""PineGuard main entrypoint for PineCam (MaixCAM2)."""
import os
import signal
import socket
import sys
from pathlib import Path

from config import ConfigStore
from db import Database
from ai_providers import AIProviderManager
from storage_nas import StorageManager
from notifiers import NotifierManager
from lan_sentinel import LanSentinel
from camera_service import CameraService
from bluetooth_audio import BluetoothAudioManager
from api_server import start_api_server

BUSY_FILE = Path("/maixapp/modelbest/run/busy")


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def set_busy_flag() -> None:
    try:
        if BUSY_FILE.parent.exists():
            BUSY_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def clear_busy_flag() -> None:
    try:
        if BUSY_FILE.exists():
            BUSY_FILE.unlink()
    except OSError:
        pass


def main() -> None:
    set_busy_flag()
    cfg = ConfigStore()
    db = Database(cfg.data_dir)
    ai_mgr = AIProviderManager(cfg)
    storage = StorageManager(cfg, db)
    notifier = NotifierManager(cfg)
    sentinel = LanSentinel(cfg, db)
    bt_audio = BluetoothAudioManager(cfg)
    cam = CameraService(cfg, db, ai_mgr, storage, notifier, get_local_ip)
    cam.weather_getter = lambda: sentinel.weather_info
    cam.bt_audio = bt_audio

    storage.start()
    sentinel.start()
    cam.start()

    port = int(cfg.get().get("port", 8000))
    server = start_api_server(
        port=port,
        cfg=cfg,
        db=db,
        ai_mgr=ai_mgr,
        storage=storage,
        notifier=notifier,
        sentinel=sentinel,
        cam=cam,
        bt_audio=bt_audio,
        ip_getter=get_local_ip,
    )

    def _shutdown(*_args):
        cam.stop()
        sentinel.stop()
        storage.stop()
        clear_busy_flag()
        try:
            server.shutdown()
        except Exception:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    print(f"[PineGuard] Running on http://{get_local_ip()}:{port}/  (default password: pineguard)", flush=True)
    try:
        server.serve_forever()
    finally:
        _shutdown()


if __name__ == "__main__":
    main()
