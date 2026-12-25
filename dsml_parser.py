"""DSML 工具调用标记的解析与流式过滤。

部分模型（如 deepseek 系列经 DashScope 兼容协议）不走原生 function calling，
而是把工具调用以 <｜DSML｜calls>...</｜DSML｜calls> 特殊标记文本输出。
本模块负责：
  1. parse_dsml_tool_calls: 从文本中解析出 langchain 标准 tool_calls，并剥离标记；
  2. DSMLStreamFilter: 流式输出时扣住 DSML 标记块，避免工具标记泄漏到前端。

仅依赖标准库，可独立离线测试。兼容全角｜与半角|、标签内多余空白。
"""
import json
import re
import uuid

_BAR = r"[|\uff5c]"  # 半角 | 或全角 ｜

_OPEN_MARK = re.compile(rf"<\s*{_BAR}\s*DSML\s*{_BAR}")
_OPEN_CALLS = re.compile(rf"<\s*{_BAR}\s*DSML\s*{_BAR}\s*calls\s*>")
_CLOSE_CALLS = re.compile(rf"</\s*{_BAR}\s*DSML\s*{_BAR}\s*calls\s*>")
_CALLS_BLOCK = re.compile(
    rf"<\s*{_BAR}\s*DSML\s*{_BAR}\s*calls\s*>(.*?)</\s*{_BAR}\s*DSML\s*{_BAR}\s*calls\s*>",
    re.DOTALL,
)
_INVOKE_RE = re.compile(
    rf"<\s*{_BAR}\s*DSML\s*{_BAR}\s*invoke\s+name\s*=\s*[\"']([^\"']+)[\"']\s*>"
    rf"(.*?)</\s*{_BAR}\s*DSML\s*{_BAR}\s*invoke\s*>",
    re.DOTALL,
)
_PARAM_RE = re.compile(
    rf"<\s*{_BAR}\s*DSML\s*{_BAR}\s*parameter\s+name\s*=\s*[\"']([^\"']+)[\"']([^>]*)>"
    rf"(.*?)</\s*{_BAR}\s*DSML\s*{_BAR}\s*parameter\s*>",
    re.DOTALL,
)
_STRING_ATTR = re.compile(r"string\s*=\s*[\"']true[\"']")


def _drain(pattern, text, handler):
    """删除 text 中所有 pattern 匹配块，对每个匹配调用 handler。"""
    out, pos = [], 0
    for m in pattern.finditer(text):
        out.append(text[pos:m.start()])
        handler(m)
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def parse_dsml_tool_calls(text):
    """返回 (剥离 DSML 标记后的干净文本, tool_calls 列表)。

    tool_calls 为 langchain 标准格式: {name, args, id, type: 'tool_call'}。
    无 DSML 标记时原样返回 (text, [])。
    """
    if not isinstance(text, str) or "DSML" not in text:
        return text, []

    calls = []

    def collect_invoke(m):
        name = m.group(1).strip()
        args = {}
        for pm in _PARAM_RE.finditer(m.group(2)):
            pname, attrs, raw = pm.group(1).strip(), pm.group(2), pm.group(3).strip()
            if _STRING_ATTR.search(attrs):
                args[pname] = raw
            else:
                try:
                    args[pname] = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    args[pname] = raw
        calls.append({
            "name": name,
            "args": args,
            "id": f"dsml_{uuid.uuid4().hex[:12]}",
            "type": "tool_call",
        })

    def collect_block(m):
        for im in _INVOKE_RE.finditer(m.group(1)):
            collect_invoke(im)

    # 1) 完整 calls 块
    clean = _drain(_CALLS_BLOCK, text, collect_block)
    # 2) 裸 invoke（没有 calls 包裹）
    clean = _drain(_INVOKE_RE, clean, collect_invoke)
    # 3) 未闭合的 calls 块（输出被截断）：解析已有 invoke，其余丢弃
    m = _OPEN_CALLS.search(clean)
    if m:
        tail = clean[m.end():]
        for im in _INVOKE_RE.finditer(tail):
            collect_invoke(im)
        clean = clean[:m.start()]
    # 4) 残留的未闭合标记（如半个 invoke），从标记起点截断
    m = _OPEN_MARK.search(clean)
    if m:
        clean = clean[:m.start()]

    return clean.strip(), calls


# 可能的标记起始（用于流式尾部前缀判断）：<|DSML| 的四种全/半角组合
_MARK_HEADS = tuple(f"<{b1}DSML{b2}" for b1 in "|\uff5c" for b2 in "|\uff5c")


class DSMLStreamFilter:
    """流式过滤器：feed(chunk) 返回可安全展示的文本，flush() 返回剩余文本。

    - 检测到 <｜DSML｜ 开标记后进入扣住模式，直到 </｜DSML｜calls> 闭合整体剥掉；
    - 尾部若可能是标记的前缀（如 "<｜DS"），先扣住等下一个 chunk；
    - flush 时仍未闭合的标记块视为工具标记残留，直接丢弃。
    """

    def __init__(self):
        self.buf = ""
        self.suppress = False

    def feed(self, chunk: str) -> str:
        self.buf += chunk
        out = []
        while True:
            if self.suppress:
                m = _CLOSE_CALLS.search(self.buf)
                if m:
                    self.buf = self.buf[m.end():]
                    self.suppress = False
                    continue
                break  # 未闭合，继续扣住
            m = _OPEN_MARK.search(self.buf)
            if m:
                out.append(self.buf[:m.start()])
                self.buf = self.buf[m.start():]
                self.suppress = True
                continue
            idx = self._partial_start()
            if idx is None:
                out.append(self.buf)
                self.buf = ""
            else:
                out.append(self.buf[:idx])
                self.buf = self.buf[idx:]
            break
        return "".join(out)

    def _partial_start(self):
        """缓冲区尾部若是 DSML 开标记的可能前缀，返回扣住起点，否则 None。"""
        idx = self.buf.rfind("<")
        if idx == -1:
            return None
        compact = re.sub(r"\s+", "", self.buf[idx:])
        if any(head.startswith(compact) for head in _MARK_HEADS):
            return idx
        return None

    def flush(self) -> str:
        tail = "" if self.suppress else self.buf
        self.buf = ""
        self.suppress = False
        return tail
