"""Simultaneous scanner card and the full trace/settings page."""
import tkinter as tk
from tkinter import ttk
from .i18n import FONTS

BG, INK, MUTED = "#eef3f8", "#172b45", "#596d85"
EXTERNAL = "#1f5fa8"

def build_scan_ui(app):
    family = FONTS[app.language]
    app.scan_static_widgets = []
    def label(parent, key=None, size=12, bold=False, **kw):
        widget = tk.Label(parent, bg=parent.cget("bg"), fg=INK,
            font=(family,size,"bold" if bold else "normal"), anchor="w", justify="left", **kw)
        if key:
            app.scan_static_widgets.append((widget,key))
            widget.configure(text=app.scan_trans(key))
        return widget
    def button(parent,key,command):
        widget=ttk.Button(parent,text=app.scan_trans(key),command=command)
        app.scan_static_widgets.append((widget,key))
        return widget

    app.scan_card=tk.Frame(app.production_center,bg="#f6fbff",padx=12,pady=8)
    app.scan_card.grid(row=0,column=1,rowspan=2,sticky="nsew",padx=(8,0))
    app.scan_card.pack_propagate(False)
    title_row=tk.Frame(app.scan_card,bg=app.scan_card.cget("bg"))
    title_row.pack(fill="x",pady=(0,5))
    app.scan_title_row=title_row
    app.scan_title_label=label(title_row,"scan",17,True)
    app.scan_title_label.pack(side="left")
    app.scan_connection_label=label(title_row,size=10,wraplength=290)
    app.scan_connection_label.pack(side="right",padx=(10,0))
    # Optional wireless receiver: shown connected/disconnected, never blocking.
    # Packed by place_scan_status() once the workflow has a status to show.
    app.scan_wireless_label=label(app.scan_card,size=10,wraplength=560)
    app.scan_wireless_status=None
    app.scan_cloud_display=("",MUTED)
    app.scan_card_short=False
    entry_frame=tk.Frame(app.scan_card,bg=app.scan_card.cget("bg"))
    entry_frame.pack(fill="x")
    app.scan_lane_var=tk.StringVar(value="A")
    app.scan_lane_box=ttk.Combobox(entry_frame,textvariable=app.scan_lane_var,values=("A","B"),state="readonly",width=3)
    app.scan_lane_box.pack(side="left",padx=(0,5))
    app.scan_input_var=tk.StringVar()
    app.scan_input=ttk.Entry(entry_frame,textvariable=app.scan_input_var,font=(family,15),width=10)
    app.scan_input.pack(side="left",fill="x",expand=True)
    app.scan_input.bind("<Return>",app.submit_keyboard_scan)
    app.scan_input.bind("<KeyPress>",app.observe_scan_key,add="+")
    app.scan_source_label=label(app.scan_card,"source",10)
    app.scan_source_label.pack(fill="x",pady=(2,3))
    result_row=tk.Frame(app.scan_card,bg=app.scan_card.cget("bg"))
    result_row.pack(fill="x",pady=(5,5))
    app.scan_result_label=label(result_row,size=18,bold=True,wraplength=280)
    app.scan_result_label.pack(fill="x")
    app.scan_barcode_label=label(result_row,size=11,wraplength=280)
    app.scan_barcode_label.pack(fill="x",pady=(2,0))
    totals=tk.Frame(app.scan_card,bg=app.scan_card.cget("bg"))
    totals.pack(fill="x")
    app.scan_count_label=label(totals,size=15,bold=True)
    app.scan_count_label.pack(side="left")
    app.scan_awaiting_label=label(totals,size=11)
    app.scan_awaiting_label.pack(side="right")
    summary_row=tk.Frame(app.scan_card,bg=app.scan_card.cget("bg"))
    summary_row.pack(fill="x",pady=(2,3))
    app.scan_ng_label=label(summary_row,size=11)
    app.scan_ng_label.pack(side="left")
    app.scan_cloud_label=label(summary_row,size=11,wraplength=290)
    app.scan_cloud_label.pack(side="right",padx=(8,0))
    app.scan_details_button=button(app.scan_card,"details",lambda:app.operator_notebook.select(app.scanning_page))
    app.scan_details_button.pack(fill="x",side="bottom",pady=(5,0))
    app.scan_history_caption=label(app.scan_card,"recent_history",12,True)
    app.scan_history_caption.pack(fill="x",pady=(5,4))
    history=tk.Frame(app.scan_card,bg=app.scan_card.cget("bg"))
    history.pack(fill="both",expand=True)
    history.columnconfigure(0,weight=1)
    history.rowconfigure(0,weight=1)
    style=ttk.Style(app.window)
    style.configure("ScanDetails.TButton",font=(family,11),padding=(6,3))
    app.scan_details_button.configure(style="ScanDetails.TButton")
    style.configure("ProductionScan.Treeview",font=(family,11),rowheight=30)
    style.configure("ProductionScan.Treeview.Heading",font=(family,10,"bold"))
    app.production_scan_history=ttk.Treeview(history,
        columns=("time","lane","barcode","result"),show="headings",height=4,
        style="ProductionScan.Treeview",selectmode="browse")
    for key,width in (("time",76),("lane",54),("barcode",200),("result",190)):
        app.production_scan_history.heading(key,text=app.scan_trans(key))
        app.production_scan_history.column(key,width=width,minwidth=width,
            stretch=key=="barcode",anchor="w")
    app.production_scan_history.tag_configure("ok",foreground="#087b68")
    app.production_scan_history.tag_configure("ext",foreground=EXTERNAL)
    app.production_scan_history.tag_configure("ng",foreground="#b42b3a")
    app.production_scan_history.grid(row=0,column=0,sticky="nsew")
    vertical=ttk.Scrollbar(history,orient="vertical",command=app.production_scan_history.yview)
    vertical.grid(row=0,column=1,sticky="ns")
    horizontal=ttk.Scrollbar(history,orient="horizontal",command=app.production_scan_history.xview)
    horizontal.grid(row=1,column=0,sticky="ew")
    app.production_scan_history.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)

    app.scanning_page=tk.Frame(app.operator_notebook,bg=BG)
    app.operator_notebook.insert(1,app.scanning_page,text=app.scan_trans("tab"))
    canvas=tk.Canvas(app.scanning_page,bg=BG,highlightthickness=0)
    scroll=ttk.Scrollbar(app.scanning_page,orient="vertical",command=canvas.yview)
    scroll.pack(side="right",fill="y"); canvas.pack(fill="both",expand=True)
    canvas.configure(yscrollcommand=scroll.set)
    page=tk.Frame(canvas,bg=BG,padx=16,pady=12)
    view=canvas.create_window((0,0),window=page,anchor="nw")
    canvas.bind("<Configure>",lambda e:canvas.itemconfigure(view,width=e.width))
    page.bind("<Configure>",lambda e:canvas.configure(scrollregion=canvas.bbox("all")))
    page.columnconfigure(0,weight=1);page.columnconfigure(1,weight=1)
    app.scan_day_label=label(page,size=12,bold=True)
    app.scan_day_label.grid(row=0,column=0,columnspan=2,sticky="ew",pady=(0,10))
    label(page,"scope",12,wraplength=1080).grid(row=1,column=0,columnspan=2,sticky="ew",pady=(0,10))
    serial=tk.Frame(page,bg="white",padx=14,pady=12)
    serial.grid(row=2,column=0,sticky="nsew",padx=(0,8))
    label(serial,"serial",16,True).pack(fill="x")
    ports=tk.Frame(serial,bg="white");ports.pack(fill="x",pady=8)
    app.scanner_port_vars={};app.scanner_port_boxes={}
    for lane in ("A","B","W"):
        if lane=="W":
            label(ports,"wireless_short",12).pack(side="left",padx=(0,5))
        else:
            label(ports,size=12,text=lane).pack(side="left",padx=(0,5))
        variable=tk.StringVar(value=app.scanner_preferences["ports"].get(lane,""))
        box=ttk.Combobox(ports,textvariable=variable,values=("",),width=8)
        box.pack(side="left",padx=(0,12))
        app.scanner_port_vars[lane]=variable;app.scanner_port_boxes[lane]=box
    app.wireless_enabled_var=tk.BooleanVar(value=app.scanner_preferences.get("wireless_enabled",True))
    wireless_check=tk.Checkbutton(serial,variable=app.wireless_enabled_var,command=app.toggle_wireless_scanner,
        bg="white",fg=INK,activebackground="white",anchor="w",font=(family,11),text=app.scan_trans("wireless_use"))
    app.scan_static_widgets.append((wireless_check,"wireless_use"))
    wireless_check.pack(fill="x")
    label(serial,"wireless_note",10,wraplength=450).pack(fill="x",pady=(0,8))
    app.scan_policy_var=tk.StringVar()
    app.scan_policy_box=ttk.Combobox(serial,textvariable=app.scan_policy_var,state="readonly",width=24)
    app.scan_policy_box.pack(fill="x",pady=(0,8))
    app.scan_policy_note=label(serial,size=10,wraplength=450)
    app.scan_policy_note.pack(fill="x",pady=(0,8))
    row=tk.Frame(serial,bg="white");row.pack(fill="x")
    button(row,"connect",app.connect_scanners).pack(side="left")
    button(row,"disconnect",app.stop_scanners).pack(side="left",padx=5)
    button(serial,"import_legacy",app.import_scanner_settings).pack(fill="x",pady=(8,0))
    app.scanner_diagnostics_label=label(serial,size=11,wraplength=470)
    app.scanner_diagnostics_label.pack(fill="x",pady=(8,0))

    cloud=tk.Frame(page,bg="white",padx=14,pady=12)
    cloud.grid(row=2,column=1,sticky="nsew")
    label(cloud,"cloud",16,True).pack(fill="x")
    label(cloud,"station",11).pack(fill="x",pady=(8,0))
    app.scan_station_id_var=tk.StringVar(value=app.scan_store.station_id if app.scan_store else "—")
    ttk.Entry(cloud,textvariable=app.scan_station_id_var,state="readonly",font=(family,12)).pack(fill="x",pady=(2,8))
    row=tk.Frame(cloud,bg="white");row.pack(fill="x")
    app.import_cloud_button=button(row,"import_cloud",app.import_render_connection)
    app.import_cloud_button.pack(side="left")
    app.retry_cloud_button=button(row,"retry",app.retry_render_upload)
    app.retry_cloud_button.pack(side="left",padx=(6,0))
    app.cloud_details_label=label(cloud,size=12,wraplength=470)
    app.cloud_details_label.pack(fill="x",pady=(10,5))
    label(cloud,"cloud_note",11,wraplength=470).pack(fill="x")

    actions=tk.Frame(page,bg=BG);actions.grid(row=3,column=0,columnspan=2,sticky="ew",pady=(12,8))
    label(actions,"history",16,True).pack(side="left")
    button(actions,"export",app.export_scan_history).pack(side="right")
    if app.preview_mode:
        button(actions,"preview_scan",app.scan_preview_label).pack(side="right",padx=6)
        button(actions,"preview_sample",app.create_scan_preview).pack(side="right")
    app.scan_history=ttk.Treeview(page,columns=("time","lane","barcode","result","job","source_column"),show="headings",height=8)
    for key,width in (("time",185),("lane",70),("barcode",280),("result",175),("job",240),("source_column",100)):
        app.scan_history.heading(key,text=app.scan_trans(key));app.scan_history.column(key,width=width,minwidth=60,stretch=key=="barcode")
    app.scan_history.tag_configure("ok",foreground="#087b68")
    app.scan_history.tag_configure("ext",foreground=EXTERNAL)
    app.scan_history.tag_configure("ng",foreground="#b42b3a")
    app.scan_history.grid(row=4,column=0,columnspan=2,sticky="ew")
    h=ttk.Scrollbar(page,orient="horizontal",command=app.scan_history.xview)
    h.grid(row=5,column=0,columnspan=2,sticky="ew");app.scan_history.configure(xscrollcommand=h.set)
    last_size=None
    def resize_card(event=None):
        nonlocal last_size
        dimensions=(app.scan_card.winfo_width(),app.scan_card.winfo_height(),app.language,
                    app.scan_connection_label.cget("text"),app.scan_ng_label.cget("text"))
        if dimensions==last_size:return
        last_size=dimensions
        width=max(180,dimensions[0]-24)
        family=FONTS[app.language]
        compact=dimensions[1]<550
        short=dimensions[1]<430
        for widget,size,bold in ((app.scan_title_label,15 if compact else 18,True),
                                 (app.scan_result_label,16 if compact else 20,True),
                                 (app.scan_count_label,12 if compact else 15,True),
                                 (app.scan_awaiting_label,10 if compact else 11,False),
                                 (app.scan_barcode_label,10 if compact else 12,False),
                                 (app.scan_ng_label,10 if compact else 11,False),
                                 (app.scan_connection_label,9 if compact else 10,False),
                                 (app.scan_wireless_label,9 if compact else 10,False),
                                 (app.scan_cloud_label,9 if compact else 10,False)):
            widget.configure(font=(family,size,"bold" if bold else "normal"))
        app.scan_connection_label.configure(wraplength=max(150,width-app.scan_title_label.winfo_reqwidth()-12))
        app.scan_cloud_label.configure(wraplength=max(140,width-app.scan_ng_label.winfo_reqwidth()-10))
        app.scan_wireless_label.configure(wraplength=width)
        app.scan_result_label.configure(wraplength=width*.45 if compact else width)
        app.scan_barcode_label.configure(wraplength=width*.52 if compact else width)
        app.scan_result_label.pack_configure(side="left" if compact else "top",fill="x")
        app.scan_barcode_label.pack_configure(side="right" if compact else "top",fill="x",pady=(0,0) if compact else (2,0))
        if compact:
            app.scan_source_label.pack_forget()
        elif not app.scan_source_label.winfo_manager():
            app.scan_source_label.pack(fill="x",pady=(2,3),before=result_row)
        # The same settings/history action is always available in the notebook.
        # At short heights, prioritize the actual rows over duplicate chrome.
        if short != app.scan_card_short:
            app.scan_card_short=short
            place_scan_status()
        # The wireless status line costs one row, so compact cards rely on the
        # table headings instead of the duplicate history caption.
        if short:
            app.scan_details_button.pack_forget()
        elif not app.scan_details_button.winfo_manager():
            app.scan_details_button.pack(fill="x",side="bottom",pady=(5,0),before=history)
        if compact:
            app.scan_history_caption.pack_forget()
        elif not app.scan_history_caption.winfo_manager():
            app.scan_history_caption.pack(fill="x",pady=(5,4),before=history)
        style.configure("ProductionScan.Treeview",font=(family,10 if compact else 11),rowheight=26 if compact else 30)
        style.configure("ProductionScan.Treeview.Heading",font=(family,10,"bold"))
        style.configure("ScanDetails.TButton",font=(family,11),padding=(6,3))
    def place_scan_status():
        """Wireless line under the title; on short cards it takes the cloud slot.

        The cloud/server state remains in the scan details tab, while the
        operator keeps seeing whether the optional receiver is disconnected.
        """
        wireless=app.scan_wireless_status
        inline=app.scan_card_short and wireless is not None
        if wireless is None or inline:
            app.scan_wireless_label.pack_forget()
        else:
            app.scan_wireless_label.configure(text=wireless[0],fg=wireless[1])
            if not app.scan_wireless_label.winfo_manager():
                app.scan_wireless_label.pack(fill="x",pady=(0,4),after=title_row)
        text,colour=wireless if inline else app.scan_cloud_display
        app.scan_cloud_label.configure(text=text,fg=colour)
    app.place_scan_status=place_scan_status
    app.fit_scan_card=resize_card
    app.scan_card.bind("<Configure>",resize_card)
