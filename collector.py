"""Agentless SSH metrics collector for Linux servers (+ demo mode)."""

from __future__ import annotations

import math
import os
import random
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from config import WidgetConfig

try:
    import paramiko  # type: ignore

    HAS_PARAMIKO = True
except ImportError:
    paramiko = None  # type: ignore
    HAS_PARAMIKO = False


def is_paramiko_available() -> bool:
    """Check if paramiko is importable (retries dynamically if installed after launch)."""
    global paramiko, HAS_PARAMIKO
    if HAS_PARAMIKO and paramiko is not None:
        return True
    try:
        import importlib

        paramiko = importlib.import_module("paramiko")
        HAS_PARAMIKO = True
        return True
    except ImportError:
        return False

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


@dataclass
class DiskMetric:
    mount: str
    total_bytes: int
    used_bytes: int
    avail_bytes: int

    @property
    def percent(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.used_bytes / self.total_bytes) * 100.0))


@dataclass
class GpuMetric:
    name: str
    vram_used_bytes: int
    vram_total_bytes: int
    utilization_percent: Optional[float] = None
    vendor: str = "nvidia"

    @property
    def vram_percent(self) -> float:
        if self.vram_total_bytes <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.vram_used_bytes / self.vram_total_bytes) * 100.0))


@dataclass
class ServerMetrics:
    timestamp: float
    hostname: str = ""
    uptime_seconds: float = 0.0
    load_avg: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    cpu_percent: float = 0.0
    mem_total_bytes: int = 0
    mem_used_bytes: int = 0
    swap_total_bytes: int = 0
    swap_used_bytes: int = 0

    gpus: List[GpuMetric] = field(default_factory=list)
    disks: List[DiskMetric] = field(default_factory=list)

    net_interface: str = ""
    net_rx_bps: float = 0.0  # bytes per second (download)
    net_tx_bps: float = 0.0  # bytes per second (upload)
    net_rx_total: int = 0
    net_tx_total: int = 0

    transport: str = ""  # "paramiko", "openssh", or "demo"

    @property
    def mem_percent(self) -> float:
        if self.mem_total_bytes <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.mem_used_bytes / self.mem_total_bytes) * 100.0))

    @property
    def swap_percent(self) -> float:
        if self.swap_total_bytes <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.swap_used_bytes / self.swap_total_bytes) * 100.0))


def build_remote_command(mounts: List[str]) -> str:
    """Build a single lightweight POSIX shell command to snapshot server metrics."""
    safe_mounts = " ".join(shlex.quote(m) for m in (mounts or ["/"]))
    return (
        "printf '===HOST===\\n'; hostname 2>/dev/null || echo unknown; "
        "printf '===UPTIME===\\n'; cat /proc/uptime 2>/dev/null; "
        "printf '===LOAD===\\n'; cat /proc/loadavg 2>/dev/null; "
        "printf '===CPU===\\n'; head -n 1 /proc/stat 2>/dev/null; "
        "printf '===MEM===\\n'; cat /proc/meminfo 2>/dev/null; "
        "printf '===NET===\\n'; cat /proc/net/dev 2>/dev/null; "
        f"printf '===DISK===\\n'; df -k -P {safe_mounts} 2>/dev/null; "
        "printf '===GPU===\\n'; "
        "if command -v nvidia-smi >/dev/null 2>&1; then "
        "nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu "
        "--format=csv,noheader,nounits 2>/dev/null | sed 's/^/NV|/'; "
        "else "
        "for d in /sys/class/drm/card*/device; do "
        "if [ -r \"$d/mem_info_vram_total\" ] && [ -r \"$d/mem_info_vram_used\" ]; then "
        "t=$(cat \"$d/mem_info_vram_total\" 2>/dev/null); "
        "u=$(cat \"$d/mem_info_vram_used\" 2>/dev/null); "
        "g=$(cat \"$d/gpu_busy_percent\" 2>/dev/null || echo ''); "
        "n=$(basename \"$(dirname \"$d\")\"); "
        "printf 'AMD|%s|%s|%s|%s\\n' \"$n\" \"$u\" \"$t\" \"$g\"; "
        "fi; done; fi"
    )


