"""领域模型：发票、报销明细草稿。字段以沙箱实测为准，此处为通用结构。"""
from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional, Literal


InvoiceKind = Literal[
    "special",        # 增值税专用发票
    "railway",        # 铁路电子客票
    "air",            # 航空运输电子客票行程单
    "passenger",      # 普票·含“旅客运输服务”且列示税额
    "road_water",     # 公路/水路客票
    "general_other",  # 其他普票（非旅客运输）
]

FMT = Literal["OFD", "PDF", "IMG"]


@dataclass
class Invoice:
    """识别后的发票（来自 OFD/OCR 解析）。"""
    invoice_no: str
    total: Decimal                      # 价税合计（票面总额）
    fmt: FMT = "OFD"
    title: str = ""                     # 抬头
    tax_no: str = ""                    # 纳税人识别号
    kind: Optional[InvoiceKind] = None  # 票种（可由 tax_engine.classify 推断）
    face_tax: Optional[Decimal] = None  # 票面已列税额（专票/全电票有）
    face_net: Optional[Decimal] = None  # 票面已列不含税金额
    passenger: Optional[str] = None     # 出行人（旅客运输抵扣必填）
    fuel: Optional[Decimal] = None      # 航空燃油附加费
    category_hint: str = ""             # 费用类型提示（餐饮/交通/住宿…）


@dataclass
class ExpenseLine:
    """报销单一行明细（写入草稿用）。fKey 以沙箱实测为准。"""
    invoice_no: str
    amount: Decimal          # 价税合计
    tax: Decimal             # 税额
    net: Decimal             # 不含税价
    cost_category_id: str = ""   # 支出类别 id（面B基础资料，需实测）
    deductible: bool = True
    passenger: Optional[str] = None
    remark: str = ""


@dataclass
class ExpenseDraft:
    """报销单草稿（受控写入 POST /finance/expense）。"""
    applicant: str = ""
    trip_form_id: str = ""            # 关联钉钉出差单（由钉钉 MCP 提供）
    lines: list[ExpenseLine] = field(default_factory=list)
    status: str = "draft"            # 仅草稿态，不提交
