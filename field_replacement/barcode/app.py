import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, date
import serial
import serial.tools.list_ports
import threading
import queue
from collections import deque
import csv
from hashlib import sha256
import os
import re
import sys
import tempfile
import uuid
import time as monotonic_time
import logging
import sqlite3
import json
from pathlib import Path

from field_agent.barcode_logic import BarcodeRules, FieldPartError, build_field_parts, normalize_field_parts
from .scanner_service import (
    ScannerWorker,
    auto_assign_scanner_ports,
    conflicting_configured_lanes,
    detect_scanner_ports,
    port_identity,
)
from .process_lock import InterProcessFileLock
from .bridge import BarcodeOutbox, enqueue_event, initialize_outbox
from .part_registry import PartRegistry, rules_for
from .part_registry_ui import open_registry, TOOL_TEXT
from .work_history import read_layout, save_layout
from .work_view import BarcodeWorkView, LaneReading, TEXT as WORK_TEXT, live_reason
from field_agent.config import LanguagePreferences
from field_agent.protocol import SHANGHAI, event_time, timestamp
from field_replacement import VERSION

RUNTIME = None
PREFERENCES = None
PART_REGISTRY = None
PART_REVISION = 0
PART_OVERRIDES = {}
CONFIG_SAVE_LOCK = threading.Lock()

# Defaults contain no field parts, device identities, or deployed rules.
# Running requires the original local configuration and live archive.
DEFAULT_CONFIG = {
    "ports": {"A": "", "B": ""},
    "barcode": {
        "prefixes": [], "length": 21, "parity_index": 10,
        "recent_records_limit": 100, "allowed_sizes": [], "size_groups": {},
        "site_vendor_codes": [], "serial_length": 4, "any_scanner_parts": [],
        "part_rules": [], "model_part_prefixes": {}, "field_parts": {},
    },
    "scanner": {"auto_reconnect": True, "retry_seconds": 2, "identities": {"A": {}, "B": {}}},
    "production": {"require_group_selection": True, "default_group": ""},
}

# UI 스타일
UI_COLORS = {
    "bg": "#F5F7FB",
    "header_bg": "#0F172A",
    "header_fg": "#FFFFFF",
    "header_sub_fg": "#CBD5E1",
    "card_bg": "#E2E8F0",
    "text": "#0F172A",
    "muted": "#64748B",
    "list_bg": "#FFFFFF",
    "list_fg": "#1F2937",
    "list_ok_bg": "#87E68A",
    "list_err_bg": "#FF8A8A",
    "border": "#D1D5DB"
}
FONT_FAMILY = "Malgun Gothic"
LIST_FONT_FAMILY = "Cascadia Mono"

def _copy_default_config():
    return {
        "ports": {
            "A": DEFAULT_CONFIG["ports"]["A"],
            "B": DEFAULT_CONFIG["ports"]["B"]
        },
        "barcode": {
            "prefixes": list(DEFAULT_CONFIG["barcode"]["prefixes"]),
            "length": DEFAULT_CONFIG["barcode"]["length"],
            "parity_index": DEFAULT_CONFIG["barcode"]["parity_index"],
            "recent_records_limit": DEFAULT_CONFIG["barcode"]["recent_records_limit"],
            "allowed_sizes": list(DEFAULT_CONFIG["barcode"]["allowed_sizes"]),
            "size_groups": {
                name: list(sizes)
                for name, sizes in DEFAULT_CONFIG["barcode"]["size_groups"].items()
            },
            "site_vendor_codes": list(DEFAULT_CONFIG["barcode"]["site_vendor_codes"]),
            "serial_length": DEFAULT_CONFIG["barcode"]["serial_length"],
            "any_scanner_parts": list(DEFAULT_CONFIG["barcode"]["any_scanner_parts"]),
            "part_rules": [
                dict(rule)
                for rule in DEFAULT_CONFIG["barcode"]["part_rules"]
            ],
            "model_part_prefixes": dict(DEFAULT_CONFIG["barcode"]["model_part_prefixes"]),
            "field_parts": {}
        },
        "scanner": {
            "auto_reconnect": DEFAULT_CONFIG["scanner"]["auto_reconnect"],
            "retry_seconds": DEFAULT_CONFIG["scanner"]["retry_seconds"],
            "identities": {"A": {}, "B": {}}
        },
        "production": {
            "require_group_selection": DEFAULT_CONFIG["production"]["require_group_selection"],
            "default_group": DEFAULT_CONFIG["production"]["default_group"]
        }
    }

def _normalize_prefixes(prefixes):
    if not isinstance(prefixes, list):
        return list(DEFAULT_CONFIG["barcode"]["prefixes"])
    normalized = [str(p).strip() for p in prefixes if str(p).strip()]
    return normalized or list(DEFAULT_CONFIG["barcode"]["prefixes"])

def _normalize_sizes(sizes):
    if not isinstance(sizes, list):
        return list(DEFAULT_CONFIG["barcode"]["allowed_sizes"])
    normalized = [str(size).strip() for size in sizes if str(size).strip()]
    return normalized or list(DEFAULT_CONFIG["barcode"]["allowed_sizes"])

def _normalize_size_groups(groups):
    if not isinstance(groups, dict):
        return {
            name: list(sizes)
            for name, sizes in DEFAULT_CONFIG["barcode"]["size_groups"].items()
        }
    normalized = {}
    for name, sizes in groups.items():
        group_name = str(name).strip()
        if not group_name or not isinstance(sizes, list):
            continue
        group_sizes = [str(size).strip() for size in sizes if str(size).strip()]
        if group_sizes:
            normalized[group_name] = group_sizes
    return normalized or {
        name: list(sizes)
        for name, sizes in DEFAULT_CONFIG["barcode"]["size_groups"].items()
    }

def _normalize_site_vendor_codes(codes):
    if not isinstance(codes, list):
        return list(DEFAULT_CONFIG["barcode"]["site_vendor_codes"])
    normalized = [str(code).strip().upper() for code in codes if str(code).strip()]
    return normalized or list(DEFAULT_CONFIG["barcode"]["site_vendor_codes"])

def _normalize_any_scanner_parts(parts):
    if not isinstance(parts, list):
        return list(DEFAULT_CONFIG["barcode"]["any_scanner_parts"])
    normalized = [str(part).strip().upper() for part in parts if str(part).strip()]
    return normalized or list(DEFAULT_CONFIG["barcode"]["any_scanner_parts"])

def _normalize_part_rules(rules):
    if not isinstance(rules, list):
        return [dict(rule) for rule in DEFAULT_CONFIG["barcode"]["part_rules"]]
    normalized = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        part_no = str(rule.get("part_no", "")).strip().upper()
        size = str(rule.get("size", "")).strip()
        group = str(rule.get("group", "")).strip()
        scanner = str(rule.get("scanner", "")).strip().upper()
        if part_no and size and group:
            normalized.append({
                "part_no": part_no,
                "size": size,
                "group": group,
                "scanner": scanner if scanner in ("A", "B", "ANY") else ""
            })
    return normalized or [dict(rule) for rule in DEFAULT_CONFIG["barcode"]["part_rules"]]

def _normalize_model_part_prefixes(prefixes, size_groups):
    normalized = {
        group: prefix
        for group, prefix in DEFAULT_CONFIG["barcode"]["model_part_prefixes"].items()
        if group in size_groups
    }
    if isinstance(prefixes, dict):
        for group, prefix in prefixes.items():
            group_name = str(group).strip()
            value = str(prefix or "").strip().upper()
            if group_name in size_groups and value.isalnum():
                normalized[group_name] = value
    return normalized

def _normalize_field_parts(parts, size_groups):
    return {
        group: values
        for group, values in normalize_field_parts(parts).items()
        if group in size_groups
    }

def _to_bool(value, default):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return default

def _normalize_config(raw):
    if not isinstance(raw, dict):
        return _copy_default_config()

    if isinstance(raw.get("ports"), dict):
        ports_raw = raw.get("ports", {})
    else:
        ports_raw = {"A": raw.get("A"), "B": raw.get("B")}

    ports = {
        "A": (ports_raw.get("A") or DEFAULT_CONFIG["ports"]["A"]).strip().upper(),
        "B": (ports_raw.get("B") or DEFAULT_CONFIG["ports"]["B"]).strip().upper()
    }

    barcode_raw = raw.get("barcode", {}) if isinstance(raw.get("barcode"), dict) else {}
    legacy_position_config = "part_rules" not in barcode_raw and (
        "size_start" in barcode_raw or "size_length" in barcode_raw
    )
    if legacy_position_config:
        size_groups = {
            name: list(sizes)
            for name, sizes in DEFAULT_CONFIG["barcode"]["size_groups"].items()
        }
    else:
        size_groups = _normalize_size_groups(barcode_raw.get("size_groups"))
    default_allowed_sizes = [
        size
        for sizes in size_groups.values()
        for size in sizes
    ]
    allowed_sizes = _normalize_sizes(barcode_raw.get("allowed_sizes"))
    if legacy_position_config or "allowed_sizes" not in barcode_raw:
        allowed_sizes = default_allowed_sizes
    any_scanner_parts = _normalize_any_scanner_parts(barcode_raw.get("any_scanner_parts"))
    part_rules = _normalize_part_rules(barcode_raw.get("part_rules"))
    for rule in part_rules:
        if rule["part_no"] in any_scanner_parts:
            rule["scanner"] = "ANY"
    barcode = {
        "prefixes": _normalize_prefixes(barcode_raw.get("prefixes")),
        "length": int(barcode_raw.get("length", DEFAULT_CONFIG["barcode"]["length"])),
        "parity_index": int(barcode_raw.get("parity_index", DEFAULT_CONFIG["barcode"]["parity_index"])),
        "recent_records_limit": int(barcode_raw.get("recent_records_limit", DEFAULT_CONFIG["barcode"]["recent_records_limit"])),
        "allowed_sizes": allowed_sizes,
        "size_groups": size_groups,
        "site_vendor_codes": _normalize_site_vendor_codes(barcode_raw.get("site_vendor_codes")),
        "serial_length": int(barcode_raw.get("serial_length", DEFAULT_CONFIG["barcode"]["serial_length"])),
        "any_scanner_parts": any_scanner_parts,
        "part_rules": part_rules,
        "model_part_prefixes": _normalize_model_part_prefixes(
            barcode_raw.get("model_part_prefixes"), size_groups
        ),
        "field_parts": _normalize_field_parts(barcode_raw.get("field_parts"), size_groups)
    }

    scanner_raw = raw.get("scanner", {}) if isinstance(raw.get("scanner"), dict) else {}
    identities_raw = scanner_raw.get("identities", {}) if isinstance(scanner_raw.get("identities"), dict) else {}
    scanner = {
        "auto_reconnect": _to_bool(
            scanner_raw.get("auto_reconnect"), DEFAULT_CONFIG["scanner"]["auto_reconnect"]
        ),
        "retry_seconds": max(
            float(scanner_raw.get("retry_seconds", DEFAULT_CONFIG["scanner"]["retry_seconds"])),
            0.5
        ),
        "identities": {
            name: dict(identities_raw.get(name, {})) if isinstance(identities_raw.get(name), dict) else {}
            for name in ("A", "B")
        }
    }

    production_raw = raw.get("production", {}) if isinstance(raw.get("production"), dict) else {}
    production = {
        "require_group_selection": _to_bool(
            production_raw.get("require_group_selection"),
            DEFAULT_CONFIG["production"]["require_group_selection"]
        ),
        "default_group": str(
            production_raw.get("default_group", DEFAULT_CONFIG["production"]["default_group"])
        ).strip()
    }
    if production["default_group"] and production["default_group"] not in size_groups:
        production["default_group"] = ""

    return {
        "ports": ports,
        "barcode": barcode,
        "scanner": scanner,
        "production": production,
        "lane_swap": _checked_lane_swap(raw.get("wj_replacement_lane_swap")),
    }

