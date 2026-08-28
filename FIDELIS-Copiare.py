import os
import sys
import json
import zlib
import hashlib
import time
import csv
from pathlib import Path
import threading
from queue import Queue
import tkinter as tk
import customtkinter as ctk
from tkinter import filedialog, messagebox

# Determinar la carpeta donde está instalado/ejecutándose el programa (.py o .exe)
if getattr(sys, 'frozen', False):
    APP_DIR = Path(sys.executable).parent
else:
    APP_DIR = Path(__file__).parent

SESSION_FILE = APP_DIR / "session_state.json"
TEMP_CSV_FILE = APP_DIR / "temp_report.csv"
MAX_SESSION_ENTRIES = 1500

# Intentar cargar xxhash para alta velocidad
try:
    import xxhash
    HAS_XXHASH = True
except ImportError:
    HAS_XXHASH = False

# Configuración de apariencia
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


class ToolTip:
    """Clase para mostrar cuadritos flotantes (Tooltips) al hacer hover sobre widgets."""
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tipwindow = None
        self.widget.bind("<Enter>", self.show_tip)
        self.widget.bind("<Leave>", self.hide_tip)

    def show_tip(self, event=None):
        if self.tipwindow or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 8
        self.tipwindow = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            tw, 
            text=self.text, 
            justify=tk.LEFT,
            background="#2B2B2B", 
            foreground="#FFFFFF",
            relief=tk.SOLID, 
            borderwidth=1,
            font=("Segoe UI", 9, "normal"), 
            padx=8, 
            pady=6
        )
        label.pack(ipadx=1)

    def hide_tip(self, event=None):
        tw = self.tipwindow
        self.tipwindow = None
        if tw:
            tw.destroy()


def compute_hash(file_path: Path, algo: str, chunk_size: int = 1024 * 1024, stop_event=None) -> str:
    """Calcula el hash del archivo soportando XXHASH, SHA-256 y CRC32 en bloques."""
    if not file_path.exists():
        return ""
    if algo == "XXHASH" and HAS_XXHASH:
        hasher = xxhash.xxh64()
        update = hasher.update
        get_res = lambda: hasher.hexdigest()
    elif algo == "SHA-256":
        hasher = hashlib.sha256()
        update = hasher.update
        get_res = lambda: hasher.hexdigest()
    elif algo == "CRC32":
        crc_val = 0
        def update_crc(chunk):
            nonlocal crc_val
            crc_val = zlib.crc32(chunk, crc_val)
        update = update_crc
        get_res = lambda: f"{crc_val & 0xFFFFFFFF:08X}"
    else:  # Fallback a MD5
        hasher = hashlib.md5()
        update = hasher.update
        get_res = lambda: hasher.hexdigest()

    try:
        with open(file_path, "rb") as f:
            while chunk := f.read(chunk_size):
                if stop_event and stop_event.is_set():
                    return ""
                update(chunk)
        return get_res()
    except Exception:
        return ""


class CancelConfirmationDialog(ctk.CTkToplevel):
    """Ventana modal personalizada para confirmar la cancelación de la copia."""
    def __init__(self, parent, on_confirm_cancel, on_continue):
        super().__init__(parent)
        self.title("Confirmar cancelación")
        self.geometry("480x200")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.on_confirm_cancel = on_confirm_cancel
        self.on_continue = on_continue

        lbl = ctk.CTkLabel(
            self,
            text="Usted está cancelando el proceso de copia.\nLos archivos copiados hasta el momento quedan en disco.\nSi desea eliminarlos, deberá hacerlo manualmente.",
            font=("Arial", 13, "bold"),
            wraplength=440,
            justify="center"
        )
        lbl.pack(expand=True, pady=(20, 10))

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", pady=15, padx=20)

        btn_cancel = ctk.CTkButton(
            btn_frame, 
            text="Cancelar copia", 
            fg_color="red", 
            hover_color="#990000", 
            command=self._confirm
        )
        btn_cancel.pack(side="left", expand=True, padx=10)

        btn_continue = ctk.CTkButton(
            btn_frame, 
            text="Continuar copia", 
            fg_color="green", 
            hover_color="#006600", 
            command=self._resume
        )
        btn_continue.pack(side="right", expand=True, padx=10)

    def _confirm(self):
        self.destroy()
        self.on_confirm_cancel()

    def _resume(self):
        self.destroy()
        self.on_continue()


