"""
金蝶云星辰（jdy）开放网关签名实现。

算法逐行对齐金蝶官方 PHP SDK（zhuger/kingdee，Swagger Codegen 生成）中
lib/data/api/*.php 里重复出现的签名块，以及 test.php 里的 app_signature 计算。

两层凭据，别搞混：
  1) ISV 应用凭据  client_id / client_secret
     → X-Api-ClientID 头 + X-Api-Signature 的 HMAC 密钥
  2) 租户（账套）凭据  app_key / app_secret
     ← 由 POST /jdyconnector/app_management/push_app_authorize?outerInstanceId=... 返回
     → 只用于计算 app_signature（换 app-token 时的 query 参数）

注意两处反直觉的坑（PHP 原样如此，改了就验签失败）：
  * hash_hmac(..., raw_output=false) 返回的是 **小写 hex 字符串**，
    再对这个 hex 字符串做 base64 —— 不是对 raw bytes 做 base64。
  * 待签名串里的头名是**小写**，且顺序是 nonce 在前、timestamp 在后，
    与 X-Api-SignHeaders 头里声明的顺序相反。末尾还有一个换行。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import random
import string
import time
from typing import Mapping

# X-Api-SignHeaders / X-Api-Auth-Version 在 PHP SDK 里是硬编码常量
SIGN_HEADERS = "X-Api-TimeStamp,X-Api-Nonce"
AUTH_VERSION = "2.0"

_URLENCODE_SAFE = frozenset(string.ascii_letters + string.digits + "-_.")
_RAWURLENCODE_SAFE = frozenset(string.ascii_letters + string.digits + "-_.~")


def php_urlencode(s: str) -> str:
    """等价于 PHP urlencode()：空格→'+'，仅 [A-Za-z0-9-_.] 不转义（'~' 会被转义）。"""
    out = []
    for b in s.encode("utf-8"):
        c = chr(b)
        if c in _URLENCODE_SAFE:
            out.append(c)
        elif c == " ":
            out.append("+")
        else:
            out.append("%%%02X" % b)
    return "".join(out)


def php_rawurlencode(s: str) -> str:
    """等价于 PHP rawurlencode()（RFC3986）：仅 [A-Za-z0-9-_.~] 不转义。"""
    out = []
    for b in s.encode("utf-8"):
        c = chr(b)
        if c in _RAWURLENCODE_SAFE:
            out.append(c)
        else:
            out.append("%%%02X" % b)
    return "".join(out)


def _hmac_sha256_hex_b64(message: str, key: str) -> str:
    """base64( hex( HMAC-SHA256(message, key) ) ) —— 金蝶特有的双层编码。"""
    digest_hex = hmac.new(key.encode("utf-8"), message.encode("utf-8"),
                          hashlib.sha256).hexdigest()
    return base64.b64encode(digest_hex.encode("utf-8")).decode("ascii")


def app_signature(app_key: str, app_secret: str) -> str:
    """换 app-token 用的 app_signature。

    PHP 原文： base64_encode(hash_hmac('sha256', $app_key, $app_secret, false))
    即：消息=app_key，密钥=app_secret。
    """
    return _hmac_sha256_hex_b64(app_key, app_secret)


def canonical_query(query: Mapping[str, object]) -> str:
    """待签名串里的 query 段：键值各做**两次** rawurlencode，用 & 连接。

    不排序 —— PHP 按插入顺序 foreach，所以调用方必须保证 dict 顺序
    与实际发出的请求参数顺序一致。
    """
    return "&".join(
        f"{php_rawurlencode(php_rawurlencode(str(k)))}="
        f"{php_rawurlencode(php_rawurlencode(str(v)))}"
        for k, v in query.items()
    )


def string_to_sign(method: str, path: str, query: Mapping[str, object],
                   nonce: str, timestamp: str) -> str:
    """构造待签名串（5 段，每段以 \\n 结尾，含末尾换行）。

    PHP 原文：
        strtoupper('GET') . "\\n" . urlencode($resourcePath) . "\\n"
        . $urlencode_params . "\\nx-api-nonce:" . $nonce
        . "\\nx-api-timestamp:" . $timestamp . "\\n"
    """
    return (
        f"{method.upper()}\n"
        f"{php_urlencode(path)}\n"
        f"{canonical_query(query)}\n"
        f"x-api-nonce:{nonce}\n"
        f"x-api-timestamp:{timestamp}\n"
    )


def build_headers(method: str, path: str, query: Mapping[str, object],
                  client_id: str, client_secret: str,
                  app_token: str = "",
                  router_addr: str = "",
                  nonce: str | None = None,
                  timestamp: str | None = None) -> dict:
    """生成一次请求所需的全部 X-Api-* 签名头（含 app-token / X-GW-Router-Addr）。

    router_addr 对应 X-GW-Router-Addr，官方文档标注全部接口必填，
    取换 appKey 返回报文里的 domain 字段。它不参与签名，但少了会 404。

    nonce / timestamp 允许注入，仅为单测复现固定签名之用。
    """
    ts = timestamp if timestamp is not None else str(int(time.time() * 1000))
    nc = nonce if nonce is not None else str(random.randint(1000000, 9999999))
    data = string_to_sign(method, path, query, nc, ts)
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "X-Api-SignHeaders": SIGN_HEADERS,
        "X-Api-Auth-Version": AUTH_VERSION,
        "X-Api-ClientID": client_id,
        "X-Api-TimeStamp": ts,
        "X-Api-Nonce": nc,
        "X-Api-Signature": _hmac_sha256_hex_b64(data, client_secret),
        "app-token": app_token or "",
    }
    if router_addr:
        headers["X-GW-Router-Addr"] = router_addr
    return headers