def _checked_lane_swap(note):
    if note is None:
        return None
    if not isinstance(note, dict) or set(note) != {"id", "at", "before", "after"}:
        raise ValueError("Invalid saved scanner exchange")
    if (not isinstance(note["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", note["id"])
            or not isinstance(note["at"], str)):
        raise ValueError("Invalid saved scanner exchange")
    for pair in (note["before"], note["after"]):
        if (not isinstance(pair, dict) or set(pair) != {"A", "B"} or pair["A"] == pair["B"]
                or any(not isinstance(port, str) or not re.fullmatch(r"COM[1-9][0-9]{0,3}", port) for port in pair.values())):
            raise ValueError("Invalid saved scanner exchange")
    if note["after"] != {"A": note["before"]["B"], "B": note["before"]["A"]}:
        raise ValueError("Invalid saved scanner exchange")
    event_time(note["at"])
    return note

def _write_config_atomic(config):
    descriptor, temp_name = tempfile.mkstemp(
        prefix=".config-", suffix=".tmp", dir=str(CONFIG_FILE.parent)
    )
    os.close(descriptor)
    try:
        with open(temp_name, 'w', encoding='utf-8') as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_name, str(CONFIG_FILE))
        temp_name = None
        return True
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink()
            except OSError:
                pass


def save_config_sections(sections):
    """Reload and merge only selected top-level sections under a process lock."""
    with CONFIG_SAVE_LOCK:
        try:
            with InterProcessFileLock(CONFIG_LOCK_FILE, timeout=5.0):
                current = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, 'r', encoding='utf-8-sig') as handle:
                        loaded = json.load(handle)
                    if isinstance(loaded, dict):
                        current = loaded
                for key, value in sections.items():
                    current[key] = json.loads(json.dumps(value))
                normalized = _normalize_config(current)
                if not _write_config_atomic(current):
                    return None
                return normalized
        except (OSError, ValueError) as exc:
            RUNTIME.log.fault("program", "barcode_config_save_failed", exc)
            return None

def initialize(runtime):
    """Bind the preserved scanner workflow to the one local production archive."""
    global RUNTIME, PREFERENCES, CONFIG_FILE, CONFIG_LOCK_FILE, CSV_DIR, DB_FILE
    global CONFIG, SCANNER_PORTS, BARCODE_LENGTH, RECENT_RECORDS_LIMIT, SIZE_GROUPS
    global SCANNER_CONFIG, PRODUCTION_CONFIG, BARCODE_RULES
    global PART_REGISTRY, PART_REVISION, PART_OVERRIDES
    RUNTIME = runtime
    source = Path(runtime.settings["legacy_root"]).resolve(strict=True)
    CONFIG_FILE = source / "config.json"
    CONFIG_LOCK_FILE = source / "data" / ".config.lock"
    DB_FILE = source / "data" / "barcodes.db"
    for required in (CONFIG_FILE, DB_FILE):
        if required.is_symlink() or not required.is_file():
            raise ValueError("Production barcode archive and configuration must be present")
    with CONFIG_FILE.open(encoding="utf-8-sig") as stream:
        raw = json.load(stream)
    if not isinstance(raw, dict) or not isinstance(raw.get("barcode"), dict):
        raise ValueError("Invalid barcode configuration")
    CONFIG = _normalize_config(raw)
    SCANNER_PORTS = CONFIG["ports"]
    BARCODE_LENGTH = CONFIG["barcode"]["length"]
    RECENT_RECORDS_LIMIT = CONFIG["barcode"]["recent_records_limit"]
    SIZE_GROUPS = CONFIG["barcode"]["size_groups"]
    SCANNER_CONFIG = CONFIG["scanner"]
    PRODUCTION_CONFIG = CONFIG["production"]
    PART_REGISTRY = PartRegistry(Path(runtime.data))
    PART_REVISION, PART_OVERRIDES = PART_REGISTRY.read()
    BARCODE_RULES = rules_for(CONFIG["barcode"], PART_OVERRIDES)
    if (not SIZE_GROUPS or not BARCODE_RULES.prefixes or not BARCODE_RULES.site_vendor_codes
            or not BARCODE_RULES.part_rules):
        raise ValueError("Barcode rules are incomplete")
    CSV_DIR = Path(runtime.data) / "exports"
    CSV_DIR.mkdir(exist_ok=True)
    PREFERENCES = LanguagePreferences(runtime.data)
    if not PREFERENCES.persisted:
        PREFERENCES.set(runtime.settings["language"])

def apply_part_revision(revision, overrides):
    global PART_REVISION, PART_OVERRIDES, BARCODE_RULES
    BARCODE_RULES = rules_for(CONFIG["barcode"], overrides)
    PART_REVISION, PART_OVERRIDES = revision, overrides

def save_field_parts(product_group, prefix, parts):
    """Persist the floor-entered A/B target parts and apply them immediately."""
    global CONFIG, BARCODE_RULES
    barcode = json.loads(json.dumps(CONFIG["barcode"]))
    barcode.setdefault("model_part_prefixes", {})[product_group] = prefix
    barcode.setdefault("field_parts", {})[product_group] = dict(parts)
    updated = save_config_sections({"barcode": barcode})
    if updated is None:
        return False
    CONFIG = updated
    BARCODE_RULES = rules_for(CONFIG["barcode"], PART_OVERRIDES)
    RUNTIME.log.record("program", "barcode_rule_changed")
    return True

def list_available_com_ports():
    ports = []
    for port in serial.tools.list_ports.comports():
        label = f"{port.device} - {port.description}" if port.description else port.device
        ports.append((port.device.upper(), label))
    ports.sort(key=lambda item: item[0])
    return ports

def get_available_port_objects():
    return list(serial.tools.list_ports.comports())

def capture_port_identity(device):
    selected = str(device or "").strip().upper()
    for item in get_available_port_objects():
        if str(item.device).upper() == selected:
            return port_identity(item)
    return {}

def detect_and_assign_scanners():
    candidates = detect_scanner_ports(get_available_port_objects())
    assigned = auto_assign_scanner_ports(
        SCANNER_PORTS,
        SCANNER_CONFIG.get("identities", {}),
        candidates,
    )
    return assigned, candidates

def save_ports(ports, identities=None, *, lane_swap=None):
    global CONFIG, SCANNER_PORTS, SCANNER_CONFIG
    updated_ports = dict(CONFIG["ports"])
    updated_scanner = json.loads(json.dumps(CONFIG["scanner"]))
    updated_ports["A"] = ports.get("A", CONFIG["ports"]["A"])
    updated_ports["B"] = ports.get("B", CONFIG["ports"]["B"])
    if identities is not None:
        for scanner in ("A", "B"):
            if scanner in identities:
                # Clear a stale identity when a manually selected COM port is
                # not currently visible. This prevents silent redirection to
                # the other scanner's port.
                updated_scanner["identities"][scanner] = dict(identities[scanner] or {})
    sections = {"ports": updated_ports, "scanner": updated_scanner}
    if lane_swap is not None:
        sections["wj_replacement_lane_swap"] = lane_swap
    updated_config = save_config_sections(sections)
    if updated_config is None:
        return False
    CONFIG = updated_config
    SCANNER_PORTS = CONFIG["ports"]
    SCANNER_CONFIG = CONFIG["scanner"]
    return True

