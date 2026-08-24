"""
金蝶云星辰 MCP Server（jdy 开放网关）
以 FastMCP / MCPServer 暴露工具，供 OpenClaw / 支持 MCP 的 Agent 连接后调用。

运行（stdio）：
    python -m kingdee_star.server
安全：一期只读 + 报销单受控写入；付款/凭证禁写（见 guards.py）。
"""
from __future__ import annotations
import logging
from decimal import Decimal
from typing import Any, Optional

# mcp 2.0 把 FastMCP 改名为 MCPServer 并搬到 mcp.server.mcpserver，
# 1.x 仍在 mcp.server.fastmcp。两个版本都要能跑。
try:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

from .config import CONFIG
from .star_client import StarRestClient, StarApiError
from .models import Invoice, ExpenseDraft
from . import tax_engine

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("kingdee_star.mcp")

mcp = FastMCP("kingdee-star")
_client: Optional[StarRestClient] = None


def client() -> StarRestClient:
    global _client
    if _client is None:
        _client = StarRestClient(CONFIG)
    return _client


def _ok(data: Any) -> dict:
    return {"ok": True, "data": data}


def _err(e: Exception) -> dict:
    code = getattr(e, "code", type(e).__name__)
    return {"ok": False, "error": str(e), "code": str(code)}


def _invoice_from(d: dict) -> Invoice:
    def dec(k):
        v = d.get(k)
        return Decimal(str(v)) if v is not None else None
    return Invoice(
        invoice_no=d["invoice_no"], total=Decimal(str(d["total"])),
        category_hint=d.get("category_hint", ""), kind=d.get("kind") or None,
        title=d.get("title", ""), face_tax=dec("face_tax"), face_net=dec("face_net"),
        passenger=d.get("passenger") or None, fuel=dec("fuel"),
    )


# ============ 元信息 / 鉴权 ============
@mcp.tool()
def kdy_health() -> dict:
    """健康检查：返回环境、基址、只读开关、凭据与令牌就绪状态。"""
    c = client()
    return _ok({"env": CONFIG.env, "base_url": CONFIG.base_url,
                "router_addr": CONFIG.router_addr,
                "readonly": CONFIG.readonly, "allow_fill": CONFIG.allow_fill_reimbursement,
                "client_id_set": bool(CONFIG.client_id),
                "app_key_set": bool(c._app_key),
                "token_ready": c.token_ready,
                "missing_config": CONFIG.missing()})


@mcp.tool()
def kdy_auth_fetch_token(uid: str = "") -> dict:
    """换取 app-token。缺 app_key/app_secret 时自动先用第三方实例ID走 push_app_authorize。"""
    try:
        tok = client().fetch_token(uid)
        return _ok({"token_ready": bool(tok)})
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_current_user() -> dict:
    """当前用户信息（只读，零参数，最轻量的连通性探针）。GET /jdy/v2/sys/current_user_info。"""
    try:
        return _ok(client().current_user_info())
    except Exception as e:
        return _err(e)


