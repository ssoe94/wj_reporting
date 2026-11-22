"""On-demand graphical editor. No timers, serial reservation or hardware I/O."""
import copy
from datetime import date
import tkinter as tk
from tkinter import ttk

from ..native.label_elements import (SETTING, DOTS_MM, scope_key, canvas_dots, preview_elements,
                            validate_adjustments, PROTECTED_TEXT, part_text_key, validate_label_text)
from ..native.label_output import LabelOutputError, get_label_output_spec
from field_agent.weigh.serials import make_barcode

from .part_catalog import PartCatalog
from .dialog_language import DialogLanguage
from .i18n import FONTS
from ..native.zpl_native import render_zpl_row_parts

TEXT = {
    'title': ('라벨 편집 · 문구 / 위치 / 크기', '标签编辑 · 文字 / 位置 / 大小'),
    'scope': ('위치·크기: 같은 모델·디자인 공통 / 문구: 선택한 PART만 적용', '位置、大小：相同型号和版式共用 / 文字：仅应用于所选 PART'),
    'text': ('인쇄 문구', '打印文字'), 'text_apply': ('문구 적용', '应用文字'),
    'text_reset': ('기본 문구', '原始文字'),
    'text_hint': ('선택한 PART의 표시 문구 · 영문·숫자·기호 96자 이내 · Enter로 미리보기 적용',
                  '所选 PART 的显示文字 · 英文、数字、符号，最多 96 字符 · Enter 应用预览'),
    'text_locked': ('제품 PART·시리얼·A/B는 품목 정보와 자동 연동됩니다. 문구 수정 대상이 아닙니다.',
                    '产品 PART、流水号、A/B 与产品资料自动关联，不支持修改显示内容。'),
    'text_invalid': ('영문·숫자·기호 96자 이내로 입력하세요. ^, ~, 역슬래시와 줄바꿈은 사용할 수 없습니다.',
                     '请输入最多 96 个英文、数字或符号，不可含 ^、~、反斜杠或换行。'),
    'hint': ('글자를 읽는 방향 기준 · ← 왼쪽 / ↑ 위쪽\n이동 0.1 mm · 출력 시 300 DPI 도트로 반올림 · 글자 모양·폭은 근사 표시',
             '以文字正向阅读为准 · ← 向左 / ↑ 向上\n移动 0.1 mm · 打印时取整为 300 DPI 点数· 字形、字宽为示意'),
    'footer': ('3열 회전은 인쇄 시 자동 적용 · 전체 용지 오프셋과 별도 · 다음 계량부터 적용',
               '三列旋转在打印时自动应用 · 独立于整张纸偏移 · 从下一次称重生效'),
    'save': ('저장·적용', '保存并应用'), 'cancel': ('닫기 · 미저장 변경 취소', '关闭 · 放弃未保存修改'),
    'step': ('이동 간격 (mm)', '移动步长（mm）'),
    'height': ('높이 (dot)', '高度（dot）'), 'width': ('글자 폭 (dot)', '字符宽度（dot）'),
    'size': ('선택 요소 크기 적용', '应用所选元素尺寸'),
    'reset': ('선택 요소 원래대로', '重置所选元素'), 'reset_model': ('이 모델 배치 원래대로', '重置当前型号版式'),
    'invalid': ('라벨 영역 또는 바코드 여백을 벗어납니다. 이동·크기를 줄여 주세요.', '超出标签区域或条码空白区，请减小移动量或尺寸。'),
    'number': ('1~1500 범위의 정수를 입력하세요.', '请输入 1~1500 的整数。'),
    'mode': ('300 DPI 원본 ZPL 출력에서 사용할 수 있습니다.', '此功能适用于 300 DPI 原始 ZPL 输出。'),
    'saved': ('라벨 배치 변경', '标签布局修改'),
    'position': ('원점 X {x:.2f} / Y {y:.2f} mm\n기존 대비 ΔX {dx:+.1f} / ΔY {dy:+.1f} mm\n크기 약 {w:.2f} × {h:.2f} mm',
                 '原点 X {x:.2f} / Y {y:.2f} mm\n相对原版 ΔX {dx:+.1f} / ΔY {dy:+.1f} mm\n尺寸约 {w:.2f} × {h:.2f} mm'),
    'dimensions': ('읽는 방향 {w:g} × {h:g} mm · {cols}열', '阅读方向 {w:g} × {h:g} mm · {cols}列'),
}
NAMES = {
    'heading': ('상단 모델명', '顶部型号'), 'label_part': ('라벨 PART 번호 (MEZ…)', '标签 PART 编号（MEZ…）'),
    'revision': ('REV 번호', 'REV 版本'), 'barcode': ('바코드', '条码'),
    'part_text': ('하단 PART · 시리얼', '底部 PART · 流水号'), 'color': ('색상', '颜色'),
    'side': ('A/B 구분', 'A/B 标识'), 'heading_bottom': ('하단 모델명', '底部型号'),
    'color_bottom': ('하단 색상', '底部颜色'), 'side_bottom': ('하단 A/B 구분', '底部 A/B 标识'),
    'label_part_revision': ('라벨 PART 번호 · REV', '标签 PART 编号 · REV'), 'test_note': ('테스트 안내', '测试说明'),
}


