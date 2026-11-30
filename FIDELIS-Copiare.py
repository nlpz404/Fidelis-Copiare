import os
import sys
import json
import zlib
import hashlib
import time
import csv
from pathlib import Path
import threading
from queue import Queue, Empty
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
import ctypes
import webbrowser
import subprocess

# ============================================================
# FIDELIS-Copiare
# Copia masiva + verificación de integridad
# ============================================================

APP_VERSION = "1.2.0"
APP_ID = "fidelis.copiare.app.1.2"
CHUNK_SIZE = 1024 * 1024
MAX_SESSION_ENTRIES = 1500

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

SESSION_FILE = APP_DIR / "session_state.json"
TEMP_CSV_FILE = APP_DIR / "temp_report.csv"
LICENSE_FILE = APP_DIR / "LICENSE.txt"

# Intentar cargar xxhash para alta velocidad.
try:
    import xxhash
    HAS_XXHASH = True
except ImportError:
    HAS_XXHASH = False

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


def get_resource_path(relative_path: str) -> Path:
    """Obtiene la ruta de un recurso tanto en modo .py como PyInstaller."""
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / relative_path
    return Path(__file__).resolve().parent / relative_path


def apply_app_icon(window):
    """Aplica el icono de la app a cualquier Toplevel"""
    icon_path = get_resource_path("FIDELIS-Copiare.ico")
    if not icon_path.exists():
        return
    try:
        if hasattr(window, "iconbitmap"):
            window.iconbitmap(str(icon_path))
        elif hasattr(window, "wm_iconbitmap"):
            window.wm_iconbitmap(str(icon_path))
    except Exception:
        pass


def is_temporary_network_error(exc: OSError) -> bool:
    """Indica si el error es por ruta de red temporalmente no disponible."""
    msg = str(exc).lower()
    network_markers = (
        "winerror 53",
        "network path was not found",
        "no se ha encontrado la ruta de acceso de la red",
        "path not found",
        "the system cannot find the path specified",
        "no such file or directory",
        "temporary failure in name resolution",
        "not connected",
        "cannot assign requested address",
        "connection timed out",
        "network is unreachable",
        "filename not found",
        "bad file descriptor",
        "descriptor no válido",
    )
    if getattr(exc, "errno", None) is not None:
        transient_errnos = {
            2,   # ENOENT
            9,   # EBADF
            20,  # ENOTDIR
            21,  # Is a directory (no aplica para un target, pero útil como ruta interrumpida)
            22,  # EINVAL
            5,   # EIO
            116, # ESTALE
            131, # ENOENT-ish / remota en algunos casos
        }
        if exc.errno in transient_errnos:
            return True
    return any(marker in msg for marker in network_markers)


def compute_hash(
    file_path: Path,
    algo: str,
    chunk_size: int = CHUNK_SIZE,
    stop_event: threading.Event | None = None,
    progress_callback=None,
) -> str:
    """Calcula el hash leyendo el archivo por bloques.

    Devuelve cadena vacía si el archivo no puede leerse o si se solicita
    detener el proceso. No modifica nunca el archivo.
    """
    try:
        if not file_path.is_file():
            return ""

        if algo == "XXHASH" and HAS_XXHASH:
            hasher = xxhash.xxh64()
            update = hasher.update
            result = hasher.hexdigest
        elif algo == "SHA-256":
            hasher = hashlib.sha256()
            update = hasher.update
            result = hasher.hexdigest
        elif algo == "CRC32":
            crc_value = 0

            def update(chunk):
                nonlocal crc_value
                crc_value = zlib.crc32(chunk, crc_value)

            def result():
                return f"{crc_value & 0xFFFFFFFF:08X}"
        else:
            # No debería ocurrir desde la GUI, pero mantenemos un fallback
            # explícito y correcto por compatibilidad con sesiones antiguas.
            hasher = hashlib.md5()
            update = hasher.update
            result = hasher.hexdigest

        with file_path.open("rb") as source:
            pending_progress = 0
            last_report = time.monotonic()
            while True:
                if stop_event is not None and stop_event.is_set():
                    return ""

                chunk = source.read(chunk_size)
                if not chunk:
                    break

                update(chunk)
                pending_progress += len(chunk)

                now = time.monotonic()
                if progress_callback is not None and (
                    pending_progress >= 2 * 1024 * 1024 or now - last_report >= 0.15
                ):
                    progress_callback(pending_progress)
                    pending_progress = 0
                    last_report = now

            if progress_callback is not None and pending_progress > 0:
                progress_callback(pending_progress)

        return result()
    except (OSError, IOError):
        return ""
    except Exception:
        return ""


class ToolTip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tipwindow = None
        widget.bind("<Enter>", self.show_tip, add="+")
        widget.bind("<Leave>", self.hide_tip, add="+")

    def show_tip(self, event=None):
        if self.tipwindow or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 8
        self.tipwindow = tk.Toplevel(self.widget)
        self.tipwindow.wm_overrideredirect(True)
        self.tipwindow.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            self.tipwindow,
            text=self.text,
            justify=tk.LEFT,
            background="#2B2B2B",
            foreground="#FFFFFF",
            relief=tk.SOLID,
            borderwidth=1,
            font=("Segoe UI", 9, "normal"),
            padx=8,
            pady=6,
        )
        label.pack(ipadx=1)

    def hide_tip(self, event=None):
        tip = self.tipwindow
        self.tipwindow = None
        if tip:
            tip.destroy()


class CancelConfirmationDialog(ctk.CTkToplevel):
    def __init__(self, parent, on_confirm_cancel, on_continue):
        super().__init__(parent)
        self.title("Confirmar cancelación")
        self.geometry("480x200")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.on_confirm_cancel = on_confirm_cancel
        self.on_continue = on_continue
        apply_app_icon(self)

        ctk.CTkLabel(
            self,
            text=(
                "Usted está cancelando el proceso de copia.\n"
                "Los archivos copiados hasta el momento quedan en disco.\n"
                "Si desea eliminarlos, deberá hacerlo manualmente."
            ),
            font=("Arial", 13, "bold"),
            wraplength=440,
            justify="center",
        ).pack(expand=True, pady=(20, 10))

        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", pady=15, padx=20)

        ctk.CTkButton(
            frame,
            text="Cancelar copia",
            fg_color="red",
            hover_color="#990000",
            command=self._confirm,
        ).pack(side="left", expand=True, padx=10)

        ctk.CTkButton(
            frame,
            text="Continuar copia",
            fg_color="green",
            hover_color="#006600",
            command=self._resume,
        ).pack(side="right", expand=True, padx=10)

    def _confirm(self):
        self.destroy()
        self.on_confirm_cancel()

    def _resume(self):
        self.destroy()
        self.on_continue()


