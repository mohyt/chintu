"""The Ataria setup as a window: the same questions as `chintu-desktop ataria init`, one at a time.

`WindowPrompter` stands in for the terminal prompter, so there is one list of questions. The interview
runs on its own thread and hands each question to the window; the window runs in its own process
(`chintu-desktop setup-window`), like the pairing window. Nothing is saved before the last question.
"""

import queue
import threading
from dataclasses import dataclass, field

from .pairing import ACCENT, BACKGROUND, MUTED, PANEL, TEXT


@dataclass
class Question:
    kind: str                 # "text", "choice", or "done"
    text: str
    current: str = ""
    options: tuple = ()
    notes: list = field(default_factory=list)      # what was said since the last question
    part: str = ""
    problem: str = ""


class WindowPrompter:
    """The interface of `chintu_ataria.setup.Prompter`; `exchange(question)` returns the answer."""

    def __init__(self, exchange):
        self.exchange = exchange
        self._notes, self._part = [], ""

    def say(self, text=""):
        self._notes += [line.strip() for line in str(text).splitlines() if line.strip()]

    def part(self, title, intro):
        self._part, self._notes = title, [intro]

    def heading(self, title, note=None):
        self._notes = [title + (": " + note if note else "")]

    def _ask(self, kind, text, current="", options=(), why=None, problem=""):
        notes = self._notes + ([why[:1].upper() + why[1:] + "."] if why else [])
        answer = self.exchange(Question(kind, text, str(current), tuple(options), notes, self._part, problem))
        if answer is None:
            raise EOFError("the window was closed")
        return answer

    def ask(self, question, current=None, required=False, check=None, why=None):
        value, problem = "" if current is None else str(current), ""
        while True:
            value = self._ask("text", question, value, why=why, problem=problem).strip()
            value = "" if value == "-" else value
            problem = "This one is needed." if required and not value else (check(value) if value and check else None) or ""
            if not problem:
                self._notes = []
                return value

    def choice(self, question, options, current=None, why=None):
        value = self._ask("choice", question, current or options[0], options, why)
        self._notes = []
        return value if value in options else options[0]

    def yes(self, question, current=True, why=None):
        return self.choice(question, ("Yes", "No"), "Yes" if current else "No", why) == "Yes"

    def items(self, question, current=(), why=None):
        value = self.ask(question + ", separated by commas", ", ".join(current), why=why)
        return [part.strip() for part in value.split(",") if part.strip()]


def run_setup(path, exchange):
    """The whole interview. Returns the text for the last page."""
    from chintu_ataria import setup
    prompter = WindowPrompter(exchange)
    try:
        saved = setup.init(path, prompter)
    except EOFError:
        return "Nothing was saved."
    except Exception as error:  # noqa: BLE001 - shown in the window, never a traceback
        return "Nothing was saved: %s" % error
    if saved is None:
        return "Nothing was saved."
    return ("Saved. If the Ataria engine is not running, choose Start Ataria engine in the Chintu menu.\n\n"
            "To check everything, run: chintu-desktop ataria doctor")


def show_window(path, run=run_setup):
    """Open the window and block until it is closed."""
    import tkinter as tk
    from tkinter import font as tkfont

    root = tk.Tk()
    root.title("Set up Ataria")
    root.configure(bg=BACKGROUND)
    root.geometry("620x460")
    root.minsize(520, 380)
    base = tkfont.nametofont("TkDefaultFont").actual()["family"]
    asked, answers = queue.Queue(), queue.Queue()

    def label(parent, size, colour, weight="normal"):
        return tk.Label(parent, text="", fg=colour, bg=BACKGROUND, font=(base, size, weight), wraplength=560, justify="left", anchor="w")

    part, notes, text, problem = label(root, 12, ACCENT), label(root, 12, MUTED), label(root, 17, TEXT, "bold"), label(root, 12, ACCENT)
    area, bar = tk.Frame(root, bg=BACKGROUND), tk.Frame(root, bg=BACKGROUND)
    part.pack(fill="x", padx=28, pady=(22, 4))
    notes.pack(fill="x", padx=28, pady=(0, 10))
    text.pack(fill="x", padx=28, pady=(0, 10))
    area.pack(fill="x", padx=28)
    problem.pack(fill="x", padx=28, pady=(6, 0))
    bar.pack(side="bottom", fill="x", padx=28, pady=20)

    def button(parent, words, action):
        return tk.Button(parent, text=words, command=action, highlightbackground=BACKGROUND, font=(base, 13), padx=12, pady=4)

    def answer(value):
        for child in (*area.winfo_children(), *bar.winfo_children()):
            child.destroy()
        answers.put(value)

    def show(question):
        for child in (*area.winfo_children(), *bar.winfo_children()):
            child.destroy()
        part.configure(text=question.part)
        notes.configure(text="\n".join(question.notes[-14:]))
        text.configure(text=question.text)
        problem.configure(text=question.problem)
        root.unbind("<Return>")
        if question.kind == "done":
            close = button(bar, "Close", root.destroy)
            close.pack(side="right")
            close.focus_set()
            return
        button(bar, "Cancel setup", root.destroy).pack(side="left")
        if question.kind == "choice":
            for option in question.options:
                widget = button(area, option, lambda value=option: answer(value))
                widget.pack(side="left", padx=(0, 10))
                if option == question.current:
                    widget.configure(default="active")
                    widget.focus_set()
                    root.bind("<Return>", lambda _event, value=option: answer(value))
            return
        entry = tk.Entry(area, font=(base, 15), bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
        entry.insert(0, question.current)
        entry.pack(fill="x", ipady=8)
        entry.focus_set()
        button(bar, "Next", lambda: answer(entry.get())).pack(side="right")
        root.bind("<Return>", lambda _event: answer(entry.get()))

    def exchange(question):
        asked.put(question)
        return answers.get()

    def work():
        asked.put(Question("done", run(path, exchange)))

    def poll():
        try:
            show(asked.get_nowait())
        except queue.Empty:
            pass
        root.after(40, poll)

    threading.Thread(target=work, name="ataria-setup", daemon=True).start()
    poll()
    root.lift()
    root.mainloop()
    answers.put(None)       # closed early: the interview ends without saving