# 로깅 설정
LANG = {
    'ko': {
        'title': 'WJ 바코드 검사',
        'storage_fault': '기록을 저장하지 못했습니다. 저장소를 확인한 뒤 다시 실행하세요.',
        'startup_fault': '바코드 앱을 열 수 없습니다. 전환 상태와 기존 설정을 확인하세요.',
        'scanner_a_status': 'A 정상 스캔',
        'scanner_b_status': 'B 정상 스캔',
        'error': '오류',
        'duplicate': '중복',
        'a_record': 'A 스캔 기록',
        'b_record': 'B 스캔 기록',
        'export_csv': 'CSV 내보내기',
        'export_pdf': 'PDF 보고서',
        'error_report': '오류 보고서',
        'reset': '전체 기록 삭제',
        'admin': '관리자 모드',
        'quit': '종료',
        'master_monitor': '통합 모니터',
        'select_lang': '언어를 선택하세요',
        'lang_ko': '한국어',
        'lang_zh': '中文',
        'start_date': '시작 날짜',
        'end_date': '종료 날짜',
        'ok': '확인',
        'cancel': '취소',
        'save_csv': 'CSV로 저장',
        'save_done': 'CSV 파일이 저장되었습니다:',
        'loading': '불러오는 중...',
        'reset_confirm': '공유 스캔 기록과 이 앱의 CSV를 초기화할까요? 이미 읽은 바코드를 다시 스캔할 수 있게 됩니다.',
        'reset_done': '모든 데이터가 삭제되었습니다.',
        'admin_set': '설정이 저장되었습니다.',
        'error_title': '오류',
        'success': '성공',
        'csv_fail': 'CSV 내보내기 실패:',
        'pdf_fail': 'PDF 생성 실패:',
        'report_title': '오류 보고서',
        'total_error': '총 오류',
        'dups': '중복',
        'invalid': '유효하지 않은 바코드',
        'wrong': '스캐너 불일치',
        'over': '21자 초과',
        'time': '시간',
        'scanner': '스캐너',
        'barcode': '바코드',
        'size': '사이즈',
        'status': '상태',
        'errtype': '오류 종류',
        'select_com_a': 'A 스캐너 COM 포트 (예: COM5)',
        'select_com_b': 'B 스캐너 COM 포트 (예: COM6)',
        'confirm_quit': '프로그램을 종료하시겠습니까?',
        'product_group_label': '생산 모델군',
        'select_product_group_title': '생산 모델 선택',
        'select_product_group_prompt': '생산할 모델군을 선택하세요',
        'default_suffix': '기본',
        'change_product_group': '모델 변경',
        'product_group_changed': '생산 모델군이 변경되었습니다:',
        'reconnect_scanners': '스캐너 재연결',
        'reconnect_title': '스캐너 포트 선택 / 재연결',
        'reconnect_prompt': '사용할 COM 포트를 선택한 뒤 적용하면 프로그램 재시작 없이 바로 재연결됩니다.',
        'scanner_a_port': 'A 스캐너',
        'scanner_b_port': 'B 스캐너',
        'auto_detect_scanners': '스캐너 자동 감지',
        'auto_detect_short': '지원되는 스캐너가 {count}대만 감지되었습니다.\n감지 포트: {ports}',
        'auto_detect_failed': '두 스캐너를 서로 다른 포트로 구분하지 못했습니다.',
        'auto_detect_done': '스캐너 2대를 자동 감지했습니다.\nA 스캐너: {a}\nB 스캐너: {b}\n\n“적용 후 재연결”을 눌러 설정을 완료하세요.',
        'refresh_ports': '포트 새로고침',
        'apply_reconnect': '적용 후 재연결',
        'reconnect_done': '포트 설정을 저장하고 재연결을 시작했습니다.',
        'no_com_ports': '사용 가능한 COM 포트가 없습니다.',
        'port_required': 'A/B 스캐너 포트를 모두 선택하세요.',
        'ports_must_differ': 'A/B 스캐너에 서로 다른 COM 포트를 선택하세요.',
        'config_save_failed': '포트 설정을 저장하지 못했습니다. 프로그램 폴더의 쓰기 권한을 확인하세요.',
        'detected_ports': '현재 감지된 포트: {ports}',
        'none': '없음',
        'scanner_state_connected': '연결됨',
        'scanner_state_connecting': '연결 중',
        'scanner_state_retrying': '재시도 중',
        'scanner_state_waiting': '포트 대기',
        'scanner_state_paused': '일시 정지',
        'scanner_state_stopped': '중지',
        'scanner_rx_waiting': '첫 바이트 대기',
        'scanner_rx_seen': '첫 바이트 수신',
        'overlength_message': '바코드가 연속으로 입력되어 {length}자를 초과했습니다:\n{barcode}\n\n2초 후 스캔을 다시 시작합니다.',
        'master_launch_failed': '통합 모니터 실행 실패: {error}',
        'date_range_title': '기간 선택',
        'year_unit': '년',
        'month_unit': '월',
        'day_unit': '일',
        'input_error_title': '입력 오류',
        'invalid_date': '날짜를 모두 올바르게 입력하세요.',
        'reset_failed': '데이터를 삭제하는 중 오류가 발생했습니다: {error}',
        'csv_file_type': 'CSV 파일',
        'unknown_status': '알 수 없는 상태 ({code})',
        'web_title': '바코드 모니터',
        'web_updated': '갱신',
        'web_production': '생산 모델군',
        'field_parts': '대상 품번 설정',
        'field_parts_title': '대상 품번 설정',
        'field_parts_prompt': '품번 마지막 4자리를 입력하세요. A는 홀수, B는 짝수로 끝나야 합니다.',
        'field_parts_header': '대상 품번',
        'field_parts_none': '미설정',
        'field_prefix': '품번 앞자리',
        'field_suffix_a': 'A 스캐너 (홀수)',
        'field_suffix_b': 'B 스캐너 (짝수)',
        'field_preview': '적용될 품번  A: {a}   B: {b}',
        'field_saved': '대상 품번이 적용되었습니다.\n{group}\nA: {a}\nB: {b}',
        'field_save_failed': '대상 품번을 저장하지 못했습니다. 프로그램 폴더의 쓰기 권한을 확인하세요.',
        'field_error_prefix_invalid': '품번 앞자리가 올바르지 않습니다.',
        'field_error_prefix_mismatch': '품번은 {prefixes}(으)로 시작해야 합니다.',
        'field_error_suffix_invalid': '{scanner} 스캐너 품번 뒷자리는 숫자 4자리로 입력하세요.',
        'field_error_parity_mismatch': '{scanner} 스캐너 품번이 홀짝 규칙에 맞지 않습니다.\n(A는 홀수, B는 짝수로 끝나야 합니다)',
        'field_error_suffix_required': 'A 또는 B 품번 뒷자리를 입력하세요.',
        'field_error_group_required': '생산 모델군을 선택하세요.',
        'status_msg': {
            'ok': '정상',
            'duplicate': '중복',
            'invalid': '유효하지 않은 바코드',
            'wrong_scanner_A': '스캐너 불일치(A에서 스캔 필요)',
            'wrong_scanner_B': '스캐너 불일치(B에서 스캔 필요)',
            'over21': '연속으로 입력된 바코드(21자 초과)',
            'wrong_product_group': '현재 생산 모델군과 불일치',
            'scan_error': '스캔 오류',
        },
    },
    'zh': {
        'storage_fault': '记录保存失败。请检查存储后重新启动。',
        'startup_fault': '无法打开扫码程序。请检查切换状态和原配置。',
        'title': 'WJ 条码检查',
        'scanner_a_status': 'A 正常扫码数',
        'scanner_b_status': 'B 正常扫码数',
        'error': '错误',
        'duplicate': '重复',
        'a_record': 'A 扫码记录',
        'b_record': 'B 扫码记录',
        'export_csv': '导出 CSV',
        'export_pdf': '生成 PDF 报告',
        'error_report': '错误报告',
        'reset': '清除全部记录',
        'admin': '管理员模式',
        'quit': '退出',
        'master_monitor': '综合监控台',
        'select_lang': '请选择语言',
        'lang_ko': '韩语',
        'lang_zh': '中文',
        'start_date': '开始日期',
        'end_date': '结束日期',
        'ok': '确认',
        'cancel': '取消',
        'save_csv': '保存为 CSV',
        'save_done': 'CSV 文件已保存：',
        'loading': '加载中...',
        'reset_confirm': '是否清除共享扫码记录及本程序的 CSV？清除后可以重新扫描原条码。',
        'reset_done': '所有数据已清除。',
        'admin_set': '设置已保存。',
        'error_title': '错误',
        'success': '成功',
        'csv_fail': 'CSV 导出失败：',
        'pdf_fail': 'PDF 生成失败：',
        'report_title': '错误报告',
        'total_error': '错误总数',
        'dups': '重复',
        'invalid': '无效条码',
        'wrong': '扫码枪不匹配',
        'over': '超过21个字符',
        'time': '时间',
        'scanner': '扫码枪',
        'barcode': '条码',
        'size': '尺寸',
        'status': '状态',
        'errtype': '错误类型',
        'select_com_a': 'A 扫码枪 COM 端口（例如：COM5）',
        'select_com_b': 'B 扫码枪 COM 端口（例如：COM6）',
        'confirm_quit': '确定要退出程序吗？',
        'product_group_label': '生产机型组',
        'select_product_group_title': '选择生产机型',
        'select_product_group_prompt': '请选择要生产的机型组',
        'default_suffix': '默认',
        'change_product_group': '切换机型',
        'product_group_changed': '生产机型组已切换为：',
        'reconnect_scanners': '重新连接扫码枪',
        'reconnect_title': '选择扫码枪端口 / 重新连接',
        'reconnect_prompt': '选择要使用的 COM 端口并应用后，无需重启程序即可重新连接扫码枪。',
        'scanner_a_port': 'A 扫码枪',
        'scanner_b_port': 'B 扫码枪',
        'auto_detect_scanners': '自动检测扫码枪',
        'auto_detect_short': '仅检测到 {count} 台支持型号的扫码枪。\n检测到的端口：{ports}',
        'auto_detect_failed': '无法将两台扫码枪分配到不同端口。',
        'auto_detect_done': '已自动检测到两台扫码枪。\nA 扫码枪：{a}\nB 扫码枪：{b}\n\n请点击“应用并重新连接”完成设置。',
        'refresh_ports': '刷新端口',
        'apply_reconnect': '应用并重新连接',
        'reconnect_done': '端口设置已保存，正在重新连接扫码枪。',
        'no_com_ports': '没有可用的 COM 端口。',
        'port_required': '请选择 A/B 扫码枪端口。',
        'ports_must_differ': '请为 A/B 扫码枪选择不同的 COM 端口。',
        'config_save_failed': '无法保存端口设置。请检查程序文件夹的写入权限。',
        'detected_ports': '当前检测到的端口：{ports}',
        'none': '无',
        'scanner_state_connected': '已连接',
        'scanner_state_connecting': '正在连接',
        'scanner_state_retrying': '正在重试',
        'scanner_state_waiting': '等待端口',
        'scanner_state_paused': '已暂停',
        'scanner_state_stopped': '已停止',
        'scanner_rx_waiting': '等待首字节',
        'scanner_rx_seen': '已收到首字节',
        'overlength_message': '条码被连续读取，长度超过 {length} 个字符：\n{barcode}\n\n2秒后恢复扫码。',
        'master_launch_failed': '启动综合监控台失败：{error}',
        'date_range_title': '选择日期范围',
        'year_unit': '年',
        'month_unit': '月',
        'day_unit': '日',
        'input_error_title': '输入错误',
        'invalid_date': '请正确填写完整日期。',
        'reset_failed': '清除数据时发生错误：{error}',
        'csv_file_type': 'CSV 文件',
        'unknown_status': '未知状态（{code}）',
        'web_title': '条码监控',
        'web_updated': '更新',
        'web_production': '生产机型组',
        'field_parts': '设置目标料号',
        'field_parts_title': '设置目标料号',
        'field_parts_prompt': '请输入料号后4位。A 须以奇数结尾，B 须以偶数结尾。',
        'field_parts_header': '目标料号',
        'field_parts_none': '未设置',
        'field_prefix': '料号前缀',
        'field_suffix_a': 'A 扫码枪（奇数）',
        'field_suffix_b': 'B 扫码枪（偶数）',
        'field_preview': '将应用的料号  A：{a}   B：{b}',
        'field_saved': '目标料号已应用。\n{group}\nA：{a}\nB：{b}',
        'field_save_failed': '无法保存目标料号。请检查程序文件夹的写入权限。',
        'field_error_prefix_invalid': '料号前缀不正确。',
        'field_error_prefix_mismatch': '料号必须以 {prefixes} 开头。',
        'field_error_suffix_invalid': '{scanner} 扫码枪料号后位须为4位数字。',
        'field_error_parity_mismatch': '{scanner} 扫码枪料号不符合奇偶规则。\n（A 须以奇数结尾，B 须以偶数结尾）',
        'field_error_suffix_required': '请输入 A 或 B 料号后4位。',
        'field_error_group_required': '请选择生产机型组。',
        'status_msg': {
            'ok': '正常',
            'duplicate': '重复扫描',
            'invalid': '条码无效',
            'wrong_scanner_A': '扫码枪不匹配（应使用 A 扫码枪）',
            'wrong_scanner_B': '扫码枪不匹配（应使用 B 扫码枪）',
            'over21': '条码连续读取（超过21个字符）',
            'wrong_product_group': '与当前生产机型组不符',
            'scan_error': '扫码错误',
        },
    },
}


def normalize_status_code(status):
    """Normalize current and legacy database status text to a stable code."""
    code = str(status or '').strip()
    aliases = {
        '정상': 'ok',
        '중복': 'duplicate',
        '유효하지 않음': 'invalid',
        '오류': 'scan_error',
        '에러': 'scan_error',
        '생산 제품군 불일치': 'wrong_product_group',
        '생산 모델군 불일치': 'wrong_product_group',
    }
    if code in aliases:
        return aliases[code]
    if code.startswith('유효하지'):
        return 'invalid'
    if code.startswith(('붙어서', '바코드 길이 초과', '연속으로 입력된 바코드')):
        return 'over21'
    if code.startswith(('잘못된 스캐너', '스캐너 불일치', '스캐너 오류')):
        if 'A' in code:
            return 'wrong_scanner_A'
        if 'B' in code:
            return 'wrong_scanner_B'
    return code


def localized_status(status, language='ko'):
    language = language if language in LANG else 'ko'
    raw = str(status or '').strip()
    code = normalize_status_code(raw)
    translated = LANG[language]['status_msg'].get(code)
    if translated:
        return translated
    return LANG[language]['unknown_status'].format(code=raw or '-')

SCAN_REASONS = {
    "ok": "scan_match",
    "duplicate": "scan_duplicate",
    "invalid": "scan_invalid",
    "over21": "scan_overlength",
    "wrong_product_group": "scan_wrong_product_group",
    "wrong_scanner_A": "scan_wrong_device",
    "wrong_scanner_B": "scan_wrong_device",
}


def scanner_failure_reason(message):
    text = message.lower()
    if "permissionerror" in text or "access is denied" in text or "winerror 5" in text:
        return "port_access_denied"
    if "filenotfounderror" in text or "cannot find" in text or "winerror 2" in text:
        return "port_not_found"
    if "timeout" in text or "semaphore" in text or "winerror 121" in text:
        return "port_timeout"
    return "port_io_failure"


def open_scanner(port, *args, **kwargs):
    if RUNTIME.stop.is_set():
        raise RuntimeError("Barcode device activation ended")
    return serial.Serial(port, *args, **kwargs)