class ConflictDialog(ctk.CTkToplevel):
    def __init__(self, parent, filename):
        super().__init__(parent)
        self.title("Conflicto de archivo")
        self.geometry("520x220")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.action = None
        self.apply_to_all = False
        apply_app_icon(self)

        ctk.CTkLabel(
            self,
            text=f"El archivo ya existe en el destino:\n\n{filename}",
            font=("Arial", 13, "bold"),
            wraplength=480,
            justify="center",
        ).pack(expand=True, pady=(20, 10))

        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", pady=10, padx=10)

        ctk.CTkButton(
            frame,
            text="Reemplazar",
            fg_color="#B22222",
            hover_color="#8B0000",
            command=lambda: self.set_action("replace"),
        ).pack(side="left", expand=True, padx=5)
        ctk.CTkButton(
            frame,
            text="Omitir",
            command=lambda: self.set_action("skip"),
        ).pack(side="left", expand=True, padx=5)
        ctk.CTkButton(
            frame,
            text="Conservar ambos",
            fg_color="#228B22",
            hover_color="#006400",
            command=lambda: self.set_action("keep_both"),
        ).pack(side="left", expand=True, padx=5)

        self.chk_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            self,
            text="Aplicar a todos los conflictos restantes",
            variable=self.chk_var,
        ).pack(pady=(0, 15))

    def set_action(self, action):
        self.action = action
        self.apply_to_all = self.chk_var.get()
        self.destroy()


class ConfirmStartDialog(ctk.CTkToplevel):
    def __init__(self, parent, tasks, dst_dir, algo, threads):
        super().__init__(parent)
        self.title("Confirmar operación")
        self.geometry("650x450")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.confirmed = False
        apply_app_icon(self)

        ctk.CTkLabel(
            self,
            text="Se procesarán los siguientes archivos:",
            font=("Arial", 13, "bold"),
        ).pack(pady=(15, 5), padx=20, anchor="w")

        self.txt_files = ctk.CTkTextbox(self, font=("Consolas", 11))
        self.txt_files.pack(pady=5, padx=20, fill="both", expand=True)
        for task in tasks:
            self.txt_files.insert("end", f"{task.get('src', '')}\n")
        self.txt_files.configure(state="disabled")

        ctk.CTkLabel(
            self,
            text=f"En el directorio destino:\n{dst_dir}",
            font=("Arial", 12, "bold"),
            justify="left",
        ).pack(pady=(10, 5), padx=20, anchor="w")

        ctk.CTkLabel(
            self,
            text=f"Parámetros seleccionados → Algoritmo: {algo} | Hilos: {threads}",
            font=("Arial", 12),
        ).pack(pady=(0, 15), padx=20, anchor="w")

        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", pady=10, padx=20)
        ctk.CTkButton(
            frame,
            text="Cancelar",
            fg_color="#B22222",
            hover_color="#8B0000",
            command=self.destroy,
        ).pack(side="left", expand=True, padx=10)
        ctk.CTkButton(
            frame,
            text="Iniciar copia",
            fg_color="green",
            hover_color="#006600",
            command=self._confirm,
        ).pack(side="right", expand=True, padx=10)

    def _confirm(self):
        self.confirmed = True
        self.destroy()


class MultiFolderDialog(ctk.CTkToplevel):
    def __init__(self, parent, initial_dir: Path | None = None):
        super().__init__(parent)
        self.title("Seleccionar carpetas")
        self.geometry("680x460")
        self.minsize(540, 360)
        self.transient(parent)
        self.grab_set()
        apply_app_icon(self)

        self.selected_folders: list[Path] = []
        self.subdirs: list[Path] = []
        start_dir = initial_dir if initial_dir and initial_dir.is_dir() else Path.home()
        self.current_path = start_dir

        nav = ctk.CTkFrame(self)
        nav.pack(fill="x", padx=12, pady=(12, 6))

        ctk.CTkButton(nav, text="Arriba", width=70, command=self._go_up).pack(
            side="left", padx=(0, 6)
        )

        self.path_var = tk.StringVar(value=str(self.current_path))
        self.entry_path = ctk.CTkEntry(nav, textvariable=self.path_var)
        self.entry_path.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.entry_path.bind("<Return>", lambda e: self._go_to_entry())

        ctk.CTkButton(nav, text="Ir", width=50, command=self._go_to_entry).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(nav, text="Examinar...", width=95, command=self._browse_native).pack(
            side="left"
        )

        list_frame = ctk.CTkFrame(self)
        list_frame.pack(fill="both", expand=True, padx=12, pady=6)

        self.listbox = tk.Listbox(
            list_frame,
            selectmode="extended",
            bg="#2B2B2B",
            fg="#FFFFFF",
            selectbackground="#1F6AA5",
            selectforeground="#FFFFFF",
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            font=("Consolas", 11),
        )
        scrollbar = tk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scrollbar.set)
        self.listbox.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        scrollbar.pack(side="right", fill="y", pady=6, padx=(0, 6))
        self.listbox.bind("<Double-Button-1>", self._on_double_click)

        ctk.CTkLabel(
            self,
            text="Ctrl+Clic o Shift+Clic para selección múltiple | Doble clic para abrir carpeta",
            font=("Segoe UI", 11),
            text_color="#AAAAAA",
        ).pack(anchor="w", padx=14, pady=(0, 4))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=12, pady=(4, 12))

        ctk.CTkButton(
            actions,
            text="Cancelar",
            fg_color="#B22222",
            hover_color="#8B0000",
            command=self.destroy,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            actions,
            text="Agregar seleccionadas",
            fg_color="green",
            hover_color="#006600",
            command=self._confirm,
        ).pack(side="right")

        self._load_directory(self.current_path)

    def _load_directory(self, path: Path):
        try:
            entries = [
                Path(entry.path)
                for entry in os.scandir(str(path))
                if entry.is_dir()
            ]
        except OSError as exc:
            messagebox.showerror(
                "Error de acceso",
                f"No se pudo abrir la ruta:\n{path}\n\n{exc}",
                parent=self,
            )
            return

        entries.sort(key=lambda p: p.name.lower())
        self.current_path = path
        self.path_var.set(str(path))
        self.subdirs = entries

        self.listbox.delete(0, "end")
        for subdir in entries:
            self.listbox.insert("end", subdir.name)

    def _go_up(self):
        parent = self.current_path.parent
        if parent != self.current_path:
            self._load_directory(parent)

    def _go_to_entry(self):
        raw = self.path_var.get().strip()
        if not raw:
            return
        target = Path(raw)
        if not target.is_dir():
            messagebox.showwarning(
                "Ruta inválida",
                f"No se encontró la carpeta:\n{raw}",
                parent=self,
            )
            return
        self._load_directory(target)

    def _browse_native(self):
        chosen = filedialog.askdirectory(
            parent=self,
            title="Ir a carpeta",
            initialdir=str(self.current_path),
        )
        if chosen:
            self._load_directory(Path(chosen))

    def _on_double_click(self, event):
        idx = self.listbox.nearest(event.y)
        if 0 <= idx < len(self.subdirs):
            self._load_directory(self.subdirs[idx])

    def _confirm(self):
        selection = self.listbox.curselection()
        if selection:
            self.selected_folders = [self.subdirs[i] for i in selection]
        elif self.current_path.is_dir():
            self.selected_folders = [self.current_path]
        self.destroy()