class ConflictDialog(ctk.CTkToplevel):
    """Ventana modal para resolver conflictos de archivos duplicados."""
    def __init__(self, parent, filename):
        super().__init__(parent)
        self.title("Conflicto de archivo")
        self.geometry("520x220")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.action = "cancel"
        self.apply_to_all = False

        lbl = ctk.CTkLabel(
            self, 
            text=f"El archivo ya existe en el destino:\n\n{filename}", 
            font=("Arial", 13, "bold"), 
            wraplength=480, 
            justify="center"
        )
        lbl.pack(expand=True, pady=(20, 10))

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", pady=10, padx=10)

        ctk.CTkButton(btn_frame, text="Reemplazar", fg_color="#B22222", hover_color="#8B0000", command=lambda: self.set_action("replace")).pack(side="left", expand=True, padx=5)
        ctk.CTkButton(btn_frame, text="Omitir", command=lambda: self.set_action("skip")).pack(side="left", expand=True, padx=5)
        ctk.CTkButton(btn_frame, text="Conservar ambos", fg_color="#228B22", hover_color="#006400", command=lambda: self.set_action("keep_both")).pack(side="left", expand=True, padx=5)

        self.chk_var = tk.BooleanVar(value=False)
        chk = ctk.CTkCheckBox(self, text="Aplicar a todos los conflictos restantes", variable=self.chk_var)
        chk.pack(pady=(0, 15))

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

        lbl_title = ctk.CTkLabel(self, text="Se copiarán los siguientes archivos:", font=("Arial", 13, "bold"))
        lbl_title.pack(pady=(15, 5), padx=20, anchor="w")

        # Recuadro deslizable para las rutas
        self.txt_files = ctk.CTkTextbox(self, font=("Consolas", 11))
        self.txt_files.pack(pady=5, padx=20, fill="both", expand=True)
        
        # Llenar el recuadro con los orígenes y bloquear edición
        for task in tasks:
            self.txt_files.insert("end", f"{task['src']}\n")
        self.txt_files.configure(state="disabled")

        lbl_dst = ctk.CTkLabel(self, text=f"En el directorio destino:\n{dst_dir}", font=("Arial", 12, "bold"), justify="left")
        lbl_dst.pack(pady=(10, 5), padx=20, anchor="w")

        lbl_params = ctk.CTkLabel(self, text=f"Parámetros seleccionados -> Algoritmo: {algo} | Hilos: {threads}", font=("Arial", 12))
        lbl_params.pack(pady=(0, 15), padx=20, anchor="w")

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", pady=10, padx=20)

        ctk.CTkButton(btn_frame, text="Cancelar", fg_color="#B22222", hover_color="#8B0000", command=self._cancel).pack(side="left", expand=True, padx=10)
        ctk.CTkButton(btn_frame, text="Iniciar copia", fg_color="green", hover_color="#006600", command=self._confirm).pack(side="right", expand=True, padx=10)

    def _confirm(self):
        self.confirmed = True
        self.destroy()

    def _cancel(self):
        self.destroy()