class BarcodeManager:
    def __init__(self, production_group=""):
        self.stats = {'A': 0, 'B': 0, 'errors': 0, 'duplicates': 0}
        self.production_group = production_group
        self.scanner_records = {
            'A': deque(maxlen=RECENT_RECORDS_LIMIT),
            'B': deque(maxlen=RECENT_RECORDS_LIMIT)
        }
        self.db_lock = threading.Lock()
        self._group_counts_cache = None
        self._group_counts_data_version = None
        self.conn = self._get_conn()
        self.create_table()
        self.flush_lane_swap()

    def set_production_group(self, production_group):
        self.production_group = production_group

    def _get_conn(self):
        try:
            conn = sqlite3.connect(DB_FILE.as_uri() + "?mode=rw", uri=True,
                                   check_same_thread=False, timeout=0.5)
            conn.execute("PRAGMA journal_mode=WAL")  # Write-Ahead Logging 모드 사용
            conn.execute("PRAGMA synchronous=FULL")
            return conn
        except sqlite3.Error as e:
            logging.error(f"데이터베이스 연결 실패: {e}")
            raise

    def create_table(self):
        with self.db_lock:
            c = self.conn.cursor()
            c.execute('''CREATE TABLE IF NOT EXISTS barcodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                time TEXT,
                scanner TEXT,
                barcode TEXT,
                status TEXT,
                product_size TEXT,
                product_group TEXT
            )''')
            c.execute('''CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )''')
            initialize_outbox(self.conn)
            c.execute("SELECT value FROM app_meta WHERE key = 'database_id'")
            database_row = c.fetchone()
            if database_row:
                self.database_id = database_row[0]
            else:
                self.database_id = str(uuid.uuid4())
                c.execute(
                    "INSERT INTO app_meta (key, value) VALUES ('database_id', ?)",
                    (self.database_id,)
                )
            c.execute("PRAGMA table_info(barcodes)")
            columns = {row[1] for row in c.fetchall()}
            if "product_size" not in columns:
                c.execute("ALTER TABLE barcodes ADD COLUMN product_size TEXT")
            if "product_group" not in columns:
                c.execute("ALTER TABLE barcodes ADD COLUMN product_group TEXT")
            if PART_REVISION:
                # Managed part rules apply to future scans. Reopening the app
                # must not reclassify decisions made before a rule was edited.
                self.conn.commit()
                return
            # Keep legacy reconciliation semantics without loading the entire
            # production history into Python memory at startup.
            reader = self.conn.execute(
                "SELECT id, scanner, barcode, status, product_size, product_group FROM barcodes ORDER BY id"
            )
            while True:
                rows = reader.fetchmany(1000)
                if not rows:
                    break
                updates = []
                for row_id, scanner, barcode, status, product_size, product_group in rows:
                    size = self.get_product_size(barcode)
                    group = self.get_product_group(size, barcode)
                    new_status = status
                    if status == "wrong_product_group" and group == self.production_group:
                        expected = self.get_expected_scanner(barcode)
                        if expected == "ANY" or expected == scanner:
                            new_status = "ok"
                        elif expected in ("A", "B"):
                            new_status = f"wrong_scanner_{expected}"
                    if size != product_size or group != product_group or new_status != status:
                        updates.append((new_status, size, group, row_id))
                c.executemany(
                    "UPDATE barcodes SET status = ?, product_size = ?, product_group = ? WHERE id = ?",
                    updates,
                )
            reader.close()
            self.conn.commit()
            self._group_counts_cache = None

    def ensure_indexes(self):
        with self.db_lock:
            c = self.conn.cursor()
            c.execute("CREATE INDEX IF NOT EXISTS idx_barcodes_barcode ON barcodes(barcode)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_barcodes_status ON barcodes(status)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_barcodes_scanner ON barcodes(scanner)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_barcodes_product_size ON barcodes(product_size)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_barcodes_product_group ON barcodes(product_group)")
            self.conn.commit()

    def load_stats_and_recent(self):
        self.ensure_indexes()
        ok_statuses = ('ok', '정상')
        dup_statuses = ('duplicate', '중복')
        with self.db_lock:
            c = self.conn.cursor()
            # 통계 로드
            c.execute("SELECT scanner, COUNT(*) FROM barcodes WHERE status IN (?, ?) GROUP BY scanner", ok_statuses)
            ok_counts = dict(c.fetchall())
            c.execute("SELECT COUNT(*) FROM barcodes")
            total = c.fetchone()[0]
            c.execute("SELECT COUNT(*) FROM barcodes WHERE status IN (?, ?)", ok_statuses)
            ok_total = c.fetchone()[0]
            c.execute("SELECT COUNT(*) FROM barcodes WHERE status IN (?, ?)", dup_statuses)
            dup_total = c.fetchone()[0]
            # 최근 기록만 로드
            c.execute(
                "SELECT time, scanner, barcode, status, product_size FROM barcodes ORDER BY id DESC LIMIT ?",
                (RECENT_RECORDS_LIMIT,)
            )
            rows = c.fetchall()

        self.stats = {
            'A': ok_counts.get('A', 0),
            'B': ok_counts.get('B', 0),
            'errors': max(total - ok_total - dup_total, 0),
            'duplicates': dup_total
        }
        self.scanner_records = {
            'A': deque(maxlen=RECENT_RECORDS_LIMIT),
            'B': deque(maxlen=RECENT_RECORDS_LIMIT)
        }
        for time, scanner, barcode, status, product_size in reversed(rows):
            self.scanner_records[scanner].append((time, barcode, status, product_size or ""))
        return rows

    def get_last_ok_scanner(self, barcode):
        ok_statuses = ('ok', '정상')
        with self.db_lock:
            c = self.conn.cursor()
            c.execute(
                "SELECT scanner FROM barcodes WHERE barcode = ? AND status IN (?, ?) ORDER BY id DESC LIMIT 1",
                (barcode, ok_statuses[0], ok_statuses[1])
            )
            row = c.fetchone()
        return row[0] if row else None

    def _event(self, moment, kind, result, reason, **fields):
        config = json.dumps([CONFIG["barcode"], PART_OVERRIDES, SCANNER_PORTS, self.production_group],
                            sort_keys=True, ensure_ascii=False).encode()
        return {
            "app": "barcode", "app_version": VERSION, "agent_version": VERSION,
            "config_version": sha256(config).hexdigest(), "mode": RUNTIME.mode,
            "occurred_at": moment, "type": kind, "result": result, "reason": reason, **fields,
        }

    def flush_lane_swap(self):
        """Recover the audit once after atomic configuration save or a crash."""
        exchange = CONFIG.get("lane_swap")
        if not exchange:
            return False
        with self.db_lock, self.conn:
            self.conn.execute("CREATE TABLE IF NOT EXISTS barcode_lane_swaps (id TEXT PRIMARY KEY)")
            if not self.conn.execute("INSERT OR IGNORE INTO barcode_lane_swaps VALUES (?)",
                                     (exchange["id"],)).rowcount:
                return False
            enqueue_event(self.conn, self._event(
                exchange["at"], "operator.action", "info", "barcode_lane_swapped",
                detail={"action": "swap_lanes", "operation_id": exchange["id"],
                        "before": exchange["before"], "after": exchange["after"]},
            ))
        return True

    def add_barcode(self, scanner, barcode, recorded_at):
        began = monotonic_time.monotonic()
        decision = BARCODE_RULES.evaluate(scanner, barcode, self.production_group)
        if decision.status not in ("over21", "invalid", "wrong_product_group"):
            previous = self.get_last_ok_scanner(decision.barcode)
            decision = BARCODE_RULES.evaluate(
                scanner, decision.barcode, self.production_group, previous
            )

        code = decision.barcode
        detail = {}
        if decision.status.startswith("wrong_scanner_"):
            detail["expected_device"] = decision.status[-1]
        if decision.product_group:
            detail["product_group"] = decision.product_group[:128]
        allowed = len(code.encode("utf-8")) <= 256 and "\0" not in code
        if not allowed:
            detail["source_value_omitted"] = True
        moment = timestamp(datetime.strptime(recorded_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI))
        part_rule = BARCODE_RULES.get_part_rule(code) if allowed else None
        part_no = (part_rule or {}).get("part_no")
        event = self._event(moment, "scan.recorded", "ok" if decision.success else "ng",
                            SCAN_REASONS[decision.status], device=scanner, status_raw=decision.status,
                            barcode=code if allowed else None, detail=detail,
                            part_no=part_no if isinstance(part_no, str) and len(part_no) <= 128 else None)
        self.insert_db(
            recorded_at, scanner, code, decision.status, decision.product_size, decision.product_group,
            event=event,
        )
        RUNTIME.last_work(moment)
        with suppress(OSError):
            RUNTIME.log.record("program", "barcode_decision", lane=scanner, reason=decision.status,
                               elapsed_ms=round((monotonic_time.monotonic() - began) * 1000))
        if decision.success:
            self.stats[scanner] += 1
        elif decision.status == "duplicate":
            self.stats["duplicates"] += 1
        else:
            self.stats["errors"] += 1

        # 초과 길이는 팝업으로 별도 표시하고, 나머지는 최근 기록에도 남긴다.
        if decision.status != "over21":
            self.scanner_records[scanner].append(
                (recorded_at, decision.barcode, decision.status, decision.product_size)
            )
        return decision.success, decision.status

    def insert_db(self, time, scanner, barcode, status, product_size=None, product_group=None, *, event):
        with self.db_lock, self.conn:
            c = self.conn.cursor()
            c.execute(
                "INSERT INTO barcodes (time, scanner, barcode, status, product_size, product_group) VALUES (?, ?, ?, ?, ?, ?)",
                (time, scanner, barcode, status, product_size, product_group)
            )
            enqueue_event(self.conn, event)
        with self.db_lock:
            # Update the already initialized summary after durable insertion.
            # A retry/duplicate/error must never inflate the OK counters.
            if self._group_counts_cache is not None and status in ('ok', '정상'):
                counts = self._group_counts_cache.setdefault(product_group or 'Unknown', {'A': 0, 'B': 0})
                if scanner in counts:
                    counts[scanner] += 1

    def group_scanner_counts_locked(self):
        """Return a detached summary; caller holds db_lock with the row query.

        Build once, update on inserts, and rebuild after reset or a write from
        another SQLite connection. Polling and backup pages do not rescan history.
        """
        data_version = self.conn.execute('PRAGMA data_version').fetchone()[0]
        if self._group_counts_cache is None or data_version != self._group_counts_data_version:
            counts = {}
            for group, scanner, count in self.conn.execute(
                "SELECT COALESCE(product_group, ''), scanner, COUNT(*) FROM barcodes "
                "WHERE status IN ('ok', '정상') GROUP BY product_group, scanner"
            ):
                values = counts.setdefault(group or 'Unknown', {'A': 0, 'B': 0})
                if scanner in values:
                    values[scanner] += count
            self._group_counts_cache = counts
            self._group_counts_data_version = data_version
        return {group: dict(values) for group, values in self._group_counts_cache.items()}

    def reset(self):
        database_id = str(uuid.uuid4())
        with self.db_lock, self.conn:
            self.conn.execute("DELETE FROM barcodes")
            self.conn.execute("DELETE FROM sqlite_sequence WHERE name='barcodes'")
            self.conn.execute("UPDATE app_meta SET value=? WHERE key='database_id'", (database_id,))
            enqueue_event(self.conn, self._event(timestamp(), "operator.action", "info", "barcode_reset",
                                                 detail={"action": "reset"}))
        self.database_id = database_id
        self._group_counts_cache = None
        self.stats = {'A': 0, 'B': 0, 'errors': 0, 'duplicates': 0}
        self.scanner_records = {
            'A': deque(maxlen=RECENT_RECORDS_LIMIT),
            'B': deque(maxlen=RECENT_RECORDS_LIMIT)
        }

    def export_csv(self, language='ko'):
        now = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join(CSV_DIR, f"scanned_{now}.csv")
        # A separate WAL reader supplies a consistent snapshot without holding
        # the scanning connection's lock during file I/O. Stream bounded batches
        # rather than rows + dictionaries + a pandas/numpy DataFrame in memory.
        temporary_path = None
        reader_conn = sqlite3.connect(str(DB_FILE), timeout=30)
        try:
            reader_conn.execute('PRAGMA query_only=ON')
            cursor = reader_conn.execute(
                'SELECT time, scanner, barcode, status, product_size, product_group FROM barcodes ORDER BY id ASC'
            )
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='',
                                             dir=str(CSV_DIR), suffix='.tmp', delete=False) as output:
                temporary_path = output.name
                writer = csv.writer(output)
                writer.writerow(['Time', 'Scanner', 'Barcode', 'Size', 'ProductGroup', 'Status', 'StatusText'])
                while True:
                    rows = cursor.fetchmany(1000)
                    if not rows:
                        break
                    writer.writerows(
                        (t, scanner, barcode, size, group, status, localized_status(status, language))
                        for t, scanner, barcode, status, size, group in rows
                    )
            os.replace(temporary_path, path)
            temporary_path = None
        finally:
            reader_conn.close()
            if temporary_path is not None:
                os.unlink(temporary_path)
        logging.info(f"CSV exported to {path}")
        return path

    def get_product_size(self, barcode):
        return BARCODE_RULES.get_product_size(barcode)

    def get_product_group(self, product_size, barcode=None):
        return BARCODE_RULES.get_product_group(product_size, barcode)

    def get_part_rule(self, barcode):
        return BARCODE_RULES.get_part_rule(barcode)

    def has_valid_site_vendor(self, barcode, rule):
        return BARCODE_RULES.has_valid_site_vendor(barcode, rule)

    def has_valid_serial(self, barcode):
        return BARCODE_RULES.has_valid_serial(barcode)

    def get_expected_scanner(self, barcode):
        return BARCODE_RULES.get_expected_scanner(barcode)

    def is_valid_barcode(self, barcode):
        return BARCODE_RULES.is_valid_barcode(barcode)

