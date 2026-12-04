import re

from .errors import Problem


KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')
MAX_TICK = 10_000_000


def key(value, label):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise Problem(f'{label}须为 1–64 位英文字母、数字、下划线或连字符')
    return value


def label(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 96:
        raise Problem(f'{field}须为 1–96 个字符')
    return value.strip()


def integer(value, field, low=0, high=MAX_TICK):
    if type(value) is not int or not low <= value <= high:
        raise Problem(f'{field}须为 {low} 至 {high} 的整数')
    return value


def object_with(value, fields, context, optional=''):
    required = set(fields.split())
    allowed = required | set(optional.split())
    if not isinstance(value, dict) or not required <= set(value) <= allowed:
        suffix = f'，可选：{optional}' if optional else ''
        raise Problem(f'{context}字段应为：{fields}{suffix}')
    return value


def items(value, field, limit, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= limit:
        raise Problem(f'{field}应包含 {minimum} 至 {limit} 项')
    return value
