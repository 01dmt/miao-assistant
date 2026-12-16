"""Cooperative cancellation shared by collection and queue adapters."""
from contextvars import ContextVar
import re
import time
import unicodedata


class TaskCancelled(Exception):
    def __init__(self, intent="cancel"):
        self.intent = intent
        self.marker = "[task:skipped]" if intent == "skip" else "[task:cancelled]"
        super().__init__(self.marker)


collection_check = ContextVar("collection_check", default=None)


def check_cancel(check=None):
    check = check if check is not None else collection_check.get()
    if check is not None:
        check()


def interruptible_wait(seconds, check=None):
    check = check if check is not None else collection_check.get()
    check_cancel(check)
    wait = getattr(getattr(check, "__self__", None), "wait_cancel", None)
    (wait or time.sleep)(seconds)
    check_cancel(check)


_SECRET = re.compile(
    r"https?://\S+|(?:cookie|authorization|bearer|token|password|api[_-]?key|"
    r"secret|买家|凭证|--[a-z]|Traceback).*", re.I,
)
_UNTRUSTED_TAIL = re.compile(r"(?:异常|失败|自动重试).*?[：:]\s*.*")


def display_text(value, limit):
    value = "".join(c for c in str(value or "") if not unicodedata.category(c).startswith("C"))
    return value.encode("utf-8")[:limit].decode("utf-8", "ignore")


def clean(value, limit=384):
    return display_text(_SECRET.sub("[已隐藏]", str(value or "")), limit)


def cancel_log(value):
    text = str(value).split(" | 目标商品=", 1)[0].split(" | 能力=", 1)[0]
    if "[通知推送]" in text:
        text = text.split(" (", 1)[0]
    return clean(_UNTRUSTED_TAIL.sub("[诊断详情已隐藏]", text), 256)