class CopyEngine:
    def __init__(self, update_callback, log_callback):
        self.update_callback = update_callback
        self.log_callback = log_callback
        self.stop_event = threading.Event()

    def copy_file(self, task: dict, algo: str, chunk_size: int = 1024 * 1024):
        src = Path(task["src"])
        dst = Path(task["dst"])
        
        if not src.exists():
            return "ERROR_SRC_NOT_FOUND", "", ""

        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src_size = src.stat().st_size
            written_bytes = dst.stat().st_size if dst.exists() else 0

            # Si el usuario pidió explícitamente "Reemplazar", forzamos inicio desde cero
            conflict_action = task.get("conflict_action")
            
            if conflict_action == "replace" or written_bytes > src_size:
                written_bytes = 0
                mode = "wb"
            else:
                mode = "ab" if written_bytes > 0 else "wb"

            # Copia reanudable en bloques
            if written_bytes < src_size:
                with open(src, "rb") as f_src, open(dst, mode) as f_dst:
                    f_src.seek(written_bytes)
                    while chunk := f_src.read(chunk_size):
                        if self.stop_event.is_set():
                            return "PAUSED", "", ""
                        f_dst.write(chunk)
                        written_bytes += len(chunk)
                        self.update_callback(len(chunk))

        except PermissionError:
            return "ERROR_PERMISSION", "", ""
        except OSError as e:
            # Captura archivos bloqueados en red, desconexiones o nombres inválidos
            return f"ERROR_IO: {e.strerror}", "", ""
        except Exception as e:
            return f"ERROR_UNKNOWN: {str(e)}", "", ""

        if self.stop_event.is_set():
            return "PAUSED", "", ""

        # Verificación de Integridad
        self.log_callback(f"Verificando hash ({algo}): {src.name}")
        src_hash = compute_hash(src, algo, stop_event=self.stop_event)
        dst_hash = compute_hash(dst, algo, stop_event=self.stop_event)

        if self.stop_event.is_set():
            return "PAUSED", "", ""

        # Si compute_hash falló devolviendo "", significa que el archivo se bloqueó justo después de copiarse
        if not src_hash or not dst_hash:
            return "ERROR_HASH_READ", "", ""

        if src_hash == dst_hash:
            return "SUCCESS", src_hash, dst_hash
        else:
            return "HASH_MISMATCH", src_hash, dst_hash


class CopiareApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("FIDELIS-Copiare - Copia y verificación de archivos")
        self.geometry("880x680")

        self.tasks = []  # Lista de dicts: {src, dst, size, status, src_hash, dst_hash}
        self.src_dir = None
        self.dst_dir = None
        self.total_bytes = 0
        self.copied_bytes = 0
        self.is_cancelled = False
        self.engine = CopyEngine(self.on_bytes_copied, self.log_message)

        self.build_ui()

        # Interceptar evento de cierre de ventana (X)
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        # Chequear sesión previa al iniciar
        self.after(200, self.check_previous_session)

    def build_ui(self):
        # Frame Superior: Botones de Selección
        top_frame = ctk.CTkFrame(self)
        top_frame.pack(fill="x", padx=10, pady=5)

        btn_add_files = ctk.CTkButton(top_frame, text="+ Agregar Archivos", command=self.add_files)
        btn_add_files.pack(side="left", padx=5, pady=5)
        ToolTip(btn_add_files, "Seleccione archivos sueltos para la copia")

        btn_add_folder = ctk.CTkButton(top_frame, text="+ Agregar Carpeta", command=self.add_folder)
        btn_add_folder.pack(side="left", padx=5, pady=5)
        ToolTip(btn_add_folder, "Seleccione directorios completos para la copia")

        btn_set_dst = ctk.CTkButton(top_frame, text="Seleccionar Destino", command=self.set_destination, fg_color="darkblue")
        btn_set_dst.pack(side="left", padx=5, pady=5)
        ToolTip(btn_set_dst, "Seleccione el directorio donde se alojará la copia")

        ctk.CTkButton(top_frame, text="Limpiar Todo", command=self.clear_all, fg_color="maroon").pack(side="right", padx=5, pady=5)

        # Recuadro informativo de Rutas (Origen y Destino)
        paths_frame = ctk.CTkFrame(self, fg_color="#1E1E1E")
        paths_frame.pack(fill="x", padx=10, pady=5)

        self.lbl_src = ctk.CTkLabel(paths_frame, text="Origen: (No seleccionado)", anchor="w", font=("Consolas", 11), text_color="#A0C4FF")
        self.lbl_src.pack(fill="x", padx=10, pady=(4, 2))

        self.lbl_dst = ctk.CTkLabel(paths_frame, text="Destino: (No seleccionado)", anchor="w", font=("Consolas", 11), text_color="#CAFFBF")
        self.lbl_dst.pack(fill="x", padx=10, pady=(2, 4))

        # Frame Opciones y Controles
        opt_frame = ctk.CTkFrame(self)
        opt_frame.pack(fill="x", padx=10, pady=5)

        lbl_hash = ctk.CTkLabel(opt_frame, text="Hash:")
        lbl_hash.pack(side="left", padx=5)
        
        hash_opts = ["XXHASH", "SHA-256", "CRC32"] if HAS_XXHASH else ["SHA-256", "CRC32"]
        self.cmb_hash = ctk.CTkOptionMenu(opt_frame, values=hash_opts, width=100)
        self.cmb_hash.pack(side="left", padx=5)

        hash_tooltip_text = (
            "Seleccione el algoritmo para la verificación de integridad:\n\n"
            "- xxhash: rápido\n"
            "- sha-256: lento, más seguro\n"
            "- CRC32: más rápido, menos seguro"
        )
        ToolTip(lbl_hash, hash_tooltip_text)
        ToolTip(self.cmb_hash, hash_tooltip_text)

        lbl_threads = ctk.CTkLabel(opt_frame, text="Hilos:")
        lbl_threads.pack(side="left", padx=(10, 5))
        
        self.cmb_threads = ctk.CTkOptionMenu(opt_frame, values=["1", "2", "4", "8"], width=60)
        self.cmb_threads.pack(side="left", padx=5)

        threads_tooltip_text = (
            "Seleccione la cantidad de tareas en paralelo.\n"
            "A más hilos, menor tiempo de copia.\n"
            "Depende de la capacidad del procesador: puede seleccionar 8 hilos,\n"
            "pero si su procesador tiene 2 núcleos, el programa trabajará sólo con 2 hilos."
        )
        ToolTip(lbl_threads, threads_tooltip_text)
        ToolTip(self.cmb_threads, threads_tooltip_text)

        # Botones de Proceso (Iniciar, Pausar, Cancelar)
        self.btn_start = ctk.CTkButton(opt_frame, text="Iniciar / Reanudar", command=self.start_process, fg_color="green")
        self.btn_start.pack(side="right", padx=5, pady=5)

        self.btn_pause = ctk.CTkButton(opt_frame, text="Pausar", command=self.pause_process, fg_color="orange", state="disabled")
        self.btn_pause.pack(side="right", padx=5, pady=5)

        self.btn_cancel = ctk.CTkButton(opt_frame, text="Cancelar copia", command=self.cancel_process, fg_color="#B22222", hover_color="#8B0000", state="disabled")
        self.btn_cancel.pack(side="right", padx=5, pady=5)

        # Consola de Registros / Logs
        self.textbox = ctk.CTkTextbox(self, font=("Consolas", 11))
        self.textbox.pack(fill="both", expand=True, padx=10, pady=5)
        self.textbox.tag_config("error_tag", foreground="#FF4D4D")
        self.textbox.tag_config("skip_tag", foreground="#AAAAAA")

        # Frame Barra de Progreso
        progress_frame = ctk.CTkFrame(self)
        progress_frame.pack(fill="x", padx=10, pady=10)

        self.progress_bar = ctk.CTkProgressBar(progress_frame)
        self.progress_bar.pack(fill="x", padx=10, pady=5)
        self.progress_bar.set(0)

        self.lbl_status = ctk.CTkLabel(progress_frame, text="Estado: Listo | 0 MB / 0 MB")
        self.lbl_status.pack(side="left", padx=10, pady=2)

    def log_message(self, msg: str):
        formatted_msg = f"[{time.strftime('%H:%M:%S')}] {msg}\n"
        if "ERROR:" in msg or "FALLÓ:" in msg or "ERROR" in msg:
            self.textbox.insert("end", formatted_msg, "error_tag")
        elif "OMITIDO:" in msg:
            self.textbox.insert("end", formatted_msg, "skip_tag")
        else:
            self.textbox.insert("end", formatted_msg)
        self.textbox.see("end")

    def add_files(self):
        files = filedialog.askopenfilenames(title="Seleccionar archivos")
        if not files:
            return

        # Si hay una selección anterior, reemplazarla por la nueva
        self.tasks.clear()
        self.textbox.delete("1.0", "end")

        first_parent = Path(files[0]).parent
        self.src_dir = first_parent
        self.lbl_src.configure(text=f"Origen: {first_parent} (Archivos individuales)")

        dst_base = self.dst_dir
        for f in files:
            p = Path(f)
            dst = (Path(dst_base) / p.name) if dst_base else None
            self.tasks.append({
                "src": str(p),
                "dst": str(dst) if dst else "",
                "rel": p.name,
                "size": p.stat().st_size,
                "status": "PENDING",
                "src_hash": "",
                "dst_hash": ""
            })
        self.save_session()
        self.update_totals()
        self.log_message(f"Se agregaron {len(files)} archivos.")

    def add_folder(self):
        folder = filedialog.askdirectory(title="Seleccionar carpeta origen")
        if not folder:
            return

        # Si hay una selección anterior, reemplazarla por la nueva
        self.tasks.clear()
        self.textbox.delete("1.0", "end")

        src_folder = Path(folder)
        self.src_dir = src_folder
        self.lbl_src.configure(text=f"Origen: {src_folder}")

        dst_base = self.dst_dir
        count = 0
        for p in src_folder.rglob("*"):
            if p.is_file():
                rel = p.relative_to(src_folder.parent)
                dst = (Path(dst_base) / rel) if dst_base else None
                self.tasks.append({
                    "src": str(p),
                    "dst": str(dst) if dst else "",
                    "rel": str(rel),
                    "size": p.stat().st_size,
                    "status": "PENDING",
                    "src_hash": "",
                    "dst_hash": ""
                })
                count += 1
        self.save_session()
        self.update_totals()
        self.log_message(f"Se agregó la carpeta '{src_folder.name}' ({count} archivos).")

    def set_destination(self):
        dst = filedialog.askdirectory(title="Seleccionar carpeta de destino")
        if not dst:
            return
        self.dst_dir = Path(dst)
        self.lbl_dst.configure(text=f"Destino: {self.dst_dir}")
        
        # Actualizar destinos en tareas pendientes
        for task in self.tasks:
            if not task["dst"]:
                task["dst"] = str(self.dst_dir / task["rel"])
        self.save_session()
        self.log_message(f"Carpeta destino establecida: {self.dst_dir}")

    def update_totals(self):
        """Calcula el progreso real validando si los archivos existen físicamente en el destino."""
        # Excluimos los SKIPPED del tamaño total a procesar
        self.total_bytes = sum(t["size"] for t in self.tasks if t["status"] != "SKIPPED")
        self.copied_bytes = 0
        for t in self.tasks:
            if t["status"] == "SKIPPED":
                continue

            dst_path = Path(t["dst"]) if t["dst"] else None
            
            # Si figuraba como SUCCESS pero el archivo en destino fue borrado manualmente
            if t["status"] == "SUCCESS" and (not dst_path or not dst_path.exists()):
                t["status"] = "PENDING"
                t["src_hash"] = ""
                t["dst_hash"] = ""

            if t["status"] == "SUCCESS":
                self.copied_bytes += t["size"]
            elif dst_path and dst_path.exists() and t.get("conflict_action") != "replace":
                self.copied_bytes += min(dst_path.stat().st_size, t["size"])

        total_mb = self.total_bytes / (1024 * 1024)
        copied_mb = self.copied_bytes / (1024 * 1024)
        fraction = (self.copied_bytes / self.total_bytes) if self.total_bytes > 0 else 0.0
        self.progress_bar.set(min(fraction, 1.0))
        self.lbl_status.configure(text=f"Estado: Listo | {copied_mb:.1f} MB / {total_mb:.1f} MB ({len(self.tasks)} archivos)")

    def clear_all(self):
        """Limpia todo el estado, rutas, consola y registros para iniciar un proceso nuevo."""
        self.tasks.clear()
        self.src_dir = None
        self.dst_dir = None
        self.copied_bytes = 0
        self.total_bytes = 0

        self.lbl_src.configure(text="Origen: (No seleccionado)")
        self.lbl_dst.configure(text="Destino: (No seleccionado)")

        self.progress_bar.set(0)
        self.textbox.delete("1.0", "end")
        self.update_totals()

        for f in [SESSION_FILE, TEMP_CSV_FILE]:
            if f.exists():
                try: f.unlink()
                except Exception: pass
        self.log_message("Estado limpiado completamente. Listo para nueva operación.")

    def save_session(self):
        """Guarda la sesión localmente en APP_DIR recortando si excede MAX_SESSION_ENTRIES."""
        tasks_to_save = []
        for t in self.tasks:
            t_copy = dict(t)
            if t_copy["status"] == "COPYING":
                t_copy["status"] = "PAUSED"
            tasks_to_save.append(t_copy)

        if len(tasks_to_save) > MAX_SESSION_ENTRIES:
            tasks_to_save = tasks_to_save[-MAX_SESSION_ENTRIES:]

        try:
            with open(SESSION_FILE, "w", encoding="utf-8") as f:
                json.dump({"src_dir": str(self.src_dir) if self.src_dir else "", "dst_dir": str(self.dst_dir) if self.dst_dir else "", "tasks": tasks_to_save}, f, indent=2, ensure_ascii=False)
        except Exception: pass
        self.write_csv_report(TEMP_CSV_FILE)

    def check_previous_session(self):
        """Carga sesión anterior si existe. Si el usuario la rechaza, se borra el archivo de sesión."""
        if SESSION_FILE.exists():
            try:
                with open(SESSION_FILE, "r", encoding="utf-8") as f: data = json.load(f)
                tasks = data.get("tasks", [])
                if tasks and any(t["status"] in ["PENDING", "PAUSED", "COPYING"] for t in tasks):
                    if messagebox.askyesno("Reanudar Sesión", "Se detectó una tarea inconclusa. ¿Desea reanudarla?"):
                        self.tasks = tasks
                        if data.get("src_dir"):
                            self.src_dir = Path(data["src_dir"])
                            self.lbl_src.configure(text=f"Origen: {self.src_dir}")
                        if data.get("dst_dir"):
                            self.dst_dir = Path(data["dst_dir"])
                            self.lbl_dst.configure(text=f"Destino: {self.dst_dir}")
                        self.textbox.delete("1.0", "end")
                        self.log_message("=== SESIÓN ANTERIOR CARGADA ===")
                        for t in self.tasks:
                            if t["status"] == "COPYING": t["status"] = "PAUSED"
                        self.update_totals()
                    else:
                        # Si el usuario responde NO, se descarta y elimina el log de sesión
                        SESSION_FILE.unlink(missing_ok=True)
                        TEMP_CSV_FILE.unlink(missing_ok=True)
                        self.log_message("Sesión anterior descartada por el usuario.")
            except Exception as e:
                self.log_message(f"Error cargando sesión anterior: {e}")

    def on_bytes_copied(self, count: int):
        self.copied_bytes += count
        if self.total_bytes > 0:
            fraction = min(self.copied_bytes / self.total_bytes, 1.0)
            self.progress_bar.set(fraction)
            copied_mb = self.copied_bytes / (1024 * 1024)
            total_mb = self.total_bytes / (1024 * 1024)
            self.lbl_status.configure(text=f"Copiando... | {copied_mb:.1f} MB / {total_mb:.1f} MB ({fraction*100:.1f}%)")

    def get_unique_filename(self, path: Path) -> Path:
        """Genera un nombre único agregando sufijo numérico si el archivo ya existe."""
        if not path.exists():
            return path
        counter = 1
        while True:
            new_path = path.parent / f"{path.stem} ({counter}){path.suffix}"
            if not new_path.exists():
                return new_path
            counter += 1

    def preflight_conflicts(self):
        """Escanea conflictos y pregunta al usuario antes de arrancar los hilos."""
        global_action = None

        for task in self.tasks:
            # Los pausados por reanudación de sesión asumen que el usuario quiere
            # reanudar (overwrite parcial), por lo que no disparamos alerta
            if task["status"] != "PENDING":
                continue

            dst_path = Path(task["dst"])
            if dst_path.exists():
                if global_action:
                    action = global_action
                else:
                    dialog = ConflictDialog(self, task["rel"])
                    self.wait_window(dialog)
                    action = dialog.action
                    if dialog.apply_to_all:
                        global_action = action

                if action == "skip":
                    task["status"] = "SKIPPED"
                    self.log_message(f"OMITIDO: {task['rel']}")
                elif action == "replace":
                    task["conflict_action"] = "replace"
                elif action == "keep_both":
                    new_dst = self.get_unique_filename(dst_path)
                    task["dst"] = str(new_dst)
                else: 
                    return False # El usuario apretó Cancelar
        
        self.update_totals() # Refrescar tamaños si hubo skips
        return True

    def start_process(self):
        if not self.tasks:
            messagebox.showwarning("Atención", "No hay archivos en la cola.")
            return
        if not hasattr(self, "dst_dir") or not self.dst_dir:
            messagebox.showwarning("Atención", "Selecciona primero una carpeta de destino.")
            return

        # --- VENTANA DE CONFIRMACIÓN antes de iniciar la copia
        num_threads = int(self.cmb_threads.get())
        algo = self.cmb_hash.get()
        
        dialog = ConfirmStartDialog(self, self.tasks, self.dst_dir, algo, num_threads)
        self.wait_window(dialog)
        
        if not dialog.confirmed:
            self.log_message("Inicio de copia cancelado por el usuario.")
            return

        # PASO CRÍTICO: Resolver conflictos antes de encolar
        if not self.preflight_conflicts():
            self.log_message("Proceso cancelado durante la evaluación de conflictos.")
            return

        self.is_cancelled = False
        self.engine.stop_event.clear()

        self.btn_start.configure(state="disabled")
        self.btn_pause.configure(state="normal")
        self.btn_cancel.configure(state="normal")
        
        num_threads = int(self.cmb_threads.get())
        algo = self.cmb_hash.get()

        threading.Thread(target=self.run_worker_pool, args=(num_threads, algo), daemon=True).start()

    def pause_process(self):
        self.engine.stop_event.set()
        self.log_message("Pausando tareas en curso...")
        self.save_session()
        self.btn_pause.configure(state="disabled")
        self.btn_start.configure(state="normal")

    def cancel_process(self):
        self.engine.stop_event.set()

        def confirm_cancel():
            self.is_cancelled = True
            self.log_message("PROCESO CANCELADO POR EL USUARIO. Los archivos transferidos se mantuvieron intactos.")
            self.save_session()
            self.btn_start.configure(state="normal")
            self.btn_pause.configure(state="disabled")
            self.btn_cancel.configure(state="disabled")

        def resume_copy():
            self.is_cancelled = False
            self.start_process()

        CancelConfirmationDialog(self, confirm_cancel, resume_copy)

    def run_worker_pool(self, num_threads: int, algo: str):

        queue = Queue()
        for i, task in enumerate(self.tasks):
            if task["status"] not in ["SUCCESS", "SKIPPED"]:
                queue.put((i, task))

        def worker():
            while not queue.empty() and not self.engine.stop_event.is_set():
                idx, task = queue.get()
                self.tasks[idx]["status"] = "COPYING"
                
                self.log_message(f"Copiando: {task['rel']}")
                status, s_hash, d_hash = self.engine.copy_file(task, algo)

                self.tasks[idx]["status"] = status
                self.tasks[idx]["src_hash"] = s_hash
                self.tasks[idx]["dst_hash"] = d_hash
                self.save_session()

                if status == "SUCCESS":
                    self.log_message(f"OK [Hash {algo} verificado]: {task['rel']}")
                elif status == "HASH_MISMATCH":
                    self.log_message(f"ERROR: Fallo de Integridad Hash en {task['rel']}")
                elif status == "PAUSED":
                    self.log_message(f"PAUSADO: {task['rel']}")
                elif status == "ERROR_NOT_FOUND":
                    self.log_message(f"ERROR: Archivo origen no encontrado: {task['rel']}")
                elif status == "ERROR_PERMISSION":
                    self.log_message(f"ERROR: Permiso denegado (lectura/escritura): {task['rel']}")
                elif status == "ERROR_HASH_READ":
                    self.log_message(f"ERROR: Archivo bloqueado durante validación Hash: {task['rel']}")
                elif status.startswith("ERROR"):
                    self.log_message(f"FALLÓ: {status} -> {task['rel']}")
                
                queue.task_done()

        threads = []
        for _ in range(num_threads):
            t = threading.Thread(target=worker, daemon=True)
            t.start()
            threads.append(t)

        for t in threads:
            t.join()

        self.btn_start.configure(state="normal")
        self.btn_pause.configure(state="disabled")
        self.btn_cancel.configure(state="disabled")
        
        if not self.engine.stop_event.is_set() and not self.is_cancelled:
            self.save_session()
            report_name = self.finalize_report_in_destination()

            # Contar la cantidad de errores o fallos de hash
            errores = sum(1 for t in self.tasks if "ERROR" in t["status"] or t["status"] == "HASH_MISMATCH")

            if errores > 0:
                self.log_message(f"--- Proceso Finalizado con {errores} error(es) ---")
                messagebox.showwarning(
                    "Completado con errores",
                    f"El proceso de copia finalizó, pero se encontraron {errores} archivo(s) con errores o sin acceso.\n\n"
                    f"Por favor, revise la columna 'Estado' en el reporte CSV guardado ({report_name}) para identificar los motivos."
                )
            else:
                self.log_message("--- Proceso Finalizado Exitosamente ---")
                messagebox.showinfo(
                    "Completado", 
                    f"Proceso de copia y verificación finalizado con éxito sin errores.\n"
                    f"El reporte CSV fue guardado en la carpeta destino como:\n{report_name}"
                )

    def write_csv_report(self, target_path: Path):
        try:
            # Obtener el algoritmo seleccionado actualmente (o fallback a MDA5)
            algo = self.cmb_hash.get() if hasattr(self, "cmb_hash") else "MDA5"

            with open(target_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["Origen", "Destino", "Tamaño (Bytes)", "Estado", f"Hash {algo} Origen", f"Hash {algo} Destino"])
                for t in self.tasks:
                    writer.writerow([t["src"], t["dst"], t["size"], t["status"], t["src_hash"], t["dst_hash"]])
        except Exception as e:
            print(f"Error escribiendo reporte CSV: {e}")

    def finalize_report_in_destination(self) -> str:
        if self.dst_dir and self.dst_dir.exists():
            timestamp = time.strftime("%Y%m%d%H%M%S")
            report_filename = f"reporte_copia_{timestamp}.csv"
            final_report_path = self.dst_dir / report_filename
            self.write_csv_report(final_report_path)
            self.log_message(f"Reporte final de integridad generado en: {final_report_path}")
            return report_filename
        return "reporte_copia.csv"

    def on_closing(self):
        if any(t["status"] in ["COPYING", "PENDING", "PAUSED"] for t in self.tasks):
            self.engine.stop_event.set()
            self.save_session()
        self.destroy()

if __name__ == "__main__":
    app = CopiareApp()
    app.mainloop()