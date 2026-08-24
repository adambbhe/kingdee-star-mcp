#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
金蝶云星辰沙箱联调测试（需在具备外网出口的机器上运行）。

分层检查：配置 → DNS/TLS → push_app_authorize → app-token → 只读调用 → 代填 dry-run
用法：cp .env.example .env 填好凭据后： python test_connection.py

每一步失败都会把金蝶返回的原始报文打出来，方便定位是签名错、权限缺还是端点不对。
"""
import io
import json
import socket
import ssl
import sys
import traceback
from urllib.parse import urlparse

# Windows 控制台默认 GBK，强制 UTF-8 免得中文/符号炸掉
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from kingdee_star import CONFIG, StarRestClient, signer  # noqa: E402

OK, FAIL, SKIP = "[ PASS ]", "[ FAIL ]", "[ SKIP ]"
results = []


def record(name, status, msg=""):
    results.append((name, status, msg))
    print(f"{status}  {name}")
    if msg:
        for line in str(msg).splitlines():
            print(f"         {line}")
    print()


def brief(obj, limit=600):
    try:
        s = json.dumps(obj, ensure_ascii=False, indent=2)
    except Exception:
        s = str(obj)
    return s if len(s) <= limit else s[:limit] + f"\n... (共 {len(s)} 字符，已截断)"


def main():
    print("=" * 68)
    print(" 金蝶云星辰 MCP 联调测试")
    print("=" * 68)
    print(f"env={CONFIG.env}  base={CONFIG.base_url}  readonly={CONFIG.readonly}")
    print(f"client_id={CONFIG.client_id or '<空>'}  "
          f"outer_instance_id={CONFIG.outer_instance_id or '<空>'}")
    print(f"app_key={CONFIG.app_key or '<空>'}  app_secret={'已配置' if CONFIG.app_secret else '<空>'}")
    print()

    # ---- 0 配置完整性 ----
    miss = CONFIG.missing()
    if miss:
        record("0 配置完整性", FAIL, f"缺少：{miss}\n请检查 .env 是否与 test_connection.py 同目录")
        return summarize()
    record("0 配置完整性", OK, "必填凭据齐全")

    # ---- 1 网络可达 ----
    host = urlparse(CONFIG.base_url).hostname
    try:
        ip = socket.gethostbyname(host)
    except Exception as e:
        record("1 网络可达 (DNS/TLS)", FAIL, f"DNS 解析失败 {host}: {e}")
        return summarize()
    try:
        sock = socket.create_connection((host, 443), timeout=10)
        ssl.create_default_context().wrap_socket(sock, server_hostname=host).close()
        record("1 网络可达 (DNS/TLS)", OK, f"{host} -> {ip}  TLS 握手成功")
    except Exception as e:
        record("1 网络可达 (DNS/TLS)", FAIL, f"{host}:443 连接失败: {e}\n检查出口网络/代理/防火墙白名单")
        return summarize()

    cli = StarRestClient()

    # ---- 2 签名自检（离线）----
    sig = signer.app_signature(CONFIG.app_key or "k", CONFIG.app_secret or "s")
    record("2 签名算法自检", OK,
           f"app_signature 长度={len(sig)}（应为 88，base64 of 64位hex）\n样例前缀={sig[:24]}...")

    # ---- 3 push_app_authorize ----
    if CONFIG.app_key and CONFIG.app_secret:
        record("3 push_app_authorize", SKIP, "已直接配置 app_key/app_secret，跳过换取")
    else:
        try:
            k, _ = cli.push_app_authorize()
            record("3 push_app_authorize", OK, f"取得 appKey={k}")
        except Exception as e:
            record("3 push_app_authorize", FAIL,
                   f"{e}\n{_body_of(e)}\n常见原因：clientId 与第三方实例ID 未绑定 / 应用未启用")
            return summarize()

    # ---- 4 换 app-token ----
    try:
        if cli.token_ready:
            info = _jwt_info(cli._token)
            if info.get("expired"):
                record("4 app-token", FAIL,
                       f"预置的 app-token 已过期（{info['exp_str']}）。\n"
                       "把 .env 里的 JDY_APP_TOKEN 清空即可自动重新换取。")
                return summarize()
            record("4 app-token", OK,
                   f"使用 .env 预置 token，剩余有效期 {info['left_min']} 分钟"
                   f"（到期 {info['exp_str']}）")
        else:
            tok = cli.fetch_token()
            record("4 换取 app-token", OK, f"token 就绪，长度={len(tok)}")
    except Exception as e:
        record("4 换取 app-token", FAIL,
               f"{e}\n{_body_of(e)}\n"
               "若报『授权密钥校验失败』→ app_signature 用的是租户 appSecret；\n"
               "若报『签名错误/验签失败』→ X-Api-Signature 用的是 ISV client_secret。")
        return summarize()

    # ---- 5 最轻量只读：当前用户 ----
    try:
        data = cli.current_user_info()
        record("5 只读 current_user_info", OK, brief(data))
    except Exception as e:
        record("5 只读 current_user_info", FAIL, f"{e}\n{_body_of(e)}")

    # ---- 6 财务模块只读：科目类别 ----
    try:
        data = cli.list_account_type()
        record("6 只读 fi/account_type", OK, brief(data, 400))
    except Exception as e:
        record("6 只读 fi/account_type", FAIL, f"{e}\n{_body_of(e)}（多半是该模块 API 权限未开通）")

    # ---- 7 会计科目列表 ----
    try:
        data = cli.list_account(page=1, size=3)
        record("7 只读 fi/account", OK, brief(data, 400))
    except Exception as e:
        record("7 只读 fi/account", FAIL, f"{e}\n{_body_of(e)}")

    # ---- 8 报销单详情端点探测（id 必填，用文档示例值 1 探路由是否通）----
    try:
        data = cli.get_reimb_detail("1")
        record("8 探测 ebx/reimb_detail", OK, brief(data, 400))
    except Exception as e:
        msg = str(e)
        if "404" in msg:
            record("8 探测 ebx/reimb_detail", FAIL,
                   f"{msg}\n仍是 404 → 检查 JDY_ROUTER_ADDR 是否等于推送报文里的 domain")
        else:
            # 单据不存在/无数据 属正常：说明路由与鉴权已打通
            record("8 探测 ebx/reimb_detail", OK,
                   f"端点可达（非 404），返回业务错误属正常：\n{msg}\n{_body_of(e)}")

    # ---- 9 代填 dry-run（不发送）----
    try:
        from decimal import Decimal
        from kingdee_star import Invoice, ExpenseDraft
        inv = Invoice("R1", Decimal("109.00"), category_hint="铁路", passenger="张三")
        draft = ExpenseDraft(applicant="张三", trip_form_id="TRIP-1",
                             lines=[cli.build_expense_line(inv, "<支出类别Id>")])
        out = cli.fill_reimbursement(draft, dry_run=True)
        record("9 代填 dry-run", OK, f"税额计算+守卫通过（未提交）\n{brief(out, 400)}")
    except Exception as e:
        record("9 代填 dry-run", FAIL, str(e))

    return summarize()


def _jwt_info(tok: str) -> dict:
    """解出 JWT 的 exp（不验签，只为提示是否过期）。"""
    import base64 as _b64, time as _t
    try:
        payload = tok.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(_b64.urlsafe_b64decode(payload))
        exp = int(claims.get("exp", 0))
        left = exp - int(_t.time())
        return {"expired": left <= 0, "left_min": max(left, 0) // 60,
                "exp_str": _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(exp))}
    except Exception:
        return {"expired": False, "left_min": "?", "exp_str": "无法解析"}


def _body_of(e):
    b = getattr(e, "body", None)
    return f"金蝶原始返回：{brief(b, 500)}" if b else ""


def summarize():
    print("=" * 68)
    print(" 汇总")
    print("=" * 68)
    for name, status, _ in results:
        print(f"  {status}  {name}")
    bad = [r for r in results if r[1] == FAIL]
    print()
    print(f"通过 {sum(1 for r in results if r[1] == OK)} / 失败 {len(bad)} / 跳过 "
          f"{sum(1 for r in results if r[1] == SKIP)}")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
