"""
发票税额计算引擎（需求 v2.1）
按票种决策树计算【税额】与【不含税价】，供报销单代填。
税率/口径以最新增值税政策为准；本引擎规则可配置。
"""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from .models import Invoice, InvoiceKind

CENT = Decimal("0.01")

# 旅客运输抵扣税率
RATE_RAIL = Decimal("0.09")   # 铁路
RATE_AIR = Decimal("0.09")    # 航空
RATE_ROAD = Decimal("0.03")   # 公路/水路

# 旅客运输类票种（抵扣需出行人）
PASSENGER_KINDS = ("railway", "air", "passenger", "road_water")


def _round(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def taxable_base(inv: Invoice) -> Decimal:
    """计税基数。

    航空票的燃油附加费与票价一并计税，所以基数是 total + fuel；
    其余票种基数就是价税合计。校验金额时必须拿这个基数比对，
    不能直接用 inv.total —— 否则含燃油费的机票必然校验失败。
    """
    total = Decimal(inv.total)
    if classify(inv) == "air" and inv.fuel:
        return total + Decimal(inv.fuel)
    return total


def classify(inv: Invoice) -> InvoiceKind:
    """按已知标志推断票种；识别层若已给出 kind 则直接采用。"""
    if inv.kind:
        return inv.kind
    text = (inv.category_hint or "").lower()
    if inv.face_tax is not None and inv.title and "专用发票" in inv.title:
        return "special"
    if "铁路" in text or "火车" in text or "railway" in text:
        return "railway"
    if "航空" in text or "机票" in text or "行程单" in text:
        return "air"
    # 必须排在 road_water 之前：字符串「旅客运输服务」本身含有子串「客运」，
    # 顺序反了会被误判成公路水路的 3%。此处不再要求 face_tax 存在，
    # 缺票面税额的情况交由 compute_tax 显式报错，而不是静默降档到 3%。
    if "旅客运输" in text:
        return "passenger"
    if "公路" in text or "水路" in text or "客运" in text:
        return "road_water"
    return "general_other"


def compute_tax(inv: Invoice) -> tuple[Decimal, Decimal, bool, str]:
    """
    返回 (税额, 不含税价, 是否可抵扣, 说明)。
    金额自校验请用 validate_amount(taxable_base(inv), tax, net)。
    """
    total = Decimal(inv.total)
    if total < 0:
        raise ValueError("价税合计为负（红字/冲销发票），本引擎不处理，请人工冲销")

    kind = classify(inv)

    if kind == "special":
        # 专票：直接取票面税额与不含税金额
        if inv.face_tax is None or inv.face_net is None:
            raise ValueError("专票需提供票面税额(face_tax)与不含税金额(face_net)")
        return _round(Decimal(inv.face_tax)), _round(Decimal(inv.face_net)), True, "专票取票面"

    if kind == "passenger":
        # 全电/普票含“旅客运输服务”且列示税额 → 直接提取
        if inv.face_tax is None:
            raise ValueError(
                "旅客运输普票需提供票面税额(face_tax)；"
                "若确为公路/水路客票请显式传 kind='road_water'"
            )
        net = Decimal(inv.face_net) if inv.face_net is not None else total - Decimal(inv.face_tax)
        return _round(Decimal(inv.face_tax)), _round(net), True, "旅客运输·取票面税额"

    if kind == "railway":
        tax = total / (1 + RATE_RAIL) * RATE_RAIL
        return _round(tax), _round(total - tax), True, "铁路÷1.09×9%"

    if kind == "air":
        base = taxable_base(inv)
        tax = base / (1 + RATE_AIR) * RATE_AIR
        note = "航空(票价+燃油)÷1.09×9%" if inv.fuel else "航空÷1.09×9%"
        return _round(tax), _round(base - tax), True, note

    if kind == "road_water":
        tax = total / (1 + RATE_ROAD) * RATE_ROAD
        return _round(tax), _round(total - tax), True, "公路/水路÷1.03×3%"

    # general_other：其他普票（非旅客运输）一般不可抵扣
    return Decimal("0.00"), _round(total), False, "其他普票不可抵扣"


def validate_amount(base: Decimal, tax: Decimal, net: Decimal) -> None:
    """金额自校验：不含税 + 税额 == 计税基数（容差 1 分）。

    base 请传 taxable_base(inv)，不要直接传 inv.total —— 机票含燃油费时两者不同。
    """
    if abs((Decimal(net) + Decimal(tax)) - Decimal(base)) > Decimal("0.01"):
        raise ValueError(f"金额校验失败：net({net})+tax({tax}) != base({base})")


def check_deduction_compliance(inv: Invoice, deductible: bool) -> list[str]:
    """合规校验；返回问题清单（空=通过）。有问题时调用方应置为不可抵扣。"""
    issues: list[str] = []
    kind = classify(inv)
    if deductible and kind in PASSENGER_KINDS and not inv.passenger:
        issues.append("旅客运输抵扣缺少出行人信息，不予抵扣")
    # 票面已列税额却落到“其他普票”，多半是票种识别不全（如专票缺 title），
    # 不静默按 0 税额吞掉，抛出来让人工确认。
    if kind == "general_other" and inv.face_tax is not None:
        issues.append("票面已列示税额但未识别为专票/旅客运输，已按不可抵扣处理，请人工确认票种")
    return issues
