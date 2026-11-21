"""Render the original operator widgets from the compact weigh controller."""

import csv
from decimal import Decimal
from pathlib import Path
import sqlite3
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from types import SimpleNamespace
from uuid import uuid4

from field_agent.protocol import SHANGHAI, event_time
from field_agent.weigh.reread import expected_lane
from field_agent.weigh.rules import CalibrationSession

from .i18n import FONTS, KO_KEYS, LANGUAGES, part_display, translate
from .drafts import draft_profile, draft_tuning
from .label_preview import draw_label_preview
from .scan_i18n import text as scan_text
from .station_ui import INK, MUTED, build_operator_ui


def number(value):
    return '—' if value is None else f'{Decimal(str(value)):,.3f}'


def show_time(value, full=False):
    if not value:
        return '—'
    return event_time(value).astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S' if full else '%H:%M:%S')


class OperatorWindow:
    """The device threads and durable queue remain owned by WeighApp."""

    def __init__(self, window, app, prefs, snapshot, action, stop):
        self.window, self.app, self.prefs = window, app, prefs
        self.snapshot, self.action, self.stop = snapshot, action, stop
        self.language = 'zh-CN' if prefs.get() == 'zh' else 'ko'
        self.recipes = app.settings.render_recipes
        self.parts = []
        for recipe in self.recipes.values():
            self.parts.append(SimpleNamespace(**recipe['part']))
        self.preview_mode = False
        self.message = self.trans('select_part')
        self.active_part = None
        self.scanner_preferences = {'ports': {}, **app.settings.devices.get('scanner', {})}
        self.scan_store = SimpleNamespace(station_id=app.store.ledger.station_id)
        self.scan_key_times = []
        self.scan_rows = []
        self.latest = {}
        self.history_signature = None
        self.display_signature = None
        self.session_submitted = app.state['submitted']
        self.session_measured = 0
        self.last_weigh_seq = (app.last_result or {}).get('seq')
        self.last_scan_seq = (app.last_reread or {}).get('seq')
        self.change_after_flush = False
        self.calibration_part = self.calibration = None
        self.pending_request = None
        self.maintenance = None
        self.initial_port = app.settings.devices.get('scale', {}).get('port', '')
        build_operator_ui(self, False, self.initial_port)
        self.static_widgets, self.font_widgets = self._widgets()
        self._select_product(app.store.product.profile.part_no)
        self.apply_language()
        self.scan_input.focus_set()
        self.window.after(150, self.tick)

    def tr(self, ko, zh):
        return zh if self.language == 'zh-CN' else ko

    def trans(self, key, **values):
        return translate(self.language, key, **values)

    def scan_trans(self, key, **values):
        return scan_text(self.language, key, **values)

    def _widgets(self):
        descriptions, fonts = [], []
        pending = [self.window]
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            keys = widget.keys()
            if 'text' in keys and str(widget.cget('text')) in KO_KEYS:
                descriptions.append((widget, KO_KEYS[str(widget.cget('text'))]))
            if 'font' in keys and any(name in str(widget.cget('font')) for name in FONTS.values()):
                actual = tkfont.Font(root=self.window, font=widget.cget('font')).actual()
                fonts.append((widget, actual['size'], actual['weight']))
        return descriptions, fonts

    def apply_language(self):
        family = FONTS[self.language]
        self.window.title(self.trans('app_title'))
        self.language_var.set(LANGUAGES[self.language])
        style = ttk.Style(self.window)
        for name, size, weight in (('TLabel', 12, 'normal'), ('TButton', 12, 'normal'),
                                   ('TCheckbutton', 12, 'normal'), ('TCombobox', 14, 'normal'),
                                   ('Treeview', 11, 'normal'), ('Treeview.Heading', 11, 'bold')):
            style.configure(name, font=(family, size, weight))
        self.window.option_add('*TCombobox*Listbox.font', (family, 15))
        for widget, size, weight in self.font_widgets:
            widget.configure(font=(family, size, weight))
        for widget, key in self.static_widgets + self.operator_static_widgets:
            widget.configure(text=self.trans(key))
        for widget, key in self.scan_static_widgets:
            widget.configure(text=self.scan_trans(key))
        for pane, title in ((self.production_page, self.trans('operator_production_tab')),
                            (self.management_page, self.trans('operator_manage_tab')),
                            (self.scanning_page, self.scan_trans('tab'))):
            self.operator_notebook.tab(pane, text=title)
        for column, key in zip(self.history['columns'], ('time', 'result', 'PART', 'net_weight', 'quantity', 'details')):
            self.history.heading(column, text=self.trans(key))
        for tree in (self.scan_history, self.production_scan_history):
            for column in tree['columns']:
                tree.heading(column, text=self.scan_trans(column))
        for column, key in self.queue_heading_keys.items():
            self.queue_tree.heading(column, text=self.trans(key))
        self.source_display_var.set(self.tr('USB 저울', 'USB 电子秤'))
        self.station_title.configure(text=self.scan_trans('title'))
        self.auto_connect_status.configure(text=self.trans('device_auto_connect'))
        no_hardware = self.app.settings.mode != 'production'
        self.output_banner.configure(text=self.trans('simulation_banner' if no_hardware else 'auto_mode_banner'),
                                     bg='#dceaf9' if no_hardware else '#deeee9',
                                     fg='#205a91' if no_hardware else '#087b68')
        for widget in (self.source_box, self.port_box, self.scan_policy_box, *self.scanner_port_boxes.values()):
            widget.configure(state='disabled')
        self.scan_policy_note.configure(text=self.scan_trans('channel_policy'))
        self.scan_policy_box.configure(values=(self.scan_trans('any'), self.scan_trans('handoff')))
        self.scan_policy_box.current(0 if self.unified() else 1)
        part = self.selected_part()
        self.model_changed()
        if part in self.part_options:
            self.part_box.current(self.part_options.index(part))
        self.display_signature = self.history_signature = None
        self.update_view(self.snapshot())

    def change_language(self):
        selection = next((key for key, label in LANGUAGES.items() if self.language_var.get() == label), self.language)
        try:
            self.prefs.set('zh' if selection == 'zh-CN' else 'ko')
        except OSError:
            self._error()
        else:
            self.language = selection
        self.apply_language()

    def selected_part(self):
        i = self.part_box.current()
        return self.part_options[i] if 0 <= i < len(getattr(self, 'part_options', [])) else None

    def _select_product(self, part_no):
        part = next(part for part in self.parts if part.part_no == part_no)
        self.model_var.set(part.size)
        self.model_changed()
        self.part_box.current(self.part_options.index(part))

    def model_changed(self):
        parts = [part for part in self.parts if part.size == self.model_var.get()]
        self.part_options = parts
        self.part_box.configure(values=tuple(part_display(part, self.language) for part in parts))
        if parts:
            self.part_box.current(0)
        else:
            self.part_var.set('')

    def remember_part_selection(self):
        pass

    def part_selected(self):
        part = self.selected_part()
        if (self.active_part is None and part is not None
                and not self._act('product', {'part_no': part.part_no})):
            self._select_product(self.app.store.product.profile.part_no)

    def _error(self):
        messagebox.showerror(self.trans('settings_error'), self.trans('operator_review_hint'), parent=self.window)

    def _act(self, name, information=None):
        try:
            self.action(name, information or {})
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            self._error()
            return False
        return True

    def start_work(self):
        part = self.selected_part()
        if part and self._act('product', {'part_no': part.part_no}):
            self.active_part = part
            self.app.set_operator_active(True)
            self.scan_input.focus_set()

    def show_model_selection(self):
        if not self.locked():
            self._select_model()
        elif self.latest.get('queue', {}).get('partial'):
            self.finish_queued_labels(change_model=True)

    def _select_model(self):
        self.app.set_operator_active(False)
        self.active_part = None
        self.change_after_flush = False

    def locked(self):
        queue = self.latest.get('queue', {})
        return any(queue.get(key) for key in ('waiting', 'dispatching', 'uncertain'))

    def toggle_operator_pause(self):
        if self.calibration_part is not None:
            self.calibration_part = self.calibration = None
            self._select_model()
            self.display_signature = None
            return
        queue = self.latest.get('queue', {})
        self._act('resume' if queue.get('paused') else 'pause')

    def toggle_queue_dispatch(self):
        self.toggle_operator_pause()

    def finish_queued_labels(self, change_model=False):
        prompt = self.tr('마지막 미완성 행을 인쇄할까요?', '是否打印未满的最后一排？')
        if (messagebox.askyesno(self.trans('queue_flush_remaining'), prompt, parent=self.window)
                and self._act('flush') and change_model):
            self.change_after_flush = True
            self.app.set_operator_active(False)

    def cancel_waiting_queue(self):
        count = self.latest.get('queue', {}).get('waiting', 0)
        if messagebox.askyesno(self.trans('queue_cancel_waiting'), self.trans('queue_cancel_confirm', count=count),
                               parent=self.window):
            self._act('cancel_waiting')

    def confirm_queue_printer_clear(self):
        if messagebox.askyesno(self.trans('queue_clear_gate'), self.trans('queue_clear_gate_confirm'),
                               parent=self.window):
            self._act('peel')

    def open_batch_review(self):
        queue = self.latest.get('queue', {})
        ids = queue.get('uncertain_ids') or ()
        if not ids:
            return
        with self.app.store.ledger.read() as conn:
            rows = conn.execute('SELECT barcode FROM weigh_jobs WHERE row_id=? ORDER BY sequence', (ids[0],)).fetchall()
        text = self.trans('batch_review_instructions') + '\n\n' + '\n'.join(row['barcode'] for row in rows)
        amount = simpledialog.askinteger(self.trans('batch_review'), text, minvalue=0, maxvalue=len(rows),
                                         parent=self.window)
        if amount is not None:
            self._act('acknowledge', {'job_id': ids[0], 'confirmed_quantity': amount})

    def _approved_settings(self):
        messagebox.showinfo(self.trans('operator_device_section'),
                            self.tr('승인된 설정을 사용 중입니다. 변경은 작업을 끝내고 유지보수 담당자가 수행합니다.',
                                    '正在使用已批准的设置。请结束作业，由维护人员更改。'), parent=self.window)

    def begin_operator_calibration(self):
        part = self.active_part or self.selected_part()
        if not part or self.locked():
            return
        self.app.set_operator_active(False)
        self.calibration_part, self.calibration = part, None
        self.active_part = part
        self.operator_notebook.select(self.production_page)
        self.display_signature = None

    def capture(self):
        if self.calibration_part is None:
            return
        state = self.app.snapshot()
        weight = state['weight_g']
        if weight is None or not state['stable'] or state['storage_error']:
            self._error()
            return
        part = self.calibration_part
        try:
            if self.calibration is None:
                if not state['empty']:
                    raise ValueError('Wait for an empty scale')
                self.calibration = CalibrationSession(part.size, part.part_no, weight)
            else:
                self.calibration.record(self.calibration.next_quantity, weight)
                if self.calibration.next_quantity is None:
                    profile = self.calibration.finish()
                    path = draft_profile(self.app.settings.data, profile)
                    self.calibration_part = self.calibration = None
                    self._select_model()
                    self._draft_saved(path)
        except (ValueError, OSError):
            if self.calibration is not None and self.calibration.next_quantity is None:
                self.calibration = None
            messagebox.showwarning(self.trans('operator_register_weight'),
                self.tr('빈 저울, 수량 및 중량 일관성을 확인하세요. 적용된 설정은 그대로입니다.',
                        '请确认空秤、数量和称重一致性。已应用的设置保持不变。'), parent=self.window)
        self.display_signature = None

    recalibrate = begin_operator_calibration
    apply_demo = begin_operator_calibration

    def _draft_saved(self, path):
        messagebox.showinfo(self.trans('operator_device_section'),
            self.tr('검토용 설정을 저장했습니다. 유지보수 담당자가 승인 후 적용합니다.',
                    '已保存待审核设置。维护人员批准后可应用。') + '\nsetting-drafts/' + path.name,
            parent=self.window)

    def open_hardware_settings(self):
        self._approved_settings()
        self.open_maintenance()

    def open_maintenance(self):
        if self.maintenance is not None and self.maintenance.winfo_exists():
            self.maintenance.lift()
            return
        dialog = self.maintenance = tk.Toplevel(self.window)
        dialog.title(self.trans('operator_device_section'))
        dialog.geometry('710x310')
        table = ttk.Treeview(dialog, columns=('lane', 'port', 'received', 'first'), show='headings', height=3)
        for key, label, width in (
            ('lane', self.scan_trans('lane'), 85), ('port', 'COM', 90),
            ('received', self.scan_trans('time'), 200),
            ('first', self.tr('첫 바이트', '首字节'), 150),
        ):
            table.heading(key, text=label)
            table.column(key, width=width)
        table.pack(fill='x', padx=12, pady=12)
        controls = ttk.Frame(dialog, padding=12)
        controls.pack(fill='x')
        lane = ttk.Combobox(controls, values=('A', 'B', 'W'), state='readonly', width=6)
        lane.current(0)
        lane.pack(side='left', padx=(0, 8))
        choice = ttk.Combobox(controls, state='readonly', width=26)
        choice.pack(side='left')
        notice = ttk.Label(dialog, padding=12, wraplength=680)
        notice.pack(fill='x')
        binding = {'revision': None, 'choices': []}

        def refresh(_event=None):
            status = self.snapshot().get('weigh', {}).get('scanner_lanes', {})
            lanes = status.get('lanes', {})
            rows = [(key, item.get('port') or '—', show_time(item.get('last_receive_at'), True),
                     self.tr('수신 확인', '已接收') if item.get('first_byte_received') else
                     self.tr('수신 대기', '等待接收') if item.get('port_open') else '—')
                    for key, item in lanes.items()]
            self._table(table, rows)
            choices = [(item['id'], item['port']) for item in lanes.get(lane.get(), {}).get('choices', ())]
            choices.extend((('default', self.tr('설치 기본값', '安装默认值')),
                            ('unassigned', self.tr('레인 해제', '取消分配'))))
            labels = tuple(label for _, label in choices)
            if tuple(choice['values']) != labels:
                choice.configure(values=labels)
                choice.set('')
            binding.update(revision=status.get('revision'), choices=choices)
            notice.configure(text=self.tr('시도 기록은 data/logs 폴더의 scanner_attempt 항목입니다.',
                                          '扫码尝试记录位于 data/logs 文件夹中的 scanner_attempt 条目。'))

        def save():
            index = choice.current()
            if index < 0 or not binding['revision']:
                return
            if messagebox.askyesno(self.trans('operator_device_section'),
                self.tr('라벨이 지나가지 않을 때 지정하세요. 스캐너가 잠시 다시 연결됩니다.',
                        '请在没有标签经过时保存通道分配。扫码枪将短暂重连。'), parent=dialog):
                self._act('scanner_lane', {'lane': lane.get(), 'choice': binding['choices'][index][0],
                                           'revision': binding['revision']})
                refresh()

        ttk.Button(controls, text=self.tr('지정 저장', '保存分配'), command=save).pack(side='left', padx=8)
        ttk.Button(controls, text=self.tr('새로고침', '刷新'), command=refresh).pack(side='right')
        lane.bind('<<ComboboxSelected>>', refresh)
        refresh()

    def auto_connect_all_devices(self):
        self.auto_connect_status.configure(text=self.tr('자동 재연결 상태 확인', '查看自动重连状态'))
        self.operator_notebook.select(self.scanning_page)

    def open_print_tuning(self):
        part = self.active_part or self.selected_part()
        if part is None or self.locked():
            return
        self._select_model()
        recipe = self.recipes[part.part_no]['config']
        labels = (
            self.tr('인쇄 농도', '打印浓度'), self.tr('바코드 너비 (%)', '条码宽度 (%)'),
            self.tr('가로 X (mm)', '横向 X (mm)'), self.tr('세로 Y (mm)', '纵向 Y (mm)'),
        )
        dialog = tk.Toplevel(self.window)
        dialog.title(self.tr('인쇄 조절', '打印调整'))
        dialog.transient(self.window)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=20)
        body.pack(fill='both', expand=True)
        configured = (recipe.get('zpl_darkness', 6), recipe.get('barcode_width_by_model', {}).get(part.size, 100),
                      recipe.get('print_offset_x_mm', '0'), recipe.get('print_offset_y_mm', '0'))
        inputs = [tk.StringVar(value=str(value)) for value in configured]
        for row, (caption, value) in enumerate(zip(labels, inputs)):
            ttk.Label(body, text=caption).grid(row=row, column=0, sticky='w', pady=5)
            if row == 1:
                widget = ttk.Combobox(body, values=('100', '120'), state='readonly', textvariable=value, width=8)
            else:
                widget = ttk.Spinbox(body, from_=0 if row == 0 else -10, to=30 if row == 0 else 10,
                                     increment=1 if row == 0 else 0.1, textvariable=value, width=9)
            widget.grid(row=row, column=1, padx=(12, 0), sticky='e')

        def save():
            try:
                path = draft_tuning(self.app.settings.data, part.size, int(inputs[0].get()), int(inputs[1].get()),
                                    (inputs[2].get(), inputs[3].get()))
            except (OSError, ValueError):
                self._error()
                return
            dialog.destroy()
            self._draft_saved(path)

        ttk.Button(body, text=self.trans('operator_part_manager'), command=self.open_part_manager).grid(
            row=4, column=0, sticky='w', pady=(12, 0))
        ttk.Button(body, text=self.tr('검토용 저장', '保存待审核设置'), command=save).grid(
            row=4, column=1, sticky='e', pady=(12, 0))

    def open_part_manager(self):
        part = self.active_part or self.selected_part()
        if part is None:
            return
        dialog = tk.Toplevel(self.window)
        dialog.title(self.trans('operator_part_manager'))
        ttk.Label(dialog, text=part.part_no, padding=8).pack(anchor='w')
        canvas = tk.Canvas(dialog, width=540, height=220, background='white', highlightthickness=0)
        canvas.pack(fill='both', expand=True)
        data = self.recipes[part.part_no]['part']
        canvas.bind('<Configure>', lambda _: draw_label_preview(canvas, data, self.language))
        ttk.Label(dialog, text=self.tr('승인 설정 보기', '查看已批准的设置'), padding=8).pack(anchor='w')

    def _source_selected(self):
        self._approved_settings()

    change_source = auto_connect_all_devices
    connect_scanners = open_maintenance
    import_scanner_settings = open_maintenance
    stop_scanners = open_maintenance
    toggle_wireless_scanner = open_maintenance

    def import_render_connection(self):
        self._approved_settings()

    def retry_render_upload(self):
        self.open_maintenance()

    def toggle_sound(self):
        self.audio_label.configure(text=self.trans('buzzer_waiting' if self.sound_var.get() else 'buzzer_muted'))

    def sound(self, _kind):
        if self.sound_var.get():
            self.window.bell()

    def observe_scan_key(self, event):
        if len(event.char) == 1 and event.char.isprintable():
            self.scan_key_times.append(monotonic())
            self.scan_key_times = self.scan_key_times[-256:]

    def submit_keyboard_scan(self, _event=None):
        barcode = self.scan_input_var.get().strip()
        times = self.scan_key_times
        if not barcode:
            return 'break'
        wedge = (len(times) == len(barcode) >= 8 and times[-1] - times[0] <= 1
                 and monotonic() - times[-1] < 1 and all(b - a <= .05 for a, b in zip(times, times[1:])))
        source = 'keyboard' if wedge else 'manual'
        slot = 'A' if self.unified() else self.scan_lane_var.get()
        if self.pending_request is None or self.pending_request['barcode'] != barcode:
            self.pending_request = {'barcode': barcode, 'request_id': uuid4().hex,
                                    'source': source, 'keyboard_slot': slot}
        if self._act('reread', self.pending_request):
            self.pending_request = None
            self.scan_input_var.set('')
            self.scan_key_times.clear()
        return 'break'

    def unified(self):
        return expected_lane(self.app.store.product) == 'ANY'

    def export_scan_history(self):
        file = filedialog.asksaveasfilename(parent=self.window, defaultextension='.csv',
                                            filetypes=[('CSV', '*.csv')])
        if file:
            try:
                with Path(file).open('w', encoding='utf-8-sig', newline='') as stream:
                    writer = csv.writer(stream)
                    writer.writerow(('time', 'device', 'barcode', 'status', 'job_id', 'source'))
                    for row in self.scan_rows:
                        cells = [str(row.get(key) or '') for key in ('time', 'device', 'barcode', 'status', 'job_id', 'source')]
                        writer.writerow(("'" + value if value.startswith(('=', '+', '-', '@', '\t', '\r')) else value
                                         for value in cells))
            except OSError:
                self._error()

    def close(self):
        self.stop.set()
        self.window.quit()

    def tick(self):
        if self.stop.is_set():
            self.window.quit()
            return
        state = self.snapshot()
        if state:
            self.update_view(state)
        self.window.after(150, self.tick)

    def update_view(self, state):
        data = state.get('weigh', {})
        if not data:
            return
        self.latest = data
        queue = data['queue']
        if self.change_after_flush and not self.locked():
            self._select_model()
        profiles = state.get('operator_records', {})
        last = data.get('last_result') or {}
        scan = data.get('last_reread') or {}
        active = self.active_part is not None
        calibrating = self.calibration_part is not None
        next_quantity = self.calibration.next_quantity if self.calibration is not None else None
        if last and last.get('seq') != self.last_weigh_seq:
            self.last_weigh_seq = last['seq']
            ok = last.get('result') == 'ok' and not last.get('reservation_blocked')
            if ok:
                self.session_measured += last.get('quantity') or 0
            self.sound('ok' if ok else 'ng')
        if scan and scan.get('seq') != self.last_scan_seq:
            self.last_scan_seq = scan['seq']
            self.sound('ok' if scan.get('status') == 'ok' else 'ng')
        weight = data.get('weight_g')
        stable = data.get('stable')
        # Queue and scan history only repaint for changes. Measurement digits
        # may arrive continuously; do not rebuild the widget trees.
        signature = (self.language, active, calibrating, next_quantity, str(weight), stable, data.get('weigh_armed'), data.get('empty'),
                     data.get('storage_error'), queue, last, profiles, data.get('last_reread'),
                     data.get('scanner_lanes'), state.get('outbox'), state.get('devices'))
        if signature == self.display_signature:
            return
        self.display_signature = signature
        self.weight_label.configure(text=number(weight) + ' g')
        self.stability_label.configure(text=self.trans('operator_short_stable' if stable else 'operator_short_unstable'),
                                       fg='#087b68' if stable else MUTED)
        self.stability_detail_label.configure(text=self.trans('stability_status',
            status=self.trans('stable' if stable else 'not_stable'), spread='—'))
        if active:
            self.selection_frame.grid_remove()
            self.summary_frame.grid()
            self.selected_product_label.configure(text=self.trans('operator_selected_product',
                model=self.active_part.size, part=self.active_part.part_no))
        else:
            self.summary_frame.grid_remove()
            self.selection_frame.grid()
        if calibrating:
            if next_quantity:
                if not self.progress.winfo_manager():
                    self.progress.pack(fill='x', pady=(6, 0))
                values = self.calibration.calibration_g
                for index, widget in enumerate(self.steps):
                    done = index < len(values)
                    widget.configure(text=self.trans('step_weight', quantity=index + 1,
                        weight=number(values[index]) + ' g' if done else '—'),
                        bg='#d9f4e9' if done else '#edf2f7', fg='#087b68' if done else MUTED)
            else:
                self.progress.pack_forget()
            self.capture_button.configure(text=(self.trans('capture_quantity', quantity=next_quantity)
                if next_quantity else self.trans('capture_empty')), state='normal' if stable else 'disabled')
            self.capture_button.grid()
        else:
            self.capture_button.grid_remove()
            self.progress.pack_forget()
        danger = data.get('storage_error') or queue['uncertain'] or (queue['paused'] and queue['pause_reason'] != 'operator_pause')
        quantity = last.get('quantity') or 0
        if danger:
            headline, hint, lamp = 'operator_review', 'operator_review_hint', 'red'
        elif calibrating:
            headline, hint, lamp = ('operator_calibration', 'operator_calibration_hint', 'yellow') if next_quantity else (
                'operator_zero', 'empty_stable_hint', 'yellow')
        elif not active:
            headline, hint, lamp = 'operator_choose', '', 'yellow'
        elif queue['paused']:
            headline, hint, lamp = 'operator_paused', 'operator_paused_hint', 'yellow'
        elif weight is None:
            headline, hint, lamp = 'operator_connect_devices', '', 'red'
        elif queue['dispatching']:
            headline, hint, lamp = 'operator_printing', 'output_busy_hint', 'yellow'
        elif not data.get('weigh_armed'):
            headline, hint, lamp = 'operator_zero', 'auto_empty_hint', 'yellow'
        elif data.get('empty'):
            headline, hint, lamp = 'operator_ready', 'operator_auto_hint', 'yellow'
        elif not stable:
            headline, hint, lamp = 'operator_weighing', 'hands_off', 'yellow'
        elif last.get('result') == 'ng':
            headline, hint, lamp = 'operator_ng', 'operator_remove', 'red'
        elif queue['peel_wait'] or queue['submitted'] > self.session_submitted and not queue['waiting']:
            headline, hint, lamp = 'operator_sent', 'operator_remove', 'green'
        else:
            headline, hint, lamp = 'operator_ready', 'operator_auto_hint', 'yellow'
        text_quantity = next_quantity if calibrating and next_quantity else quantity
        self.instruction.configure(text=self.trans(headline, quantity=text_quantity),
                                   fg={'red': '#b42b3a', 'green': '#087b68', 'yellow': INK}[lamp])
        self.operator_hint_label.configure(text=self.trans(hint) if hint else '')
        self.message_detail_label.configure(text=self.trans(headline, quantity=text_quantity))
        self.hint.configure(text=self.trans(hint) if hint else '')
        self.connection.configure(text=self.trans('usb_connected', port=self.port_var.get()) if weight is not None
                                  else self.trans('connection_waiting'))
        self.profile_label.configure(text=self.trans('profile_status', weight=number(self.app.store.product.profile.unit_weight_g)))
        for color, bulb in self.bulbs.items():
            self.tower.itemconfigure(bulb, fill={'red': '#fb5b62', 'yellow': '#ffd166', 'green': '#40d4a7'}[color]
                                     if lamp == color else '#31445c')
        self.lamp_label.configure(text=self.trans('lamp_' + lamp))
        self.count_caption.configure(text=self.trans('queue_current_caption'))
        current = quantity if active and not data.get('empty') and last.get('result') == 'ok' and not last.get('reservation_blocked') else 0
        self.count_label.configure(text=self.trans('queue_current_value', count=current))
        self.session_count_label.configure(text=self.trans('queue_session', count=self.session_measured))
        self.total_count_label.configure(text=self.trans('queue_transmitted', count=queue['submitted'] + profiles.get('legacy_submitted', 0)))
        self.tuning_button.configure(text=self.trans('quick_tuning', value=self.recipes[data['part_no']]['config'].get('zpl_darkness', 6)))
        self.pause_button.configure(text=(self.tr('등록 취소', '取消标定') if calibrating else
            self.trans('operator_resume' if queue['paused'] else 'operator_pause')),
            state='normal' if active and not queue['dispatching'] and not queue['uncertain'] else 'disabled')
        self.model_change_button.configure(state='normal' if not calibrating and
            (not self.locked() or queue['partial'] and not danger) else 'disabled')
        for widget in (self.calibration_button, self.tuning_button):
            widget.configure(state='disabled' if calibrating or self.locked() else 'normal')
        for widget in (self.model_box, self.part_box):
            widget.configure(state='disabled' if self.locked() else 'readonly')
        self.start_button.configure(state='disabled' if self.locked() or danger else 'normal')
        if danger:
            self.production_alert_label.configure(text=self.trans('operator_review_hint'))
            self.production_alert_label.grid()
        else:
            self.production_alert_label.grid_remove()
        if queue['uncertain']:
            self.batch_frame.grid()
            self.batch_status.configure(text=self.trans('batch_uncertain', part=data['part_no'], quantity=queue['uncertain']))
            self.batch_review_button.configure(text=self.trans('batch_review'))
        else:
            self.batch_frame.grid_remove()
        self._queue_view(data)
        self._scan_view(state, data, profiles)
        self.fit_operator_screen()

    def _queue_view(self, data):
        queue = data['queue']
        pending = queue['waiting'] + queue['dispatching'] + queue['uncertain']
        self.queue_count_label.configure(text=self.trans('queue_count', count=pending, limit=100))
        key = ('queue_state_error' if queue['uncertain'] or data.get('storage_error') else
               'queue_wait_label_sensor' if queue['peel_wait'] else 'queue_state_running' if queue['dispatching'] else
               'queue_state_empty' if not pending else 'queue_state_paused' if queue['paused'] else 'queue_state_waiting')
        self.queue_state_label.configure(text=self.trans(key))
        self.queue_detail_label.configure(text=self.trans('queue_scope_hint'))
        self.queue_control_button.configure(text=self.trans('queue_resume' if queue['paused'] else 'queue_pause'),
            state='disabled' if queue['uncertain'] or queue['dispatching'] else 'normal')
        self.queue_cancel_button.configure(state='normal' if queue['waiting'] and queue['paused'] and
            not (queue['uncertain'] or queue['dispatching']) else 'disabled')
        self.queue_clear_gate_button.configure(state='normal' if queue['peel_wait'] and
            not (queue['uncertain'] or queue['dispatching']) else 'disabled')
        if not self.locked() or not queue['partial']:
            self.queue_finish_button.grid_remove()
        else:
            self.queue_finish_button.configure(text=self.trans('queue_flush_remaining'),
                state='disabled' if queue['uncertain'] or queue['dispatching'] else 'normal')
            self.queue_finish_button.grid()
        self._table(self.queue_tree, [(
            show_time(job['time'], True), job['part_no'], job['reserved'],
            self.trans('queue_state_' + {'waiting': 'queued', 'dispatching': 'sending'}.get(job['state'], job['state'])), '—'
        ) for job in data.get('jobs', [])])

    def scan_device(self, device):
        return self.scan_trans({'W': 'wireless_short', 'KEYBOARD': 'keyboard_channel'}[device]) if device in ('W', 'KEYBOARD') else device or '—'

    def scan_result(self, row, short=False):
        status = row.get('status', 'ready')
        if status == 'ok' and row.get('label_origin') == 'external':
            status = 'external_ok' if short else 'external_ok_long'
        return self.scan_trans(status)

    def _scan_view(self, state, data, profiles):
        lanes = data.get('scanner_lanes', {}).get('lanes', {})
        stats = profiles.get('stats', {})
        ok = stats.get('ok', 0)
        awaiting = stats.get('awaiting')
        self.scan_count_label.configure(text=self.scan_trans('accepted', count=f'{ok:,}'))
        self.scan_awaiting_label.configure(text=self.scan_trans('awaiting', count=awaiting if awaiting is not None else '—'))
        self.scan_ng_label.configure(text=self.scan_trans('ng', duplicate=stats.get('duplicate', 0), ng=stats.get('ng', 0)))
        self.scan_day_label.configure(text=self.scan_trans('today', day=stats.get('day', '—')))
        self.scan_source_label.configure(text=self.scan_trans('source_unified' if self.unified() else 'source'))
        if self.unified():
            self.scan_lane_box.pack_forget()
        elif not self.scan_lane_box.winfo_manager():
            self.scan_lane_box.pack(side='left', padx=(0, 5), before=self.scan_input)
        opened = any(lanes.get(lane, {}).get('port_open') for lane in ('A', 'B'))
        verified = any(lanes.get(lane, {}).get('verified_scan') for lane in ('A', 'B'))
        self.scan_connection_label.configure(text=self.scan_trans('verified' if verified else 'open' if opened else
                                            'primary_off' if lanes.get('W', {}).get('port_open') else 'scan_off'))
        w = lanes.get('W', {})
        if w.get('enabled'):
            key = 'wireless_verified' if w.get('verified_scan') else 'wireless_connected' if w.get('port_open') else 'wireless_disconnected'
            self.scan_wireless_status = (self.scan_trans(key, time=show_time(w.get('last_receive_at'))), MUTED)
        else:
            self.scan_wireless_status = None
        cloud = state.get('outbox', {})
        cloud_key = ('cloud_preview' if data.get('mode') != 'production' else
                     'cloud_unconfigured' if cloud.get('last_error_code') == 'connection_not_configured' else
                     'cloud_running' if cloud.get('state') == 'ready' else 'cloud_error' if cloud.get('state') else 'cloud_starting')
        text = self.scan_trans(cloud_key)
        self.scan_cloud_display = (text, '#b42b3a' if cloud_key == 'cloud_error' else MUTED)
        self.cloud_details_label.configure(text=text)
        for lane, var in self.scanner_port_vars.items():
            var.set(lanes.get(lane, {}).get('port') or lanes.get(lane, {}).get('configured_port') or '')
        self.scanner_diagnostics_label.configure(text=self.tr('장비 설정에서 연결 상세와 레인 지정을 확인하세요.',
                                                             '请在设备设置中查看连接详情并分配通道。'))
        self.wireless_enabled_var.set(w.get('enabled', self.scanner_preferences.get('wireless_enabled', True)))
        self.place_scan_status()
        row = data.get('last_reread') or {}
        color = ('#1f5fa8' if row.get('label_origin') == 'external' else '#087b68') if row.get('status') == 'ok' else '#b42b3a' if row else INK
        prefix = self.scan_trans('by_device', device=self.scan_device(row.get('device'))) if row else ''
        self.scan_result_label.configure(text=prefix + self.scan_result(row), fg=color)
        self.scan_barcode_label.configure(text=row.get('barcode') or '—')
        self.scan_rows = profiles.get('scans', [])
        sig = (self.language, self.scan_rows, profiles.get('weights'))
        if sig != self.history_signature:
            self.history_signature = sig
            for tree in (self.production_scan_history, self.scan_history):
                details = tree is self.scan_history
                self._table(tree, [(
                    show_time(item.get('time'), details), self.scan_device(item.get('device')),
                    item.get('barcode') or '—', self.scan_result(item, short=not details),
                    *((item.get('job_id') or '—', item.get('source') or '—') if details else ())
                ) for item in self.scan_rows], tuple(
                    ('ext' if item.get('label_origin') == 'external' else 'ok') if item.get('status') == 'ok' else 'ng'
                    for item in self.scan_rows
                ))
            self._table(self.history, [(show_time(item['time']), item['result'].upper(), item['part_no'],
                number(item['weight_g']), item.get('quantity') or '—', item['reason']) for item in profiles.get('weights', [])])
        self.fit_scan_card()

    @staticmethod
    def _table(tree, rows, tags=()):
        signature = (rows, tags)
        if getattr(tree, 'row_signature', None) == signature:
            return
        tree.row_signature = signature
        scroll = tree.yview()[0]
        selected = tree.selection()
        if tree.get_children():
            tree.delete(*tree.get_children())
        for index, row in enumerate(rows):
            tree.insert('', 'end', iid=str(index), values=row, tags=(tags[index],) if tags else ())
        keep = [key for key in selected if tree.exists(key)]
        if keep:
            tree.selection_set(keep)
        if scroll:
            tree.yview_moveto(scroll)
