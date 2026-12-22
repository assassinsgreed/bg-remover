"""Native Windows dialogs. Each runs in its own process, because Tk needs a main thread."""

import json
import subprocess
import sys
from pathlib import Path


def _run(**request):
    result = subprocess.run([sys.executable, "-m", "bgremover.dialogs"], input=json.dumps(request),
                            capture_output=True, text=True, encoding="utf-8",
                            cwd=Path(__file__).parent.parent)
    if result.returncode:
        raise RuntimeError(f"The save window failed to open: {result.stderr[-500:]}")
    return json.loads(result.stdout)


def ask_save_path(folder: str, name: str, extension: str, label: str) -> Path | None:
    answer = _run(action="save", folder=folder, name=name, extension=extension, label=label)
    return Path(answer) if answer else None


def ask_folder(folder: str) -> Path | None:
    answer = _run(action="folder", folder=folder)
    return Path(answer) if answer else None


def ask_sheet(folder: str, title: str) -> Path | None:
    answer = _run(action="sheet", folder=folder, title=title)
    return Path(answer) if answer else None


def confirm_replace(paths: list[Path]) -> bool:
    return _run(action="replace", paths=[str(path) for path in paths])


def _main():
    import ctypes
    import tkinter
    from tkinter import filedialog, messagebox

    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    request = json.load(sys.stdin)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)  # otherwise it opens behind the browser
    if request["action"] == "save":
        answer = filedialog.asksaveasfilename(
            parent=root, title="Save as", initialdir=request["folder"], initialfile=request["name"],
            defaultextension=request["extension"],
            filetypes=[(request["label"], "*" + request["extension"])])
    elif request["action"] == "folder":
        answer = filedialog.askdirectory(
            parent=root, title="Choose a folder for all images", initialdir=request["folder"], mustexist=True)
    elif request["action"] == "sheet":
        answer = filedialog.askopenfilename(
            parent=root, title=request["title"], initialdir=request["folder"],
            filetypes=[("PNG spritesheet", "*.png")])
    else:
        listing = "\n".join(request["paths"][:12])
        extra = len(request["paths"]) - 12
        if extra > 0:
            listing += f"\n...and {extra} more"
        answer = messagebox.askyesno(
            "Replace files?", f"These files already exist:\n\n{listing}\n\nReplace them?",
            parent=root, icon="warning", default="no")
    json.dump(answer or None if request["action"] != "replace" else bool(answer), sys.stdout)


if __name__ == "__main__":
    _main()
