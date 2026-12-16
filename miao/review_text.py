"""评价文字判定：平台默认模板（无意义占位评价）与有效文字。

平台默认模板是买家没有填写评价内容时，平台替买家写入的固定占位句。它们是**精确**模板：
整条正文去掉首尾空白与常见句末标点后必须与某个已知模板完全相同。任何多出来、
少一点、或只是包含类似字样的真实反馈都不算（例如「该用户未填写评价内容，但是物流很快」
「此用户没有填写评价。」带图时仍保留待复核，不应过滤）。

这个模块只做纯函数判定，不读写数据库：持久化层（``miao/reviews.py``）用
``is_default_review_text`` 决定 ``watched_reviews.is_default``（隐藏 / 不送 AI），
用 ``has_effective_text`` 判断是否有可送 AI 的有效文字。
"""
from __future__ import annotations

import re

# 真实样例（千牛 / 淘宝官网）与典型平台默认占位句。整条正文精确匹配才命中。
DEFAULT_REVIEW_TEMPLATES: tuple[str, ...] = (
    "该用户未填写评价内容",
    "此用户没有填写评价",
    "该用户未填写评价",
    "用户未填写评价内容",
    "未填写评价内容",
    "此用户未填写评价内容",
    "此用户没有填写评价内容",
    "此用户未填写评价",
    "该用户没有填写评价",
    "买家未填写评价内容",
    "买家未填写评价",
    "系统默认评价",
    "该用户觉得商品非常好，给出5星好评",
    "该用户觉得商品还不错",
    "此用户没有填写内容",
    "该用户没有填写评价内容",
)

# 句末标点 / 空白：模板句尾的标点（中英文）与首尾空白允许存在，其余一律按原样比较。
_EDGE_WS = re.compile(r"^[\s\u200b\ufeff]+|[\s\u200b\ufeff]+$")
_SENTENCE_TAIL = re.compile(r"[\s\u200b\ufeff。.!！?？~～…]+$")


def _normalized(text: str) -> str:
    value = _EDGE_WS.sub("", text)
    value = _SENTENCE_TAIL.sub("", value)
    return _EDGE_WS.sub("", value)


_TEMPLATE_SET = frozenset(_normalized(template) for template in DEFAULT_REVIEW_TEMPLATES)


def has_effective_text(content: object) -> bool:
    """正文是否有「有效文字」：存在且去掉空白后非空。

    注意：平台默认模板本身也是文字（有字），隐藏 / 不入 AI 的判定由
    ``is_default_review_text`` 负责，这个函数只回答「空白吗」。
    """
    return isinstance(content, str) and content.strip() != ""


def is_default_review_text(content: object) -> bool:
    """整条正文是否是平台默认模板的**精确**匹配。

    只认整句模板：包含模板字样但还有其它文字的真实反馈不算；空文本也不算（空文本
    由 sentiment='empty' 自己表达）。
    """
    if not isinstance(content, str):
        return False
    value = _normalized(content)
    if not value:
        return False
    return value in _TEMPLATE_SET
