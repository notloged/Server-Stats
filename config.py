"""Configuration persistence for the Linux Server Desktop Widget."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"


@dataclass
class WidgetConfig:
    # Server / SSH settings
    host: str = ""
    port: int = 22
    username: str = "root"
    auth_mode: str = "key"  # "key" or "password"
    key_path: str = ""  # Empty = default OpenSSH key / ssh-agent
    password: str = ""  # Only saved when save_password is True
    save_password: bool = False
    ssh_timeout: int = 8

    # Monitoring settings
    label: str = "Mon Serveur"
    refresh_interval: float = 2.0
    disk_mounts: List[str] = field(default_factory=lambda: ["/"])
    network_interface: str = "auto"  # "auto" or e.g. "eth0", "ens18", "enp3s0"
    demo_mode: bool = False

    # Appearance & window placement
    opacity: float = 0.90
    always_on_top: bool = True
    window_x: int | None = None
    window_y: int | None = None
    show_sparklines: bool = True
    compact_mode: bool = False
    theme_accent: str = "#38bdf8"  # Sky cyan

    # Thresholds (%)
    warn_threshold: int = 75
    crit_threshold: int = 90

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "WidgetConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        valid_fields = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = cls(**filtered)
        cfg.normalize()
        return cfg

    def normalize(self) -> None:
        self.port = max(1, min(65535, int(self.port or 22)))
        self.ssh_timeout = max(2, min(30, int(self.ssh_timeout or 8)))
        self.refresh_interval = max(1.0, min(60.0, float(self.refresh_interval or 2.0)))
        self.opacity = max(0.35, min(1.0, float(self.opacity or 0.90)))
        self.warn_threshold = max(10, min(99, int(self.warn_threshold or 75)))
        self.crit_threshold = max(self.warn_threshold + 1, min(100, int(self.crit_threshold or 90)))
        if self.auth_mode not in ("key", "password"):
            self.auth_mode = "key"
        mounts = [m.strip() for m in (self.disk_mounts or ["/"]) if m and m.strip()]
        self.disk_mounts = mounts or ["/"]
        if not self.network_interface or not self.network_interface.strip():
            self.network_interface = "auto"

    def save(self, path: Path = CONFIG_PATH) -> None:
        self.normalize()
        data = asdict(self)
        if not self.save_password:
            data["password"] = ""
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    @property
    def is_configured(self) -> bool:
        return bool(self.host.strip() and self.username.strip())
