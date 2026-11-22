"""Bilingual PART administration dialogs; never access printers or serial ports."""
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk

from .i18n import FONTS, normalize_language, translate, translate_text
from .part_catalog import FORM_FIELDS, SUPPORTED_MODELS
from .label_design_i18n import design_text
from ..native.label_designs import compatible_designs
from ..native.station_catalog import TEST_MODEL, TEST_PART_NO
from .ui_forms import scrollable_body
from .dialog_language import DialogLanguage


def _styles(parent, language):
    family = FONTS[normalize_language(language)]
    style = ttk.Style(parent)
    style.configure("PartManager.TLabel", font=(family, 14))
    style.configure("PartManager.TButton", font=(family, 14), padding=(14, 9))
    style.configure("PartManager.Treeview", font=(family, 14),
                    rowheight=tkfont.Font(parent, family=family, size=14).metrics("linespace") + 14)
    style.configure("PartManager.Treeview.Heading", font=(family, 14, "bold"))
    return family


def _restore_grab(parent):
    try:
        if parent.winfo_exists():
            parent.grab_set()
    except tk.TclError:
        pass


def _error_text(language, error):
    custom = {"SIDE_REQUIRED": "side_required", "SIDE_NOT_APPLICABLE": "side_not_applicable",
              "INVALID_LABEL_DESIGN": "invalid_design", "INVALID_MODEL": "invalid_model"}
    if getattr(error, "code", "") in custom:
        return design_text(language, custom[error.code])
    key = "part_error_" + str(getattr(error, "code", ""))
    detail = translate(language, key)
    if detail == key:
        detail = translate_text(language, str(error))
    field = getattr(error, "field", None)
    if field in FORM_FIELDS:
        name = design_text(language, "field" if field == "label_design" else "model_text") if field in ("label_design", "label_model_text") else translate(language, "part_field_" + field)
        detail = name + ": " + detail
    return detail


def request_part_password(parent, language, password_matches, *, change_language=None):
    """Return true only after the configured local management password matches."""
    dialog = tk.Toplevel(parent)
    locale = DialogLanguage(dialog, language, change_language,
                            lambda code: translate(code, "part_admin_password_title"))
    def tr(key, **values):
        return translate(locale.language, key, **values)
    family = _styles(parent, locale.language)
    locale.add(lambda: _styles(parent, locale.language))
    dialog.transient(parent)
    dialog.resizable(True, False)
    dialog.geometry(f"{min(570, parent.winfo_screenwidth() - 60)}x260")
    body = ttk.Frame(dialog, padding=24)
    body.pack(fill="both", expand=True)
    locale.widget(ttk.Label, body, lambda: tr("part_admin_password_prompt"), style="PartManager.TLabel").pack(anchor="w")
    entered = tk.StringVar(dialog)
    entry = ttk.Entry(body, textvariable=entered, show="*", font=(family, 16))
    entry.pack(fill="x", pady=18, ipady=5)
    locale.add(lambda: entry.configure(font=(FONTS[locale.language], 16)))
    accepted = False

    def unlock(_event=None):
        nonlocal accepted
        try:
            valid = password_matches(entered.get())
        except (ValueError, OSError):
            valid = False
        if not valid:
            messagebox.showerror(tr("part_admin_password_title"), tr("part_admin_password_error"), parent=dialog)
            entry.focus_set()
            entry.selection_range(0, "end")
            return
        accepted = True
        dialog.destroy()

    buttons = ttk.Frame(body)
    buttons.pack(fill="x")
    locale.widget(ttk.Button, buttons, lambda: tr("part_admin_unlock"), style="PartManager.TButton", command=unlock).pack(side="right")
    locale.widget(ttk.Button, buttons, lambda: tr("part_cancel"), style="PartManager.TButton", command=dialog.destroy).pack(side="right", padx=10)
    entry.bind("<Return>", unlock)
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    dialog.grab_set()
    entry.focus_set()
    parent.wait_window(dialog)
    return accepted