# ============ 只读查询 ============
@mcp.tool()
def kdy_list_account(page: int = 1, size: int = 100) -> dict:
    """查询会计科目列表（只读，对账基准）。GET /jdy/v2/fi/account。"""
    try:
        return _ok(client().list_account(page=page, size=size))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_list_account_type() -> dict:
    """查询科目类别（只读，零参数）。GET /jdy/v2/fi/account_type。"""
    try:
        return _ok(client().list_account_type())
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_list_voucher(page: int = 1, size: int = 20, start_date: str = "",
                     end_date: str = "") -> dict:
    """查询会计凭证列表（只读，进销项/账面对账）。GET /jdy/v2/fi/voucher。"""
    try:
        return _ok(client().list_voucher(page=page, size=size,
                                         start_date=start_date, end_date=end_date))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_get_voucher(voucher_id: str) -> dict:
    """按 id 查询凭证详情（只读）。GET /jdy/v2/fi/voucher_detail。"""
    try:
        return _ok(client().get_voucher(voucher_id))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_list_invoice(page: int = 1, size: int = 20, bill_type: str = "",
                     invoice_type: str = "", start_date: str = "",
                     end_date: str = "") -> dict:
    """查询发票列表（只读）。GET /jdy/v2/fi/invoice_fp。
    销项/进项不是不同端点，用 bill_type / invoice_type 过滤。"""
    try:
        return _ok(client().list_invoice(page=page, size=size, bill_type=bill_type,
                                         invoice_type=invoice_type,
                                         start_date=start_date, end_date=end_date))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_get_invoice(invoice_id: str) -> dict:
    """按 id 查询发票详情（只读）。GET /jdy/v2/fi/invoice_detail。"""
    try:
        return _ok(client().get_invoice(invoice_id))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_list_ar_receive(page: int = 1, size: int = 20) -> dict:
    """查询收款单列表（只读）。GET /jdy/v2/arap/ar_credit。"""
    try:
        return _ok(client().list_ar_receive(page=page, size=size))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_list_ap_pay(page: int = 1, size: int = 20) -> dict:
    """查询付款单列表（只读，付款核对；付款写入永久禁止）。GET /jdy/v2/arap/ap_credit。"""
    try:
        return _ok(client().list_ap_pay(page=page, size=size))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_reconciliation(customer_id: str = "", start: str = "", end: str = "") -> dict:
    """查询往来对账单（只读）。GET /jdy/v2/arap/reconciliation_statement。"""
    try:
        return _ok(client().reconciliation(customer_id=customer_id,
                                           start_date=start, end_date=end))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_customer_debt(customer_id: str = "") -> dict:
    """查询客户欠款余额（只读）。GET /jdy/v2/arap/customer_debt。"""
    try:
        return _ok(client().customer_debt(customer_id=customer_id))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_get_reimb_detail(reimb_id: str = "", number: str = "") -> dict:
    """查询报销单详情（只读）。GET /jdy/v2/ebx/reimb_detail。
    reimb_id 为单据内码；number 为单据编号（按沙箱实测择一传入）。"""
    try:
        q = {"number": number} if number else {}
        return _ok(client().get_reimb_detail(reimb_id, **q))
    except Exception as e:
        return _err(e)


@mcp.tool()
def kdy_list_expense(page: int = 1, size: int = 20) -> dict:
    """查询报销单列表（只读）。注意：ebx 列表端点尚未经沙箱确认，可能返回 404。"""
    try:
        return _ok(client().list_expense(page=page, size=size))
    except Exception as e:
        return _err(e)


# ============ 计算（不触达金蝶） ============
@mcp.tool()
def kdy_calc_invoice_tax(invoice_no: str, total: float, category_hint: str = "",
                         kind: str = "", title: str = "", face_tax: float | None = None,
                         face_net: float | None = None, passenger: str = "",
                         fuel: float | None = None) -> dict:
    """
    发票税额计算（本地税额引擎，不调用金蝶）。
    返回 税额/不含税/是否可抵扣/说明/合规问题。票种 kind 可空（自动推断）。
    """
    try:
        inv = _invoice_from({
            "invoice_no": invoice_no, "total": total, "category_hint": category_hint,
            "kind": kind, "title": title, "face_tax": face_tax, "face_net": face_net,
            "passenger": passenger, "fuel": fuel,
        })
        tax, net, deductible, note = tax_engine.compute_tax(inv)
        tax_engine.validate_amount(tax_engine.taxable_base(inv), tax, net)
        issues = tax_engine.check_deduction_compliance(inv, deductible)
        if issues:
            deductible = False
        return _ok({"invoice_no": invoice_no, "kind": tax_engine.classify(inv),
                    "tax": str(tax), "net": str(net), "deductible": deductible,
                    "note": note, "issues": issues})
    except Exception as e:
        return _err(e)


# ============ 受控写入：发票代填报销单草稿 ============
@mcp.tool()
def kdy_fill_reimbursement(applicant: str, trip_form_id: str,
                           invoices: list[dict], cost_category_id: str = "",
                           dry_run: bool = True) -> dict:
    """
    发票代填报销单草稿（受控写入）。
    invoices: [{invoice_no,total,category_hint?,kind?,title?,face_tax?,face_net?,passenger?,fuel?}, ...]
    默认 dry_run=True（只构造并过守卫，不真正提交）；付款/提交审批仍人工。
    """
    try:
        c = client()
        lines = [c.build_expense_line(_invoice_from(it), cost_category_id=cost_category_id)
                 for it in invoices]
        draft = ExpenseDraft(applicant=applicant, trip_form_id=trip_form_id, lines=lines)
        return _ok(c.fill_reimbursement(draft, dry_run=dry_run))
    except Exception as e:
        return _err(e)


def main():
    log.info("启动 kingdee-star MCP server（env=%s, readonly=%s）", CONFIG.env, CONFIG.readonly)
    if CONFIG.missing():
        log.warning("凭据缺失：%s —— 只读工具将在首次调用时报错", CONFIG.missing())
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
