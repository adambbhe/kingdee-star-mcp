#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
最小冒烟脚本：鉴权 → 一条只读调用 → 报销报文 dry-run。

完整的分层联调请用 test_connection.py（会逐步报出金蝶原始返回，更好定位问题）。
用法：cp .env.example .env 填好凭据后： python sandbox_smoke.py
"""
import logging
import sys
from decimal import Decimal

from kingdee_star import CONFIG, StarRestClient, Invoice, ExpenseDraft

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def main():
    print(f"环境={CONFIG.env}  base={CONFIG.base_url}  router={CONFIG.router_addr}")
    if CONFIG.missing():
        print("✗ 配置缺失：", CONFIG.missing())
        return 1

    cli = StarRestClient()

    # 1) 鉴权
    if not cli.token_ready:
        print("→ 换取 app-token ...")
        cli.fetch_token()
    print("✓ app-token 就绪")

    # 2) 只读冒烟：当前用户（零参数，最轻量）
    try:
        print("✓ 只读调用 sys/current_user_info：", str(cli.current_user_info())[:200])
    except Exception as e:
        print("✗ 只读调用失败：", e)

    # 3) 报销报文 dry-run（开放平台无写入接口，只产出待录入报文）
    inv = Invoice(invoice_no="RAIL-0001", total=Decimal("109.00"),
                  category_hint="铁路", passenger="张三")
    line = cli.build_expense_line(inv, cost_category_id="<支出类别Id-实测>")
    print(f"✓ 税额计算：税额={line.tax} 不含税={line.net} "
          f"可抵扣={line.deductible} 说明={line.remark}")
    draft = ExpenseDraft(applicant="张三", trip_form_id="<钉钉出差单Id>", lines=[line])
    print("✓ 待录入报文：", str(cli.fill_reimbursement(draft, dry_run=True))[:220])
    print("\n注意：金蝶开放平台无报销单保存接口，报文需人工录入。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
