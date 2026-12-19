"""Desktop path selection. Never enumerate the filesystem for the browser."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

from .runtime import command, external_env

KINDS = {"audio": "Seleccionar audio", "directory": "Seleccionar carpeta"}
AUDIO = "*.wav *.mp3 *.m4a *.aac *.flac *.ogg *.opus *.webm *.mp4 *.aiff *.wma"
UNAVAILABLE = "No se pudo abrir el selector del sistema. Escribe o pega la ruta."


def _dialog(kind):
    title = KINDS[kind]
    folder = kind == "directory"
    if sys.platform.startswith("linux"):
        zenity = shutil.which("zenity")
        if zenity:
            args = ["--directory"] if folder else ["--file-filter=Audio | " + AUDIO, "--file-filter=Todos | *"]
            return [zenity, "--file-selection", "--title=" + title, *args], True
        kde = shutil.which("kdialog")
        if kde:
            args = ["--getexistingdirectory"] if folder else ["--getopenfilename", ".", AUDIO + "|Audio\n*|Todos"]
            return [kde, "--title", title, *args], True
    if sys.platform == "darwin":
        choice = "choose folder" if folder else "choose file"
        script = ('try\nreturn POSIX path of (' + choice + ' with prompt "' + title +
                  '")\non error number -128\nreturn ""\nend try')
        return ["/usr/bin/osascript", "-e", script], True
    # Tk must run on the main thread of its own process, outside the HTTP worker.
    return command("voxbridge.path_picker", kind), False


def pick_path(kind):
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError("Tipo de selección no válido.")
    cmd, external = _dialog(kind)
    try:
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=300,
                                env=external_env() if external else None)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("El selector agotó el tiempo de espera. Vuelve a abrirlo.") from exc
    except OSError as exc:
        raise ValueError(UNAVAILABLE) from exc
    if external and sys.platform.startswith("linux") and result.returncode == 1 and not result.stdout:
        return None
    if result.returncode:
        raise ValueError(UNAVAILABLE)
    try:
        raw = result.stdout.decode("utf-8")
        selected = raw.removesuffix("\n") if external else json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise ValueError(UNAVAILABLE) from exc
    if not selected:
        return None
    if not isinstance(selected, str) or len(selected) > 4096 or any(ord(c) < 32 for c in selected):
        raise ValueError("La ruta seleccionada no es válida.")
    path = Path(selected)
    if not path.is_absolute() or not (path.is_dir() if kind == "directory" else path.is_file()):
        raise ValueError("Selecciona una carpeta existente." if kind == "directory" else
                         "Selecciona un archivo de audio existente.")
    return str(path)


def main():
    from tkinter import Tk, filedialog
    kind = sys.argv[1]
    root = Tk()
    root.withdraw()
    try:
        options = dict(parent=root, title=KINDS[kind])
        if kind == "directory":
            selected = filedialog.askdirectory(mustexist=True, **options)
        else:
            selected = filedialog.askopenfilename(filetypes=[("Audio", AUDIO), ("Todos", "*")], **options)
        print(json.dumps(selected or None))
    finally:
        root.destroy()


if __name__ == "__main__":
    main()
