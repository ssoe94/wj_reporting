"""Daily plan identity and the default-empty pilot boundary. No MES access."""
import re

from django.conf import settings

from .mes_progress import extract_machine_number


def pilot_machines():
    values = getattr(settings, 'MES_DAILY_ORDER_MACHINES', ())
    if isinstance(values, str):
        values = values.split(',')
    if not isinstance(values, (list, tuple)) or any(not isinstance(value, str) for value in values):
        return []
    return sorted({value.strip() for value in values if value.strip()})


def machine_allowed(machine_name):
    return isinstance(machine_name, str) and machine_name in pilot_machines()


def daily_code(plan_type, machine_name, plan_date, sequence):
    if type(sequence) is not int or not 0 <= sequence <= 9999:
        return None
    process = {'injection': 'ZS', 'machining': 'JG'}.get(plan_type)
    if not process or not isinstance(machine_name, str):
        return None
    if plan_type == 'injection':
        number = extract_machine_number(machine_name)
        if number not in range(1, 18):
            return None
        machine = str(number)
    else:
        machine = re.sub(r'[^A-Z0-9]+', '-', machine_name.upper()).strip('-')
        if not machine or len(machine) > 40:
            return None
    return f'WJ-{process}-{plan_date:%Y%m%d}-{machine}-{sequence}'
