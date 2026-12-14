"""Defence in depth for data that goes to a language model. Tool output is UNTRUSTED data (a device model
string could contain an injection attempt), so it is sanitised, size-capped and redacted before use."""
import re

CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
UUID = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")


def clean(obj, limit=120):
    if isinstance(obj, str):
        s = MAC.sub("[mac]", UUID.sub("[uuid]", CTRL.sub("", obj)))
        return s[:limit]
    if isinstance(obj, list):
        return [clean(x, limit) for x in obj[:50]]
    if isinstance(obj, dict):
        return {str(k)[:40]: clean(v, limit) for k, v in obj.items()}
    return obj