def _split_sections(raw: str) -> Dict[str, str]:
    sections: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for line in raw.splitlines():
        if line.startswith("===") and line.endswith("===") and len(line) > 6:
            current = line[3:-3].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def parse_cpu_times(cpu_line: str) -> Optional[Tuple[int, int]]:
    """Return (total, idle_all) from the first line of /proc/stat."""
    parts = cpu_line.split()
    if len(parts) < 5 or not parts[0].startswith("cpu"):
        return None
    try:
        values = [int(x) for x in parts[1:]]
    except ValueError:
        return None
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return total, idle


def parse_meminfo(text: str) -> Tuple[int, int, int, int]:
    """Return (mem_total, mem_used, swap_total, swap_used) in bytes."""
    kv: Dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        tokens = rest.strip().split()
        if not tokens:
            continue
        try:
            # /proc/meminfo values are in KiB
            kv[key.strip()] = int(tokens[0]) * 1024
        except ValueError:
            continue
    mem_total = kv.get("MemTotal", 0)
    mem_avail = kv.get("MemAvailable")
    if mem_avail is None:
        mem_avail = kv.get("MemFree", 0) + kv.get("Buffers", 0) + kv.get("Cached", 0)
    mem_used = max(0, mem_total - mem_avail)

    swap_total = kv.get("SwapTotal", 0)
    swap_free = kv.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free)
    return mem_total, mem_used, swap_total, swap_used


def parse_net_dev(text: str, preferred_iface: str = "auto") -> Tuple[str, int, int]:
    """Return (interface_name, rx_bytes, tx_bytes)."""
    ifaces: Dict[str, Tuple[int, int]] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        iface = name.strip()
        if iface == "lo":
            continue
        cols = rest.split()
        if len(cols) < 10:
            continue
        try:
            rx = int(cols[0])
            tx = int(cols[8])
        except ValueError:
            continue
        ifaces[iface] = (rx, tx)

    if not ifaces:
        return "none", 0, 0

    if preferred_iface and preferred_iface != "auto" and preferred_iface in ifaces:
        rx, tx = ifaces[preferred_iface]
        return preferred_iface, rx, tx

    # Auto-pick the interface with the highest total traffic
    best_name, (best_rx, best_tx) = max(ifaces.items(), key=lambda item: item[1][0] + item[1][1])
    return best_name, best_rx, best_tx


def parse_df(text: str, requested_mounts: List[str]) -> List[DiskMetric]:
    """Parse output of `df -k -P`."""
    disks: List[DiskMetric] = []
    seen_mounts = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("Filesystem"):
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        try:
            total_b = int(parts[1]) * 1024
            used_b = int(parts[2]) * 1024
            avail_b = int(parts[3]) * 1024
        except ValueError:
            continue
        mount = " ".join(parts[5:])
        if mount in seen_mounts:
            continue
        seen_mounts.add(mount)
        disks.append(
            DiskMetric(
                mount=mount,
                total_bytes=total_b,
                used_bytes=used_b,
                avail_bytes=avail_b,
            )
        )
    if not disks and requested_mounts:
        return [DiskMetric(mount=requested_mounts[0], total_bytes=0, used_bytes=0, avail_bytes=0)]
    return disks


def parse_gpu(text: str) -> List[GpuMetric]:
    """Parse GPU / VRAM lines emitted by NVIDIA (nvidia-smi) or AMD (sysfs)."""
    gpus: List[GpuMetric] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("NV|"):
            parts = [p.strip() for p in line[3:].split(",")]
            if len(parts) < 3:
                continue
            try:
                used_mib = float(parts[1])
                total_mib = float(parts[2])
            except ValueError:
                continue
            util: Optional[float] = None
            if len(parts) >= 4 and parts[3]:
                try:
                    util = max(0.0, min(100.0, float(parts[3])))
                except ValueError:
                    util = None
            if total_mib > 0:
                gpus.append(
                    GpuMetric(
                        name=parts[0] or "NVIDIA GPU",
                        vram_used_bytes=int(used_mib * 1024 * 1024),
                        vram_total_bytes=int(total_mib * 1024 * 1024),
                        utilization_percent=util,
                        vendor="nvidia",
                    )
                )
        elif line.startswith("AMD|"):
            parts = [p.strip() for p in line[4:].split("|")]
            if len(parts) < 3:
                continue
            try:
                used_b = int(parts[1])
                total_b = int(parts[2])
            except ValueError:
                continue
            util = None
            if len(parts) >= 4 and parts[3]:
                try:
                    util = max(0.0, min(100.0, float(parts[3])))
                except ValueError:
                    util = None
            if total_b > 0:
                gpus.append(
                    GpuMetric(
                        name=f"AMD ({parts[0]})" if parts[0] else "AMD GPU",
                        vram_used_bytes=used_b,
                        vram_total_bytes=total_b,
                        utilization_percent=util,
                        vendor="amd",
                    )
                )
    return gpus


