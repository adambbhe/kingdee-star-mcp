"""
安全守卫（需求 v2.1）
- 一期只读：默认拒绝一切写。
- 报销单受控写入：仅允许报销草稿端点的字段白名单。
- 全量审计：所有调用与拦截落审计日志。
付款/凭证写入永久禁止（人工执行）。

设计原则：**白名单 + 默认拒绝**。FORBID_ENDPOINTS 只是为了让审计日志给出
更准确的拒绝原因；即便某个危险端点没列进去，也会被"非白名单"兜底拦下。
"""
from __future__ import annotations
import logging
from typing import Iterable

audit = logging.getLogger("kingdee_star.audit")


class WriteForbidden(PermissionError):
    pass


# 受控写入白名单：仅报销单代填草稿（路径需与 star_client.EP_REIMB 保持一致）
ALLOW_WRITE_ENDPOINTS = {"POST /jdy/v2/ebx/reimb"}

# 报销单草稿允许写入的字段（fKey 以沙箱实测为准）
ALLOW_EXPENSE_FIELDS = {
    "applicant", "invoiceNo", "amount", "tax", "netAmount",
    "costCategoryId", "invoiceType", "passenger", "lines", "tripFormId",
    "status", "remark",
}

# 永久禁止（人工执行）。路径为官方 SDK 确认的真实写入端点。
FORBID_ENDPOINTS = {
    # 凭证
    "POST /jdy/v2/fi/voucher", "PUT /jdy/v2/fi/voucher", "DELETE /jdy/v2/fi/voucher",
    "POST /jdy/v2/fi/voucher_reverse",
    # 付款单
    "POST /jdy/v2/arap/ap_credit", "PUT /jdy/v2/arap/ap_credit",
    "POST /jdy/v2/arap/ap_other_credit",
    # 收款单
    "POST /jdy/v2/arap/ar_credit", "PUT /jdy/v2/arap/ar_credit",
    # 科目
    "POST /jdy/v2/fi/account", "PUT /jdy/v2/fi/account", "DELETE /jdy/v2/fi/account",
    # 报销提交审批
    "POST /jdy/v2/ebx/reimb_submit", "POST /jdy/v2/ebx/reimb_approve",
}


class Guard:
    def __init__(self, readonly: bool = False, allow_fill: bool = True):
        self.readonly = readonly
        self.allow_fill = allow_fill

    def check(self, method: str, path: str, fields: Iterable[str] | None = None,
              status: str = "draft") -> None:
        ep = f"{method.upper()} {path}"
        # 只读：GET 一律放行；其余按写规则
        if method.upper() == "GET":
            return
        if ep in FORBID_ENDPOINTS:
            audit.warning("BLOCK_FORBIDDEN %s", ep)
            raise WriteForbidden(f"永久禁止(人工执行)：{ep}")
        if self.readonly:
            audit.warning("BLOCK_READONLY %s", ep)
            raise WriteForbidden(f"一期只读：禁止 {ep}")
        # 受控写入：仅报销单草稿
        if ep not in ALLOW_WRITE_ENDPOINTS or not self.allow_fill:
            audit.warning("BLOCK_NOT_WHITELISTED %s", ep)
            raise WriteForbidden(f"非白名单写操作：{ep}")
        if status not in ("draft", "", "A"):
            audit.warning("BLOCK_STATUS %s status=%s", ep, status)
            raise WriteForbidden("仅允许写草稿态报销单")
        if fields:
            bad = [f for f in fields if f not in ALLOW_EXPENSE_FIELDS]
            if bad:
                audit.warning("BLOCK_FIELDS %s %s", ep, bad)
                raise WriteForbidden(f"禁写字段：{bad}")
        audit.info("ALLOW_CONTROLLED_WRITE %s fields=%s", ep, list(fields or []))