def save_layout(manager, adjustments):
    """Persist the same normalized layout settings used by the preview."""
    normalized = validate_adjustments(adjustments)

    def change(raw):
        if raw['render']['language'] != 'zpl':
            raise ValueError('invalid_label_output')
        config = raw['render']['config']
        old = config.get(SETTING, {})
        config[SETTING] = normalized
        changed = {key for key in old.keys() | normalized.keys() if old.get(key) != normalized.get(key)}
        codes = {name: raw[name] for name in ('site_code', 'vendor_code')}
        for product in raw['products']:
            if not product.get('enabled', True):
                continue
            part = PartCatalog.part(product)
            spec = get_label_output_spec(part, config)
            if scope_key(part, spec) in changed:
                code = make_barcode(part.part_no, 1, codes, date.today())
                render_zpl_row_parts(part, code, config, label_mode=product['label_mode'])

    return manager.apply(change, reason='layout')


class LabelEditor:
    def __init__(self, app, manager, on_close=None):
        self.app = app
        self.manager, self.on_close = manager, on_close
        raw = manager.raw()
        if raw['render']['language'] != 'zpl':
            raise ValueError(self.t('mode'))
        self.base_config = dict(raw['render']['config'], site_code=raw['site_code'], vendor_code=raw['vendor_code'])
        self.draft = copy.deepcopy(self.base_config.get(SETTING, {}))
        self.parts = PartCatalog(manager).list_parts(include_test=False)
        if not self.parts:
            raise ValueError(app.trans('part_error_PART_NOT_FOUND'))
        self.selected = 'label_part'
        self.elements = []
        self.dialog = tk.Toplevel(app.window)
        app.device_dialog = self.dialog  # Existing weighing gate pauses while open.
        locale = DialogLanguage(self.dialog, lambda: app.language, app.change_language,
                                lambda code: TEXT['title'][code == 'zh-CN'])
        self.dialog.transient(app.window)
        self.dialog.grab_set()
        self.dialog.geometry(f'{min(1080, self.dialog.winfo_screenwidth()-60)}x{min(790, self.dialog.winfo_screenheight()-100)}')
        self.dialog.minsize(740, 640)
        family = FONTS[app.language]
        style = ttk.Style(self.dialog)
        # The production screen intentionally uses very large global styles.
        # Keep this tool usable at 1366x768 without clipping its Save button.
        for kind in ('TLabel','TButton','TCombobox','TSpinbox'):
            style.configure('LabelEditor.'+kind, font=(family,11), padding=(4,3))
        body = ttk.Frame(self.dialog, padding=12)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=1)
        self.part_box = ttk.Combobox(body, state='readonly', values=[
            f'{p.size} · {p.side + " · " if p.side else ""}{p.part_no} · {p.label_text()}' for p in self.parts])
        self.part_box.grid(row=0, column=0, sticky='ew')
        current = app.active_part
        if current is None and 0 <= app.part_box.current() < len(app.part_options):
            current = app.part_options[app.part_box.current()]
        self.part_box.current(next((i for i, p in enumerate(self.parts) if current is not None and p.part_no == current.part_no), 0))
        locale.widget(ttk.Label, body, lambda: self.t('scope')).grid(row=1, column=0, sticky='w', pady=4)
        self.dimensions = ttk.Label(body)
        self.dimensions.grid(row=2, column=0, sticky='w')
        text_row = ttk.Frame(body)
        text_row.grid(row=3, column=0, sticky='ew', pady=5)
        text_row.columnconfigure(1, weight=1)
        locale.widget(ttk.Label, text_row, lambda: self.t('text')).grid(row=0, column=0, sticky='w', padx=(0,8))
        self.text_value = tk.StringVar()
        self.text_entry = ttk.Entry(text_row, textvariable=self.text_value, font=(family,12))
        self.text_entry.grid(row=0, column=1, sticky='ew', padx=(0,8))
        self.text_apply_button = locale.widget(ttk.Button, text_row, lambda: self.t('text_apply'), command=self.apply_text)
        self.text_apply_button.grid(row=0, column=2, padx=(0,6))
        self.text_reset_button = locale.widget(ttk.Button, text_row, lambda: self.t('text_reset'), command=self.reset_text)
        self.text_reset_button.grid(row=0, column=3)
        self.text_hint = ttk.Label(text_row, wraplength=940)
        self.text_hint.grid(row=1, column=0, columnspan=4, sticky='w', pady=(3,0))
        self.text_entry.bind('<Return>', lambda e:self.apply_text())
        self._text_context = self._size_context = None
        content = ttk.Frame(body)
        content.grid(row=4, column=0, sticky='nsew', pady=6)
        self.canvas = tk.Canvas(content, background='#dbe5ef', highlightthickness=0, width=450)
        self.canvas.pack(side='left', fill='both', expand=True)
        controls_viewport = ttk.Frame(content, padding=(10,0,0,0))
        controls_viewport.pack(side='right', fill='y')
        controls_scroll = ttk.Scrollbar(controls_viewport, orient='vertical')
        controls_scroll.pack(side='right', fill='y')
        self.controls_canvas = tk.Canvas(controls_viewport, width=290, highlightthickness=0,
                                         yscrollcommand=controls_scroll.set)
        self.controls_canvas.pack(side='left', fill='y', expand=True)
        controls_scroll.configure(command=self.controls_canvas.yview)
        controls = ttk.Frame(self.controls_canvas)
        controls_item = self.controls_canvas.create_window((0,0), window=controls, anchor='nw')
        controls.bind('<Configure>', lambda e:self.controls_canvas.configure(scrollregion=self.controls_canvas.bbox('all')))
        self.controls_canvas.bind('<Configure>', lambda e:self.controls_canvas.itemconfigure(controls_item,width=e.width))
        self.listbox = tk.Listbox(controls, exportselection=False, height=6, width=29,
                                  font=('Microsoft YaHei UI' if self.zh else 'Malgun Gothic', 11))
        self.listbox.pack(fill='x')
        self.position = ttk.Label(controls, wraplength=275)
        self.position.pack(fill='x', pady=8)
        row = ttk.Frame(controls)
        row.pack(fill='x')
        locale.widget(ttk.Label, row, lambda: self.t('step')).pack(side='left')
        self.step = tk.StringVar(value='0.1')
        ttk.Combobox(row, textvariable=self.step, values=('0.1', '0.5', '1.0'), state='readonly', width=5).pack(side='right')
        arrows = ttk.Frame(controls)
        arrows.pack(pady=4)
        for text, x, y, r, c in (('←',-1,0,0,0),('↑',0,-1,0,1),('↓',0,1,0,2),('→',1,0,0,3)):
            ttk.Button(arrows, text=text, width=5, command=lambda x=x,y=y:self.nudge(x,y)).grid(row=r,column=c,padx=2,pady=1)
        self.height, self.font_width = tk.StringVar(), tk.StringVar()
        for key, var in (('height', self.height), ('width', self.font_width)):
            row = ttk.Frame(controls)
            row.pack(fill='x', pady=2)
            locale.widget(ttk.Label, row, lambda key=key: self.t(key)).pack(side='left')
            widget = ttk.Spinbox(row, from_=1, to=1500, textvariable=var, width=7)
            widget.pack(side='right')
            if key == 'width': self.width_box = widget
        locale.widget(ttk.Button, controls, lambda: self.t('size'), command=self.resize).pack(fill='x', pady=4)
        locale.widget(ttk.Button, controls, lambda: self.t('reset'), command=self.reset_element).pack(fill='x', pady=2)
        locale.widget(ttk.Button, controls, lambda: self.t('reset_model'), command=self.reset_model).pack(fill='x', pady=2)
        locale.widget(ttk.Label, body, lambda: self.t('hint')).grid(row=5,column=0,sticky='w')
        locale.widget(ttk.Label, body, lambda: self.t('footer'), wraplength=950).grid(row=6,column=0,sticky='w',pady=3)
        self.error = ttk.Label(body, foreground='#b42b3a', wraplength=950)
        self.error.grid(row=7,column=0,sticky='ew')
        buttons = ttk.Frame(body)
        buttons.grid(row=8,column=0,sticky='ew',pady=(8,0))
        locale.widget(ttk.Button, buttons, lambda: self.t('cancel'), command=self.dialog.destroy).pack(side='left')
        self.save_button = locale.widget(ttk.Button, buttons, lambda: self.t('save'), command=self.save)
        self.save_button.pack(side='right')
        def local_styles(widget):
            for child in widget.winfo_children():
                if child.winfo_class() in ('TLabel','TButton','TCombobox','TSpinbox'):
                    child.configure(style='LabelEditor.'+child.winfo_class())
                local_styles(child)
        local_styles(body)
        self.part_box.bind('<<ComboboxSelected>>', self.change_part)
        self.listbox.bind('<<ListboxSelect>>', self.select_list)
        self.canvas.bind('<Configure>', lambda e:self.draw())
        self.canvas.bind('<Button-1>', self.click)
        for key, x, y in (('Left',-1,0),('Right',1,0),('Up',0,-1),('Down',0,1)):
            self.canvas.bind('<'+key+'>', lambda e,x=x,y=y:self.nudge(x,y))
        self.dialog.bind('<Destroy>', self.closed, add='+')
        self.refresh()

        def relabel():
            family = FONTS[app.language]
            for kind in ('TLabel', 'TButton', 'TCombobox', 'TSpinbox'):
                style.configure('LabelEditor.' + kind, font=(family, 11))
            self.text_entry.configure(font=(family, 12))
            self.listbox.configure(font=(family, 11))
            current = self.error.cget('text')
            for key in ('invalid', 'text_invalid', 'number'):
                if current in TEXT[key]:
                    self.error.configure(text=self.t(key))
                    break
            self.relabel_elements()
            self.draw()

        locale.add(relabel)

    @property
    def zh(self):
        return self.app.language == 'zh-CN'

    def t(self, key, **values):
        return TEXT[key][self.zh].format(**values)

    @property
    def part(self):
        return self.parts[self.part_box.current()]

    def config(self):
        return {**self.base_config, SETTING: self.draft}

    def refresh(self):
        config = self.config()
        code = make_barcode(self.part.part_no, 1, config, date.today())
        self.spec, self.elements = preview_elements(self.part, code, config)
        self.scope = scope_key(self.part, self.spec)
        self._part_index = self.part_box.current()
        if self.selected not in [e['id'] for e in self.elements]:
            self.selected = self.elements[0]['id']
        self.relabel_elements()
        self.draw()

    def relabel_elements(self):
        self.listbox.delete(0, 'end')
        for element in self.elements:
            self.listbox.insert('end', NAMES[element['id']][self.zh])
        w, h = canvas_dots(self.spec)
        self.dimensions.configure(text=self.t('dimensions', w=round(w/DOTS_MM,1), h=round(h/DOTS_MM,1), cols=self.spec.columns))

    def draw(self):
        if not self.elements: return
        canvas = self.canvas
        canvas.delete('all')
        width, height = max(canvas.winfo_width(),100), max(canvas.winfo_height(),100)
        w,h = canvas_dots(self.spec)
        self.scale = min((width-36)/w, (height-36)/h)
        self.left, self.top = (width-w*self.scale)/2, (height-h*self.scale)/2
        def px(x): return self.left+x*self.scale
        def py(y): return self.top+y*self.scale
        canvas.create_rectangle(px(0),py(0),px(w),py(h),fill='white',outline='#40668c',width=2)
        # An inexpensive 5 mm reference grid is redrawn only during editing.
        for x in range(0,w,round(5*DOTS_MM)):
            canvas.create_line(px(x),py(0),px(x),py(h),fill='#edf1f5')
        for y in range(0,h,round(5*DOTS_MM)):
            canvas.create_line(px(0),py(y),px(w),py(y),fill='#edf1f5')
        for element in self.elements:
            x,y = element['x'],element['y']
            if 'bits' in element:
                # Use the same Code128 data/width as production (sample serial only).
                bits = element['bits'] + '0'
                start = None
                for i,bit in enumerate(bits):
                    if bit == '1' and start is None: start=i
                    if bit == '0' and start is not None:
                        canvas.create_rectangle(px(x+start),py(y),px(x+i),py(y+element['height']),fill='#152738',outline='')
                        start=None
            else:
                canvas.create_text(px(x),py(y),anchor='nw',text=element['text'],fill='#152738',
                                   font=('Arial',-max(4,round(element['height']*self.scale*.85))))
            canvas.create_rectangle(px(x),py(y),px(x+element['width']),py(y+element['height']),
                outline='#e26716' if element['id']==self.selected else '#94afc8',
                width=2 if element['id']==self.selected else 1, dash=() if element['id']==self.selected else (3,3))
        selected = next(e for e in self.elements if e['id']==self.selected)
        context = (part_text_key(self.part), self.selected, selected['text'])
        if context != self._text_context:
            self.text_value.set(selected['text'])
            self._text_context = context
        editable = self.selected not in PROTECTED_TEXT
        self.text_entry.configure(state='normal' if editable else 'readonly')
        for button in (self.text_apply_button, self.text_reset_button):
            button.configure(state='normal' if editable else 'disabled')
        self.text_hint.configure(text=self.t('text_hint' if editable else 'text_locked'))
        delta = self.draft.get(self.scope,{}).get(self.selected,{})
        self.position.configure(text=self.t('position',x=selected['origin_x']/DOTS_MM,y=selected['y']/DOTS_MM,
            dx=delta.get('dx_01mm',0)/10,dy=delta.get('dy_01mm',0)/10,w=selected['width']/DOTS_MM,h=selected['height']/DOTS_MM))
        size_context = (part_text_key(self.part), self.selected, selected['height'], selected.get('font_width', ''))
        if size_context != self._size_context:
            self.height.set(str(size_context[2]))
            self.font_width.set(str(size_context[3]))
            self._size_context = size_context
        self.width_box.configure(state='disabled' if self.selected=='barcode' else 'normal')
        self.listbox.selection_clear(0,'end')
        self.listbox.selection_set(next(i for i,e in enumerate(self.elements) if e['id']==self.selected))

    def select_list(self, event=None):
        selection = self.listbox.curselection()
        if selection:
            if not self.apply_text():
                self.draw()
                return
            self.selected = self.elements[selection[0]]['id']
            self.draw()

    def change_part(self, event=None):
        requested = self.part_box.current()
        self.part_box.current(self._part_index)
        if self.apply_text():
            self.part_box.current(requested)
            self.refresh()

    def click(self, event):
        x,y = (event.x-self.left)/self.scale,(event.y-self.top)/self.scale
        hits = [e for e in self.elements if e['x']-3 <= x <= e['x']+e['width']+3 and e['y']-3 <= y <= e['y']+e['height']+3]
        if hits:
            if not self.apply_text(): return
            self.selected = min(hits,key=lambda e:e['width']*e['height'])['id']
            self.draw()
        self.canvas.focus_set()

    def change(self, callback):
        before = copy.deepcopy(self.draft)
        callback()
        # Drop zero/default entries so reset restores the original layout key.
        for scope, values in list(self.draft.items()):
            for name, delta in list(values.items()):
                values[name] = {k:v for k,v in delta.items() if k not in ('dx_01mm','dy_01mm','text_by_part') or v}
                if not values[name]: del values[name]
            if not values: del self.draft[scope]
        try:
            config = self.config()
            code = make_barcode(self.part.part_no,1,config,date.today())
            render_zpl_row_parts(self.part,code,config)
            self.refresh()
            self.error.configure(text='')
            return True
        except ValueError:
            self.draft = before
            self.error.configure(text=self.t('invalid'))
            return False

    def apply_text(self):
        if self.selected in PROTECTED_TEXT: return True
        selected = next(e for e in self.elements if e['id']==self.selected)
        value = self.text_value.get()
        if value == selected['text']: return True
        try:
            validate_label_text(value)
        except ValueError:
            self.error.configure(text=self.t('text_invalid'))
            return False
        def update():
            delta = self.draft.setdefault(self.scope,{}).setdefault(self.selected,{})
            delta.setdefault('text_by_part',{})[part_text_key(self.part)] = value
        return self.change(update)

    def reset_text(self):
        self._text_context = None
        self.change(lambda:self.draft.get(self.scope,{}).get(self.selected,{}).get('text_by_part',{}).pop(part_text_key(self.part),None))

    def nudge(self, x, y):
        if not self.apply_text(): return 'break'
        def update():
            delta = self.draft.setdefault(self.scope,{}).setdefault(self.selected,{})
            delta['dx_01mm'] = delta.get('dx_01mm',0)+x*round(float(self.step.get())*10)
            delta['dy_01mm'] = delta.get('dy_01mm',0)+y*round(float(self.step.get())*10)
        self.change(update)
        return 'break'

    def resize(self):
        try:
            values = {'height':int(self.height.get())}
            if self.selected!='barcode': values['font_width']=int(self.font_width.get())
            if any(not 1<=v<=1500 for v in values.values()): raise ValueError()
        except ValueError:
            self.error.configure(text=self.t('number'))
            return
        if self.apply_text():
            self.change(lambda:self.draft.setdefault(self.scope,{}).setdefault(self.selected,{}).update(values))

    def _reset_changes(self, names):
        for name in names:
            delta = self.draft.get(self.scope,{}).get(name,{})
            texts = dict(delta.get('text_by_part',{}))
            texts.pop(part_text_key(self.part),None)
            if self.scope in self.draft:
                self.draft[self.scope][name] = {'text_by_part':texts} if texts else {}

    def reset_element(self):
        self._text_context = None
        self.change(lambda:self._reset_changes([self.selected]))

    def reset_model(self):
        self._text_context = None
        self.change(lambda:self._reset_changes(list(self.draft.get(self.scope,{}))))

    def save(self):
        if not self.apply_text(): return
        try:
            save_layout(self.manager, self.draft)
        except (ValueError, OSError, RuntimeError) as exc:
            self.error.configure(text=self.t('invalid') if isinstance(exc, LabelOutputError) else self.app.trans('part_operation_error'))
            return
        self.dialog.destroy()

    def closed(self,event):
        if event.widget is self.dialog:
            self.app.device_dialog=None
            if self.on_close is not None:
                self.on_close()