def parse_snapshot(
    raw: str,
    prev_state: Optional[Dict[str, object]] = None,
    requested_mounts: Optional[List[str]] = None,
    preferred_iface: str = "auto",
    timestamp: Optional[float] = None,
    transport: str = "openssh",
) -> Tuple[ServerMetrics, Dict[str, object]]:
    """Parse a raw SSH snapshot into ServerMetrics and return updated delta state."""
    now = timestamp if timestamp is not None else time.monotonic()
    sections = _split_sections(raw)
    mounts = requested_mounts or ["/"]

    hostname = sections.get("HOST", "").splitlines()[0].strip() if sections.get("HOST") else "linux"

    uptime_seconds = 0.0
    uptime_raw = sections.get("UPTIME", "").split()
    if uptime_raw:
        try:
            uptime_seconds = float(uptime_raw[0])
        except ValueError:
            pass

    load_avg = (0.0, 0.0, 0.0)
    load_raw = sections.get("LOAD", "").split()
    if len(load_raw) >= 3:
        try:
            load_avg = (float(load_raw[0]), float(load_raw[1]), float(load_raw[2]))
        except ValueError:
            pass

    cpu_times = parse_cpu_times(sections.get("CPU", ""))
    cpu_percent = 0.0
    prev_cpu = prev_state.get("cpu") if prev_state else None
    if cpu_times and isinstance(prev_cpu, tuple):
        dt_total = cpu_times[0] - prev_cpu[0]
        dt_idle = cpu_times[1] - prev_cpu[1]
        if dt_total > 0:
            cpu_percent = max(0.0, min(100.0, (1.0 - (dt_idle / dt_total)) * 100.0))

    mem_total, mem_used, swap_total, swap_used = parse_meminfo(sections.get("MEM", ""))
    gpus = parse_gpu(sections.get("GPU", ""))
    disks = parse_df(sections.get("DISK", ""), mounts)

    iface, rx_total, tx_total = parse_net_dev(sections.get("NET", ""), preferred_iface)
    rx_bps = 0.0
    tx_bps = 0.0
    if prev_state:
        prev_ts = prev_state.get("ts")
        prev_iface = prev_state.get("iface")
        prev_rx = prev_state.get("rx")
        prev_tx = prev_state.get("tx")
        if (
            isinstance(prev_ts, (int, float))
            and prev_iface == iface
            and isinstance(prev_rx, int)
            and isinstance(prev_tx, int)
        ):
            dt = now - prev_ts
            if dt > 0.05:
                if rx_total >= prev_rx:
                    rx_bps = (rx_total - prev_rx) / dt
                if tx_total >= prev_tx:
                    tx_bps = (tx_total - prev_tx) / dt

    metrics = ServerMetrics(
        timestamp=now,
        hostname=hostname,
        uptime_seconds=uptime_seconds,
        load_avg=load_avg,
        cpu_percent=cpu_percent,
        mem_total_bytes=mem_total,
        mem_used_bytes=mem_used,
        swap_total_bytes=swap_total,
        swap_used_bytes=swap_used,
        gpus=gpus,
        disks=disks,
        net_interface=iface,
        net_rx_bps=rx_bps,
        net_tx_bps=tx_bps,
        net_rx_total=rx_total,
        net_tx_total=tx_total,
        transport=transport,
    )
    new_state: Dict[str, object] = {
        "ts": now,
        "cpu": cpu_times,
        "iface": iface,
        "rx": rx_total,
        "tx": tx_total,
    }
    return metrics, new_state


