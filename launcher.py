import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText

import pyautogui

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "profiles.json"

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.03

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
GMEM_ZEROINIT = 0x0040
GHND = GMEM_MOVEABLE | GMEM_ZEROINIT

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL

user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL

user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL

user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HANDLE

kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p

kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
kernel32.GlobalUnlock.restype = wintypes.BOOL

kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
kernel32.GlobalFree.restype = wintypes.HANDLE


def load_profiles():
    if not CONFIG_FILE.exists():
        save_profiles({})
        return {}

    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_profiles(profiles):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(profiles, f, ensure_ascii=False, indent=2)


def clean_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def parse_explorer_groups(text):
    groups = []
    current_group = []

    for raw_line in text.splitlines():
        line = raw_line.strip()

        if line:
            current_group.append(line)
        else:
            if current_group:
                groups.append(current_group)
                current_group = []

    if current_group:
        groups.append(current_group)

    return groups


def explorer_groups_to_text(groups):
    blocks = []
    for group in groups:
        cleaned = [line.strip() for line in group if str(line).strip()]
        if cleaned:
            blocks.append("\n".join(cleaned))
    return "\n\n".join(blocks)


def get_explorer_groups(profile_data):
    groups = profile_data.get("explorer_groups")
    if isinstance(groups, list):
        normalized = []
        for group in groups:
            if isinstance(group, list):
                cleaned = [str(item).strip() for item in group if str(item).strip()]
                if cleaned:
                    normalized.append(cleaned)
        if normalized:
            return normalized

    old_tabs = profile_data.get("explorer_tabs", [])
    if isinstance(old_tabs, list):
        cleaned = [str(item).strip() for item in old_tabs if str(item).strip()]
        if cleaned:
            return [cleaned]

    return []


def split_app_line(line):
    parts = [part.strip() for part in line.split("||")]
    parts = [part for part in parts if part]

    if not parts:
        raise ValueError("Linha de app vazia.")

    return parts[0], parts[1:]


def path_exists(path_str):
    return Path(path_str).exists()


