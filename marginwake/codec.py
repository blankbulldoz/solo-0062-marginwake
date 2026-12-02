import hashlib
import json

from .errors import Problem


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def decode(raw):
    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise Problem(f'JSON 字段重复：{name}')
            result[name] = value
        return result

    def invalid_number(token):
        raise Problem(f'JSON 数字无效：{token}')

    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=invalid_number)
        encode(value).encode('utf-8')
        return value
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Problem('请求需要有效的 UTF-8 JSON') from exc