def format_bytes(num_bytes: float) -> str:
    """Format byte count into compact French-friendly units (o, Ko, Mo, Go, To)."""
    val = float(max(0.0, num_bytes))
    units = ("o", "Ko", "Mo", "Go", "To")
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    if idx == 0:
        return f"{val:.0f} {units[idx]}"
    if val >= 100:
        return f"{val:.0f} {units[idx]}"
    return f"{val:.1f} {units[idx]}"


def format_rate(bps: float) -> str:
    return f"{format_bytes(bps)}/s"


def format_uptime(seconds: float) -> str:
    secs = int(max(0, seconds))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days > 0:
        return f"{days}j {hours}h {minutes:02d}m"
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


class CollectorError(RuntimeError):
    """Raised when metrics cannot be retrieved from the server."""


class SSHCollector:
    """Agentless SSH collector using paramiko (if installed) or Windows OpenSSH."""

    def __init__(self, config: WidgetConfig) -> None:
        self.config = config
        self._client = None
        self._prev_state: Optional[Dict[str, object]] = None
        self._last_transport = ""

    def update_config(self, config: WidgetConfig) -> None:
        changed_conn = (
            config.host != self.config.host
            or config.port != self.config.port
            or config.username != self.config.username
            or config.auth_mode != self.config.auth_mode
            or config.key_path != self.config.key_path
            or config.password != self.config.password
        )
        self.config = config
        if changed_conn:
            self.close()
            self._prev_state = None

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def _use_paramiko(self) -> bool:
        return is_paramiko_available()

    def _ensure_paramiko_client(self):
        if self._client is not None:
            transport = self._client.get_transport()
            if transport is not None and transport.is_active():
                return self._client
            self.close()

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        kwargs = {
            "hostname": self.config.host.strip(),
            "port": self.config.port,
            "username": self.config.username.strip(),
            "timeout": self.config.ssh_timeout,
            "banner_timeout": self.config.ssh_timeout,
            "auth_timeout": self.config.ssh_timeout,
            "allow_agent": True,
            "look_for_keys": self.config.auth_mode == "key",
        }
        if self.config.auth_mode == "password":
            if not self.config.password:
                raise CollectorError("Mot de passe SSH manquant (ouvrez les paramètres).")
            kwargs["password"] = self.config.password
            kwargs["allow_agent"] = False
            kwargs["look_for_keys"] = False
        elif self.config.key_path.strip():
            expanded = os.path.expanduser(self.config.key_path.strip())
            if not os.path.exists(expanded):
                raise CollectorError(f"Clé SSH introuvable : {expanded}")
            kwargs["key_filename"] = expanded

        try:
            client.connect(**kwargs)
        except Exception as exc:
            raise CollectorError(f"Connexion SSH échouée : {exc}") from exc

        self._client = client
        return client

    def _exec_paramiko(self, command: str) -> str:
        client = self._ensure_paramiko_client()
        try:
            _, stdout, stderr = client.exec_command(command, timeout=self.config.ssh_timeout)
            out = stdout.read().decode("utf-8", errors="replace")
            if not out.strip():
                err = stderr.read().decode("utf-8", errors="replace").strip()
                raise CollectorError(err or "Réponse vide du serveur.")
            self._last_transport = "paramiko"
            return out
        except CollectorError:
            raise
        except Exception as exc:
            self.close()
            raise CollectorError(f"Erreur SSH : {exc}") from exc

    def _exec_openssh(self, command: str) -> str:
        if self.config.auth_mode == "password":
            raise CollectorError(
                f"paramiko introuvable pour {sys.executable}. "
                f'Exécutez : "{sys.executable}" -m pip install paramiko (puis relancez le widget).'
            )
        ssh_bin = shutil.which("ssh")
        if not ssh_bin:
            raise CollectorError("OpenSSH (ssh.exe) introuvable et paramiko non installé.")

        cmd = [
            ssh_bin,
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={self.config.ssh_timeout}",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "LogLevel=ERROR",
            "-p", str(self.config.port),
        ]
        if self.config.key_path.strip():
            expanded = os.path.expanduser(self.config.key_path.strip())
            if not os.path.exists(expanded):
                raise CollectorError(f"Clé SSH introuvable : {expanded}")
            cmd.extend(["-i", expanded])
        cmd.append(f"{self.config.username.strip()}@{self.config.host.strip()}")
        cmd.append(command)

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.config.ssh_timeout + 4,
                creationflags=_CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise CollectorError("Délai SSH dépassé (serveur injoignable).") from exc
        except OSError as exc:
            raise CollectorError(f"Impossible de lancer ssh : {exc}") from exc

        if result.returncode != 0 and not result.stdout.strip():
            err = (result.stderr or "").strip() or f"Code sortie SSH {result.returncode}"
            raise CollectorError(err)

        self._last_transport = "openssh"
        return result.stdout

    def fetch(self) -> ServerMetrics:
        if not self.config.is_configured:
            raise CollectorError("Serveur non configuré (clic droit → Paramètres).")
        command = build_remote_command(self.config.disk_mounts)
        raw = self._exec_paramiko(command) if self._use_paramiko() else self._exec_openssh(command)
        metrics, new_state = parse_snapshot(
            raw,
            prev_state=self._prev_state,
            requested_mounts=self.config.disk_mounts,
            preferred_iface=self.config.network_interface,
            transport=self._last_transport,
        )
        self._prev_state = new_state
        return metrics


