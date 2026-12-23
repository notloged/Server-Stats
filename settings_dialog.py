"""Dark-themed settings modal dialog for the Server Desktop Widget."""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Callable, List

from collector import CollectorError, SSHCollector, is_paramiko_available
from config import WidgetConfig

BG = "#0f172a"
SURFACE = "#1e293b"
BORDER = "#334155"
TEXT = "#f1f5f9"
MUTED = "#94a3b8"
ACCENT = "#38bdf8"
OK = "#34d399"
ERR = "#f87171"


class SettingsDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        config: WidgetConfig,
        on_save: Callable[[WidgetConfig], None],
    ) -> None:
        super().__init__(parent)
        self.title("Paramètres — Server Widget")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.attributes("-topmost", True)

        self._original = config
        self._on_save = on_save

        self.var_label = tk.StringVar(value=config.label)
        self.var_host = tk.StringVar(value=config.host)
        self.var_port = tk.StringVar(value=str(config.port))
        self.var_user = tk.StringVar(value=config.username)
        self.var_auth = tk.StringVar(value=config.auth_mode)
        self.var_key = tk.StringVar(value=config.key_path)
        self.var_password = tk.StringVar(value=config.password)
        self.var_save_pw = tk.BooleanVar(value=config.save_password)
        self.var_interval = tk.StringVar(value=str(config.refresh_interval))
        self.var_mounts = tk.StringVar(value=", ".join(config.disk_mounts))
        self.var_iface = tk.StringVar(value=config.network_interface)
        self.var_opacity = tk.DoubleVar(value=config.opacity)
        self.var_topmost = tk.BooleanVar(value=config.always_on_top)
        self.var_sparklines = tk.BooleanVar(value=config.show_sparklines)
        self.var_demo = tk.BooleanVar(value=config.demo_mode)

        self._build_ui()
        self._toggle_auth_fields()
        self._center_near_parent(parent)

    def _center_near_parent(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        pw = self.winfo_reqwidth()
        ph = self.winfo_reqheight()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        px = parent.winfo_x() + (parent.winfo_width() // 2) - (pw // 2)
        py = parent.winfo_y() + 40
        x = max(20, min(sw - pw - 20, px))
        y = max(20, min(sh - ph - 40, py))
        self.geometry(f"{pw}x{ph}+{x}+{y}")

    def _section_label(self, parent: tk.Misc, text: str, row: int) -> None:
        lbl = tk.Label(
            parent,
            text=text,
            bg=BG,
            fg=ACCENT,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        lbl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 4))

    def _entry(self, parent: tk.Misc, var: tk.StringVar, show: str = "", width: int = 28) -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=var,
            show=show,
            width=width,
            bg=SURFACE,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=("Segoe UI", 9),
        )

    def _build_ui(self) -> None:
        body = tk.Frame(self, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)

        row = 0
        self._section_label(body, "CONNEXION SSH", row)
        row += 1

        self._add_row(body, row, "Nom affiché", self._entry(body, self.var_label))
        row += 1
        self._add_row(body, row, "Hôte / IP", self._entry(body, self.var_host))
        row += 1
        self._add_row(body, row, "Port SSH", self._entry(body, self.var_port, width=10))
        row += 1
        self._add_row(body, row, "Utilisateur", self._entry(body, self.var_user))
        row += 1

        tk.Label(body, text="Authentification", bg=BG, fg=MUTED, font=("Segoe UI", 9)).grid(
            row=row, column=0, sticky="w", pady=3, padx=(0, 12)
        )
        auth_frame = tk.Frame(body, bg=BG)
        auth_frame.grid(row=row, column=1, sticky="w", pady=3)
        for val, label in (("key", "Clé SSH"), ("password", "Mot de passe")):
            tk.Radiobutton(
                auth_frame,
                text=label,
                value=val,
                variable=self.var_auth,
                command=self._toggle_auth_fields,
                bg=BG,
                fg=TEXT,
                selectcolor=SURFACE,
                activebackground=BG,
                activeforeground=TEXT,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=(0, 12))
        row += 1

        self.lbl_key = tk.Label(body, text="Chemin clé SSH", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.lbl_key.grid(row=row, column=0, sticky="w", pady=3, padx=(0, 12))
        self.key_frame = tk.Frame(body, bg=BG)
        self.key_frame.grid(row=row, column=1, sticky="ew", pady=3)
        self.ent_key = self._entry(self.key_frame, self.var_key, width=22)
        self.ent_key.pack(side="left", fill="x", expand=True)
        tk.Button(
            self.key_frame,
            text="...",
            command=self._browse_key,
            bg=SURFACE,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            width=3,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="left", padx=(4, 0))
        row += 1

        self.lbl_pw = tk.Label(body, text="Mot de passe", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.lbl_pw.grid(row=row, column=0, sticky="w", pady=3, padx=(0, 12))
        self.ent_pw = self._entry(body, self.var_password, show="•")
        self.ent_pw.grid(row=row, column=1, sticky="ew", pady=3)
        row += 1

        self.chk_save_pw = tk.Checkbutton(
            body,
            text="Mémoriser le mot de passe dans config.json",
            variable=self.var_save_pw,
            bg=BG,
            fg=MUTED,
            selectcolor=SURFACE,
            activebackground=BG,
            activeforeground=TEXT,
            font=("Segoe UI", 8),
        )
        self.chk_save_pw.grid(row=row, column=1, sticky="w", pady=(0, 2))
        row += 1

        transport_info = (
            f"Transport : paramiko installé ({sys.executable})"
            if is_paramiko_available()
            else f"Transport : OpenSSH uniquement — paramiko absent de {sys.executable}"
        )
        tk.Label(body, text=transport_info, bg=BG, fg=MUTED, font=("Segoe UI", 8, "italic")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(2, 4)
        )
        row += 1

        self._section_label(body, "MONITORING & AFFICHAGE", row)
        row += 1

        self._add_row(body, row, "Intervalle (sec)", self._entry(body, self.var_interval, width=10))
        row += 1
        self._add_row(body, row, "Disques (ex: /, /mnt/data)", self._entry(body, self.var_mounts))
        row += 1
        self._add_row(body, row, "Interface (auto ou eth0)", self._entry(body, self.var_iface))
        row += 1

        tk.Label(body, text="Opacité", bg=BG, fg=MUTED, font=("Segoe UI", 9)).grid(
            row=row, column=0, sticky="w", pady=3, padx=(0, 12)
        )
        scale = tk.Scale(
            body,
            from_=0.40,
            to=1.00,
            resolution=0.05,
            orient="horizontal",
            variable=self.var_opacity,
            bg=BG,
            fg=TEXT,
            troughcolor=SURFACE,
            highlightthickness=0,
            activebackground=ACCENT,
            length=180,
        )
        scale.grid(row=row, column=1, sticky="w", pady=2)
        row += 1

        opts = tk.Frame(body, bg=BG)
        opts.grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 4))
        for text, var in (
            ("Toujours au premier plan", self.var_topmost),
            ("Mini-graphiques", self.var_sparklines),
            ("Mode démo", self.var_demo),
        ):
            tk.Checkbutton(
                opts,
                text=text,
                variable=var,
                bg=BG,
                fg=TEXT,
                selectcolor=SURFACE,
                activebackground=BG,
                activeforeground=TEXT,
                font=("Segoe UI", 8),
            ).pack(side="left", padx=(0, 10))
        row += 1

        self.status_lbl = tk.Label(body, text="", bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=360, justify="left")
        self.status_lbl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 4))
        row += 1

        btns = tk.Frame(body, bg=BG)
        btns.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        tk.Button(
            btns,
            text="Tester la connexion",
            command=self._test_connection,
            bg=SURFACE,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            padx=10,
            pady=5,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="left")

        tk.Button(
            btns,
            text="Enregistrer",
            command=self._save,
            bg=ACCENT,
            fg="#0b1120",
            activebackground="#7dd3fc",
            activeforeground="#0b1120",
            relief="flat",
            padx=14,
            pady=5,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            btns,
            text="Annuler",
            command=self.destroy,
            bg=SURFACE,
            fg=MUTED,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            padx=10,
            pady=5,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))

    def _add_row(self, parent: tk.Misc, row: int, label: str, widget: tk.Widget) -> None:
        tk.Label(parent, text=label, bg=BG, fg=MUTED, font=("Segoe UI", 9)).grid(
            row=row, column=0, sticky="w", pady=3, padx=(0, 12)
        )
        widget.grid(row=row, column=1, sticky="ew", pady=3)

    def _toggle_auth_fields(self) -> None:
        is_pw = self.var_auth.get() == "password"
        state_key = "disabled" if is_pw else "normal"
        state_pw = "normal" if is_pw else "disabled"
        self.ent_key.configure(state=state_key)
        self.ent_pw.configure(state=state_pw)
        self.chk_save_pw.configure(state=state_pw)
        if is_pw and not is_paramiko_available():
            self.status_lbl.configure(
                text=f'Installez paramiko dans ce Python : "{sys.executable}" -m pip install paramiko',
                fg="#f59e0b",
            )

    def _browse_key(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Sélectionner une clé privée SSH",
            filetypes=[("Tous les fichiers", "*.*")],
        )
        if path:
            self.var_key.set(path)

    def _build_config(self) -> WidgetConfig:
        try:
            port = int(self.var_port.get().strip() or "22")
        except ValueError as exc:
            raise ValueError("Le port SSH doit être un nombre entier.") from exc
        try:
            interval = float(self.var_interval.get().strip().replace(",", ".") or "2.0")
        except ValueError as exc:
            raise ValueError("L'intervalle doit être un nombre (ex: 2 ou 5).") from exc

        mounts: List[str] = [m.strip() for m in self.var_mounts.get().split(",") if m.strip()]
        cfg = WidgetConfig(
            host=self.var_host.get().strip(),
            port=port,
            username=self.var_user.get().strip(),
            auth_mode=self.var_auth.get(),
            key_path=self.var_key.get().strip(),
            password=self.var_password.get(),
            save_password=self.var_save_pw.get(),
            ssh_timeout=self._original.ssh_timeout,
            label=self.var_label.get().strip() or "Mon Serveur",
            refresh_interval=interval,
            disk_mounts=mounts or ["/"],
            network_interface=self.var_iface.get().strip() or "auto",
            demo_mode=self.var_demo.get(),
            opacity=float(self.var_opacity.get()),
            always_on_top=self.var_topmost.get(),
            window_x=self._original.window_x,
            window_y=self._original.window_y,
            show_sparklines=self.var_sparklines.get(),
            compact_mode=self._original.compact_mode,
            theme_accent=self._original.theme_accent,
            warn_threshold=self._original.warn_threshold,
            crit_threshold=self._original.crit_threshold,
        )
        cfg.normalize()
        return cfg

    def _test_connection(self) -> None:
        try:
            cfg = self._build_config()
        except ValueError as exc:
            self.status_lbl.configure(text=str(exc), fg=ERR)
            return
        if not cfg.is_configured:
            self.status_lbl.configure(text="Renseignez l'hôte et l'utilisateur.", fg=ERR)
            return

        self.status_lbl.configure(text="Test de connexion SSH en cours...", fg=ACCENT)

        def worker() -> None:
            collector = SSHCollector(cfg)
            try:
                metrics = collector.fetch()
                msg = f"Connecté ({metrics.transport}) — {metrics.hostname} | RAM {metrics.mem_percent:.0f}% | Disques : {len(metrics.disks)}"
                color = OK
            except CollectorError as exc:
                msg = str(exc)
                color = ERR
            finally:
                collector.close()

            def update() -> None:
                if self.winfo_exists():
                    self.status_lbl.configure(text=msg, fg=color)

            self.after(0, update)

        threading.Thread(target=worker, daemon=True).start()

    def _save(self) -> None:
        try:
            cfg = self._build_config()
        except ValueError as exc:
            messagebox.showerror("Paramètre invalide", str(exc), parent=self)
            return
        cfg.save()
        self._on_save(cfg)
        self.destroy()
