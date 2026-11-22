"""Render the original operator widgets from the compact weigh controller."""

import csv
from decimal import Decimal
from pathlib import Path
import sqlite3
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from uuid import uuid4

from field_agent.protocol import SHANGHAI, event_time
from field_agent.weigh.reread import expected_lane
from field_agent.weigh.rules import CalibrationSession
from field_agent.weigh.serial_authority import local_admin_actor
from field_pilot.diagnostics import write_json

from .i18n import FONTS, KO_KEYS, LANGUAGES, part_display, translate
from .dialog_language import DialogLanguage, window_title
from .device_controls import change_devices, legacy_values
from .print_tuning import PrintTuning
from ..native.print_offsets import normalize_offset
from .scan_i18n import text as scan_text
from .station_ui import INK, MUTED, build_operator_ui


def number(value):
    return '—' if value is None else f'{Decimal(str(value)):,.3f}'


def show_time(value, full=False):
    if not value:
        return '—'
    return event_time(value).astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S' if full else '%H:%M:%S')


class OperatorWindow(PrintTuning):
    """The device threads and durable queue remain owned by WeighApp."""

    def __init__(self, window, app, prefs, snapshot, action, stop, manager, owners):
        self.window, self.app, self.prefs = window, app, prefs
        self.snapshot, self.action, self.stop = snapshot, action, stop
        self.manager, self.owners = manager, owners
        self.language = 'zh-CN' if prefs.get() == 'zh' else 'ko'
        self._catalog()
        self.preview_mode = False
        self.message = self.trans('select_part')
        self.active_part = None
        self.scanner_preferences = {'ports': {}, **app.settings.devices.get('scanner', {})}
        self.scan_store = app.store.ledger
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
        self.device_dialog = self.part_dialog = None
        self.auto_setup_busy = False
        self.test_thread = None
        self.test_report = None
        self.device_test_message = 'device_auto_connect'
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
        self.window.title(window_title(self.window, lambda language: translate(language, 'app_title'),
                                       self.language))
        self.language_var.set(LANGUAGES[self.language])
        style = ttk.Style(self.window)
        for name, size, weight in (('TLabel', 12, 'normal'), ('TButton', 12, 'normal'),
                                   ('TCheckbutton', 12, 'normal'), ('TCombobox', 14, 'normal'),
                                   ('Treeview', 11, 'normal'), ('Treeview.Heading', 11, 'bold')):
            style.configure(name, font=(family, size, weight))
        style.configure('Operator.TNotebook.Tab', font=(family, 15, 'bold'))
        style.map('Operator.TNotebook.Tab', font=[('selected', (family, 16, 'bold'))])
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
        self.auto_connect_status.configure(text=self.trans(self.device_test_message))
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
        self._refresh_dialog_languages(self.window)

    def _refresh_dialog_languages(self, window):
        for child in window.winfo_children():
            if isinstance(child, tk.Toplevel):
                refresh = getattr(child, 'refresh_language', None)
                if refresh is not None:
                    refresh()
                self._refresh_dialog_languages(child)

    def change_language(self, selection=None):
        if selection not in LANGUAGES:
            selection = next((key for key, label in LANGUAGES.items()
                              if self.language_var.get() == label), self.language)
        focus = self.window.focus_get()
        try:
            self.prefs.set('zh' if selection == 'zh-CN' else 'ko')
        except OSError:
            self._error()
        else:
            self.language = selection
        self.apply_language()
        if focus is self.language_box and self.scan_input.winfo_ismapped():
            self.scan_input.focus_set()

    def selected_part(self):
        i = self.part_box.current()
        return self.part_options[i] if 0 <= i < len(getattr(self, 'part_options', [])) else None

    def _select_product(self, part_no):
        part = next((part for part in self.parts if part.part_no == part_no), None)
        if part is None:
            part = next(iter(self.parts), None)
        if part is None:
            return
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
                and part.part_no in self.app.settings.products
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
        if self.auto_setup_busy or self.device_dialog or self.part_dialog or self.calibration_part:
            return
        part = self.selected_part()
        if part and part.part_no not in self.app.settings.products:
            self.begin_operator_calibration()
            return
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

    @property
    def print_busy(self):
        return bool(self.app.snapshot()['queue']['dispatching'])

    def has_pending_batch(self):
        data = self.app.snapshot()
        return bool(data.get('storage_error') or data['queue']['uncertain'])

    @property
    def settings(self):
        return legacy_values(self.manager.raw(), self.language)

    def _catalog(self):
        self.recipes = self.app.settings.render_recipes
        self.parts = [row['part'] for row in self.app.settings.catalog.values() if row['enabled']]

    def _refresh_catalog(self):
        previous = self.active_part or self.selected_part()
        self._catalog()
        self.model_box.configure(values=tuple(dict.fromkeys(part.size for part in self.parts)))
        active = next((part for part in self.parts if previous and part.part_no == previous.part_no), None)
        if self.active_part:
            self.active_part = active
        self._select_product(active.part_no if active else self.app.store.product.profile.part_no)
        self.render()

    def render(self):
        self.display_signature = None
        self.update_view(self.snapshot())

    def _rearm(self):
        self.app.set_operator_active(self.active_part is not None and
            self.active_part.part_no in self.app.settings.products and
            not (self.device_dialog or self.part_dialog or self.auto_setup_busy or self.calibration_part))
        self.render()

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
        if not part or self.locked() or self.device_dialog or self.part_dialog or self.auto_setup_busy:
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
                self.calibration = CalibrationSession(part.size, part.part_no, weight)
            else:
                self.calibration.record(self.calibration.next_quantity, weight)
                if self.calibration.next_quantity is None:
                    profile = self.calibration.finish()
                    def apply_profile(raw):
                        entry = next(item for item in raw['products'] if item['part_no'] == part.part_no)
                        entry.update(unit_weight_g=str(profile.unit_weight_g),
                                     calibration_g=[str(value) for value in profile.calibration_g],
                                     calibrated_at=profile.calibrated_at)

                    self.manager.apply(apply_profile, reason='calibration')
                    self.calibration_part = self.calibration = None
                    if part.part_no not in self.app.settings.products:
                        self._select_model()
                        self._refresh_catalog()
                        messagebox.showinfo(self.trans('operator_register_weight'),
                            self.tr('중량 등록을 저장했습니다. 생산 발급에는 해당 품번의 발급 지정이 필요합니다.',
                                    '重量标定已保存。生产发号需要分配此料号的发号权限。'), parent=self.window)
                    elif self._act('product', {'part_no': part.part_no}):
                        self._refresh_catalog()
                        self._rearm()
                    else:
                        self._select_model()
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            if self.calibration is not None and self.calibration.next_quantity is None:
                self.calibration = None
            messagebox.showwarning(self.trans('operator_register_weight'),
                self.tr('빈 저울, 수량 및 중량 일관성을 확인하세요.',
                        '请确认空秤、数量和称重一致性。'), parent=self.window)
        self.display_signature = None

    recalibrate = begin_operator_calibration
    apply_demo = begin_operator_calibration

    def open_hardware_settings(self):
        if self.device_dialog or self.part_dialog or self.locked() or self.auto_setup_busy or self.calibration_part:
            return
        from .device_settings_ui import open_device_settings

        def protected_seed(_value):
            raise ValueError(self.tr('시리얼 상한은 발급 등록부에서 관리합니다.', '流水号上限由发号登记管理。'))

        self.app.set_operator_active(False)
        try:
            dialog = open_device_settings(self.window, self.settings, lambda: self.language,
                                          self._change_devices, protected_seed,
                                          part_label=self.app.store.product.profile.part_no,
                                          change_language=self.change_language)
            self.device_dialog = dialog
            dialog.grab_set()
            dialog.bind('<Destroy>', lambda event: self._dialog_closed(event, dialog, 'device_dialog'), add='+')
        except Exception:
            self._rearm()
            raise

    def _dialog_closed(self, event, dialog, name):
        if event.widget is dialog:
            setattr(self, name, None)
            if not self.stop.is_set():
                self._rearm()

    def _change_devices(self, values):
        self.owners.change(self.manager, lambda raw: change_devices(raw, values))
        self.port_var.set(self.app.settings.devices.get('scale', {}).get('port', ''))
        self._refresh_catalog()

    def open_maintenance(self):
        if self.maintenance is not None and self.maintenance.winfo_exists():
            self.maintenance.lift()
            return
        dialog = self.maintenance = tk.Toplevel(self.window)
        dialog.geometry('710x310')
        locale = DialogLanguage(dialog, lambda: self.language, self.change_language,
                                lambda language: translate(language, 'operator_device_section'))
        table = ttk.Treeview(dialog, columns=('lane', 'port', 'received', 'first'), show='headings', height=3)
        for key, label, width in (
            ('lane', lambda: self.scan_trans('lane'), 85), ('port', lambda: 'COM', 90),
            ('received', lambda: self.scan_trans('time'), 200),
            ('first', lambda: self.trans('maintenance_first_byte'), 150),
        ):
            locale.add(lambda key=key, label=label: table.heading(key, text=label()))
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
                     self.trans('maintenance_received') if item.get('first_byte_received') else
                     self.trans('maintenance_waiting') if item.get('port_open') else '—')
                    for key, item in lanes.items()]
            self._table(table, rows)
            choices = [(item['id'], item['port']) for item in lanes.get(lane.get(), {}).get('choices', ())]
            choices.extend((('default', self.trans('maintenance_default')),
                            ('unassigned', self.trans('maintenance_unassign'))))
            labels = tuple(label for _, label in choices)
            if tuple(choice['values']) != labels:
                index = choice.current()
                chosen = binding['choices'][index][0] if 0 <= index < len(binding['choices']) else None
                choice.configure(values=labels)
                updated = next((index for index, row in enumerate(choices) if row[0] == chosen), None)
                if updated is None:
                    choice.set('')
                else:
                    choice.current(updated)
            binding.update(revision=status.get('revision'), choices=choices)
            notice.configure(text=self.trans('maintenance_attempt_note'))

        def save():
            index = choice.current()
            if index < 0 or not binding['revision']:
                return
            if messagebox.askyesno(self.trans('operator_device_section'),
                self.trans('maintenance_lane_confirm'), parent=dialog):
                self._act('scanner_lane', {'lane': lane.get(), 'choice': binding['choices'][index][0],
                                           'revision': binding['revision']})
                refresh()

        locale.widget(ttk.Button, controls, lambda: self.trans('maintenance_save'), command=save).pack(side='left', padx=8)
        locale.widget(ttk.Button, controls, lambda: self.trans('maintenance_refresh'), command=refresh).pack(side='right')
        lane.bind('<<ComboboxSelected>>', refresh)
        locale.add(refresh)

    def auto_connect_all_devices(self):
        if self.device_dialog or self.part_dialog or self.auto_setup_busy or self.calibration_part or self.has_pending_batch():
            return
        with self.app.lock:
            queue = self.app.snapshot()['queue']
            if queue['dispatching']:
                self._device_status('device_auto_wait_idle')
                return
            self.app.set_operator_active(False)
            if (queue['waiting'] or queue['peel_wait']) and not queue['paused']:
                if not self._act('pause'):
                    self._rearm()
                    return
        try:
            self.owners.stop()
        except RuntimeError:
            self._device_status('device_auto_handles_busy')
            return
        self.auto_setup_busy = True
        self.active_part = None
        self.test_report = None
        self._device_status('device_auto_busy')
        self.render()
        from .automatic_devices import connect_and_test

        def run():
            try:
                self.test_report = connect_and_test(self.app.settings.data / 'logs',
                                                    command_language='zpl', stop=self.stop)
            except Exception:
                self.test_report = {'ready': False, 'steps': [], 'handles_released': False}

        self.test_thread = Thread(target=run, daemon=True, name='equipment-auto-setup')
        self.test_thread.start()
        self.window.after(150, self._poll_test)

    def _poll_test(self):
        if self.stop.is_set():
            return
        if self.test_report is None:
            self.window.after(150, self._poll_test)
            return
        report = self.test_report
        ready = report.get('ready', False)
        try:
            if not report.get('handles_released'):
                self.stop.set()
                return
            queue = self.app.snapshot()['queue']
            if ready and not any(queue[key] for key in ('waiting', 'dispatching', 'uncertain', 'peel_wait')):
                values = {**report.get('settings_updates', {}), 'scale_port': report['scale_port']}
                self._change_devices(values)
            else:
                self.owners.install(self.owners.factory(self.app.settings))
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            ready = False
            try:
                self.owners.resume_if_needed()
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                self.stop.set()
        finally:
            self.auto_setup_busy = False
            # Preserve test evidence without copying USB path, serial or raw frames.
            write_json(self.app.settings.data / 'logs' / 'autoconnect_latest.json', {
                'tested_at': report.get('tested_at'), 'ready': ready,
                'steps': [{key: row.get(key) for key in ('device', 'status', 'code')}
                          for row in report.get('steps', ())],
            })
            self._device_status('device_auto_ready' if ready else 'device_auto_failed')
            self._rearm()

    def _device_status(self, key):
        self.device_test_message = key
        self.auto_connect_status.configure(text=self.trans(key))

    def finish_test(self):
        if self.test_thread and self.test_thread.is_alive():
            self.test_thread.join(5)
            if self.test_thread.is_alive():
                raise RuntimeError('The equipment test has not released its hardware handles')

    def open_print_tuning(self):
        if self.auto_setup_busy or self.calibration_part or self.has_pending_batch() or self.print_busy:
            return
        if self.device_dialog is None and self.part_dialog is None:
            self.app.set_operator_active(False)
        super().open_print_tuning()

    def apply_print_tuning(self, density, width_percent, offset_x_mm, offset_y_mm):
        if type(density) is not int or not 0 <= density <= 30 or width_percent not in (100, 120):
            raise ValueError(self.tuning_text('invalid', maximum=30))
        part = self.active_part or self.selected_part()
        if part is None:
            raise ValueError(self.trans('select_part_first'))
        try:
            offsets = tuple(map(normalize_offset, (offset_x_mm, offset_y_mm)))
        except ValueError as exc:
            raise ValueError(self.tuning_text('offset_invalid')) from exc

        def change(raw):
            tuning = raw['render']['config']
            tuning.update(zpl_darkness=density, print_offset_x_mm=offsets[0], print_offset_y_mm=offsets[1])
            tuning.setdefault('barcode_width_by_model', {})[part.size] = width_percent

        try:
            self.manager.apply(change, reason='tuning')
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            raise ValueError(self.tuning_text('busy') if self.print_busy or self.has_pending_batch()
                             else self.tuning_text('overflow')) from exc
        self._refresh_catalog()

    def open_label_layout(self):
        if self.auto_setup_busy or self.calibration_part or self.has_pending_batch() or self.print_busy:
            return
        from .label_editor import LabelEditor

        self.app.set_operator_active(False)
        try:
            LabelEditor(self, self.manager, on_close=self._layout_closed)
        except Exception:
            self._rearm()
            raise

    def _layout_closed(self):
        if not self.stop.is_set():
            self._refresh_catalog()
            self._rearm()

    def open_part_manager(self):
        if self.device_dialog or self.part_dialog or self.locked() or self.auto_setup_busy or self.calibration_part:
            return
        from .part_catalog import PartCatalog
        from .part_manager_ui import open_part_manager, request_part_password
        from .part_pin import can_manage_parts

        self.app.set_operator_active(False)
        try:
            local_admin_actor(self.app.settings.data)
        except (OSError, ValueError):
            if not request_part_password(self.window, lambda: self.language,
                    lambda pin: can_manage_parts(self.app.settings.data, pin), change_language=self.change_language):
                self._rearm()
                return
        dialog = open_part_manager(self.window, PartCatalog(self.manager), lambda: self.language,
                                   self._refresh_catalog, change_language=self.change_language)
        self.part_dialog = dialog
        dialog.bind('<Destroy>', lambda event: self._dialog_closed(event, dialog, 'part_dialog'), add='+')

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
        language = 'zh-CN' if self.prefs.get() == 'zh' else 'ko'
        if language != self.language:
            self.language = language
            self.apply_language()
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
        self.start_button.configure(state='disabled' if self.locked() or danger or self.auto_setup_busy else 'normal')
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