class DemoCollector:
    """Produces realistic simulated server metrics for previewing the widget."""

    def __init__(self, config: WidgetConfig) -> None:
        self.config = config
        self._start = time.monotonic()
        self._rx_total = 48 * 1024**3
        self._tx_total = 19 * 1024**3
        self._last_ts = self._start

    def update_config(self, config: WidgetConfig) -> None:
        self.config = config

    def close(self) -> None:
        pass

    def fetch(self) -> ServerMetrics:
        now = time.monotonic()
        elapsed = now - self._start
        dt = max(0.5, now - self._last_ts)
        self._last_ts = now

        cpu = 28 + 20 * math.sin(elapsed * 0.45) + random.uniform(-6, 10)
        cpu = max(3.0, min(97.0, cpu))

        mem_total = 16 * 1024**3
        mem_used = int(mem_total * max(0.35, min(0.88, 0.56 + 0.08 * math.sin(elapsed * 0.12) + random.uniform(-0.02, 0.02))))
        swap_total = 4 * 1024**3
        swap_used = int(swap_total * 0.14)

        rx_bps = max(5_000.0, (1.8 + 1.4 * abs(math.sin(elapsed * 0.5)) + random.uniform(0, 1.8)) * 1024**2)
        tx_bps = max(2_000.0, (0.6 + 0.5 * abs(math.cos(elapsed * 0.35)) + random.uniform(0, 0.7)) * 1024**2)
        self._rx_total += int(rx_bps * dt)
        self._tx_total += int(tx_bps * dt)

        disks = [
            DiskMetric(
                mount=m,
                total_bytes=500 * 1024**3 if idx == 0 else 2 * 1024**4,
                used_bytes=int((312 + idx * 400) * 1024**3),
                avail_bytes=int((188 + idx * 1600) * 1024**3),
            )
            for idx, m in enumerate(self.config.disk_mounts or ["/"])
        ]

        vram_total = 24 * 1024**3
        vram_used = int(vram_total * max(0.15, min(0.95, 0.48 + 0.14 * math.sin(elapsed * 0.25) + random.uniform(-0.03, 0.03))))
        gpu_util = max(5.0, min(99.0, 42 + 25 * math.sin(elapsed * 0.35) + random.uniform(-8, 8)))
        gpus = [
            GpuMetric(
                name="RTX 4090",
                vram_used_bytes=vram_used,
                vram_total_bytes=vram_total,
                utilization_percent=gpu_util,
                vendor="nvidia",
            )
        ]

        return ServerMetrics(
            timestamp=now,
            hostname="demo-linux",
            uptime_seconds=12 * 86400 + 5 * 3600 + elapsed,
            load_avg=(round(cpu / 32.0, 2), round(cpu / 38.0 + 0.2, 2), 0.74),
            cpu_percent=cpu,
            mem_total_bytes=mem_total,
            mem_used_bytes=mem_used,
            swap_total_bytes=swap_total,
            swap_used_bytes=swap_used,
            gpus=gpus,
            disks=disks,
            net_interface="eth0" if self.config.network_interface == "auto" else self.config.network_interface,
            net_rx_bps=rx_bps,
            net_tx_bps=tx_bps,
            net_rx_total=self._rx_total,
            net_tx_total=self._tx_total,
            transport="demo",
        )
