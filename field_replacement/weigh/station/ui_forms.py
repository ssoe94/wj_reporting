"""Scrollable setup forms for smaller Windows workstation displays."""
import tkinter as tk
from tkinter import ttk


def scrollable_body(dialog, width=780, height=680):
    dialog.geometry(f"{min(width, dialog.winfo_screenwidth()-60)}x{min(height, dialog.winfo_screenheight()-110)}")
    viewport = ttk.Frame(dialog)
    viewport.pack(fill="both", expand=True)
    scrollbar = ttk.Scrollbar(viewport, orient="vertical")
    scrollbar.pack(side="right", fill="y")
    canvas = tk.Canvas(viewport, highlightthickness=0, yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.configure(command=canvas.yview)
    body = ttk.Frame(canvas, padding=18)
    item = canvas.create_window((0, 0), window=body, anchor="nw")
    body.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
    return body