def get_profile_delays(profile_data):
    old_delay = int(profile_data.get("delay_ms", 1400))
    explorer_delay_ms = int(profile_data.get("explorer_delay_ms", max(750, old_delay // 2)))
    launch_delay_ms = int(profile_data.get("launch_delay_ms", 20))
    return explorer_delay_ms, launch_delay_ms


def copy_to_clipboard_windows(text, retries=6, retry_delay=0.05):
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    data = text + "\0"
    size = len(data) * ctypes.sizeof(ctypes.c_wchar)

    last_error = None

    for _ in range(retries):
        h_global = None

        if not user32.OpenClipboard(None):
            last_error = ctypes.get_last_error()
            time.sleep(retry_delay)
            continue

        try:
            if not user32.EmptyClipboard():
                raise RuntimeError(f"EmptyClipboard falhou. Código: {ctypes.get_last_error()}")

            h_global = kernel32.GlobalAlloc(GHND, size)
            if not h_global:
                raise RuntimeError(f"GlobalAlloc falhou. Código: {ctypes.get_last_error()}")

            locked_mem = kernel32.GlobalLock(h_global)
            if not locked_mem:
                kernel32.GlobalFree(h_global)
                h_global = None
                raise RuntimeError(f"GlobalLock falhou. Código: {ctypes.get_last_error()}")

            try:
                buffer = ctypes.create_unicode_buffer(data)
                ctypes.memmove(locked_mem, ctypes.addressof(buffer), size)
            finally:
                kernel32.GlobalUnlock(h_global)

            if not user32.SetClipboardData(CF_UNICODETEXT, h_global):
                kernel32.GlobalFree(h_global)
                h_global = None
                raise RuntimeError(f"SetClipboardData falhou. Código: {ctypes.get_last_error()}")

            h_global = None
            return

        except RuntimeError:
            last_error = ctypes.get_last_error()
            time.sleep(retry_delay)
        finally:
            user32.CloseClipboard()
            if h_global:
                kernel32.GlobalFree(h_global)

    raise RuntimeError(f"Não consegui escrever na clipboard do Windows. Código: {last_error}")


def wait_for_explorer_window(timeout=6):
    end_time = time.time() + timeout

    while time.time() < end_time:
        try:
            active = pyautogui.getActiveWindow()
            if active and active.title:
                return active
        except Exception:
            pass
        time.sleep(0.1)

    return None


def focus_window(win, tries=5):
    for _ in range(tries):
        try:
            if win is None:
                return False

            if getattr(win, "isMinimized", False):
                win.restore()
                time.sleep(0.15)

            win.activate()
            time.sleep(0.2)

            active = pyautogui.getActiveWindow()
            if active and active.title == win.title:
                return True
        except Exception:
            pass

        time.sleep(0.12)

    return False


def click_relative(win, rel_x, rel_y, clicks=1):
    x = int(win.left + rel_x)
    y = int(win.top + rel_y)
    pyautogui.click(x=x, y=y, clicks=clicks)


def click_explorer_content_area(win):
    rel_x = min(max(260, win.width // 2), win.width - 260)
    rel_y = min(160, max(120, win.height // 3))
    click_relative(win, rel_x, rel_y)
    time.sleep(0.06)


def focus_explorer_address_bar(win):
    if not focus_window(win):
        raise RuntimeError("Não consegui focar a janela do Explorador.")

    click_explorer_content_area(win)
    time.sleep(0.05)

    pyautogui.hotkey("alt", "d")
    time.sleep(0.16)

    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.06)


def paste_path_into_explorer(win, path):
    if not focus_window(win):
        raise RuntimeError("Não consegui focar a janela do Explorador.")

    focus_explorer_address_bar(win)

    copy_to_clipboard_windows(path)
    time.sleep(0.05)

    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.12)

    pyautogui.press("enter")


def get_plus_button_x(current_tab_count):
    if current_tab_count <= 1:
        return 340
    if current_tab_count == 2:
        return 650
    if current_tab_count == 3:
        return 960
    if current_tab_count == 4:
        return 1180

    base = 340
    step = 220
    return base + (current_tab_count - 1) * step


def click_new_tab_button(win, current_tab_count):
    if not focus_window(win):
        raise RuntimeError("Não consegui focar a janela do Explorador.")

    rel_x = get_plus_button_x(current_tab_count)
    rel_y = 18

    max_x = max(120, win.width - 40)
    rel_x = min(rel_x, max_x)

    click_relative(win, rel_x, rel_y)
    time.sleep(0.35)


def open_single_explorer_group(group_paths, explorer_delay_ms):
    valid_paths = [p for p in group_paths if str(p).strip()]
    if not valid_paths:
        return

    for path in valid_paths:
        if not path_exists(path):
            raise FileNotFoundError(f"Pasta não encontrada: {path}")

    first = valid_paths[0]
    subprocess.Popen(["explorer", first])

    if len(valid_paths) == 1:
        time.sleep(max(0.60, explorer_delay_ms / 1000.0))
        return

    time.sleep(max(1.4, explorer_delay_ms / 1000.0 + 0.45))

    explorer_window = wait_for_explorer_window(timeout=6)
    if explorer_window is None:
        raise RuntimeError("Não consegui obter a janela do Explorador para abrir os separadores.")

    if not focus_window(explorer_window):
        raise RuntimeError("Não consegui focar a janela do Explorador.")

    current_tab_count = 1

    for path in valid_paths[1:]:
        click_new_tab_button(explorer_window, current_tab_count)

        if not focus_window(explorer_window):
            raise RuntimeError("A janela do Explorador perdeu o foco.")

        time.sleep(0.10)
        paste_path_into_explorer(explorer_window, path)
        time.sleep(max(0.75, explorer_delay_ms / 1000.0))

        current_tab_count += 1


def open_all_explorer_groups(explorer_groups, explorer_delay_ms):
    for index, group in enumerate(explorer_groups):
        open_single_explorer_group(group, explorer_delay_ms)

        if index < len(explorer_groups) - 1:
            time.sleep(max(0.25, explorer_delay_ms / 1000.0 / 2))


def run_profile(profile_name, profile_data):
    explorer_delay_ms, launch_delay_ms = get_profile_delays(profile_data)

    explorer_groups = get_explorer_groups(profile_data)
    apps = profile_data.get("apps", [])
    files = profile_data.get("files", [])
    urls = profile_data.get("urls", [])
    commands = profile_data.get("commands", [])

    open_all_explorer_groups(explorer_groups, explorer_delay_ms)

    for line in apps:
        exe_path, args = split_app_line(line)
        if not path_exists(exe_path):
            raise FileNotFoundError(f"Aplicação não encontrada: {exe_path}")
        subprocess.Popen([exe_path, *args])
        if launch_delay_ms > 0:
            time.sleep(launch_delay_ms / 1000.0)

    for file_path in files:
        if not path_exists(file_path):
            raise FileNotFoundError(f"Ficheiro não encontrado: {file_path}")
        os.startfile(file_path)
        if launch_delay_ms > 0:
            time.sleep(launch_delay_ms / 1000.0)

    for url in urls:
        webbrowser.open(url)
        if launch_delay_ms > 0:
            time.sleep(launch_delay_ms / 1000.0)

    for command in commands:
        subprocess.Popen(command, shell=True)
        if launch_delay_ms > 0:
            time.sleep(launch_delay_ms / 1000.0)


class ProfileEditor(tk.Toplevel):
    def __init__(self, master, profiles, on_save, original_name=None):
        super().__init__(master)
        self.title("Perfil")
        self.geometry("980x780")
        self.minsize(860, 700)
        self.profiles = profiles
        self.on_save = on_save
        self.original_name = original_name

        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        data = profiles.get(original_name, {}) if original_name else {}
        explorer_delay_ms, launch_delay_ms = get_profile_delays(data)
        explorer_groups = get_explorer_groups(data)

        top = ttk.Frame(self, padding=12)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="Nome do perfil:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.name_var = tk.StringVar(value=original_name or "")
        ttk.Entry(top, textvariable=self.name_var).grid(row=0, column=1, sticky="ew")

        ttk.Label(top, text="Delay do Explorador (ms):").grid(row=1, column=0, sticky="w", pady=(8, 0), padx=(0, 8))
        self.explorer_delay_var = tk.StringVar(value=str(explorer_delay_ms))
        ttk.Entry(top, textvariable=self.explorer_delay_var).grid(row=1, column=1, sticky="ew", pady=(8, 0))

        ttk.Label(top, text="Delay de apps/PDFs/URLs (ms):").grid(row=2, column=0, sticky="w", pady=(8, 0), padx=(0, 8))
        self.launch_delay_var = tk.StringVar(value=str(launch_delay_ms))
        ttk.Entry(top, textvariable=self.launch_delay_var).grid(row=2, column=1, sticky="ew", pady=(8, 0))

        info = (
            "Explorador: cada bloco corresponde a uma janela.\n"
            "Dentro do mesmo bloco, cada linha é uma pasta.\n"
            "Blocos separados por linha em branco.\n\n"
            "Exemplo:\n"
            "C:\\Pasta1\n"
            "C:\\Pasta2\n"
            "C:\\Pasta3\n\n"
            "C:\\OutraPasta\n\n"
            "Apps: uma linha por app.\n"
            "Formato: caminho_do_exe || argumento1 || argumento2 ..."
        )
        ttk.Label(top, text=info, justify="left").grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))

        middle = ttk.Frame(self, padding=(12, 0, 12, 0))
        middle.grid(row=3, column=0, sticky="nsew")
        for i in range(2):
            middle.columnconfigure(i, weight=1)
        for i in range(3):
            middle.rowconfigure(i, weight=1)

        self.explorer_text = self._make_box(middle, 0, 0, "Janelas do Explorador (blocos separados por linha em branco)")
        self.apps_text = self._make_box(middle, 0, 1, "Apps")
        self.files_text = self._make_box(middle, 1, 0, "Ficheiros")
        self.urls_text = self._make_box(middle, 1, 1, "URLs")
        self.commands_text = self._make_box(middle, 2, 0, "Comandos")

        filler = ttk.Frame(middle)
        filler.grid(row=2, column=1, sticky="nsew")

        self.explorer_text.insert("1.0", explorer_groups_to_text(explorer_groups))
        self.apps_text.insert("1.0", "\n".join(data.get("apps", [])))
        self.files_text.insert("1.0", "\n".join(data.get("files", [])))
        self.urls_text.insert("1.0", "\n".join(data.get("urls", [])))
        self.commands_text.insert("1.0", "\n".join(data.get("commands", [])))

        bottom = ttk.Frame(self, padding=12)
        bottom.grid(row=4, column=0, sticky="ew")

        ttk.Button(bottom, text="Guardar", command=self.save).pack(side="left")
        ttk.Button(bottom, text="Cancelar", command=self.destroy).pack(side="left", padx=(8, 0))

        self.transient(master)
        self.grab_set()
        self.focus()

    def _make_box(self, parent, row, col, title):
        frame = ttk.LabelFrame(parent, text=title, padding=8)
        frame.grid(row=row, column=col, sticky="nsew", padx=6, pady=6)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        text = ScrolledText(frame, wrap="word", height=10)
        text.grid(row=0, column=0, sticky="nsew")
        return text

    def save(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Erro", "O perfil tem de ter um nome.", parent=self)
            return

        try:
            explorer_delay_ms = int(self.explorer_delay_var.get().strip())
            launch_delay_ms = int(self.launch_delay_var.get().strip())
            if explorer_delay_ms < 0 or launch_delay_ms < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Erro", "Os delays têm de ser inteiros >= 0.", parent=self)
            return

        explorer_groups = parse_explorer_groups(self.explorer_text.get("1.0", "end"))

        data = {
            "explorer_delay_ms": explorer_delay_ms,
            "launch_delay_ms": launch_delay_ms,
            "explorer_groups": explorer_groups,
            "apps": clean_lines(self.apps_text.get("1.0", "end")),
            "files": clean_lines(self.files_text.get("1.0", "end")),
            "urls": clean_lines(self.urls_text.get("1.0", "end")),
            "commands": clean_lines(self.commands_text.get("1.0", "end")),
        }

        if self.original_name and self.original_name != name:
            self.profiles.pop(self.original_name, None)

        self.profiles[name] = data
        save_profiles(self.profiles)
        self.on_save(name)
        self.destroy()


class LauncherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Setup Launcher")
        self.geometry("700x500")
        self.minsize(640, 420)

        self.profiles = load_profiles()
        self.running = False

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self, padding=12)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        ttk.Label(
            header,
            text="Perfis guardados",
            font=("Segoe UI", 15, "bold")
        ).grid(row=0, column=0, sticky="w")

        body = ttk.Frame(self, padding=(12, 0, 12, 0))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=0)
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)

        self.listbox = tk.Listbox(left, font=("Consolas", 12))
        self.listbox.grid(row=0, column=0, sticky="nsew")
        self.listbox.bind("<Double-Button-1>", lambda e: self.run_selected())

        scrollbar = ttk.Scrollbar(left, orient="vertical", command=self.listbox.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.listbox.config(yscrollcommand=scrollbar.set)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="ns", padx=(12, 0))

        self.run_btn = ttk.Button(right, text="Executar", width=18, command=self.run_selected)
        self.run_btn.pack(pady=(0, 8))

        self.new_btn = ttk.Button(right, text="Novo perfil", width=18, command=self.new_profile)
        self.new_btn.pack(pady=8)

        self.edit_btn = ttk.Button(right, text="Editar perfil", width=18, command=self.edit_selected)
        self.edit_btn.pack(pady=8)

        self.delete_btn = ttk.Button(right, text="Apagar perfil", width=18, command=self.delete_selected)
        self.delete_btn.pack(pady=8)

        self.refresh_btn = ttk.Button(right, text="Atualizar lista", width=18, command=self.refresh_profiles)
        self.refresh_btn.pack(pady=8)

        ttk.Button(right, text="Sair", width=18, command=self.destroy).pack(pady=(24, 0))

        footer = ttk.Frame(self, padding=12)
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)

        self.status_var = tk.StringVar(value="Pronto.")
        ttk.Label(footer, textvariable=self.status_var).grid(row=0, column=0, sticky="w")

        note = "Nota: durante a abertura automática das tabs do Explorador, não mexas no teclado/rato por alguns segundos."
        ttk.Label(footer, text=note).grid(row=1, column=0, sticky="w", pady=(6, 0))

        self.refresh_profiles()

    def refresh_profiles(self, selected_name=None):
        self.profiles = load_profiles()
        names = sorted(self.profiles.keys(), key=str.lower)

        self.listbox.delete(0, tk.END)
        for name in names:
            self.listbox.insert(tk.END, name)

        if names:
            index = 0
            if selected_name in names:
                index = names.index(selected_name)
            self.listbox.selection_set(index)
            self.listbox.activate(index)

    def get_selected_name(self):
        selection = self.listbox.curselection()
        if not selection:
            return None
        return self.listbox.get(selection[0])

    def set_running(self, running, status_text):
        self.running = running
        state = "disabled" if running else "normal"
        self.run_btn.config(state=state)
        self.new_btn.config(state=state)
        self.edit_btn.config(state=state)
        self.delete_btn.config(state=state)
        self.refresh_btn.config(state=state)
        self.status_var.set(status_text)

    def run_selected(self):
        if self.running:
            return

        name = self.get_selected_name()
        if not name:
            messagebox.showwarning("Aviso", "Seleciona um perfil primeiro.")
            return

        profile = self.profiles.get(name)
        if not profile:
            messagebox.showerror("Erro", "Perfil não encontrado.")
            return

        self.set_running(True, f"A executar perfil '{name}'...")

        def worker():
            try:
                run_profile(name, profile)
                self.after(0, self.finish_run_success, name)
            except Exception as e:
                error_text = str(e)
                self.after(0, self.finish_run_error, error_text)

        threading.Thread(target=worker, daemon=True).start()

    def finish_run_success(self, name):
        self.set_running(False, f"Perfil '{name}' executado com sucesso.")
        messagebox.showinfo("Concluído", f"O perfil '{name}' foi executado.")

    def finish_run_error(self, error_text):
        self.set_running(False, "Ocorreu um erro.")
        messagebox.showerror("Erro", error_text)

    def new_profile(self):
        ProfileEditor(self, self.profiles, self.refresh_profiles)

    def edit_selected(self):
        name = self.get_selected_name()
        if not name:
            messagebox.showwarning("Aviso", "Seleciona um perfil primeiro.")
            return
        ProfileEditor(self, self.profiles, self.refresh_profiles, original_name=name)

    def delete_selected(self):
        name = self.get_selected_name()
        if not name:
            messagebox.showwarning("Aviso", "Seleciona um perfil primeiro.")
            return

        ok = messagebox.askyesno("Confirmar", f"Queres apagar o perfil '{name}'?")
        if not ok:
            return

        self.profiles.pop(name, None)
        save_profiles(self.profiles)
        self.refresh_profiles()
        self.status_var.set(f"Perfil '{name}' apagado.")


if __name__ == "__main__":
    app = LauncherApp()
    app.mainloop()