def _part_form(parent, store, language, on_saved, part=None, *, change_language=None):
    dialog = tk.Toplevel(parent)
    locale = DialogLanguage(dialog, language, change_language,
                            lambda code: translate(code, "part_form_edit" if part else "part_form_add"))
    def tr(key, **values):
        return translate(locale.language, key, **values)
    family = _styles(parent, locale.language)
    locale.add(lambda: _styles(parent, locale.language))
    dialog.transient(parent)
    dialog.resizable(True, True)
    body = scrollable_body(dialog, width=850, height=800)
    body.columnconfigure(1, weight=1)
    hint = "part_identity_locked" if part else "part_new_weight_hint"
    locale.widget(ttk.Label, body, lambda: tr(hint), wraplength=710, justify="left", style="PartManager.TLabel").grid(
        row=0, column=0, columnspan=2, sticky="ew", pady=(0, 16))
    variables = {}
    entries = {}
    design_display = tk.StringVar(dialog)
    variable_traces = []
    disposed = False
    for row, field in enumerate(FORM_FIELDS, start=1):
        value = getattr(part, field) if part else (SUPPORTED_MODELS[0] if field == "size" else "auto" if field == "label_design" else "")
        variables[field] = tk.StringVar(dialog, value=value)
        field_name = lambda field=field: design_text(locale.language, "field" if field == "label_design" else "model_text") if field in ("label_design", "label_model_text") else tr("part_field_" + field)
        locale.widget(ttk.Label, body, field_name, style="PartManager.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 20), pady=9)
        if field == "label_design":
            entry = ttk.Combobox(body, textvariable=design_display, state="readonly", font=(family, 16), width=26)
        elif field in ("size", "side"):
            values = SUPPORTED_MODELS if field == "size" else ("A", "B")
            entry = ttk.Combobox(body, textvariable=variables[field], values=values,
                                 state="disabled" if part and field == "size" else "readonly",
                                 font=(family, 16), width=26)
        else:
            entry = ttk.Entry(body, textvariable=variables[field], font=(family, 16), width=28,
                              state="readonly" if part and field == "part_no" else "normal")
        entry.grid(row=row, column=1, sticky="ew", pady=9, ipady=4)
        entries[field] = entry

    summary = ttk.Label(body, wraplength=710, justify="left", style="PartManager.TLabel")
    summary.grid(row=len(FORM_FIELDS) + 1, column=0, columnspan=2, sticky="ew", pady=(2, 10))
    preview = tk.Canvas(body, width=500, height=180, bg="white", highlightthickness=1,
                        highlightbackground="#bcc9d5")
    preview.grid(row=len(FORM_FIELDS) + 2, column=0, columnspan=2, sticky="ew", pady=(0, 10))

    def redraw_preview(*_args):
        if disposed:
            return
        from .label_preview import draw_label_preview
        draw_label_preview(preview, {field: variable.get().strip() for field, variable in variables.items()}, locale.language)

    def refresh_design_summary(*_args):
        if disposed:
            return
        chosen = variables["label_design"].get()
        text = design_text(locale.language, chosen + "_summary")
        if chosen == "auto":
            model = variables["size"].get()
            default = "vertical_ab" if model in ("55", "65") else "small_oled" if model == "OLED 55 - C7/97" else "small_standard"
            text += "\n" + design_text(locale.language, default + "_summary")
        text += "\n" + design_text(locale.language, "model_text_hint")
        summary.configure(text=text)
        redraw_preview()

    def refresh_model(*_args):
        if disposed:
            return
        model = variables["size"].get()
        if model in ("55", "65"):
            entries["side"].configure(state="readonly", values=("A", "B"))
        else:
            variables["side"].set("")
            entries["side"].configure(state="disabled", values=())
        choices = compatible_designs(model)
        if variables["label_design"].get() not in choices:
            variables["label_design"].set("auto")
        entries["label_design"].configure(values=tuple(design_text(locale.language, value) for value in choices))
        design_display.set(design_text(locale.language, variables["label_design"].get()))
        refresh_design_summary()

    def choose_design(_event=None):
        if disposed:
            return
        choices = compatible_designs(variables["size"].get())
        index = entries["label_design"].current()
        if 0 <= index < len(choices):
            variables["label_design"].set(choices[index])
            refresh_design_summary()

    def add_trace(variable, callback):
        variable_traces.append((variable, "write", variable.trace_add("write", callback)))

    add_trace(variables["size"], refresh_model)
    add_trace(variables["label_design"], refresh_design_summary)
    entries["label_design"].bind("<<ComboboxSelected>>", choose_design)
    for field, variable in variables.items():
        if field not in ("size", "label_design"):
            add_trace(variable, redraw_preview)
    preview.bind("<Configure>", redraw_preview)
    def localize_preview():
        family = FONTS[locale.language]
        for entry in entries.values():
            entry.configure(font=(family, 16))
        choices = compatible_designs(variables["size"].get())
        entries["label_design"].configure(values=tuple(design_text(locale.language, value) for value in choices))
        design_display.set(design_text(locale.language, variables["label_design"].get()))
        refresh_design_summary()

    refresh_model()
    locale.add(localize_preview)
    # Stable handles also let UI verification inspect actual form behavior.
    dialog.part_form_variables = variables
    dialog.part_form_entries = entries
    dialog.part_design_summary = summary
    dialog.part_design_preview = preview

    def dispose_form(event):
        nonlocal disposed, design_display
        if event.widget is not dialog or disposed:
            return
        disposed = True
        # Tcl variable callbacks outlive widgets unless explicitly removed.
        # Their closures retain this form's variables and Tk interpreter, so
        # remove them on the UI thread for every destruction path (including
        # destruction of the parent), before a worker's GC can find a cycle.
        for variable, mode, callback_name in variable_traces:
            try:
                variable.trace_remove(mode, callback_name)
            except tk.TclError:
                pass
        variable_traces.clear()
        variables.clear()
        entries.clear()
        design_display = None
        dialog.part_design_summary = None
        dialog.part_design_preview = None

    dialog.bind("<Destroy>", dispose_form, add="+")

    def close():
        dialog.destroy()
        _restore_grab(parent)

    def save():
        values = {field: variable.get().strip() for field, variable in variables.items()}
        try:
            if part is None:
                saved = store.add(values)
            else:
                fields = {key: value for key, value in values.items() if key not in ("size", "part_no")}
                saved = store.update((part.size, part.part_no), fields)
        except (ValueError, OSError, RuntimeError) as exc:
            messagebox.showerror(tr("part_operation_error"), _error_text(locale.language, exc), parent=dialog)
            field = getattr(exc, "field", None)
            if field in entries:
                entries[field].focus_set()
            return
        close()
        on_saved((saved.size, saved.part_no))

    buttons = ttk.Frame(body)
    buttons.grid(row=len(FORM_FIELDS) + 3, column=0, columnspan=2, sticky="ew", pady=(20, 4))
    locale.widget(ttk.Button, buttons, lambda: tr("part_save"), style="PartManager.TButton", command=save).pack(side="right")
    locale.widget(ttk.Button, buttons, lambda: tr("part_cancel"), style="PartManager.TButton", command=close).pack(side="right", padx=10)
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.bind("<Escape>", lambda _event: close())
    dialog.grab_set()
    entries["label_part_no" if part else "part_no"].focus_set()
    return dialog


def _confirm_delete(parent, language, part, on_delete, *, change_language=None):
    dialog = tk.Toplevel(parent)
    locale = DialogLanguage(dialog, language, change_language,
                            lambda code: translate(code, "part_delete_title"))
    def tr(key, **values):
        return translate(locale.language, key, **values)
    locale.add(lambda: _styles(parent, locale.language))
    dialog.transient(parent)
    dialog.resizable(True, True)
    body = scrollable_body(dialog, width=730, height=370)
    locale.widget(ttk.Label, body, lambda: tr("part_delete_body", model=part.size, part=part.part_no),
              style="PartManager.TLabel", wraplength=620, justify="left").pack(fill="x", pady=(0, 24))

    def close():
        dialog.destroy()
        _restore_grab(parent)

    def remove():
        close()
        on_delete()

    buttons = ttk.Frame(body)
    buttons.pack(fill="x")
    locale.widget(ttk.Button, buttons, lambda: tr("part_delete_confirm"), style="PartManager.TButton", command=remove).pack(side="right")
    locale.widget(ttk.Button, buttons, lambda: tr("part_cancel"), style="PartManager.TButton", command=close).pack(side="right", padx=10)
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.bind("<Escape>", lambda _event: close())
    dialog.grab_set()
    return dialog


def open_part_manager(parent, store, language, on_changed, *, change_language=None):
    """Open a modal manager; caller authenticates and pauses production first.

    Returns the Toplevel immediately. on_changed() runs after a stored change;
    closing this dialog does not resume production or modify any print ledger.
    """
    dialog = tk.Toplevel(parent)
    locale = DialogLanguage(dialog, language, change_language,
                            lambda code: translate(code, "part_manager_title"))
    def tr(key, **values):
        return translate(locale.language, key, **values)
    locale.add(lambda: _styles(parent, locale.language))
    dialog.transient(parent)
    width, height = min(1160, parent.winfo_screenwidth() - 60), min(780, parent.winfo_screenheight() - 110)
    dialog.geometry(f"{width}x{height}")
    dialog.minsize(min(width, 820), min(height, 450))
    body = ttk.Frame(dialog, padding=18)
    body.pack(fill="both", expand=True)
    locale.widget(ttk.Label, body, lambda: tr("part_manage_hint"), style="PartManager.TLabel", wraplength=1040).pack(anchor="w", pady=(0, 15))
    table_area = ttk.Frame(body)
    table_area.pack(fill="both", expand=True)
    table_area.columnconfigure(0, weight=1)
    table_area.rowconfigure(0, weight=1)
    columns = ("size", "part_no", "side", "color", "label_part_no", "revision")
    tree = ttk.Treeview(table_area, columns=columns, show="headings", selectmode="browse", style="PartManager.Treeview")
    tree.grid(row=0, column=0, sticky="nsew")
    for field, column_width in zip(columns, (160, 260, 100, 220, 230, 130)):
        key = "part_table_color" if field == "color" else "part_field_" + field
        locale.add(lambda field=field, key=key: tree.heading(field, text=tr(key)))
        tree.column(field, width=column_width, minwidth=column_width, stretch=True)
    vertical = ttk.Scrollbar(table_area, orient="vertical", command=tree.yview)
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal = ttk.Scrollbar(table_area, orient="horizontal", command=tree.xview)
    horizontal.grid(row=1, column=0, sticky="ew")
    tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    rows = {}

    def refresh(selected=None):
        parts = store.list_parts(include_test=False)
        tree.delete(*tree.get_children())
        rows.clear()
        for part in parts:
            if part.size == TEST_MODEL or part.part_no == TEST_PART_NO:
                continue
            iid = "part-" + str(len(rows))
            rows[iid] = part
            color = part.color_zh if locale.language == "zh-CN" else part.color_ko
            tree.insert("", "end", iid=iid, values=(part.size, part.part_no, part.side,
                                                    color, part.label_part_no, part.revision))
            if selected == (part.size, part.part_no):
                tree.selection_set(iid)
                tree.see(iid)
        selection_changed()

    def localize_rows():
        for iid, part in rows.items():
            tree.set(iid, "color", part.color_zh if locale.language == "zh-CN" else part.color_ko)

    locale.add(localize_rows)

    def publish_change(selected=None):
        try:
            refresh(selected)
            on_changed()
        except Exception:
            messagebox.showerror(tr("part_operation_error"), tr("part_refresh_failed"), parent=dialog)

    def selected_part():
        selected = tree.selection()
        return rows.get(selected[0]) if selected else None

    def edit():
        part = selected_part()
        if part is not None:
            _part_form(dialog, store, language, publish_change, part, change_language=change_language)

    def delete():
        part = selected_part()
        if part is None:
            return
        def remove():
            try:
                store.delete((part.size, part.part_no))
            except (ValueError, OSError, RuntimeError) as exc:
                messagebox.showerror(tr("part_operation_error"), _error_text(locale.language, exc), parent=dialog)
                return
            publish_change()
        _confirm_delete(dialog, language, part, remove, change_language=change_language)

    buttons = ttk.Frame(body)
    buttons.pack(fill="x", pady=(18, 0))
    locale.widget(ttk.Button, buttons, lambda: tr("part_add"), style="PartManager.TButton",
               command=lambda: _part_form(dialog, store, language, publish_change, change_language=change_language)).pack(side="left")
    edit_button = locale.widget(ttk.Button, buttons, lambda: tr("part_edit"), style="PartManager.TButton", command=edit)
    edit_button.pack(side="left", padx=10)
    delete_button = locale.widget(ttk.Button, buttons, lambda: tr("part_delete"), style="PartManager.TButton", command=delete)
    delete_button.pack(side="left")
    locale.widget(ttk.Button, buttons, lambda: tr("part_close"), style="PartManager.TButton", command=dialog.destroy).pack(side="right")

    def selection_changed(_event=None):
        state = "normal" if selected_part() is not None else "disabled"
        edit_button.configure(state=state)
        delete_button.configure(state=state)

    tree.bind("<<TreeviewSelect>>", selection_changed)
    tree.bind("<Double-1>", lambda _event: edit())
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    try:
        refresh()
    except (ValueError, OSError) as exc:
        dialog.destroy()
        raise exc
    dialog.grab_set()
    return dialog
