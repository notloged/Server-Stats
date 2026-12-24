"""Frameless translucent desktop widget displaying Linux server metrics."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections import deque
from typing import Deque, List, Optional, Tuple

from collector import (
    CollectorError,
    DemoCollector,
    SSHCollector,
    ServerMetrics,
    format_bytes,
    format_rate,
    format_uptime,
)
from config import WidgetConfig
from settings_dialog import SettingsDialog

# Palette (modern slate dark)
BG = "#0f172a"
BORDER = "#1e293b"
CARD = "#162032"
TRACK = "#263349"
TEXT = "#f1f5f9"
MUTED = "#94a3b8"
SUBTLE = "#64748b"

CYAN = "#38bdf8"
TEAL = "#2dd4bf"
VIOLET = "#a78bfa"
PINK = "#f472b6"
EMERALD = "#34d399"
ORANGE = "#fb923c"
AMBER = "#f59e0b"
CORAL = "#f87171"

HISTORY_LEN = 36
OPACITY_STEPS = (0.95, 0.85, 0.72, 0.58)
WIDGET_WIDTH = 292


def threshold_color(percent: float, default_color: str, warn: int, crit: int) -> str:
    if percent >= crit:
        return CORAL
    if percent >= warn:
        return AMBER
    return default_color


class ProgressBar(tk.Canvas):
    """Sleek flat progress bar drawn on a Tk Canvas."""

    def __init__(self, parent: tk.Misc, width: int = 246, height: int = 6, bg: str = CARD) -> None:
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self._bar_w = width
        self._bar_h = height
        self._track_id = self.create_rectangle(0, 0, width, height, fill=TRACK, width=0)
        self._fill_id = self.create_rectangle(0, 0, 0, height, fill=CYAN, width=0)

    def set_value(self, percent: float, color: str) -> None:
        pct = max(0.0, min(100.0, percent))
        fill_w = int(round((pct / 100.0) * self._bar_w))
        self.coords(self._fill_id, 0, 0, fill_w, self._bar_h)
        self.itemconfigure(self._fill_id, fill=color)


class Sparkline(tk.Canvas):
    """Lightweight single- or dual-series sparkline canvas."""

    def __init__(self, parent: tk.Misc, width: int = 246, height: int = 30, bg: str = CARD) -> None:
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self._cw = width
        self._ch = height

    def draw_series(
        self,
        series: List[Tuple[List[float], str]],
        max_val: Optional[float] = None,
    ) -> None:
        self.delete("all")
        # Baseline subtle grid
        self.create_line(0, self._ch - 1, self._cw, self._ch - 1, fill=TRACK, width=1)
        self.create_line(0, self._ch // 2, self._cw, self._ch // 2, fill="#1d2a3f", width=1, dash=(2, 4))

        all_vals = [v for vals, _ in series for v in vals]
        if not all_vals:
            return
        top = max_val if max_val is not None else max(max(all_vals) * 1.15, 1.0)
        if top <= 0:
            top = 1.0

        pad_top = 3
        usable_h = max(4, self._ch - pad_top - 2)

        for vals, color in series:
            if len(vals) < 2:
                continue
            step = self._cw / max(1, HISTORY_LEN - 1)
            start_x = self._cw - (len(vals) - 1) * step
            pts: List[float] = []
            for idx, v in enumerate(vals):
                x = start_x + idx * step
                clamped = max(0.0, min(top, v))
                y = pad_top + usable_h * (1.0 - clamped / top)
                pts.extend([x, y])
            self.create_line(*pts, fill=color, width=1.6, smooth=False)


class ServerWidgetApp:
    """Main desktop widget window and polling coordinator."""

    def __init__(self, root: tk.Tk, config: WidgetConfig) -> None:
        self.root = root
        self.config = config

        self._queue: "queue.Queue[Tuple[str, object]]" = queue.Queue()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._collector_lock = threading.Lock()
        self._collector = self._create_collector(config)

        self._drag_offset = (0, 0)
        self._cpu_hist: Deque[float] = deque(maxlen=HISTORY_LEN)
        self._rx_hist: Deque[float] = deque(maxlen=HISTORY_LEN)
        self._tx_hist: Deque[float] = deque(maxlen=HISTORY_LEN)
        self._gpu_rows: List[Tuple[tk.Frame, tk.Label, tk.Frame, tk.Label, ProgressBar, tk.Label, ProgressBar]] = []
        self._disk_rows: List[Tuple[tk.Frame, tk.Label, tk.Label, ProgressBar]] = []
        self._menu: Optional[tk.Menu] = None
        self._settings_open = False

        self._configure_window()
        self._build_ui()
        self._build_context_menu()
        self._bind_drag(self.card)
        self._bind_drag(self.header)
        self._bind_drag(self.lbl_title)
        self._bind_drag(self.lbl_subtitle)
        self._bind_drag(self.status_dot)

        self._apply_window_placement()
        self._start_worker()
        self.root.after(120, self._drain_queue)

    def _create_collector(self, cfg: WidgetConfig):
        return DemoCollector(cfg) if cfg.demo_mode else SSHCollector(cfg)

    def _configure_window(self) -> None:
        self.root.title("Server Stats Widget")
        self.root.overrideredirect(True)
        self.root.configure(bg=BORDER)
        self.root.attributes("-alpha", self.config.opacity)
        self.root.attributes("-topmost", self.config.always_on_top)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

    def _apply_window_placement(self) -> None:
        self.root.update_idletasks()
        w = WIDGET_WIDTH
        h = self.root.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        if self.config.window_x is not None and self.config.window_y is not None:
            x = max(0, min(sw - w, self.config.window_x))
            y = max(0, min(sh - 60, self.config.window_y))
        else:
            x = sw - w - 24
            y = 24
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _resize_to_content(self) -> None:
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        self.root.geometry(f"{WIDGET_WIDTH}x{h}+{self.root.winfo_x()}+{self.root.winfo_y()}")

    def _build_ui(self) -> None:
        # Outer 1px border container
        self.card = tk.Frame(self.root, bg=BG, padx=11, pady=10)
        self.card.pack(fill="both", expand=True, padx=1, pady=1)

        # Header
        self.header = tk.Frame(self.card, bg=BG)
        self.header.pack(fill="x", pady=(0, 8))

        left = tk.Frame(self.header, bg=BG)
        left.pack(side="left", fill="x", expand=True)

        title_row = tk.Frame(left, bg=BG)
        title_row.pack(fill="x")

        self.status_dot = tk.Canvas(title_row, width=10, height=10, bg=BG, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 6))
        self._dot_id = self.status_dot.create_oval(1, 1, 9, 9, fill=AMBER, width=0)

        self.lbl_title = tk.Label(
            title_row,
            text=self.config.label,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        self.lbl_title.pack(side="left", fill="x", expand=True)

        self.lbl_subtitle = tk.Label(
            left,
            text="Connexion..." if not self.config.demo_mode else "Mode démo",
            bg=BG,
            fg=SUBTLE,
            font=("Segoe UI", 7),
            anchor="w",
        )
        self.lbl_subtitle.pack(fill="x", padx=(16, 0))

        # Action icons
        actions = tk.Frame(self.header, bg=BG)
        actions.pack(side="right", anchor="n")

        self.btn_pin = self._icon_btn(actions, "📌", self.toggle_topmost, active=self.config.always_on_top)
        self.btn_pin.pack(side="left", padx=1)
        self._icon_btn(actions, "◐", self.cycle_opacity).pack(side="left", padx=1)
        self._icon_btn(actions, "↻", self.refresh_now).pack(side="left", padx=1)
        self._icon_btn(actions, "⚙", self.open_settings).pack(side="left", padx=1)
        self._icon_btn(actions, "✕", self.quit, hover_fg=CORAL).pack(side="left", padx=(2, 0))

        # Metrics container
        self.metrics_frame = tk.Frame(self.card, bg=BG)
        self.metrics_frame.pack(fill="x")

        # --- CPU Section ---
        self.cpu_card = self._make_section()
        top_cpu = tk.Frame(self.cpu_card, bg=CARD)
        top_cpu.pack(fill="x")
        tk.Label(top_cpu, text="CPU", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.lbl_cpu_val = tk.Label(top_cpu, text="-- %", bg=CARD, fg=CYAN, font=("Segoe UI", 9, "bold"))
        self.lbl_cpu_val.pack(side="right")

        self.bar_cpu = ProgressBar(self.cpu_card)
        self.bar_cpu.pack(fill="x", pady=(4, 2))
        self.lbl_cpu_sub = tk.Label(self.cpu_card, text="Charge : --", bg=CARD, fg=SUBTLE, font=("Segoe UI", 7), anchor="w")
        self.lbl_cpu_sub.pack(fill="x")
        self.spark_cpu = Sparkline(self.cpu_card, height=28)
        if self.config.show_sparklines and not self.config.compact_mode:
            self.spark_cpu.pack(fill="x", pady=(4, 0))

        # --- Memory Section ---
        self.mem_card = self._make_section()
        top_mem = tk.Frame(self.mem_card, bg=CARD)
        top_mem.pack(fill="x")
        tk.Label(top_mem, text="MÉMOIRE", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.lbl_mem_val = tk.Label(top_mem, text="-- %", bg=CARD, fg=VIOLET, font=("Segoe UI", 9, "bold"))
        self.lbl_mem_val.pack(side="right")

        self.bar_mem = ProgressBar(self.mem_card)
        self.bar_mem.pack(fill="x", pady=(4, 2))
        self.lbl_mem_sub = tk.Label(self.mem_card, text="-- / --", bg=CARD, fg=SUBTLE, font=("Segoe UI", 7), anchor="w")
        self.lbl_mem_sub.pack(fill="x")

        # --- VRAM / GPU Section (auto-shown when a GPU is detected) ---
        self.vram_card = tk.Frame(self.metrics_frame, bg=CARD, padx=9, pady=7)
        self._bind_drag(self.vram_card)
        top_vram = tk.Frame(self.vram_card, bg=CARD)
        top_vram.pack(fill="x", pady=(0, 3))
        tk.Label(top_vram, text="GPU / VRAM", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.lbl_gpu_tag = tk.Label(top_vram, text="", bg=CARD, fg=SUBTLE, font=("Segoe UI", 7))
        self.lbl_gpu_tag.pack(side="right")
        self.gpu_container = tk.Frame(self.vram_card, bg=CARD)
        self.gpu_container.pack(fill="x")
        self._vram_visible = False

        # --- Disk Section ---
        self.disk_card = self._make_section()
        top_disk = tk.Frame(self.disk_card, bg=CARD)
        top_disk.pack(fill="x", pady=(0, 3))
        tk.Label(top_disk, text="DISQUE DUR", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.disk_container = tk.Frame(self.disk_card, bg=CARD)
        self.disk_container.pack(fill="x")
        self._ensure_disk_rows(len(self.config.disk_mounts))

        # --- Network Section ---
        self.net_card = self._make_section(last=True)
        top_net = tk.Frame(self.net_card, bg=CARD)
        top_net.pack(fill="x")
        tk.Label(top_net, text="RÉSEAU", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.lbl_net_iface = tk.Label(top_net, text="—", bg=CARD, fg=SUBTLE, font=("Segoe UI", 7))
        self.lbl_net_iface.pack(side="right")

        rates = tk.Frame(self.net_card, bg=CARD)
        rates.pack(fill="x", pady=(3, 0))
        self.lbl_rx = tk.Label(rates, text="↓ --", bg=CARD, fg=CYAN, font=("Segoe UI", 9, "bold"), anchor="w")
        self.lbl_rx.pack(side="left", fill="x", expand=True)
        self.lbl_tx = tk.Label(rates, text="↑ --", bg=CARD, fg=ORANGE, font=("Segoe UI", 9, "bold"), anchor="e")
        self.lbl_tx.pack(side="right", fill="x", expand=True)

        self.spark_net = Sparkline(self.net_card, height=28)
        if self.config.show_sparklines and not self.config.compact_mode:
            self.spark_net.pack(fill="x", pady=(4, 0))

        # Error banner (hidden when healthy)
        self.error_lbl = tk.Label(
            self.card,
            text="",
            bg="#2b141a",
            fg=CORAL,
            font=("Segoe UI", 7),
            wraplength=WIDGET_WIDTH - 34,
            justify="left",
            padx=6,
            pady=4,
        )

    def _make_section(self, last: bool = False) -> tk.Frame:
        frame = tk.Frame(self.metrics_frame, bg=CARD, padx=9, pady=7)
        frame.pack(fill="x", pady=(0, 0 if last else 6))
        self._bind_drag(frame)
        return frame

    def _ensure_gpu_rows(self, count: int) -> None:
        while len(self._gpu_rows) > count:
            row_frame, *_ = self._gpu_rows.pop()
            row_frame.destroy()
        while len(self._gpu_rows) < count:
            idx = len(self._gpu_rows)
            row_frame = tk.Frame(self.gpu_container, bg=CARD)
            row_frame.pack(fill="x", pady=(0 if idx == 0 else 6, 0))

            lbl_name = tk.Label(row_frame, text="GPU", bg=CARD, fg=TEXT, font=("Segoe UI", 8, "bold"), anchor="w")
            lbl_name.pack(fill="x", pady=(0, 2))

            # GPU utilization bar
            util_wrap = tk.Frame(row_frame, bg=CARD)
            util_wrap.pack(fill="x", pady=(0, 4))
            util_info = tk.Frame(util_wrap, bg=CARD)
            util_info.pack(fill="x")
            tk.Label(util_info, text="GPU", bg=CARD, fg=MUTED, font=("Segoe UI", 7), anchor="w").pack(side="left")
            lbl_util = tk.Label(util_info, text="-- %", bg=CARD, fg=TEAL, font=("Segoe UI", 8, "bold"), anchor="e")
            lbl_util.pack(side="right")
            bar_util = ProgressBar(util_wrap, height=5)
            bar_util.pack(fill="x", pady=(2, 0))

            # VRAM usage bar
            vram_info = tk.Frame(row_frame, bg=CARD)
            vram_info.pack(fill="x")
            tk.Label(vram_info, text="VRAM", bg=CARD, fg=MUTED, font=("Segoe UI", 7), anchor="w").pack(side="left")
            lbl_vram = tk.Label(vram_info, text="--", bg=CARD, fg=PINK, font=("Segoe UI", 8, "bold"), anchor="e")
            lbl_vram.pack(side="right")
            bar_vram = ProgressBar(row_frame, height=5)
            bar_vram.pack(fill="x", pady=(2, 0))

            self._gpu_rows.append((row_frame, lbl_name, util_wrap, lbl_util, bar_util, lbl_vram, bar_vram))

    def _ensure_disk_rows(self, count: int) -> None:
        while len(self._disk_rows) > count:
            row_frame, *_ = self._disk_rows.pop()
            row_frame.destroy()
        while len(self._disk_rows) < count:
            idx = len(self._disk_rows)
            row_frame = tk.Frame(self.disk_container, bg=CARD)
            row_frame.pack(fill="x", pady=(0 if idx == 0 else 5, 0))

            info = tk.Frame(row_frame, bg=CARD)
            info.pack(fill="x")
            lbl_mount = tk.Label(info, text="/", bg=CARD, fg=TEXT, font=("Segoe UI", 8), anchor="w")
            lbl_mount.pack(side="left")
            lbl_val = tk.Label(info, text="--", bg=CARD, fg=EMERALD, font=("Segoe UI", 8, "bold"), anchor="e")
            lbl_val.pack(side="right")

            bar = ProgressBar(row_frame, height=5)
            bar.pack(fill="x", pady=(2, 0))
            self._disk_rows.append((row_frame, lbl_mount, lbl_val, bar))

    def _icon_btn(
        self,
        parent: tk.Misc,
        text: str,
        command,
        active: bool = False,
        hover_fg: str = TEXT,
    ) -> tk.Label:
        fg_default = CYAN if active else SUBTLE
        lbl = tk.Label(
            parent,
            text=text,
            bg=BG,
            fg=fg_default,
            font=("Segoe UI Symbol", 9),
            padx=3,
            pady=1,
            cursor="hand2",
        )
        lbl.bind("<Button-1>", lambda _e: command())
        lbl.bind("<Enter>", lambda _e: lbl.configure(fg=hover_fg))
        lbl.bind("<Leave>", lambda _e: lbl.configure(fg=CYAN if (lbl is getattr(self, "btn_pin", None) and self.config.always_on_top) else SUBTLE))
        return lbl

    def _build_context_menu(self) -> None:
        menu = tk.Menu(self.root, tearoff=0, bg=CARD, fg=TEXT, activebackground=BORDER, activeforeground=TEXT)
        menu.add_command(label="↻  Rafraîchir maintenant", command=self.refresh_now)
        menu.add_command(label="⚙  Paramètres...", command=self.open_settings)
        menu.add_separator()
        menu.add_command(label="📌  Toujours au premier plan", command=self.toggle_topmost)
        menu.add_command(label="◐  Changer l'opacité", command=self.cycle_opacity)
        menu.add_command(label="📈  Afficher/masquer graphiques", command=self.toggle_sparklines)
        menu.add_command(label="⊟  Mode compact", command=self.toggle_compact)
        menu.add_command(label="⌖  Réinitialiser la position", command=self.reset_position)
        menu.add_separator()
        menu.add_command(label="✕  Quitter", command=self.quit)
        self._menu = menu

    def _show_menu(self, event: tk.Event) -> None:
        if self._menu is not None:
            try:
                self._menu.tk_popup(event.x_root, event.y_root)
            finally:
                self._menu.grab_release()

    def _bind_drag(self, widget: tk.Misc) -> None:
        widget.bind("<ButtonPress-1>", self._on_drag_start)
        widget.bind("<B1-Motion>", self._on_drag_motion)
        widget.bind("<ButtonRelease-1>", self._on_drag_end)
        widget.bind("<Button-3>", self._show_menu)

    def _on_drag_start(self, event: tk.Event) -> None:
        self._drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag_motion(self, event: tk.Event) -> None:
        x = event.x_root - self._drag_offset[0]
        y = event.y_root - self._drag_offset[1]
        self.root.geometry(f"+{x}+{y}")

    def _on_drag_end(self, _event: tk.Event) -> None:
        self.config.window_x = self.root.winfo_x()
        self.config.window_y = self.root.winfo_y()
        self.config.save()

    # --- Actions ---
    def toggle_topmost(self) -> None:
        self.config.always_on_top = not self.config.always_on_top
        self.root.attributes("-topmost", self.config.always_on_top)
        self.btn_pin.configure(fg=CYAN if self.config.always_on_top else SUBTLE)
        self.config.save()

    def cycle_opacity(self) -> None:
        current = self.config.opacity
        next_op = OPACITY_STEPS[0]
        for idx, step in enumerate(OPACITY_STEPS):
            if abs(current - step) < 0.04:
                next_op = OPACITY_STEPS[(idx + 1) % len(OPACITY_STEPS)]
                break
        self.config.opacity = next_op
        self.root.attributes("-alpha", next_op)
        self.config.save()

    def toggle_sparklines(self) -> None:
        self.config.show_sparklines = not self.config.show_sparklines
        self._update_sparkline_visibility()
        self.config.save()

    def toggle_compact(self) -> None:
        self.config.compact_mode = not self.config.compact_mode
        self._update_sparkline_visibility()
        self.config.save()

    def _update_sparkline_visibility(self) -> None:
        show = self.config.show_sparklines and not self.config.compact_mode
        if show:
            self.spark_cpu.pack(fill="x", pady=(4, 0))
            self.spark_net.pack(fill="x", pady=(4, 0))
        else:
            self.spark_cpu.pack_forget()
            self.spark_net.pack_forget()
        self._resize_to_content()

    def reset_position(self) -> None:
        sw = self.root.winfo_screenwidth()
        x = sw - WIDGET_WIDTH - 24
        y = 24
        self.root.geometry(f"+{x}+{y}")
        self.config.window_x = x
        self.config.window_y = y
        self.config.save()

    def refresh_now(self) -> None:
        self._wake_event.set()

    def open_settings(self) -> None:
        if self._settings_open:
            return
        self._settings_open = True

        def on_saved(new_cfg: WidgetConfig) -> None:
            self.config = new_cfg
            self.lbl_title.configure(text=new_cfg.label)
            self.root.attributes("-alpha", new_cfg.opacity)
            self.root.attributes("-topmost", new_cfg.always_on_top)
            self.btn_pin.configure(fg=CYAN if new_cfg.always_on_top else SUBTLE)
            self._cpu_hist.clear()
            self._rx_hist.clear()
            self._tx_hist.clear()
            with self._collector_lock:
                self._collector.close()
                self._collector = self._create_collector(new_cfg)
            self._update_sparkline_visibility()
            self._set_status(AMBER, "Reconnexion..." if not new_cfg.demo_mode else "Mode démo")
            self._wake_event.set()

        dlg = SettingsDialog(self.root, self.config, on_saved)
        dlg.bind("<Destroy>", lambda _e: setattr(self, "_settings_open", False))

    def quit(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        with self._collector_lock:
            self._collector.close()
        self.root.destroy()

    # --- Background polling ---
    def _start_worker(self) -> None:
        self._worker_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._worker_thread.start()

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.clear()
            try:
                with self._collector_lock:
                    metrics = self._collector.fetch()
                self._queue.put(("ok", metrics))
            except CollectorError as exc:
                self._queue.put(("err", str(exc)))
            except Exception as exc:
                self._queue.put(("err", f"Erreur inattendue : {exc}"))

            interval = self.config.refresh_interval if self.config.is_configured or self.config.demo_mode else 5.0
            self._wake_event.wait(timeout=interval)

    def _drain_queue(self) -> None:
        latest: Optional[Tuple[str, object]] = None
        while True:
            try:
                latest = self._queue.get_nowait()
            except queue.Empty:
                break

        if latest is not None:
            kind, payload = latest
            if kind == "ok" and isinstance(payload, ServerMetrics):
                self._render_metrics(payload)
            elif kind == "err" and isinstance(payload, str):
                self._render_error(payload)

        if not self._stop_event.is_set():
            self.root.after(150, self._drain_queue)

    def _set_status(self, color: str, subtitle: str) -> None:
        self.status_dot.itemconfigure(self._dot_id, fill=color)
        self.lbl_subtitle.configure(text=subtitle)

    def _render_error(self, message: str) -> None:
        self._set_status(CORAL, "Hors ligne")
        self.error_lbl.configure(text=message)
        if not self.error_lbl.winfo_ismapped():
            self.error_lbl.pack(fill="x", pady=(6, 0))
            self._resize_to_content()

    def _render_metrics(self, m: ServerMetrics) -> None:
        if self.error_lbl.winfo_ismapped():
            self.error_lbl.pack_forget()
            self._resize_to_content()

        tag = "démo" if m.transport == "demo" else m.hostname
        self._set_status(EMERALD, f"{tag} • actif {format_uptime(m.uptime_seconds)}")

        # CPU
        cpu_c = threshold_color(m.cpu_percent, CYAN, self.config.warn_threshold, self.config.crit_threshold)
        self.lbl_cpu_val.configure(text=f"{m.cpu_percent:4.1f} %", fg=cpu_c)
        self.bar_cpu.set_value(m.cpu_percent, cpu_c)
        self.lbl_cpu_sub.configure(text=f"Charge : {m.load_avg[0]:.2f}  {m.load_avg[1]:.2f}  {m.load_avg[2]:.2f}")
        self._cpu_hist.append(m.cpu_percent)
        if self.config.show_sparklines and not self.config.compact_mode:
            self.spark_cpu.draw_series([(list(self._cpu_hist), cpu_c)], max_val=100.0)

        # Memory
        mem_c = threshold_color(m.mem_percent, VIOLET, self.config.warn_threshold, self.config.crit_threshold)
        self.lbl_mem_val.configure(text=f"{m.mem_percent:4.1f} %", fg=mem_c)
        self.bar_mem.set_value(m.mem_percent, mem_c)
        swap_txt = f"  •  Swap {m.swap_percent:.0f}%" if m.swap_total_bytes > 0 else ""
        self.lbl_mem_sub.configure(
            text=f"{format_bytes(m.mem_used_bytes)} / {format_bytes(m.mem_total_bytes)}{swap_txt}"
        )

        # VRAM / GPU
        resized = False
        if m.gpus:
            if not self._vram_visible:
                self.vram_card.pack(fill="x", pady=(0, 6), before=self.disk_card)
                self._vram_visible = True
                resized = True
            prev_gpu_count = len(self._gpu_rows)
            self._ensure_gpu_rows(len(m.gpus))
            if prev_gpu_count != len(m.gpus):
                resized = True
            if len(m.gpus) == 1:
                self.lbl_gpu_tag.configure(text=m.gpus[0].vendor.upper())
            else:
                self.lbl_gpu_tag.configure(text=f"{len(m.gpus)} GPU")
            for (_row, lbl_name, util_wrap, lbl_util, bar_util, lbl_vram, bar_vram), g in zip(self._gpu_rows, m.gpus):
                short_name = g.name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
                lbl_name.configure(text=short_name)

                if g.utilization_percent is not None:
                    if not util_wrap.winfo_ismapped():
                        util_wrap.pack(fill="x", pady=(0, 4), after=lbl_name)
                        resized = True
                    uc = threshold_color(g.utilization_percent, TEAL, self.config.warn_threshold, self.config.crit_threshold)
                    lbl_util.configure(text=f"{g.utilization_percent:4.1f} %", fg=uc)
                    bar_util.set_value(g.utilization_percent, uc)
                elif util_wrap.winfo_ismapped():
                    util_wrap.pack_forget()
                    resized = True

                gc = threshold_color(g.vram_percent, PINK, self.config.warn_threshold, self.config.crit_threshold)
                lbl_vram.configure(
                    text=f"{g.vram_percent:.0f}%  ({format_bytes(g.vram_used_bytes)} / {format_bytes(g.vram_total_bytes)})",
                    fg=gc,
                )
                bar_vram.set_value(g.vram_percent, gc)
        elif self._vram_visible:
            self.vram_card.pack_forget()
            self._vram_visible = False
            resized = True

        # Disks
        prev_count = len(self._disk_rows)
        self._ensure_disk_rows(len(m.disks))
        for (row_frame, lbl_mount, lbl_val, bar), d in zip(self._disk_rows, m.disks):
            dc = threshold_color(d.percent, EMERALD, self.config.warn_threshold, self.config.crit_threshold)
            lbl_mount.configure(text=d.mount)
            lbl_val.configure(
                text=f"{d.percent:.0f}%  ({format_bytes(d.used_bytes)} / {format_bytes(d.total_bytes)})",
                fg=dc,
            )
            bar.set_value(d.percent, dc)
        if prev_count != len(m.disks) or resized:
            self._resize_to_content()

        # Network
        self.lbl_net_iface.configure(text=m.net_interface)
        self.lbl_rx.configure(text=f"↓ {format_rate(m.net_rx_bps)}")
        self.lbl_tx.configure(text=f"↑ {format_rate(m.net_tx_bps)}")
        self._rx_hist.append(m.net_rx_bps)
        self._tx_hist.append(m.net_tx_bps)
        if self.config.show_sparklines and not self.config.compact_mode:
            self.spark_net.draw_series(
                [(list(self._rx_hist), CYAN), (list(self._tx_hist), ORANGE)]
            )