class BarcodeApp:
    def __init__(self, root, lang, production_group):
        self.lang = lang
        self.L = LANG[lang]
        self.root = root
        self.root.title(self.L['title'])
        self.layout = read_layout(RUNTIME.data)
        self.set_layout_geometry()
        self.root.configure(bg=UI_COLORS["bg"])
        self.root.update_idletasks()
        self.production_group = production_group
        self.root.lift()
        self.root.focus_force()
        self.manager = BarcodeManager(self.production_group)
        self.outbox = BarcodeOutbox(self.manager, RUNTIME)
        self.scan_queue = queue.Queue()
        self.scanners_started = False
        self.scanner_states = {"A": ("waiting", ""), "B": ("waiting", "")}
        self.scanner_received_at = {}
        self.scanner_received = set()
        self.scanner_binding_blocked = set()
        self.lane_readings = {lane: LaneReading() for lane in ("A", "B")}
        self.recent_display = deque(maxlen=RECENT_RECORDS_LIMIT)
        self.history_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="barcode-history")
        self._retry_log_state = {}
        self.closing = False
        self.setup_style()
        self.setup_gui()
        self.outbox.worker.start()
        self.start_background_load()
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.after(50, self.process_queue)

    def select_product_group(self, current_group=None):
        default_group = current_group or PRODUCTION_CONFIG.get("default_group", "")
        selected = {"value": None}
        win = tk.Toplevel(self.root)
        win.title(self.L['select_product_group_title'])
        win.geometry("380x240")
        win.resizable(False, False)
        win.configure(bg=UI_COLORS["bg"])
        self.root.update_idletasks()
        root_x = self.root.winfo_rootx()
        root_y = self.root.winfo_rooty()
        root_w = self.root.winfo_width()
        root_h = self.root.winfo_height()
        win.geometry(f"380x240+{root_x + max((root_w - 380) // 2, 0)}+{root_y + max((root_h - 240) // 2, 0)}")
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.lift()
        win.focus_force()
        win.grab_set()
        tk.Label(
            win,
            text=self.L['select_product_group_prompt'],
            font=(FONT_FAMILY, 13, "bold"),
            bg=UI_COLORS["bg"],
            fg=UI_COLORS["text"]
        ).pack(pady=(18, 10))
        button_frame = tk.Frame(win, bg=UI_COLORS["bg"])
        button_frame.pack(fill=tk.BOTH, expand=True, padx=28)

        def choose(group_name):
            selected["value"] = group_name
            win.destroy()

        for group_name in SIZE_GROUPS.keys():
            label = group_name
            if group_name == default_group:
                label = f"{group_name} ({self.L['default_suffix']})"
            tk.Button(
                button_frame,
                text=label,
                font=(FONT_FAMILY, 12, "bold"),
                command=lambda value=group_name: choose(value)
            ).pack(fill=tk.X, pady=5)

        def cancel():
            selected["value"] = None
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", cancel)
        win.after(300, lambda: win.attributes("-topmost", False))
        self.root.wait_window(win)
        return selected["value"]

    def change_product_group(self):
        selected = self.select_product_group(self.production_group)
        if not selected or selected == self.production_group:
            return
        self.production_group = selected
        self.manager.set_production_group(selected)
        if hasattr(self, "product_group_label"):
            self.product_group_label.config(text=f"{self.L['product_group_label']}: {selected}")
        self.update_field_parts_label()
        messagebox.showinfo(
            self.L['success'],
            f"{self.L['product_group_changed']}\n{selected}"
        )

    def update_field_parts_label(self):
        if not hasattr(self, "field_parts_label"):
            return
        parts = CONFIG["barcode"].get("field_parts", {}).get(self.production_group, {})
        none = self.L['field_parts_none']
        self.field_parts_label.config(
            text=f"{self.L['field_parts_header']}  A: {parts.get('A') or none}  B: {parts.get('B') or none}"
        )

    def set_field_parts(self):
        """Let the floor operator register the A/B target part numbers."""
        barcode_config = CONFIG["barcode"]
        groups = list(SIZE_GROUPS.keys())
        win = tk.Toplevel(self.root)
        win.title(self.L['field_parts_title'])
        win.geometry("520x340")
        win.resizable(False, False)
        win.configure(bg=UI_COLORS["bg"])
        win.transient(self.root)
        win.lift()
        win.focus_force()
        win.grab_set()

        tk.Label(
            win,
            text=self.L['field_parts_prompt'],
            font=(FONT_FAMILY, 11, "bold"),
            bg=UI_COLORS["bg"],
            fg=UI_COLORS["text"],
            wraplength=480,
            justify="left"
        ).pack(fill=tk.X, padx=18, pady=(16, 8))

        form = ttk.Frame(win, style="App.TFrame")
        form.pack(fill=tk.X, padx=18, pady=4)
        form.columnconfigure(1, weight=1)

        group_var = tk.StringVar(value=self.production_group if self.production_group in groups else "")
        prefix_var = tk.StringVar()
        a_var = tk.StringVar()
        b_var = tk.StringVar()
        preview_var = tk.StringVar()
        entry_font = (LIST_FONT_FAMILY, 14)

        def load_group(*_):
            group = group_var.get()
            prefix = barcode_config.get("model_part_prefixes", {}).get(group, "")
            current = barcode_config.get("field_parts", {}).get(group, {})
            prefix_var.set(prefix)
            for scanner, variable in (("A", a_var), ("B", b_var)):
                part_no = current.get(scanner, "")
                variable.set(part_no[len(prefix):] if prefix and part_no.startswith(prefix) else "")

        def update_preview(*_):
            prefix = prefix_var.get().strip().upper()
            a = a_var.get().strip()
            b = b_var.get().strip()
            preview_var.set(self.L['field_preview'].format(
                a=prefix + a if a else "-",
                b=prefix + b if b else "-",
            ))

        ttk.Label(form, text=self.L['product_group_label'], style="TLabel").grid(row=0, column=0, sticky="w", pady=6)
        group_combo = ttk.Combobox(form, textvariable=group_var, values=groups, state="readonly", width=20)
        group_combo.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=6)
        group_combo.bind("<<ComboboxSelected>>", load_group)

        ttk.Label(form, text=self.L['field_prefix'], style="TLabel").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Entry(form, textvariable=prefix_var, font=entry_font, width=12).grid(
            row=1, column=1, sticky="w", padx=(12, 0), pady=6
        )
        ttk.Label(form, text=self.L['field_suffix_a'], style="TLabel").grid(row=2, column=0, sticky="w", pady=6)
        a_entry = ttk.Entry(form, textvariable=a_var, font=entry_font, width=8)
        a_entry.grid(row=2, column=1, sticky="w", padx=(12, 0), pady=6)
        ttk.Label(form, text=self.L['field_suffix_b'], style="TLabel").grid(row=3, column=0, sticky="w", pady=6)
        b_entry = ttk.Entry(form, textvariable=b_var, font=entry_font, width=8)
        b_entry.grid(row=3, column=1, sticky="w", padx=(12, 0), pady=6)

        def suggest_b(_event=None):
            # A에 0701 입력 시 B가 비어 있으면 짝이 되는 0702를 제안한다.
            a = a_var.get().strip()
            if not b_var.get().strip() and len(a) == 4 and a.isdigit() and int(a) % 2 == 1:
                b_var.set(f"{int(a) + 1:04d}")

        def a_return(_event=None):
            suggest_b()
            b_entry.focus_set()

        a_entry.bind("<FocusOut>", suggest_b)
        a_entry.bind("<Return>", a_return)

        for variable in (prefix_var, a_var, b_var):
            variable.trace_add("write", update_preview)

        tk.Label(
            win,
            textvariable=preview_var,
            font=(LIST_FONT_FAMILY, 12, "bold"),
            bg=UI_COLORS["bg"],
            fg=UI_COLORS["text"],
            anchor="w"
        ).pack(fill=tk.X, padx=18, pady=(8, 4))

        def apply_parts(_event=None):
            group = group_var.get()
            if group not in SIZE_GROUPS:
                messagebox.showerror(self.L['error_title'], self.L['field_error_group_required'], parent=win)
                return
            try:
                parts = build_field_parts(
                    prefix_var.get(),
                    a_var.get(),
                    b_var.get(),
                    parity_index=barcode_config.get("parity_index", 10),
                )
            except FieldPartError as exc:
                message = self.L.get(f"field_error_{exc.code}", str(exc)).format(scanner=exc.scanner)
                messagebox.showerror(self.L['error_title'], message, parent=win)
                return
            prefix = prefix_var.get().strip().upper()
            allowed_prefixes = [str(value).upper() for value in barcode_config.get("prefixes", [])]
            if allowed_prefixes and not any(prefix.startswith(value) for value in allowed_prefixes):
                messagebox.showerror(
                    self.L['error_title'],
                    self.L['field_error_prefix_mismatch'].format(prefixes=", ".join(allowed_prefixes)),
                    parent=win,
                )
                return
            if not save_field_parts(group, prefix, parts):
                messagebox.showerror(self.L['error_title'], self.L['field_save_failed'], parent=win)
                return
            self.update_field_parts_label()
            win.destroy()
            messagebox.showinfo(
                self.L['success'],
                self.L['field_saved'].format(
                    group=group, a=parts.get('A', '-'), b=parts.get('B', '-')
                ),
            )

        button_frame = ttk.Frame(win, style="App.TFrame")
        button_frame.pack(fill=tk.X, side=tk.BOTTOM, padx=18, pady=12)
        ttk.Button(button_frame, text=self.L['ok'], command=apply_parts, style="Action.TButton").pack(side=tk.RIGHT, padx=4)
        ttk.Button(button_frame, text=self.L['cancel'], command=win.destroy, style="Danger.TButton").pack(side=tk.RIGHT, padx=4)
        b_entry.bind("<Return>", apply_parts)

        load_group()
        update_preview()
        a_entry.focus_set()
        a_entry.select_range(0, tk.END)
        self.root.wait_window(win)

    def set_layout_geometry(self):
        width = min(940, self.root.winfo_screenwidth() - 32)
        height = min(840 if self.layout == "legacy" else 700, self.root.winfo_screenheight() - 70)
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(840, width), min(560, height))

    def setup_gui(self):
        self.work_view = None
        if self.layout == "work":
            self.work_view = BarcodeWorkView(self, DB_FILE, RECENT_RECORDS_LIMIT, normalize_status_code)
        else:
            self.setup_legacy_gui()

    def setup_legacy_gui(self):
        main_frame = ttk.Frame(self.root, padding="12", style="App.TFrame")
        self.main_frame = main_frame
        main_frame.pack(fill=tk.BOTH, expand=True)
        header = ttk.Frame(main_frame, style="Header.TFrame")
        header.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(header, text=self.L['title'], style="Header.TLabel").pack(side=tk.LEFT, padx=12, pady=8)
        for language, label in (("zh", "中文"), ("ko", "한국어")):
            ttk.Button(header, text=label, command=lambda code=language: self.change_language(code)).pack(
                side=tk.RIGHT, padx=2, pady=6,
            )
        details = ttk.Frame(main_frame, style="App.TFrame")
        details.pack(fill=tk.X)
        self.product_group_label = ttk.Label(
            details,
            text=f"{self.L['product_group_label']}: {self.production_group}",
            style="TLabel"
        )
        self.product_group_label.pack(side=tk.TOP, anchor="w", padx=6, pady=2)
        self.field_parts_label = ttk.Label(details, text="", style="TLabel", wraplength=760)
        self.field_parts_label.pack(side=tk.TOP, anchor="w", padx=6, pady=2)
        self.update_field_parts_label()
        self.loading_label = ttk.Label(header, text=self.L['loading'], style="HeaderSub.TLabel")
        self.loading_label.pack(side=tk.RIGHT, padx=12, pady=8)
        status_frame = ttk.Frame(main_frame, style="App.TFrame")
        status_frame.pack(fill=tk.X, pady=5)
        self.stats_labels = {
            'A': ttk.Label(status_frame, text=f"{self.L['scanner_a_status']}: 0", style="Stat.TLabel"),
            'B': ttk.Label(status_frame, text=f"{self.L['scanner_b_status']}: 0", style="Stat.TLabel"),
            'errors': ttk.Label(status_frame, text=f"{self.L['error']}: 0", style="Stat.TLabel"),
            'duplicates': ttk.Label(status_frame, text=f"{self.L['duplicate']}: 0", style="Stat.TLabel")
        }
        self.stats_labels['A'].pack(side=tk.LEFT, padx=6, pady=4)
        self.stats_labels['B'].pack(side=tk.LEFT, padx=6, pady=4)
        self.stats_labels['errors'].pack(side=tk.LEFT, padx=6, pady=4)
        self.stats_labels['duplicates'].pack(side=tk.LEFT, padx=6, pady=4)
        connection_frame = ttk.Frame(main_frame, style="App.TFrame")
        connection_frame.pack(fill=tk.X, pady=(0, 3))
        self.connection_labels = {
            'A': ttk.Label(connection_frame, text=f"A COM: {self.L['scanner_state_waiting']}", style="TLabel"),
            'B': ttk.Label(connection_frame, text=f"B COM: {self.L['scanner_state_waiting']}", style="TLabel")
        }
        self.connection_labels['A'].pack(side=tk.LEFT, padx=6)
        self.connection_labels['B'].pack(side=tk.LEFT, padx=6)
        ttk.Separator(main_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)
        btn_frame = ttk.Frame(main_frame, style="App.TFrame")
        btn_frame.pack(fill=tk.X, pady=(2, 8))
        actions = (
            ('change_product_group', self.change_product_group), ('field_parts', self.set_field_parts),
            ('reconnect_scanners', self.admin_mode), ('quit', self.quit),
            ('export_csv', self.export_csv), ('error_report', self.error_report), ('reset', self.reset_data),
        )
        for index, (label, command) in enumerate(actions):
            style = "Danger.TButton" if label in {"quit", "reset"} else "Action.TButton"
            ttk.Button(btn_frame, text=self.L[label], command=command, style=style).grid(
                row=index // 4, column=index % 4, padx=4, pady=2, sticky="w",
            )
        labels = TOOL_TEXT[self.lang]
        tools = ttk.Menubutton(btn_frame, text=labels["tools"])
        menu = tk.Menu(tools, tearoff=False)
        menu.add_command(label=labels["part_title"], command=self.manage_parts)
        menu.add_command(label=labels["swap"], command=self.swap_scanners)
        menu.add_separator()
        menu.add_command(label=WORK_TEXT[self.lang]["work_view"], command=lambda: self.change_layout("work"))
        tools.configure(menu=menu)
        tools.grid(row=1, column=3, padx=4, pady=2, sticky="w")
        records_frame = ttk.Frame(main_frame, style="App.TFrame")
        records_frame.pack(fill=tk.BOTH, expand=True, pady=6)
        a_frame = ttk.LabelFrame(records_frame, text=self.L['a_record'], padding="8", style="Card.TLabelframe")
        a_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.a_list = tk.Listbox(
            a_frame,
            font=(LIST_FONT_FAMILY, 12),
            height=20,
            bg=UI_COLORS["list_bg"],
            fg=UI_COLORS["list_fg"],
            selectbackground="#C7D2FE",
            highlightthickness=1,
            highlightbackground=UI_COLORS["border"],
            relief="flat"
        )
        self.a_list.pack(fill=tk.BOTH, expand=True)
        b_frame = ttk.LabelFrame(records_frame, text=self.L['b_record'], padding="8", style="Card.TLabelframe")
        b_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.b_list = tk.Listbox(
            b_frame,
            font=(LIST_FONT_FAMILY, 12),
            height=20,
            bg=UI_COLORS["list_bg"],
            fg=UI_COLORS["list_fg"],
            selectbackground="#C7D2FE",
            highlightthickness=1,
            highlightbackground=UI_COLORS["border"],
            relief="flat"
        )
        self.b_list.pack(fill=tk.BOTH, expand=True)

    def change_language(self, language):
        if language == self.lang or self.closing:
            return
        PREFERENCES.set(language)
        self.lang = language
        self.L = LANG[language]
        self.root.title(self.L["title"])
        self.rebuild_view()

    def change_layout(self, layout):
        if layout == self.layout or self.closing:
            return
        try:
            save_layout(RUNTIME.data, layout)
        except OSError:
            messagebox.showerror(self.L["error_title"], WORK_TEXT[self.lang]["save_failed"], parent=self.root)
            return
        self.layout = layout
        self.rebuild_view()

    def rebuild_view(self):
        self.main_frame.destroy()
        self.setup_gui()
        self.load_records_to_gui()
        if self.scanners_started:
            self.loading_label.config(text="")
        for scanner, (state, port) in self.scanner_states.items():
            self.show_scanner_state(scanner, state, port)

    def setup_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background=UI_COLORS["bg"])
        style.configure(
            "TLabel",
            background=UI_COLORS["bg"],
            foreground=UI_COLORS["text"],
            font=(FONT_FAMILY, 11)
        )
        style.configure("TButton", font=(FONT_FAMILY, 11))
        style.configure("App.TFrame", background=UI_COLORS["bg"])
        style.configure("Header.TFrame", background=UI_COLORS["header_bg"])
        style.configure(
            "Header.TLabel",
            background=UI_COLORS["header_bg"],
            foreground=UI_COLORS["header_fg"],
            font=(FONT_FAMILY, 18, "bold")
        )
        style.configure(
            "HeaderSub.TLabel",
            background=UI_COLORS["header_bg"],
            foreground=UI_COLORS["header_sub_fg"],
            font=(FONT_FAMILY, 11)
        )
        style.configure(
            "Stat.TLabel",
            background=UI_COLORS["card_bg"],
            foreground=UI_COLORS["text"],
            font=(FONT_FAMILY, 13, "bold"),
            padding=(10, 6)
        )
        style.configure("Card.TLabelframe", background=UI_COLORS["bg"])
        style.configure(
            "Card.TLabelframe.Label",
            background=UI_COLORS["bg"],
            foreground=UI_COLORS["text"],
            font=(FONT_FAMILY, 12, "bold")
        )
        style.configure(
            "Action.TButton",
            font=(FONT_FAMILY, 11, "bold"),
            padding=(12, 6)
        )
        style.configure(
            "Danger.TButton",
            font=(FONT_FAMILY, 11, "bold"),
            padding=(12, 6)
        )
        style.configure("TSeparator", background=UI_COLORS["border"])
    def load_records_to_gui(self):
        if self.work_view is not None:
            self.work_view.load_recent(self.recent_display)
            self.update_stats()
            return
        # DB에서 불러온 기록을 GUI에 표시
        self.a_list.delete(0, tk.END)
        self.b_list.delete(0, tk.END)
        for scanner in ['A', 'B']:
            for time, barcode, status, product_size in reversed(self.manager.scanner_records[scanner]):
                # MM-DD  HH:MM 포맷으로 변환
                try:
                    display_time = datetime.strptime(time, "%Y-%m-%d %H:%M:%S").strftime("%m-%d  %H:%M")
                except Exception:
                    display_time = time
                self.add_to_list(scanner, display_time, barcode, status, product_size=product_size)
        self.update_stats()
    def setup_scanners(self):
        if self.scanners_started or RUNTIME.stop.is_set():
            return
        auto_ports, candidates = detect_and_assign_scanners()
        if set(auto_ports) == {"A", "B"}:
            detected = {str(item.device).upper(): item for item in candidates}
            auto_identities = {
                scanner: port_identity(detected[port])
                for scanner, port in auto_ports.items()
            }
            identities_changed = any(
                auto_identities.get(scanner) != SCANNER_CONFIG.get("identities", {}).get(scanner, {})
                for scanner in ("A", "B")
            )
            if auto_ports != dict(SCANNER_PORTS) or identities_changed:
                if save_ports(auto_ports, auto_identities):
                    logging.info(
                        "Auto-detected scanner ports: A=%s, B=%s",
                        auto_ports.get("A"), auto_ports.get("B"),
                    )
        duplicate_port = SCANNER_PORTS.get("A") == SCANNER_PORTS.get("B")
        self.scanner_binding_blocked = conflicting_configured_lanes(
            SCANNER_PORTS, SCANNER_CONFIG.get("identities", {}), candidates, auto_ports)
        for lane in sorted(self.scanner_binding_blocked):
            RUNTIME.log.record("device", "barcode_binding_confirmation_required", lane=lane)
        self.scanners = {
            name: ScannerWorker(
                name,
                port,
                self.enqueue_scan,
                state_callback=self.enqueue_scanner_state,
                retry_seconds=SCANNER_CONFIG.get("retry_seconds", 2),
                # Port assignment is coordinated for A/B as one atomic pair by
                # monitor_scanner_devices. Independent worker resolution can
                # make both identical scanners select the same COM port.
                port_resolver=None,
                serial_factory=open_scanner,
                enabled=name not in self.scanner_binding_blocked and not (duplicate_port and name == "B"),
                frame_callback=self.enqueue_scanner_frame,
            )
            for name, port in SCANNER_PORTS.items()
        }
        for thread in self.scanners.values():
            thread.start()
        self.scanners_started = True
        self.root.after(5000, self.monitor_scanner_devices)

    def monitor_scanner_devices(self):
        """Low-frequency, coordinated A/B recovery after USB re-enumeration."""
        if self.closing or RUNTIME.stop.is_set():
            return
        try:
            candidates = detect_scanner_ports(get_available_port_objects())
            current = dict(SCANNER_PORTS)
            known = SCANNER_CONFIG.get("identities", {})
            assigned = auto_assign_scanner_ports(current, known, candidates)
            conflicts = conflicting_configured_lanes(current, known, candidates, assigned)
            for lane in sorted(conflicts - self.scanner_binding_blocked):
                self.scanners[lane].pause()
                self.scanner_binding_blocked.add(lane)
                RUNTIME.log.record("device", "barcode_binding_confirmation_required", lane=lane)
            if set(assigned) == {"A", "B"} and (assigned != current or self.scanner_binding_blocked):
                by_device = {str(item.device).upper(): item for item in candidates}
                identities = {lane: port_identity(by_device[port]) for lane, port in assigned.items()}
                if save_ports(assigned, identities):
                    RUNTIME.log.record("device", "barcode_automatic_lane_recovery",
                                       previous_ports=current, selected_ports=assigned)
                    self.reconnect_all_scanners(assigned)
        except (OSError, ValueError) as exc:
            RUNTIME.log.fault("device", "barcode_device_monitor_failed", exc)
        finally:
            if not self.closing:
                # Keep silent-disconnect detection, but avoid a PnP enumeration
                # every five seconds while both scanner handles are healthy.
                connected = all(worker.serial is not None for worker in self.scanners.values())
                self.root.after(30000 if connected else 5000, self.monitor_scanner_devices)

    def start_background_load(self):
        def load():
            if self.closing or RUNTIME.stop.is_set():
                return
            try:
                self.recent_display.extend(self.manager.load_stats_and_recent())
                self.finish_startup()
            except (OSError, sqlite3.Error, ValueError) as exc:
                self.storage_fault(exc)
        self.root.after_idle(load)

    def finish_startup(self):
        self.load_records_to_gui()
        self.setup_scanners()
        RUNTIME.state = "running"
        if hasattr(self, "loading_label"):
            self.loading_label.config(text="")

    def enqueue_scan(self, scanner, barcode):
        self.scan_queue.put(("scan", scanner, barcode, ""))

    def enqueue_scanner_state(self, scanner, state, port, message=""):
        self.scan_queue.put(("state", scanner, state, (port, message)))

    def enqueue_scanner_frame(self, scanner, port, seen_at, byte_count, parse_failed):
        self.scan_queue.put(("frame", scanner, port, (seen_at, byte_count, parse_failed)))

    def process_queue(self):
        if self.closing:
            return
        if RUNTIME.stop.is_set():
            self.close()
            return
        deadline = monotonic_time.monotonic() + 0.010
        for _ in range(50):
            try:
                kind, scanner, value, extra = self.scan_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "state":
                port, message = extra
                self.update_scanner_state(scanner, value, port, message)
            elif kind == "frame":
                self.update_scanner_frame(scanner, value, *extra)
            else:
                try:
                    self.process_barcode(scanner, value)
                except (sqlite3.Error, ValueError, OSError) as exc:
                    self.storage_fault(exc)
                    return
            if monotonic_time.monotonic() >= deadline:
                break
        self.root.after(50, self.process_queue)

    def show_scanner_state(self, scanner, state, port):
        state_labels = {
            "connected": self.L['scanner_state_connected'],
            "connecting": self.L['scanner_state_connecting'],
            "retrying": self.L['scanner_state_retrying'],
            "waiting": self.L['scanner_state_waiting'],
            "paused": self.L['scanner_state_paused'],
            "stopped": self.L['scanner_state_stopped'],
        }
        label = state_labels.get(state, state)
        display_port = port if port and (state == "connected" or self.work_view is not None) else "—"
        seen_at = self.scanner_received_at.get(scanner)
        received = self.L["scanner_rx_seen" if scanner in self.scanner_received else "scanner_rx_waiting"]
        if scanner in self.connection_labels:
            self.connection_labels[scanner].config(
                text=f"{scanner} {display_port}: {label} · {received} · {seen_at[11:19] if seen_at else '—'}"
            )

    def update_scanner_frame(self, scanner, port, seen_at, byte_count, parse_failed):
        first_byte = scanner not in self.scanner_received
        self.scanner_received.add(scanner)
        self.scanner_received_at[scanner] = seen_at
        state, assigned = self.scanner_states[scanner]
        self.show_scanner_state(scanner, state, assigned)
        RUNTIME.log.record("device", "barcode_frame_received", lane=scanner, port=port, received_at=seen_at,
                           byte_count=byte_count, first_byte=first_byte, parse_failed=parse_failed)

    def update_scanner_state(self, scanner, state, port, message=""):
        previous_state, _ = self.scanner_states[scanner]
        if (state == "retrying"
                or (state == "waiting" and previous_state == "connected")
                or (state == "paused" and scanner in self.scanner_binding_blocked)):
            self.lane_readings[scanner].connection()
            if self.work_view is not None:
                self.work_view.draw(scanner)
        if state != "connected":
            self.scanner_received.discard(scanner)
        self.scanner_states[scanner] = (state, port)
        self.show_scanner_state(scanner, state, port)
        RUNTIME.set_device(scanner, "connected" if state == "connected" else
                           "fault" if state == "retrying" else "disconnected")
        reason = None
        if state == "connected":
            self._retry_log_state.pop(scanner, None)
        elif state == "retrying":
            reason = scanner_failure_reason(message)
            now = monotonic_time.monotonic()
            signature = (port, reason)
            previous, logged_at = self._retry_log_state.get(scanner, (None, 0))
            if previous == signature and now - logged_at < 30:
                return
            self._retry_log_state[scanner] = (signature, now)
        RUNTIME.log.record("device", "barcode_port_state", lane=scanner, state=state, port=port,
                           reason=reason)

    def storage_fault(self, error):
        RUNTIME.log.fault("program", "barcode_storage_failed", error)
        RUNTIME.state = "fault"
        for worker in getattr(self, "scanners", {}).values():
            worker.stop()
            worker.interrupt_read()
        messagebox.showerror(self.L["error_title"], self.L["storage_fault"], parent=self.root)
        self.close()
    def show_auto_close_warning(self, title, message, duration=2000):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("400x200")  # 세로 크기 200px로 늘림
        win.resizable(False, False)
        win.configure(bg=UI_COLORS["bg"])
        tk.Label(
            win,
            text=message,
            font=(FONT_FAMILY, 13),
            bg=UI_COLORS["bg"],
            fg=UI_COLORS["text"],
            justify="left"
        ).pack(expand=True, fill="both", padx=20, pady=20)
        win.after(duration, win.destroy)
        win.grab_set()

    def process_barcode(self, scanner, barcode, error=None):
        moment = datetime.now(SHANGHAI)
        now = moment.strftime("%Y-%m-%d %H:%M:%S")
        display_time = moment.strftime("%m-%d  %H:%M")
        if error:
            self.update_lane_display(scanner, now, barcode or error, "scan_error")
            if self.work_view is None:
                self.add_to_list(scanner, display_time, barcode or error, "scan_error")
            self.update_stats()
            return
        RUNTIME.set_device(scanner, "connected", timestamp(moment))
        success, status = self.manager.add_barcode(scanner, barcode, now)
        self.outbox.wakeup.set()
        self.update_lane_display(scanner, now, barcode, status)
        if not success and status == "over21":
            self.scanners[scanner].pause()
            self.show_auto_close_warning(
                self.L['error_title'],
                self.L['overlength_message'].format(length=BARCODE_LENGTH, barcode=barcode)
            )
            self.update_stats()
            self.root.after(2000, lambda: self.restart_scanner(scanner))
            return
        if self.work_view is None:
            self.add_to_list(scanner, display_time, barcode, status)
        self.update_stats()

    def update_lane_display(self, scanner, at, barcode, status):
        code = BARCODE_RULES.normalize_barcode(barcode)
        reason = live_reason(status, code, BARCODE_RULES)
        self.lane_readings[scanner].scan(reason, code)
        row = (at, scanner, code[:128], reason, self.manager.get_product_size(code))
        self.recent_display.appendleft(row)
        if self.work_view is not None:
            self.work_view.draw(scanner)
            self.work_view.add_recent(row)

    def add_to_list(self, scanner, time, barcode, status, *, product_size=None):
        if product_size is None:
            product_size = self.manager.get_product_size(barcode)
        product_label = product_size or "-"
        msg = f"{time} | {product_label} | {barcode} | {self.status_msg(status)}"
        is_ok = normalize_status_code(status) == 'ok'
        if scanner == 'A':
            self.a_list.insert(0, msg)
            self.a_list.itemconfig(0, {'bg': UI_COLORS["list_ok_bg"] if is_ok else UI_COLORS["list_err_bg"]})
        elif scanner == 'B':
            self.b_list.insert(0, msg)
            self.b_list.itemconfig(0, {'bg': UI_COLORS["list_ok_bg"] if is_ok else UI_COLORS["list_err_bg"]})
        # Only the visible history is bounded; SQLite keeps every scan.
        target = self.a_list if scanner == 'A' else self.b_list if scanner == 'B' else None
        if target is not None and target.size() > RECENT_RECORDS_LIMIT:
            target.delete(RECENT_RECORDS_LIMIT, tk.END)
    def update_stats(self):
        stats = self.manager.stats
        self.stats_labels['A'].config(text=f"{self.L['scanner_a_status']}: {stats['A']}")
        self.stats_labels['B'].config(text=f"{self.L['scanner_b_status']}: {stats['B']}")
        self.stats_labels['errors'].config(text=f"{self.L['error']}: {stats['errors']}")
        self.stats_labels['duplicates'].config(text=f"{self.L['duplicate']}: {stats['duplicates']}")
    def export_csv(self):
        try:
            path = self.manager.export_csv(self.lang)
            messagebox.showinfo(self.L['success'], f"{self.L['save_done']}\n{path}")
        except Exception as e:
            messagebox.showerror(self.L['error_title'], f"{self.L['csv_fail']} {e}")

    def error_report(self):
        # 년/월/일 각각 따로 입력받는 팝업 (오늘 날짜 기본값)
        today = date.today()
        def select_dates():
            win = tk.Toplevel(self.root)
            win.title(self.L['date_range_title'])
            win.geometry("400x250")
            win.resizable(False, False)
            def date_row(label, default):
                frame = tk.Frame(win)
                frame.pack(pady=5)
                tk.Label(frame, text=label, width=8).pack(side=tk.LEFT)
                year = tk.Entry(frame, width=6)
                year.pack(side=tk.LEFT, padx=2)
                tk.Label(frame, text=self.L['year_unit']).pack(side=tk.LEFT)
                month = tk.Entry(frame, width=4)
                month.pack(side=tk.LEFT, padx=2)
                tk.Label(frame, text=self.L['month_unit']).pack(side=tk.LEFT)
                day = tk.Entry(frame, width=4)
                day.pack(side=tk.LEFT, padx=2)
                tk.Label(frame, text=self.L['day_unit']).pack(side=tk.LEFT)
                # 기본값 입력
                year.insert(0, f"{default.year:04d}")
                month.insert(0, f"{default.month:02d}")
                day.insert(0, f"{default.day:02d}")
                return year, month, day
            sy, sm, sd = date_row(self.L['start_date'], today)
            ey, em, ed = date_row(self.L['end_date'], today)
            def on_ok():
                try:
                    s = f"{int(sy.get()):04d}-{int(sm.get()):02d}-{int(sd.get()):02d}"
                    e = f"{int(ey.get()):04d}-{int(em.get()):02d}-{int(ed.get()):02d}"
                    win.selected = (s, e)
                    win.destroy()
                except Exception:
                    messagebox.showerror(self.L['input_error_title'], self.L['invalid_date'])
            btn_frame = tk.Frame(win)
            btn_frame.pack(pady=10)
            ttk.Button(btn_frame, text=self.L['ok'], command=on_ok).pack(side=tk.LEFT, padx=10)
            ttk.Button(btn_frame, text=self.L['cancel'], command=win.destroy).pack(side=tk.LEFT, padx=10)
            win.selected = None
            win.grab_set()
            self.root.wait_window(win)
            return win.selected
        dates = select_dates()
        if not dates:
            return
        start, end = dates
        # DB에서 오류 기록 추출
        with self.manager.db_lock:
            c = self.manager.conn.cursor()
            c.execute("""
                SELECT time, barcode, status FROM barcodes
                WHERE status NOT IN ('ok', '정상') AND date(time) BETWEEN ? AND ?
                ORDER BY time ASC
            """, (start, end))
            rows = c.fetchall()
        # 통계 집계
        total = len(rows)
        normalized_statuses = [normalize_status_code(row[2]) for row in rows]
        dup = sum(1 for status in normalized_statuses if status == 'duplicate')
        invalid = sum(1 for status in normalized_statuses if status == 'invalid')
        wrong = sum(1 for status in normalized_statuses if status.startswith('wrong_scanner_'))
        over = sum(1 for status in normalized_statuses if status == 'over21')
        # 결과 표시용 새 창
        report_win = tk.Toplevel(self.root)
        report_win.title(f"{self.L['report_title']}: {start} ~ {end}")
        report_win.geometry("600x500")
        stats = f"{self.L['total_error']}: {total}, {self.L['dups']}: {dup}, {self.L['invalid']}: {invalid}, {self.L['wrong']}: {wrong}, {self.L['over']}: {over}"
        tk.Label(report_win, text=stats, font=("Arial", 11, "bold")).pack(pady=5)
        listbox = tk.Listbox(report_win, font=("Courier", 11), width=70, height=20)
        listbox.pack(padx=10, pady=5)
        for t, b, s in rows:
            listbox.insert(tk.END, f"{t} | {b} | {self.status_msg(s)}")
        # CSV 저장 버튼
        def save_csv():
            file = filedialog.asksaveasfilename(
                defaultextension=".csv",
                filetypes=[(self.L['csv_file_type'], "*.csv")],
            )
            if not file:
                return
            with open(file, 'w', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                writer.writerow([stats])
                writer.writerow([self.L['time'], self.L['barcode'], self.L['errtype']])
                for r in rows:
                    writer.writerow([r[0], r[1], self.status_msg(r[2])])
            messagebox.showinfo(self.L['success'], f"{self.L['save_done']}\n{file}")
        ttk.Button(report_win, text=self.L['save_csv'], command=save_csv).pack(pady=5)
    def reset_data(self):
        if not messagebox.askyesno(self.L['reset'], self.L['reset_confirm'], parent=self.root):
            return
        try:
            self.manager.reset()
            for file in CSV_DIR.glob('scanned_*.csv'):
                file.unlink()
            self.recent_display.clear()
            for scanner, (state, _) in self.scanner_states.items():
                self.lane_readings[scanner] = LaneReading()
                if state == "retrying" or scanner in self.scanner_binding_blocked:
                    self.lane_readings[scanner].connection()
                if self.work_view is not None:
                    self.work_view.draw(scanner)
            self.load_records_to_gui()
            if self.work_view is not None:
                self.work_view.invalidate_history()
            messagebox.showinfo(self.L['success'], self.L['reset_done'], parent=self.root)
        except OSError as exc:
            RUNTIME.log.fault("program", "barcode_export_delete_failed", exc)
            self.update_stats()
            messagebox.showerror(self.L['error_title'], self.L['storage_fault'], parent=self.root)
        except sqlite3.Error as exc:
            RUNTIME.log.fault("program", "barcode_reset_failed", exc)
            messagebox.showerror(self.L['error_title'], self.L['storage_fault'], parent=self.root)

    def quit(self):
        if messagebox.askyesno(self.L['quit'], self.L['confirm_quit'], parent=self.root):
            self.close()

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.history_reader.shutdown(wait=False, cancel_futures=True)
        for worker in getattr(self, "scanners", {}).values():
            worker.stop()
            worker.interrupt_read()
        for worker in getattr(self, "scanners", {}).values():
            worker.join(timeout=1.5)
        try:
            self.outbox.close()
            try:
                self.manager.export_csv(self.lang)
            except (OSError, sqlite3.Error) as exc:
                RUNTIME.log.fault("program", "barcode_final_export_failed", exc)
        finally:
            self.manager.conn.close()
            self.root.destroy()

    def admin_mode(self):
        ports = load_ports()
        win = tk.Toplevel(self.root)
        win.title(self.L['reconnect_title'])
        win.geometry("500x330")
        win.resizable(False, False)
        win.configure(bg=UI_COLORS["bg"])
        win.transient(self.root)
        win.lift()
        win.focus_force()
        win.grab_set()

        tk.Label(
            win,
            text=self.L['reconnect_prompt'],
            font=(FONT_FAMILY, 11, "bold"),
            bg=UI_COLORS["bg"],
            fg=UI_COLORS["text"],
            wraplength=410,
            justify="left"
        ).pack(fill=tk.X, padx=18, pady=(16, 8))

        form = ttk.Frame(win, style="App.TFrame")
        form.pack(fill=tk.X, padx=18, pady=8)

        a_var = tk.StringVar(value=ports.get('A', 'COM5'))
        b_var = tk.StringVar(value=ports.get('B', 'COM6'))
        port_info_var = tk.StringVar()
        combos = {}

        def refresh_ports():
            available = list_available_com_ports()
            detected = {device for device, _ in available}
            # Keep every normal Windows COM number selectable even when a USB
            # scanner is temporarily disconnected and therefore absent from
            # pyserial's current device list.
            values = ["COM{}".format(number) for number in range(1, 257)]
            for current in (a_var.get().strip().upper(), b_var.get().strip().upper()):
                if current and current not in values:
                    values.append(current)
            for combo in combos.values():
                combo["values"] = values
            if available:
                port_info_var.set(
                    self.L['detected_ports'].format(
                        ports=" / ".join(label for _, label in available)
                    )
                )
            else:
                port_info_var.set(self.L['no_com_ports'])
            return detected

        def auto_refresh_ports():
            if win.winfo_exists():
                refresh_ports()
                win.after(1500, auto_refresh_ports)

        def add_port_row(row, label, variable):
            ttk.Label(form, text=label, style="TLabel").grid(row=row, column=0, sticky="w", pady=6)
            combo = ttk.Combobox(form, textvariable=variable, width=24, state="readonly")
            combo.grid(row=row, column=1, sticky="ew", padx=(12, 0), pady=6)
            combos[label] = combo

        form.columnconfigure(1, weight=1)
        add_port_row(0, self.L['scanner_a_port'], a_var)
        add_port_row(1, self.L['scanner_b_port'], b_var)

        tk.Label(
            win,
            textvariable=port_info_var,
            font=(FONT_FAMILY, 9),
            bg=UI_COLORS["bg"],
            fg=UI_COLORS["muted"],
            justify="left",
            anchor="w"
        ).pack(fill=tk.X, padx=18, pady=(2, 8))

        button_frame = ttk.Frame(win, style="App.TFrame")
        button_frame.pack(fill=tk.X, padx=18, pady=8)

        def normalize_port(value):
            fields = value.split()
            return fields[0].upper() if fields else ""

        def apply_ports():
            new_ports = {
                'A': normalize_port(a_var.get()),
                'B': normalize_port(b_var.get())
            }
            if not new_ports['A'] or not new_ports['B']:
                messagebox.showerror(
                    self.L['error_title'],
                    self.L['port_required']
                )
                return
            if new_ports['A'] == new_ports['B']:
                messagebox.showerror(
                    self.L['error_title'],
                    self.L['ports_must_differ']
                )
                return
            identities = {
                scanner: capture_port_identity(port)
                for scanner, port in new_ports.items()
            }
            old_ports = dict(SCANNER_PORTS)
            if not save_ports(new_ports, identities):
                messagebox.showerror(
                    self.L['error_title'],
                    self.L['config_save_failed']
                )
                return
            RUNTIME.log.record("program", "barcode_operator_lane_reassignment",
                               previous_ports=old_ports, selected_ports=new_ports)
            if not self.reconnect_all_scanners(new_ports):
                return
            win.destroy()
            messagebox.showinfo(
                self.L['success'],
                self.L['reconnect_done']
            )

        def auto_detect_ports():
            assigned, candidates = detect_and_assign_scanners()
            devices = [str(item.device).upper() for item in candidates]
            if len(devices) < 2:
                messagebox.showwarning(
                    self.L['error_title'],
                    self.L['auto_detect_short'].format(
                        count=len(devices),
                        ports=', '.join(devices) if devices else self.L['none'],
                    )
                )
                refresh_ports()
                return
            if set(assigned) != {"A", "B"}:
                messagebox.showerror(
                    self.L['error_title'],
                    self.L['auto_detect_failed']
                )
                return
            a_var.set(assigned['A'])
            b_var.set(assigned['B'])
            refresh_ports()
            messagebox.showinfo(
                self.L['success'],
                self.L['auto_detect_done'].format(a=assigned['A'], b=assigned['B'])
            )

        ttk.Button(
            button_frame,
            text=self.L['auto_detect_scanners'],
            command=auto_detect_ports,
            style="Action.TButton"
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(button_frame, text=self.L['refresh_ports'], command=refresh_ports, style="Action.TButton").pack(side=tk.LEFT, padx=4)
        ttk.Button(button_frame, text=self.L['apply_reconnect'], command=apply_ports, style="Action.TButton").pack(side=tk.RIGHT, padx=4)
        ttk.Button(button_frame, text=self.L['cancel'], command=win.destroy, style="Danger.TButton").pack(side=tk.RIGHT, padx=4)

        refresh_ports()
        win.after(1500, auto_refresh_ports)
        self.root.wait_window(win)

    def manage_parts(self):
        open_registry(self.root, self.lang, PART_REGISTRY, CONFIG["barcode"], self.production_group,
                      apply_part_revision)

    def swap_scanners(self):
        if self.closing or RUNTIME.stop.is_set():
            return
        labels = TOOL_TEXT[self.lang]
        before = {lane: SCANNER_PORTS.get(lane, "") for lane in ("A", "B")}
        connected = {port for state, port in self.scanner_states.values() if state == "connected"}
        try:
            candidates = {port.device.upper(): port_identity(port)
                          for port in detect_scanner_ports(get_available_port_objects())}
        except OSError:
            candidates = {}
        if (not all(re.fullmatch(r"COM[1-9][0-9]{0,3}", port) for port in before.values())
                or before["A"] == before["B"] or not set(before.values()) <= connected | candidates.keys()):
            messagebox.showwarning(labels["swap"], labels["swap_ports_missing"], parent=self.root)
            return
        after = {"A": before["B"], "B": before["A"]}
        if not messagebox.askyesno(labels["swap"], labels["swap_confirm"].format(**before), parent=self.root):
            return
        if self.closing or RUNTIME.stop.is_set() or before != SCANNER_PORTS:
            return
        if not self.release_scanner_ports():
            return
        pending = {"id": uuid.uuid4().hex, "at": timestamp(), "before": before, "after": after}
        saved = SCANNER_CONFIG.get("identities", {})
        identities = {lane: candidates.get(port) or saved.get("B" if lane == "A" else "A", {})
                      for lane, port in after.items()}
        try:
            self.manager.flush_lane_swap()
            if not save_ports(after, identities, lane_swap=pending):
                for lane, port in before.items():
                    self.reconnect_scanner(lane, port)
                messagebox.showerror(self.L["error_title"], self.L["config_save_failed"], parent=self.root)
                return
            self.manager.flush_lane_swap()
        except sqlite3.Error as exc:
            self.storage_fault(exc)
            return
        self.outbox.wakeup.set()
        for lane, port in after.items():
            self.reconnect_scanner(lane, port)
        self.scanner_binding_blocked.clear()
        messagebox.showinfo(labels["swap"], labels["swap_check"], parent=self.root)

    def status_msg(self, code):
        return localized_status(code, self.lang)

    def restart_scanner(self, scanner):
        if self.closing or RUNTIME.stop.is_set():
            return
        worker = getattr(self, "scanners", {}).get(scanner)
        if scanner in self.scanner_binding_blocked:
            return
        if worker and worker.is_alive():
            worker.resume()
        else:
            self.reconnect_scanner(scanner, SCANNER_PORTS[scanner])

    def reconnect_all_scanners(self, ports):
        if self.closing or RUNTIME.stop.is_set():
            return False
        if ports.get("A") == ports.get("B"):
            logging.error("Blocked duplicate scanner port assignment: %s", ports.get("A"))
            return False
        if not self.release_scanner_ports():
            return False
        for scanner in ("A", "B"):
            self.reconnect_scanner(scanner, ports.get(scanner, SCANNER_PORTS.get(scanner)))
        self.scanner_binding_blocked.clear()
        return True

    def release_scanner_ports(self):
        # Release both handles first. This also makes A/B port swaps safe and
        # prevents one worker from repeatedly opening a port still owned by the
        # other worker.
        workers = list(getattr(self, "scanners", {}).values())
        for worker in workers:
            worker.pause()
        for worker in workers:
            if not worker.wait_until_released(2.5):
                logging.warning("Scanner %s did not release its COM handle in time", worker.scanner_name)
                worker.interrupt_read()
                if not worker.wait_until_released(1.0):
                    RUNTIME.log.record("device", "barcode_port_release_timeout", lane=worker.scanner_name)
                    RUNTIME.stop.set()
                    return False
        return True

    def reconnect_scanner(self, scanner, port):
        if self.closing or RUNTIME.stop.is_set():
            return
        if not port:
            return
        if not hasattr(self, "scanners"):
            self.scanners = {}
        old_thread = self.scanners.get(scanner)
        if old_thread and old_thread.is_alive():
            old_thread.update_port(port)
            logging.info(f"Scanner {scanner} switching to {port}")
            return
        new_thread = ScannerWorker(
            scanner,
            port,
            self.enqueue_scan,
            state_callback=self.enqueue_scanner_state,
            retry_seconds=SCANNER_CONFIG.get("retry_seconds", 2),
            port_resolver=None,
            serial_factory=open_scanner,
            frame_callback=self.enqueue_scanner_frame,
        )
        self.scanners[scanner] = new_thread
        new_thread.start()
        logging.info(f"Scanner {scanner} reconnected on {port}")

# 프로그램 시작 시 언어 선택
def select_product_group_startup(lang):
    labels = LANG[lang]
    default_group = PRODUCTION_CONFIG.get("default_group", "")
    selected = {'value': None}
    win = tk.Tk()
    win.title(labels['select_product_group_title'])
    win.geometry('380x240')
    win.resizable(False, False)
    win.configure(bg=UI_COLORS["bg"])
    win.attributes("-topmost", True)
    win.lift()
    win.focus_force()

    def choose(group_name):
        selected['value'] = group_name
        win.destroy()

    def cancel():
        selected['value'] = None
        win.destroy()

    def check_stop():
        if RUNTIME.stop.is_set():
            cancel()
            return
        win.after(100, check_stop)

    tk.Label(
        win,
        text=labels['select_product_group_prompt'],
        font=(FONT_FAMILY, 13, "bold"),
        bg=UI_COLORS["bg"],
        fg=UI_COLORS["text"]
    ).pack(pady=(18, 10))

    button_frame = tk.Frame(win, bg=UI_COLORS["bg"])
    button_frame.pack(fill=tk.BOTH, expand=True, padx=28)

    for group_name in SIZE_GROUPS.keys():
        label = group_name
        if group_name == default_group:
            label = f"{group_name} ({labels['default_suffix']})"
        tk.Button(
            button_frame,
            text=label,
            font=(FONT_FAMILY, 12, "bold"),
            command=lambda value=group_name: choose(value)
        ).pack(fill=tk.X, pady=5)

    win.protocol("WM_DELETE_WINDOW", cancel)
    win.after(300, lambda: win.attributes("-topmost", False))
    win.after(100, check_stop)
    win.mainloop()
    return selected['value']
