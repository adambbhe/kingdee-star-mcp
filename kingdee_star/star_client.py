"""
金蝶云星辰 jdy 开放网关客户端。

鉴权链路（对齐官方 PHP SDK）：
    POST /jdyconnector/app_management/push_app_authorize?outerInstanceId=...
        → data[0].appKey / data[0].appSecret          （租户级凭据）
    GET  /jdyconnector/app_management/kingdee_auth_token?app_key=...&app_signature=...
        → data['app-token']                            （有效期约 2h）
    业务请求：GET /jdy/v2/{module}/{object}
        → 头部带 app-token + X-Api-* 签名（ISV 密钥签）

端点来源标注：
    ✔SDK  = 在官方 PHP SDK（zhuger/kingdee）中逐字确认的真实路径
    TODO  = 尚未确认，调用前必须用沙箱实测替换
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

import requests

from .config import CONFIG, StarConfig
from .guards import Guard
from .models import Invoice, ExpenseDraft, ExpenseLine
from . import tax_engine, signer

log = logging.getLogger("kingdee_star.client")

# ---------------- 鉴权端点（✔SDK 确认）----------------
EP_PUSH_AUTHORIZE = "/jdyconnector/app_management/push_app_authorize"
EP_AUTH_TOKEN = "/jdyconnector/app_management/kingdee_auth_token"

# ---------------- 业务端点 ----------------
# ✔SDK 确认：以下路径逐字取自官方 PHP SDK 的 $resourcePath
EP_CURRENT_USER = "/jdy/v2/sys/current_user_info"      # ✔SDK 零参数，最轻量，适合冒烟
EP_ACCOUNT = "/jdy/v2/fi/account"                      # ✔SDK 会计科目列表
EP_ACCOUNT_DETAIL = "/jdy/v2/fi/account_detail"        # ✔SDK 科目详情
EP_ACCOUNT_TYPE = "/jdy/v2/fi/account_type"            # ✔SDK 科目类别（零参数）
EP_VOUCHER = "/jdy/v2/fi/voucher"                      # ✔SDK 凭证列表
EP_VOUCHER_DETAIL = "/jdy/v2/fi/voucher_detail"        # ✔SDK 凭证详情
EP_INVOICE = "/jdy/v2/fi/invoice_fp"                   # ✔SDK 发票列表（销项/进项靠字段过滤）
EP_INVOICE_DETAIL = "/jdy/v2/fi/invoice_detail"        # ✔SDK 发票详情
EP_AR_CREDIT = "/jdy/v2/arap/ar_credit"                # ✔SDK 收款单列表
EP_AR_CREDIT_DETAIL = "/jdy/v2/arap/ar_credit_detail"  # ✔SDK 收款单详情
EP_AP_CREDIT = "/jdy/v2/arap/ap_credit"                # ✔SDK 付款单列表
EP_AP_CREDIT_DETAIL = "/jdy/v2/arap/ap_credit_detail"  # ✔SDK 付款单详情
EP_RECON = "/jdy/v2/arap/reconciliation_statement"     # ✔SDK 往来对账单
EP_CUSTOMER_DEBT = "/jdy/v2/arap/customer_debt"        # ✔SDK 客户欠款余额

# 报销（ebx 模块）
# ⚠ 重要：官方开放平台文档共 370 个接口，ebx 模块**只有「报销单详情」这一个**。
#   没有报销单列表接口，也没有任何报销单保存/写入接口。
#   因此「发票代填报销单草稿」无法通过开放 API 落库，只能产出待录入报文由人工录入。
EP_REIMB_DETAIL = "/jdy/v2/ebx/reimb_detail"           # ✔文档确认（id 必填）
EP_REIMB = "/jdy/v2/ebx/reimb"                         # ✘ 开放平台不存在此端点


class StarApiError(RuntimeError):
    def __init__(self, code, msg, body=None):
        super().__init__(f"[{code}] {msg}")
        self.code, self.msg, self.body = code, msg, body


class StarAuthError(StarApiError):
    pass


class StarRestClient:
    def __init__(self, cfg: StarConfig = CONFIG, session: Optional[requests.Session] = None):
        self.cfg = cfg
        self.s = session or requests.Session()
        self.guard = Guard(readonly=cfg.readonly, allow_fill=cfg.allow_fill_reimbursement)
        self._app_key = cfg.app_key or ""
        self._app_secret = cfg.app_secret or ""
        self._token = cfg.app_token or ""

    # ================= 鉴权 =================
    def push_app_authorize(self, outer_instance_id: str = "") -> tuple[str, str]:
        """用第三方实例ID换取租户级 app_key / app_secret。"""
        oid = outer_instance_id or self.cfg.outer_instance_id
        if not oid:
            raise StarAuthError("NO_INSTANCE", "缺少第三方实例ID（JDY_OUTER_INSTANCE_ID）")
        query = {"outerInstanceId": oid}
        headers = signer.build_headers("POST", EP_PUSH_AUTHORIZE, query,
                                       self.cfg.client_id, self.cfg.client_secret)
        r = self.s.post(self.cfg.base_url + EP_PUSH_AUTHORIZE, headers=headers,
                        params=query, json={}, timeout=30)
        data = self._unwrap(r)
        item = data[0] if isinstance(data, list) and data else data
        if not isinstance(item, dict):
            raise StarAuthError("BAD_AUTH_RESP", f"push_app_authorize 返回异常: {data}")
        self._app_key = item.get("appKey") or item.get("app_key") or ""
        self._app_secret = item.get("appSecret") or item.get("app_secret") or ""
        if not (self._app_key and self._app_secret):
            raise StarAuthError("NO_APPKEY", f"未取得 appKey/appSecret: {item}")
        return self._app_key, self._app_secret

    def fetch_token(self, uid: str = "") -> str:
        """换取 app-token。缺 app_key/app_secret 时自动先走 push_app_authorize。"""
        if not (self._app_key and self._app_secret):
            self.push_app_authorize()
        sig = signer.app_signature(self._app_key, self._app_secret)
        # query 顺序必须与 PHP SDK 一致：app_key, app_signature, uid
        query: dict[str, str] = {"app_key": self._app_key, "app_signature": sig}
        if uid:
            query["uid"] = uid
        headers = signer.build_headers("GET", EP_AUTH_TOKEN, query,
                                       self.cfg.client_id, self.cfg.client_secret)
        r = self.s.get(self.cfg.base_url + EP_AUTH_TOKEN, headers=headers,
                       params=query, timeout=30)
        data = self._unwrap(r)
        if isinstance(data, list) and data:
            data = data[0]
        self._token = ""
        if isinstance(data, dict):
            self._token = (data.get("app-token") or data.get("app_token")
                           or data.get("appToken") or data.get("access_token") or "")
        if not self._token:
            raise StarAuthError("NO_TOKEN", f"未取得 app-token: {data}")
        return self._token

    @property
    def token_ready(self) -> bool:
        return bool(self._token)

    # ================= 通用请求 =================
    def _unwrap(self, r: requests.Response) -> Any:
        """解包金蝶统一返回。兼容 errcode / code / status 三种壳。"""
        try:
            body = r.json()
        except ValueError:
            r.raise_for_status()
            raise StarApiError("NOT_JSON", f"响应非 JSON（HTTP {r.status_code}）: {r.text[:300]}")
        if not isinstance(body, dict):
            return body
        code = body.get("errcode", body.get("code", body.get("status")))
        ok = code in (0, "0", 200, "200", "success", None, True)
        if not ok:
            msg = (body.get("description") or body.get("errmsg")
                   or body.get("msg") or body.get("message") or "")
            raise StarApiError(code, msg, body)
        if r.status_code >= 400:
            raise StarApiError(r.status_code, r.text[:300], body)
        return body.get("data", body)

    def _signed(self, method: str, path: str, query: dict) -> dict:
        return signer.build_headers(method, path, query, self.cfg.client_id,
                                    self.cfg.client_secret, app_token=self._token,
                                    router_addr=self.cfg.router_addr)

    def _get(self, path: str, params: dict | None = None) -> Any:
        self.guard.check("GET", path)
        if not self._token:
            self.fetch_token()
        q = {k: v for k, v in (params or {}).items() if v not in ("", None)}
        r = self.s.get(self.cfg.base_url + path, headers=self._signed("GET", path, q),
                       params=q, timeout=30)
        return self._unwrap(r)

    def _post(self, path: str, body: dict, fields: Iterable[str] | None = None,
              status: str = "draft", params: dict | None = None) -> Any:
        self.guard.check("POST", path, fields=fields, status=status)
        if not self._token:
            self.fetch_token()
        q = {k: v for k, v in (params or {}).items() if v not in ("", None)}
        r = self.s.post(self.cfg.base_url + path, headers=self._signed("POST", path, q),
                        params=q, json=body, timeout=30)
        return self._unwrap(r)

    @staticmethod
    def _page(params: dict | None, page: int, size: int) -> dict:
        """jdy 分页参数为 page_no / page_size（见 SDK 的 *ListReq 模型）。"""
        p = dict(params or {})
        p.update({"page_no": page, "page_size": size})
        return p

    # ================= 只读查询 =================
    def current_user_info(self):
        """当前用户信息（零参数，最轻量的连通性探针）。"""
        return self._get(EP_CURRENT_USER)

    def list_account(self, page=1, size=100, **q):
        return self._get(EP_ACCOUNT, self._page(q, page, size))

    def list_account_type(self, **q):
        return self._get(EP_ACCOUNT_TYPE, q)

    def get_account(self, account_id: str):
        return self._get(EP_ACCOUNT_DETAIL, {"id": account_id})

    def list_voucher(self, page=1, size=20, **q):
        return self._get(EP_VOUCHER, self._page(q, page, size))

    def get_voucher(self, voucher_id: str):
        return self._get(EP_VOUCHER_DETAIL, {"id": voucher_id})

    def list_invoice(self, page=1, size=20, **q):
        """发票列表。销项/进项通过 bill_type / invoice_type 字段过滤，不是不同路径。"""
        return self._get(EP_INVOICE, self._page(q, page, size))

    def get_invoice(self, invoice_id: str):
        return self._get(EP_INVOICE_DETAIL, {"id": invoice_id})

    def list_ar_receive(self, page=1, size=20, **q):
        return self._get(EP_AR_CREDIT, self._page(q, page, size))

    def list_ap_pay(self, page=1, size=20, **q):
        return self._get(EP_AP_CREDIT, self._page(q, page, size))

    def reconciliation(self, **q):
        return self._get(EP_RECON, q)

    def customer_debt(self, **q):
        return self._get(EP_CUSTOMER_DEBT, q)

    # ---- 报销（ebx，端点待实测）----
    def get_reimb_detail(self, reimb_id: str = "", **q):
        params = dict(q)
        if reimb_id:
            params.setdefault("id", reimb_id)
        return self._get(EP_REIMB_DETAIL, params)

    def list_expense(self, page=1, size=20, **q):
        """开放平台没有报销单列表接口，直接说清楚，不要发一个必然 404 的请求。"""
        raise StarApiError(
            "NO_SUCH_API",
            "金蝶云星辰开放平台未提供报销单列表接口（ebx 模块仅有 reimb_detail）。"
            "请改用 kdy_get_reimb_detail 按 id 单查，单据 id 需由钉钉审批流或人工提供。")

    # ================= 受控写入：发票代填报销单草稿 =================
    def build_expense_line(self, inv: Invoice, cost_category_id: str = "") -> ExpenseLine:
        tax, net, deductible, note = tax_engine.compute_tax(inv)
        tax_engine.validate_amount(tax_engine.taxable_base(inv), tax, net)
        issues = tax_engine.check_deduction_compliance(inv, deductible)
        if issues:
            log.warning("发票 %s 合规提示：%s", inv.invoice_no, issues)
            deductible = False
        return ExpenseLine(invoice_no=inv.invoice_no, amount=inv.total, tax=tax, net=net,
                           cost_category_id=cost_category_id, deductible=deductible,
                           passenger=inv.passenger, remark=note)

    def fill_reimbursement(self, draft: ExpenseDraft, dry_run: bool = True) -> Any:
        """构造报销单草稿报文。

        ⚠ 开放平台没有报销单写入接口，dry_run=False 会被显式拒绝。
        本方法的产出是「已算好税额、已过合规校验的待录入报文」，供人工录入或
        后续接入非开放-API 通道使用。
        """
        if not dry_run:
            raise StarApiError(
                "NO_WRITE_API",
                "金蝶云星辰开放平台未提供报销单保存接口，无法自动写入。"
                "请使用 dry_run=True 产出待录入报文后人工录入。")
        body = {
            "status": "draft",
            "applicant": draft.applicant,
            "tripFormId": draft.trip_form_id,
            "lines": [
                {"invoiceNo": l.invoice_no, "amount": str(l.amount),
                 "tax": str(l.tax), "netAmount": str(l.net),
                 "costCategoryId": l.cost_category_id,
                 "passenger": l.passenger, "remark": l.remark}
                for l in draft.lines
            ],
        }
        fields = {"applicant", "tripFormId", "lines", "status"}
        self.guard.check("POST", EP_REIMB, fields=fields, status="draft")
        return {"dry_run": True,
                "writable": False,
                "note": "开放平台无报销单写入接口，以下为待人工录入报文",
                "body": body}
