"""Quick unit tests for collector parsing and config persistence."""

from __future__ import annotations

import tempfile
from pathlib import Path

from collector import DemoCollector, format_bytes, format_uptime, parse_snapshot
from config import WidgetConfig

SAMPLE_1 = """===HOST===
homelab-01
===UPTIME===
123456.78 234567.89
===LOAD===
0.42 0.55 0.61 1/312 9876
===CPU===
cpu  1000 100 500 8000 400 0 0 0 0 0
===MEM===
MemTotal:       16384000 kB
MemFree:         2048000 kB
MemAvailable:    8192000 kB
Buffers:          512000 kB
Cached:          4096000 kB
SwapTotal:       2097152 kB
SwapFree:        1572864 kB
===NET===
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 99999999 100 0 0 0 0 0 0 99999999 100 0 0 0 0 0 0
  eth0: 10000000 100 0 0 0 0 0 0  5000000 80 0 0 0 0 0 0
===DISK===
Filesystem     1024-blocks      Used Available Capacity Mounted on
/dev/sda1        104857600  52428800  52428800      50% /
/dev/sdb1        209715200 157286400  52428800      75% /mnt/data
===GPU===
NV|NVIDIA GeForce RTX 3090, 6144, 24576, 37
AMD|card1|2147483648|8589934592|55
"""

SAMPLE_2 = SAMPLE_1.replace(
    "cpu  1000 100 500 8000 400 0 0 0 0 0",
    "cpu  1400 100 600 8450 450 0 0 0 0 0",
).replace(
    "eth0: 10000000 100 0 0 0 0 0 0  5000000 80 0 0 0 0 0 0",
    "eth0: 14000000 120 0 0 0 0 0 0  6000000 90 0 0 0 0 0 0",
)


def main() -> None:
    m1, state1 = parse_snapshot(SAMPLE_1, timestamp=100.0, requested_mounts=["/", "/mnt/data"])
    assert m1.hostname == "homelab-01"
    assert abs(m1.mem_percent - 50.0) < 0.01
    assert abs(m1.swap_percent - 25.0) < 0.01
    assert len(m1.disks) == 2
    assert m1.disks[0].mount == "/" and abs(m1.disks[0].percent - 50.0) < 0.01
    assert m1.disks[1].mount == "/mnt/data" and abs(m1.disks[1].percent - 75.0) < 0.01
    assert m1.net_interface == "eth0"
    assert len(m1.gpus) == 2
    assert m1.gpus[0].vendor == "nvidia" and abs(m1.gpus[0].vram_percent - 25.0) < 0.01
    assert m1.gpus[0].utilization_percent == 37.0
    assert m1.gpus[1].vendor == "amd" and abs(m1.gpus[1].vram_percent - 25.0) < 0.01
    assert m1.gpus[1].utilization_percent == 55.0

    m2, _ = parse_snapshot(SAMPLE_2, prev_state=state1, timestamp=102.0, requested_mounts=["/", "/mnt/data"])
    # delta total = (400+0+100+450+50) = 1000, delta idle = (450+50) = 500 -> 50% CPU
    assert abs(m2.cpu_percent - 50.0) < 0.01, f"Expected 50% CPU, got {m2.cpu_percent}"
    # delta rx = 4_000_000 / 2s = 2_000_000 B/s, tx = 1_000_000 / 2s = 500_000 B/s
    assert abs(m2.net_rx_bps - 2_000_000) < 1.0
    assert abs(m2.net_tx_bps - 500_000) < 1.0

    # Format helpers
    assert format_bytes(1024**3) == "1.0 Go"
    assert format_uptime(90061) == "1j 1h 01m"

    # Config save/load without persisting password unless requested
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "config.json"
        cfg = WidgetConfig(host="192.168.1.10", username="admin", password="secret", save_password=False)
        cfg.save(p)
        loaded = WidgetConfig.load(p)
        assert loaded.host == "192.168.1.10"
        assert loaded.password == ""

    # Demo collector smoke test
    demo = DemoCollector(WidgetConfig(disk_mounts=["/", "/data"]))
    dm = demo.fetch()
    assert 0 <= dm.cpu_percent <= 100
    assert len(dm.disks) == 2

    print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()