class CopyEngine:
    """Motor de copia independiente de Tkinter."""

    def __init__(self, progress_callback=None, log_callback=None):
        self.progress_callback = progress_callback
        self.log_callback = log_callback
        self.stop_event = threading.Event()
        self.network_block = threading.Event()

    def copy_file(self, task: dict, algo: str, chunk_size: int = CHUNK_SIZE):
        src = Path(task["src"])
        dst = Path(task["dst"])

        if not src.is_file():
            return "ERROR_SRC_NOT_FOUND", "", ""

        src_stat = src.stat()
        src_size = src_stat.st_size
        while True:
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                written_bytes = dst.stat().st_size if dst.is_file() else 0

                conflict_action = task.get("conflict_action")

                if conflict_action == "replace":
                    written_bytes = 0
                    mode = "wb"
                elif written_bytes > src_size:
                    written_bytes = 0
                    mode = "wb"
                elif written_bytes == src_size:
                    mode = None
                else:
                    mode = "ab" if written_bytes > 0 else "wb"

                if src_size == 0 and not dst.exists():
                    with dst.open("wb") as f_dst:
                        pass

                if mode is not None and written_bytes < src_size:
                    with src.open("rb") as f_src, dst.open(mode) as f_dst:
                        f_src.seek(written_bytes)

                        pending_progress = 0
                        last_report = time.monotonic()
                        while True:
                            if self.stop_event.is_set():
                                return "PAUSED", "", ""

                            chunk = f_src.read(chunk_size)
                            if not chunk:
                                break

                            f_dst.write(chunk)
                            written_bytes += len(chunk)
                            pending_progress += len(chunk)

                            now = time.monotonic()
                            if self.progress_callback and (
                                pending_progress >= 2 * 1024 * 1024 or now - last_report >= 0.15
                            ):
                                self.progress_callback(pending_progress)
                                pending_progress = 0
                                last_report = now

                        if self.progress_callback and pending_progress > 0:
                            self.progress_callback(pending_progress)

                        f_dst.flush()
                        os.fsync(f_dst.fileno())

                try:
                    os.utime(dst, (src_stat.st_atime, src_stat.st_mtime))
                except OSError:
                    pass

                break
            except PermissionError:
                return "ERROR_PERMISSION", "", ""
            except OSError as exc:
                if not is_temporary_network_error(exc):
                    return f"ERROR_IO: {exc}", "", ""
                if self.stop_event.is_set():
                    return "PAUSED", "", ""

                self.network_block.set()
                if self.log_callback:
                    self.log_callback(
                        f"ERROR_IO: {exc} | CONEXIÓN DE RED interrumpida para {dst.name}. "
                        "Esperando restauración..."
                    )

                while True:
                    if self.stop_event.is_set():
                        self.network_block.clear()
                        return "PAUSED", "", ""
                    try:
                        if dst.parent.exists():
                            self.network_block.clear()
                            break
                    except OSError:
                        pass
                    time.sleep(2)
            except Exception as exc:
                return f"ERROR_UNKNOWN: {exc}", "", ""

        if self.stop_event.is_set():
            return "PAUSED", "", ""

        if self.log_callback:
            self.log_callback(f"Verificando hash ({algo}): {src.name}")

        src_hash = compute_hash(
            src,
            algo,
            stop_event=self.stop_event,
            progress_callback=None,
        )
        if self.stop_event.is_set():
            return "PAUSED", "", ""
        if not src_hash:
            return "ERROR_HASH_SRC_READ", "", ""

        dst_hash = compute_hash(
            dst,
            algo,
            stop_event=self.stop_event,
            progress_callback=None,
        )
        if self.stop_event.is_set():
            return "PAUSED", "", ""
        if not dst_hash:
            return "ERROR_HASH_DST_READ", src_hash, ""

        if src_size == 0:
            if self.log_callback:
                self.log_callback(f"ADVERTENCIA: archivo vacío -> {src.name}")
            return "WARNING_EMPTY", src_hash, dst_hash

        if src_hash == dst_hash:
            return "SUCCESS", src_hash, dst_hash
        return "HASH_MISMATCH", src_hash, dst_hash


class CopiareApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("FIDELIS-Copiare - Copia y verificación de archivos")
        self.geometry("880x680")
        self.minsize(760, 580)

        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
            except Exception:
                pass

        apply_app_icon(self)

        # Estado interno.
        self.tasks = []
        self.src_dir = None
        self.source_entries = set()
        self.dst_dir = None
        self.total_bytes = 0
        self.copied_bytes = 0
        self.processed_bytes = 0
        self.effective_total_bytes = 0
        self.start_time = 0.0
        self.is_cancelled = False
        self.process_thread = None
        self.ui_queue = Queue()
        self.state_lock = threading.RLock()
        self.worker_count = 0
        self._ui_refresh_scheduled = False
        self.ui_refresh_ms = 25

        self.engine = CopyEngine(
            progress_callback=self.queue_progress,
            log_callback=self.queue_log,
        )

        self.build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        self.btn_about = tk.Button(
            self,
            text="?",
            command=self.open_about,
            width=3,
            font=("Segoe UI", 9, "bold"),
        )
        self.btn_about.place(relx=0.98, rely=0.98, anchor="se")

        self.after(100, self.process_ui_queue)
        self.after(200, self.check_previous_session)

    # --------------------------------------------------------
    # UI / thread communication
    # --------------------------------------------------------

    def queue_ui(self, kind, payload=None):
        self.ui_queue.put((kind, payload))
        if not self._ui_refresh_scheduled and self.winfo_exists():
            self._ui_refresh_scheduled = True
            self.after(self.ui_refresh_ms, self.process_ui_queue)

    def queue_progress(self, count):
        self.queue_ui("progress", count)

    def queue_log(self, msg):
        self.queue_ui("log", msg)

    def process_ui_queue(self):
        self._ui_refresh_scheduled = False
        processed = 0
        max_per_tick = 20

        try:
            while processed < max_per_tick:
                try:
                    kind, payload = self.ui_queue.get_nowait()
                except Empty:
                    break

                if kind == "progress":
                    self._on_bytes_processed(payload)
                elif kind == "log":
                    self._log_message(payload)
                elif kind == "task_result":
                    self._apply_task_result(*payload)
                elif kind == "worker_finished":
                    self._finish_process_ui()
                elif kind == "save":
                    self._save_session_now()
                processed += 1
        except tk.TclError:
            return

        if self.winfo_exists() and not self.ui_queue.empty():
            self._ui_refresh_scheduled = True
            self.after(self.ui_refresh_ms, self.process_ui_queue)

    def _on_bytes_processed(self, count):
        self.processed_bytes += count
        total = self.effective_total_bytes
        if total <= 0:
            return

        fraction = min(self.processed_bytes / total, 1.0)
        self.progress_bar.set(fraction)

        done_mb = self.processed_bytes / (1024 * 1024)
        total_mb = total / (1024 * 1024)

        elapsed = time.time() - self.start_time if self.start_time else 0
        if elapsed > 1 and self.processed_bytes > 0:
            speed = self.processed_bytes / elapsed
            remaining = max(0, total - self.processed_bytes)
            eta = int(remaining / speed) if speed > 0 else 0
            h, rem = divmod(eta, 3600)
            m, s = divmod(rem, 60)
            eta_text = f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
            eta_label = f" | Restante: ~{eta_text}"
        else:
            eta_label = " | Calculando..."

        self.lbl_status.configure(
            text=(
                f"Procesando... | {done_mb:.1f} MB / {total_mb:.1f} MB "
                f"({fraction * 100:.1f}%){eta_label}"
            )
        )

    def _log_message(self, msg: str):
        formatted = f"[{time.strftime('%H:%M:%S')}] {msg}\n"
        if "ERROR:" in msg or "FALLÓ:" in msg or "ERROR" in msg:
            tag = "error_tag"
        elif "ADVERTENCIA:" in msg or "WARNING:" in msg or "AVISO:" in msg:
            tag = "warning_tag"
        elif "OMITIDO:" in msg:
            tag = "skip_tag"
        else:
            tag = None
        self.textbox.insert("end", formatted, tag)
        self.textbox.see("end")

    def log_message(self, msg):
        # Método público para llamadas desde el hilo de UI.
        self._log_message(msg)

    # --------------------------------------------------------
    # UI construction
    # --------------------------------------------------------

    def build_ui(self):
        top = ctk.CTkFrame(self)
        top.pack(fill="x", padx=10, pady=5)

        btn = ctk.CTkButton(top, text="+ Agregar Archivos", command=self.add_files)
        btn.pack(side="left", padx=5, pady=5)
        ToolTip(btn, "Seleccione archivos sueltos para la copia")

        btn = ctk.CTkButton(top, text="+ Agregar Carpeta", command=self.add_folder)
        btn.pack(side="left", padx=5, pady=5)
        ToolTip(btn, "Seleccione un directorio completo para la copia")

        btn = ctk.CTkButton(
            top,
            text="Seleccionar Destino",
            command=self.set_destination,
            fg_color="darkblue",
        )
        btn.pack(side="left", padx=5, pady=5)
        ToolTip(btn, "Seleccione el directorio donde se alojará la copia")

        ctk.CTkButton(
            top,
            text="Limpiar Todo",
            command=self.clear_all,
            fg_color="maroon",
        ).pack(side="right", padx=5, pady=5)

        paths = ctk.CTkFrame(self, fg_color="#1E1E1E")
        paths.pack(fill="x", padx=10, pady=5)

        self.lbl_src = ctk.CTkLabel(
            paths,
            text="Origen: (No seleccionado)",
            anchor="w",
            font=("Consolas", 11),
            text_color="#A0C4FF",
        )
        self.lbl_src.pack(fill="x", padx=10, pady=(4, 2))

        self.lbl_dst = ctk.CTkLabel(
            paths,
            text="Destino: (No seleccionado)",
            anchor="w",
            font=("Consolas", 11),
            text_color="#CAFFBF",
        )
        self.lbl_dst.pack(fill="x", padx=10, pady=(2, 4))

        opt = ctk.CTkFrame(self)
        opt.pack(fill="x", padx=10, pady=5)

        lbl = ctk.CTkLabel(opt, text="Hash:")
        lbl.pack(side="left", padx=5)
        hash_opts = ["XXHASH", "SHA-256", "CRC32"] if HAS_XXHASH else ["SHA-256", "CRC32"]
        self.cmb_hash = ctk.CTkOptionMenu(opt, values=hash_opts, width=100)
        self.cmb_hash.pack(side="left", padx=5)
        hash_tip = (
            "Seleccione el algoritmo para la verificación de integridad:\n\n"
            "- xxhash: muy rápido, orientado a detección de cambios\n"
            "- sha-256: más lento, con propiedades criptográficas\n"
            "- CRC32: muy rápido, menor capacidad de detección"
        )
        ToolTip(lbl, hash_tip)
        ToolTip(self.cmb_hash, hash_tip)

        lbl = ctk.CTkLabel(opt, text="Hilos:")
        lbl.pack(side="left", padx=(10, 5))
        self.cmb_threads = ctk.CTkOptionMenu(opt, values=["1", "2", "4", "8"], width=60)
        self.cmb_threads.pack(side="left", padx=5)
        ToolTip(
            lbl,
            "Cantidad de archivos procesados en paralelo.\n"
            "El rendimiento real depende del almacenamiento, red y CPU.",
        )

        self.btn_cancel = ctk.CTkButton(
            opt,
            text="Cancelar copia",
            command=self.cancel_process,
            fg_color="#B22222",
            hover_color="#8B0000",
            state="disabled",
        )
        self.btn_cancel.pack(side="right", padx=5, pady=5)

        self.btn_pause = ctk.CTkButton(
            opt,
            text="Pausar",
            command=self.pause_process,
            fg_color="orange",
            state="disabled",
        )
        self.btn_pause.pack(side="right", padx=5, pady=5)

        self.btn_start = ctk.CTkButton(
            opt,
            text="Iniciar / Reanudar",
            command=self.start_process,
            fg_color="green",
        )
        self.btn_start.pack(side="right", padx=5, pady=5)

        self.textbox = ctk.CTkTextbox(self, font=("Consolas", 11))
        self.textbox.pack(fill="both", expand=True, padx=10, pady=5)
        self.textbox.tag_config("error_tag", foreground="#FF4D4D")
        self.textbox.tag_config("warning_tag", foreground="#FFD166")
        self.textbox.tag_config("skip_tag", foreground="#AAAAAA")

        progress = ctk.CTkFrame(self)
        progress.pack(fill="x", padx=10, pady=10)
        self.progress_bar = ctk.CTkProgressBar(progress)
        self.progress_bar.pack(fill="x", padx=10, pady=5)
        self.progress_bar.set(0)
        self.lbl_status = ctk.CTkLabel(progress, text="Estado: Listo | 0 MB / 0 MB")
        self.lbl_status.pack(side="left", padx=10, pady=2)

    # --------------------------------------------------------
    # About
    # --------------------------------------------------------

    def open_about(self):
        win = tk.Toplevel(self)
        win.title("Acerca de")
        win.geometry("390x270")
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()
        apply_app_icon(win)

        tk.Label(win, text="FIDELIS - Copiare", font=("Segoe UI", 14, "bold")).pack(pady=(20, 5))
        tk.Label(win, text=f"Versión {APP_VERSION}", font=("Segoe UI", 10)).pack()
        tk.Label(win, text="Copyright © 2026 Marcos Nicolás López", font=("Segoe UI", 10)).pack(pady=(15, 5))
        tk.Label(
            win,
            text="Este programa es software libre\nbajo licencia GNU GPLv3.",
            font=("Segoe UI", 9),
            justify="center",
        ).pack(pady=5)

        links = tk.Frame(win)
        links.pack(pady=15)

        lbl_license = tk.Label(
            links,
            text="[ Ver licencia ]",
            fg="#0055cc",
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        lbl_license.pack(side="left", padx=10)
        lbl_license.bind("<Button-1>", lambda e: self.open_license(win))

        lbl_github = tk.Label(
            links,
            text="[ GitHub ]",
            fg="#0055cc",
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        lbl_github.pack(side="left", padx=10)
        lbl_github.bind(
            "<Button-1>",
            lambda e: webbrowser.open("https://github.com/nlpz404/Fidelis-Copiare"),
        )

    def open_license(self, parent):
        try:
            if not LICENSE_FILE.exists():
                raise FileNotFoundError
            if hasattr(os, "startfile"):
                os.startfile(str(LICENSE_FILE))
            else:
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, str(LICENSE_FILE)])
        except FileNotFoundError:
            messagebox.showwarning(
                "Archivo no encontrado",
                "No se encontró el archivo 'LICENSE.txt' en la carpeta del programa.",
                parent=parent,
            )
        except OSError as exc:
            messagebox.showwarning(
                "No se pudo abrir la licencia",
                str(exc),
                parent=parent,
            )

    # --------------------------------------------------------
    # Task creation
    # --------------------------------------------------------

    def _new_task(self, src: Path, rel: str):
        try:
            size = src.stat().st_size
        except OSError:
            size = 0
        dst = str(self.dst_dir / rel) if self.dst_dir else ""
        return {
            "src": str(src),
            "dst": dst,
            "rel": str(rel),
            "size": size,
            "status": "PENDING",
            "src_hash": "",
            "dst_hash": "",
            "algo": "",
            "conflict_action": None,
        }

    def _existing_resolved_sources(self) -> set[str]:
        resolved = set()
        for task in self.tasks:
            src_val = task.get("src", "")
            if not src_val:
                continue
            try:
                resolved.add(str(Path(src_val).resolve()))
            except OSError:
                resolved.add(src_val)
        return resolved

    def _update_src_label(self):
        if not self.tasks:
            self.lbl_src.configure(text="Origen: (No seleccionado)")
            return
        roots_count = len(self.source_entries)
        if roots_count:
            self.lbl_src.configure(
                text=f"Origen: {roots_count} origen(es) en cola ({len(self.tasks)} archivos)"
            )
        else:
            self.lbl_src.configure(text=f"Origen: {len(self.tasks)} archivos en cola")

    def add_files(self):
        files = filedialog.askopenfilenames(title="Seleccionar archivos")
        if not files:
            return

        existing_sources = self._existing_resolved_sources()
        first_parent = Path(files[0]).parent
        if self.src_dir is None:
            self.src_dir = first_parent

        added = 0
        for filename in files:
            path = Path(filename)
            if not path.is_file():
                continue
            try:
                resolved_src = str(path.resolve())
            except OSError:
                resolved_src = str(path)
            if resolved_src in existing_sources:
                continue
            existing_sources.add(resolved_src)
            self.source_entries.add(resolved_src)
            self.tasks.append(self._new_task(path, path.name))
            added += 1

        self._update_src_label()
        self.update_totals()
        self.log_message(f"Se agregaron {added} archivo(s) nuevos a la cola.")
        if self.dst_dir is None:
            self.set_destination()
        else:
            self.save_session()

    def add_folder(self):
        dialog = MultiFolderDialog(self, self.src_dir)
        self.wait_window(dialog)
        folders = dialog.selected_folders
        if not folders:
            return

        existing_sources = self._existing_resolved_sources()
        if self.src_dir is None:
            self.src_dir = folders[0]

        total_added = 0
        for src_folder in folders:
            try:
                self.source_entries.add(str(src_folder.resolve()))
            except OSError:
                self.source_entries.add(str(src_folder))

            count = 0
            try:
                for path in src_folder.rglob("*"):
                    try:
                        if not path.is_file():
                            continue
                        try:
                            resolved_src = str(path.resolve())
                        except OSError:
                            resolved_src = str(path)
                        if resolved_src in existing_sources:
                            continue
                        existing_sources.add(resolved_src)
                        rel = path.relative_to(src_folder.parent)
                        self.tasks.append(self._new_task(path, str(rel)))
                        count += 1
                    except OSError:
                        self.log_message(f"ERROR: No se pudo inspeccionar {path}")
            except OSError as exc:
                messagebox.showerror("Error", f"No se pudo recorrer la carpeta:\n{exc}")
                continue

            total_added += count
            self.log_message(f"Se agregó la carpeta '{src_folder.name}' ({count} archivo(s) nuevos).")

        self._update_src_label()
        self.update_totals()
        if total_added == 0:
            return
        if self.dst_dir is None:
            self.set_destination()
        else:
            self.save_session()

    def _reset_task_selection(self):
        self.tasks.clear()
        self.source_entries.clear()
        self.textbox.delete("1.0", "end")
        self.dst_dir = None
        self.lbl_dst.configure(text="Destino: (No seleccionado)")
        self.progress_bar.set(0)

    def set_destination(self):
        dst = filedialog.askdirectory(title="Seleccionar carpeta de destino")
        if not dst:
            return

        self.dst_dir = Path(dst)
        self.lbl_dst.configure(text=f"Destino: {self.dst_dir}")

        for task in self.tasks:
            # La ruta relativa es la fuente de verdad para reconstruir destinos.
            task["dst"] = str(self.dst_dir / task["rel"])
            task["conflict_action"] = None

        self.update_totals()
        self.save_session()
        self.log_message(f"Carpeta destino establecida: {self.dst_dir}")

    # --------------------------------------------------------
    # Progress / totals
    # --------------------------------------------------------

    def update_totals(self):
        with self.state_lock:
            self.total_bytes = sum(
                int(t.get("size", 0) or 0)
                for t in self.tasks
                if t.get("status") != "SKIPPED"
            )
            self.copied_bytes = 0

            for task in self.tasks:
                if task.get("status") in {"SKIPPED"}:
                    continue

                dst_value = task.get("dst")
                if not dst_value:
                    continue
                dst = Path(dst_value)

                if task.get("status") in {"SUCCESS", "WARNING_EMPTY"}:
                    self.copied_bytes += int(task.get("size", 0) or 0)
                elif dst.is_file() and task.get("conflict_action") != "replace":
                    try:
                        self.copied_bytes += min(dst.stat().st_size, int(task.get("size", 0) or 0))
                    except OSError:
                        pass

            total_mb = self.total_bytes / (1024 * 1024)
            copied_mb = self.copied_bytes / (1024 * 1024)
            fraction = self.copied_bytes / self.total_bytes if self.total_bytes else 0
            self.progress_bar.set(min(fraction, 1.0))
            self.lbl_status.configure(
                text=(
                    f"Estado: Listo | {copied_mb:.1f} MB / {total_mb:.1f} MB "
                    f"({len(self.tasks)} archivos)"
                )
            )

    # --------------------------------------------------------
    # Session/report persistence
    # --------------------------------------------------------

    def _session_payload(self):
        with self.state_lock:
            tasks = []
            for task in self.tasks:
                copy = dict(task)
                if copy.get("status") == "COPYING":
                    copy["status"] = "PAUSED"
                tasks.append(copy)

            if len(tasks) > MAX_SESSION_ENTRIES:
                tasks = tasks[-MAX_SESSION_ENTRIES:]

            return {
                "version": 1,
                "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "src_dir": str(self.src_dir) if self.src_dir else "",
                "dst_dir": str(self.dst_dir) if self.dst_dir else "",
                "tasks": tasks,
            }

    def save_session(self):
        """Persiste la sesión y el reporte temporal de forma atómica.

        Se llama desde la GUI o desde workers; no toca widgets Tkinter.
        """
        payload = self._session_payload()
        self._write_session_payload(payload)
        self._write_csv_report(TEMP_CSV_FILE, payload.get("tasks", []))

    def _save_session_now(self):
        self.save_session()

    def _write_session_payload(self, payload):
        tmp = SESSION_FILE.with_suffix(".json.tmp")
        try:
            with self.state_lock:
                with tmp.open("w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=2, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, SESSION_FILE)
        except OSError as exc:
            self._log_message(f"ERROR: No se pudo guardar la sesión: {exc}")
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _write_csv_report(self, target_path: Path, tasks=None):
        if tasks is None:
            with self.state_lock:
                tasks = [dict(t) for t in self.tasks]

        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = target_path.with_name(target_path.name + ".tmp")

            with tmp.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "Relativo",
                    "Origen",
                    "Destino",
                    "Tamaño (Bytes)",
                    "Estado",
                    "Algoritmo",
                    "Hash Origen",
                    "Hash Destino",
                ])
                for task in tasks:
                    algo = str(task.get("algo") or self.cmb_hash.get() if hasattr(self, "cmb_hash") else "SHA-256")
                    writer.writerow([
                        task.get("rel", ""),
                        task.get("src", ""),
                        task.get("dst", ""),
                        task.get("size", 0),
                        task.get("status", ""),
                        algo,
                        task.get("src_hash", ""),
                        task.get("dst_hash", ""),
                    ])
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target_path)
        except OSError as exc:
            self._log_message(f"ERROR: No se pudo escribir el reporte: {exc}")
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    def finalize_report_in_destination(self):
        if not self.dst_dir or not self.dst_dir.exists():
            return ""

        timestamp = time.strftime("%Y%m%d_%H%M%S")
        report_name = f"Reporte_Copia_{timestamp}.csv"
        final_path = self.dst_dir / report_name
        self._write_csv_report(final_path)
        self.log_message(f"Reporte guardado en directorio destino con nombre: {final_path}")
        return report_name

    def check_previous_session(self):
        if not SESSION_FILE.exists():
            return

        try:
            with SESSION_FILE.open("r", encoding="utf-8") as f:
                data = json.load(f)

            tasks = data.get("tasks", [])
            unfinished = any(
                isinstance(task, dict)
                and task.get("status") in {"PENDING", "PAUSED", "COPYING"}
                for task in tasks
            )

            if not tasks or not unfinished:
                return

            if messagebox.askyesno(
                "Reanudar sesión",
                "Se detectó una tarea inconclusa. ¿Desea reanudarla?",
            ):
                self.tasks = tasks
                self.src_dir = Path(data["src_dir"]) if data.get("src_dir") else None
                self.dst_dir = Path(data["dst_dir"]) if data.get("dst_dir") else None
                self.source_entries = {str(t.get("src", "")) for t in self.tasks if t.get("src")}

                self._update_src_label()
                self.lbl_dst.configure(
                    text=f"Destino: {self.dst_dir}" if self.dst_dir else "Destino: (No seleccionado)"
                )

                for task in self.tasks:
                    if task.get("status") == "COPYING":
                        task["status"] = "PAUSED"
                    task.setdefault("src_hash", "")
                    task.setdefault("dst_hash", "")
                    task.setdefault("algo", "")
                    task.setdefault("conflict_action", None)
                    task.setdefault("rel", Path(task.get("src", "")).name)

                self.textbox.delete("1.0", "end")
                self.log_message("=== SESIÓN ANTERIOR CARGADA ===")
                self.update_totals()
            else:
                SESSION_FILE.unlink(missing_ok=True)
                TEMP_CSV_FILE.unlink(missing_ok=True)
                self.log_message("Sesión anterior descartada por el usuario.")

        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            self.log_message(f"ERROR: No se pudo cargar la sesión anterior: {exc}")

    # --------------------------------------------------------
    # Conflict handling
    # --------------------------------------------------------

    @staticmethod
    def get_unique_filename(path: Path, reserved=None):
        reserved = reserved or set()
        if not path.exists() and str(path) not in reserved:
            return path

        counter = 1
        while True:
            candidate = path.parent / f"{path.stem} ({counter}){path.suffix}"
            if not candidate.exists() and str(candidate) not in reserved:
                return candidate
            counter += 1

    def preflight_conflicts(self):
        global_action = None
        reserved = set()

        for task in self.tasks:
            if task.get("status") not in {"PENDING", "PAUSED"}:
                continue

            dst_value = task.get("dst")
            if not dst_value:
                self.log_message(f"ERROR: No hay destino definido para {task.get('rel', '')}")
                return False

            dst = Path(dst_value)
            if not dst.exists():
                continue

            if global_action is not None:
                action = global_action
            else:
                dialog = ConflictDialog(self, task.get("rel", dst.name))
                self.wait_window(dialog)
                action = dialog.action
                if action is None:
                    return False
                if dialog.apply_to_all:
                    global_action = action

            if action == "skip":
                task["status"] = "SKIPPED"
                self.log_message(f"OMITIDO: {task.get('rel', dst.name)}")
            elif action == "replace":
                task["conflict_action"] = "replace"
            elif action == "keep_both":
                new_dst = self.get_unique_filename(dst, reserved)
                task["dst"] = str(new_dst)
                reserved.add(str(new_dst))
            else:
                return False

        self.update_totals()
        self.save_session()
        return True

    # --------------------------------------------------------
    # Process lifecycle
    # --------------------------------------------------------

    def start_process(self):
        if self.process_thread and self.process_thread.is_alive():
            return

        if not self.tasks:
            messagebox.showwarning("Atención", "No hay archivos en la cola.")
            return
        if not self.dst_dir:
            messagebox.showwarning("Atención", "Seleccione primero una carpeta de destino.")
            return

        num_threads = int(self.cmb_threads.get())
        algo = self.cmb_hash.get()
        has_paused_or_copying = any(
            task.get("status") in {"PAUSED", "COPYING"} for task in self.tasks
        )

        if not has_paused_or_copying:
            dialog = ConfirmStartDialog(self, self.tasks, self.dst_dir, algo, num_threads)
            self.wait_window(dialog)
            if not dialog.confirmed:
                self.log_message("Inicio de copia cancelado por el usuario.")
                return

            if not self.preflight_conflicts():
                self.log_message("Proceso cancelado durante la evaluación de conflictos.")
                return
        else:
            self.log_message("Reanudando desde el último punto válido de la sesión.")

        self.is_cancelled = False
        self.engine.stop_event.clear()

        # El progreso se calcula sobre los bytes originales del origen,
        # no sobre "equivalentes" generados por las verificaciones de hash.
        work_total = 0
        with self.state_lock:
            for task in self.tasks:
                if task.get("status") in {"SUCCESS", "SKIPPED", "WARNING_EMPTY"}:
                    continue
                size = int(task.get("size", 0) or 0)
                dst = Path(task["dst"])
                existing = 0
                if dst.is_file() and task.get("conflict_action") != "replace":
                    try:
                        existing = min(dst.stat().st_size, size)
                    except OSError:
                        existing = 0
                work_total += max(0, size - existing)

        self.effective_total_bytes = work_total
        self.processed_bytes = 0
        self.start_time = time.time()

        self.btn_start.configure(state="disabled")
        self.btn_pause.configure(state="normal")
        self.btn_cancel.configure(state="normal")

        self.process_thread = threading.Thread(
            target=self.run_worker_pool,
            args=(num_threads, algo),
            daemon=True,
        )
        self.process_thread.start()

    def pause_process(self):
        if not self.process_thread or not self.process_thread.is_alive():
            return
        self.engine.stop_event.set()
        self.log_message("Pausando tareas en curso...")
        self.btn_pause.configure(state="disabled")

    def resume_paused_process(self):
        if self.process_thread and self.process_thread.is_alive():
            return

        if not self.tasks:
            return

        self.is_cancelled = False
        self.engine.stop_event.clear()
        self.btn_start.configure(state="disabled")
        self.btn_pause.configure(state="normal")
        self.btn_cancel.configure(state="normal")

        if not self.start_time:
            self.start_time = time.time()

        self.process_thread = threading.Thread(
            target=self.run_worker_pool,
            args=(int(self.cmb_threads.get()), self.cmb_hash.get()),
            daemon=True,
        )
        self.process_thread.start()

    def cancel_process(self):
        if not self.process_thread or not self.process_thread.is_alive():
            return

        self.engine.stop_event.set()

        def confirm_cancel():
            self.is_cancelled = True
            self.log_message(
                "PROCESO CANCELADO POR EL USUARIO. Los archivos transferidos se mantuvieron intactos."
            )
            self.save_session()
            self.btn_start.configure(state="normal")
            self.btn_pause.configure(state="disabled")
            self.btn_cancel.configure(state="disabled")

        def resume_copy():
            self.resume_paused_process()
            self.log_message("Reanudando copia...")

        CancelConfirmationDialog(self, confirm_cancel, resume_copy)

    def _apply_task_result(self, idx, status, src_hash, dst_hash):
        with self.state_lock:
            if 0 <= idx < len(self.tasks):
                task = self.tasks[idx]
                task["status"] = status
                task["src_hash"] = src_hash
                task["dst_hash"] = dst_hash
                task["algo"] = task.get("algo") or self.cmb_hash.get()

        rel = self.tasks[idx].get("rel", "") if 0 <= idx < len(self.tasks) else ""
        if status == "SUCCESS":
            self.log_message(f"OK [Hash {self.cmb_hash.get()} verificado]: {rel}")
        elif status == "WARNING_EMPTY":
            self.log_message(f"ADVERTENCIA: archivo vacío -> {rel}")
        elif status == "HASH_MISMATCH":
            self.log_message(f"ERROR: Fallo de integridad Hash en {rel}")
        elif status == "PAUSED":
            self.log_message(f"PAUSADO: {rel}")
        elif status == "ERROR_SRC_NOT_FOUND":
            self.log_message(f"ERROR: Archivo origen no encontrado: {rel}")
        elif status == "ERROR_PERMISSION":
            self.log_message(f"ERROR: Permiso denegado (lectura/escritura): {rel}")
        elif status == "ERROR_HASH_SRC_READ":
            self.log_message(f"ERROR: No se pudo leer el origen para verificar Hash: {rel}")
        elif status == "ERROR_HASH_DST_READ":
            self.log_message(f"ERROR: No se pudo leer el destino para verificar Hash: {rel}")
        elif status.startswith("ERROR"):
            self.log_message(f"FALLÓ: {status} -> {rel}")

    def run_worker_pool(self, num_threads: int, algo: str):
        queue = Queue()
        for idx, task in enumerate(self.tasks):
            if task.get("status") not in {"SUCCESS", "SKIPPED", "WARNING_EMPTY"}:
                queue.put((idx, task))

        def worker():
            while not self.engine.stop_event.is_set():
                if self.engine.network_block.is_set():
                    time.sleep(1)
                    continue

                try:
                    idx, task = queue.get_nowait()
                except Empty:
                    break

                with self.state_lock:
                    if idx >= len(self.tasks):
                        queue.task_done()
                        continue
                    self.tasks[idx]["status"] = "COPYING"
                    self.tasks[idx]["algo"] = algo

                self.queue_log(f"Copiando: {task.get('rel', '')}")
                status, src_hash, dst_hash = self.engine.copy_file(task, algo)
                self.queue_ui("task_result", (idx, status, src_hash, dst_hash))
                self.queue_ui("save", None)
                queue.task_done()

        threads = []
        for _ in range(max(1, num_threads)):
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            threads.append(thread)

        for thread in threads:
            thread.join()

        self.queue_ui("worker_finished", None)

    def _finish_process_ui(self):
        # Si el hilo principal del proceso terminó, se determina si fue pausa,
        # cancelación o finalización normal.
        self.process_thread = None

        stopped = self.engine.stop_event.is_set()
        cancelled = self.is_cancelled

        self.btn_start.configure(state="normal")
        self.btn_pause.configure(state="disabled")
        self.btn_cancel.configure(state="disabled")

        if stopped and not cancelled:
            # Pausa: mantener sesión para poder reanudar.
            self.save_session()
            self.update_totals()
            self.log_message("--- Proceso pausado. Puede utilizar 'Iniciar / Reanudar'. ---")
            return

        if cancelled:
            self.update_totals()
            return

        self.save_session()
        self.update_totals()
        report_name = self.finalize_report_in_destination()

        with self.state_lock:
            errors = sum(
                1
                for task in self.tasks
                if task.get("status") == "HASH_MISMATCH"
                or str(task.get("status", "")).startswith("ERROR")
            )
            warnings = sum(1 for task in self.tasks if task.get("status") == "WARNING_EMPTY")
            pending = sum(1 for task in self.tasks if task.get("status") == "PENDING")
            paused = sum(1 for task in self.tasks if task.get("status") == "PAUSED")

        if errors or warnings or pending or paused:
            self.log_message(
                f"--- Proceso finalizado con {errors} error(es), "
                f"{warnings} advertencia(s), {pending} pendiente(s) y {paused} pausado(s) ---"
            )
            messagebox.showwarning(
                "Completado con observaciones",
                (
                    f"El proceso terminó con {errors} error(es), "
                    f"{warnings} advertencia(s), {pending} pendiente(s) y {paused} pausado(s).\n\n"
                    f"Revise el reporte CSV en la carpeta destino.\n"
                    f"{report_name or 'No se pudo generar el reporte.'}"
                ),
            )
        else:
            self.log_message("--- Proceso Finalizado Exitosamente ---")
            messagebox.showinfo(
                "Completado",
                (
                    "Proceso de copia y verificación finalizado con éxito sin errores.\n\n"
                    f"Reporte guardado como:\n{report_name or 'No disponible'}"
                ),
            )

    # --------------------------------------------------------
    # Clear / close
    # --------------------------------------------------------

    def clear_all(self):
        if self.process_thread and self.process_thread.is_alive():
            messagebox.showwarning(
                "Acción denegada",
                "No se puede limpiar la lista mientras haya un proceso activo.\n"
                "Pause o cancele la copia primero.",
            )
            return

        self.tasks.clear()
        self.source_entries.clear()
        self.src_dir = None
        self.dst_dir = None
        self.copied_bytes = 0
        self.total_bytes = 0
        self.processed_bytes = 0
        self.effective_total_bytes = 0

        self.lbl_src.configure(text="Origen: (No seleccionado)")
        self.lbl_dst.configure(text="Destino: (No seleccionado)")
        self.progress_bar.set(0)
        self.textbox.delete("1.0", "end")

        for path in (SESSION_FILE, TEMP_CSV_FILE):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

        self.update_totals()
        self.log_message("Estado limpiado completamente. Listo para nueva operación.")

    def on_closing(self):
        active = self.process_thread and self.process_thread.is_alive()
        if active:
            if not messagebox.askyesno(
                "Salir",
                "Hay una copia en curso. ¿Desea detenerla y guardar la sesión para reanudarla?",
            ):
                return

            self.engine.stop_event.set()
            self.is_cancelled = False

            # Esperar brevemente para que los workers abandonen la operación y
            # no queden escribiendo mientras la aplicación se destruye.
            self.process_thread.join(timeout=3.0)
            self.save_session()

        try:
            self.destroy()
        except tk.TclError:
            pass


if __name__ == "__main__":
    app = CopiareApp()
    app.mainloop()
