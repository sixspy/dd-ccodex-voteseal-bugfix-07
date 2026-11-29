"""双请求争用脚本：duel_dlg_skip_dst。

同一委托边（from → to）两路并发起笔；只允许一路成交，
败方只留痕，不得出现成功句。测试器〈双边修锚〉引用本脚本。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable


def duel_dlg_skip_dst(send: Callable[[dict], tuple], bodies: Iterable[dict], timeout: float = 15.0):
    """并发投递两笔同边委托，按入参顺序返回 (status_code, payload)。"""
    payloads = list(bodies)
    with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
        futures = [pool.submit(send, body) for body in payloads]
        return [f.result(timeout=timeout) for f in futures]
