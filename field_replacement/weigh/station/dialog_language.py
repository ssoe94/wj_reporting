"""Relabel open station dialogs without replacing input widgets or their variables."""

import tkinter as tk
from tkinter import font as tkfont

from .i18n import LANGUAGES, normalize_language, translate


def window_title(window, renderer, language):
    """Fit paired titles in the OS title bar without changing the client area."""
    other = "zh-CN" if language == "ko" else "ko"
    selected = renderer(language)
    alternate = renderer(other)
    proposed = f"{selected} · {alternate}"
    font = tkfont.nametofont("TkCaptionFont", root=window)
    width = max(window.winfo_width(), window.winfo_reqwidth(), 360)
    return (proposed if selected != alternate and font.measure(proposed) + 110 <= width
            else selected)


class DialogLanguage:
    """Attach an optional language menu and update only presentation callbacks."""

    def __init__(self, dialog, current, change, title):
        self.dialog = dialog
        self.current = current if callable(current) else lambda: current
        self.title = title
        self.refreshers = []
        self.menu = None
        if change is not None:
            bar = tk.Menu(dialog, tearoff=False)
            self.menu = tk.Menu(bar, tearoff=False)
            self.selected = tk.StringVar(dialog)
            for code, label in LANGUAGES.items():
                self.menu.add_radiobutton(label=label, variable=self.selected, value=code,
                                          command=lambda code=code: change(code))
            bar.add_cascade(menu=self.menu)
            self.bar = bar
            dialog.configure(menu=bar)
        dialog.refresh_language = self.refresh
        dialog.bind("<Destroy>", self.dispose, add="+")
        self.refresh()

    @property
    def language(self):
        return normalize_language(self.current())

    def refresh(self):
        language = self.language
        self.dialog.title(window_title(self.dialog, self.title, language))
        if self.menu is not None:
            self.selected.set(language)
            self.bar.entryconfigure(0, label=translate(language, "language"))
        for callback in self.refreshers:
            callback()

    def add(self, callback):
        self.refreshers.append(callback)
        callback()

    def widget(self, widget_type, parent, text, **options):
        widget = widget_type(parent, **options)
        self.add(lambda: widget.configure(text=text()))
        return widget

    def dispose(self, event):
        if event.widget is self.dialog:
            self.refreshers.clear()
            del self.dialog.refresh_language
            self.selected = None
