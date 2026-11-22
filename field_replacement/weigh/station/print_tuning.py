"""Operator print adjustments without reconnecting hardware or resetting counts."""
import tkinter as tk
from tkinter import ttk

from .dialog_language import DialogLanguage
from .i18n import translate
from ..native.print_offsets import OFFSET_KEYS, normalize_offset


TEXT = {
    'label_editor': ('라벨 배치 편집', '编辑标签布局'),
    'title': ('인쇄 조절', '打印调整'),
    'density': ('인쇄 농도 · 작을수록 연함', '打印浓度 · 数值越小越浅'),
    'hint': ('다음 계량부터 적용 · 대기분은 이전 설정으로 먼저 출력 · 시리얼과 누적 유지', '从下一次称重生效 · 待打印标签先按原设置打印 · 保留序列号和累计数量'),
    'apply': ('저장·적용', '保存并应用'),
    'busy': ('대기 라벨을 먼저 마쳐 주세요. 생산 화면의 남은 라벨 인쇄를 사용하세요.', '请先完成待打印标签，可在生产画面点击打印剩余标签。'),
    'invalid': ('농도 범위: 0~{maximum}', '浓度范围：0~{maximum}'),
    'width': ('선택 모델 바코드 너비', '所选型号的条码宽度'),
    'trial': ('120%는 확대 시험 · 실물 스캔 확인 필요', '120% 为放大试验 · 请验证实物扫码'),
    'overflow': ('이 PART는 확대 후 여백이 부족합니다. 100%를 사용하세요.', '此 PART 放大后空白区不足，请使用 100%。'),
    'x': ('가로 X (mm) · − 왼쪽 / + 오른쪽', '横向 X (mm) · − 向左 / + 向右'),
    'y': ('세로 Y (mm) · − 위쪽 / + 아래쪽', '纵向 Y (mm) · − 向上 / + 向下'),
    'offset_hint': ('라벨 좌상단 기준 · 0은 원래 위치 · 전체 모델에 적용', '以标签左上角为基准 · 0 为原始位置 · 应用于所有型号'),
    'offset_invalid': ('오프셋 범위: −10~+10 mm (0.1 mm 단위)', '偏移范围：−10~+10 mm（步长 0.1 mm）'),
    'design_origin': ('현재 모델 v2: 하단 잘림 방지를 위해 배치 기준점을 용지 오른쪽으로 3.4 mm 보정',
                      '当前型号 v2：为避免底部截断，布局基准点已向纸张右侧调整 3.4 mm'),
}


class PrintTuning:
    def tuning_text(self, key, **values):
        return TEXT[key][1 if self.language == 'zh-CN' else 0].format(**values)

    def open_print_tuning(self):
        if self.device_dialog is not None:
            self.device_dialog.lift()
            return
        if self.print_busy or self.auto_setup_busy or self.part_dialog is not None:
            return
        dialog = tk.Toplevel(self.window)
        self.device_dialog = dialog  # Pause weighing while an operator edits.
        locale = DialogLanguage(dialog, lambda: self.language, self.change_language,
                                lambda language: TEXT['title'][language == 'zh-CN'])
        dialog.transient(self.window)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=20)
        body.pack(fill='both', expand=True)
        def edit_layout():
            dialog.destroy()
            self.open_label_layout()
        self.label_editor_button = locale.widget(ttk.Button, body, lambda: self.tuning_text('label_editor'),
                   command=edit_layout)
        self.label_editor_button.pack(fill='x', pady=(0, 12))
        maximum = 30
        density = tk.StringVar(value=str(self.settings.get('zpl_darkness', 6)))
        locale.widget(ttk.Label, body, lambda: self.tuning_text('density')).pack(anchor='w')
        line = ttk.Frame(body)
        line.pack(fill='x', pady=12)
        def step(delta):
            try: value = int(density.get())
            except ValueError: value = 0
            density.set(str(min(maximum, max(0, value + delta))))
        ttk.Button(line, text='−', command=lambda: step(-1)).pack(side='left')
        ttk.Spinbox(line, from_=0, to=maximum, width=5, textvariable=density,
                    font=('Microsoft YaHei UI', 24)).pack(side='left', padx=12)
        ttk.Button(line, text='+', command=lambda: step(1)).pack(side='left')
        selected_model = self.active_part.size if self.active_part else self.model_var.get()
        if self.settings.get('small_label_revision_by_model', {}).get(str(selected_model)) == 'scan-v2':
            locale.widget(ttk.Label, body, lambda: self.tuning_text('design_origin'), wraplength=420).pack(anchor='w')
        width = tk.StringVar(value=str(self.settings.get('barcode_width_by_model', {}).get(selected_model,100))+'%')
        offsets = [tk.StringVar(value=normalize_offset(self.settings.get(name, '0'))) for name in OFFSET_KEYS]
        locale.widget(ttk.Label, body, lambda: self.tuning_text('offset_hint'), wraplength=420).pack(anchor='w')
        for label, variable in zip(('x', 'y'), offsets):
            row = ttk.Frame(body)
            row.pack(fill='x', pady=6)
            locale.widget(ttk.Label, row, lambda label=label: self.tuning_text(label)).pack(side='left')
            ttk.Spinbox(row, from_=-10, to=10, increment=0.1, width=6,
                        textvariable=variable, font=('Microsoft YaHei UI', 20)).pack(side='right')
        locale.widget(ttk.Label, body, lambda: self.tuning_text('width')+' · '+selected_model).pack(anchor='w')
        ttk.Combobox(body, textvariable=width, values=('100%', '120%'), state='readonly', width=8).pack(anchor='w', pady=6)
        locale.widget(ttk.Label, body, lambda: self.tuning_text('trial'), wraplength=420).pack(anchor='w')
        locale.widget(ttk.Label, body, lambda: self.tuning_text('hint'), wraplength=420).pack(anchor='w')
        def text_in(language, value):
            for key in ('invalid', 'busy', 'overflow', 'offset_invalid'):
                ko, zh = (message.format(maximum=maximum) for message in TEXT[key])
                if value in (ko, zh):
                    return zh if language == 'zh-CN' else ko
            if value in (translate('ko', 'select_part_first'), translate('zh-CN', 'select_part_first')):
                return translate(language, 'select_part_first')
            return value
        error = ttk.Label(body, text='', foreground='#b42b3a', wraplength=420)
        error.pack(fill='x', pady=8)
        locale.add(lambda: error.configure(text=text_in(self.language, error.cget('text'))))
        def apply():
            try:
                try: value = int(density.get())
                except ValueError: raise ValueError(self.tuning_text('invalid', maximum=maximum))
                self.apply_print_tuning(value, int(width.get().rstrip('%')),
                                        offsets[0].get(),
                                        offsets[1].get())
            except (ValueError, OSError) as exc:
                error.configure(text=str(exc))
                return
            dialog.destroy()
        locale.widget(ttk.Button, body, lambda: self.tuning_text('apply'), command=apply).pack(fill='x')
        def closed(event):
            if event.widget is dialog:
                self.device_dialog = None
                if not getattr(self, 'closed', False):
                    self._rearm()
        dialog.bind('<Destroy>', closed, add='+')
