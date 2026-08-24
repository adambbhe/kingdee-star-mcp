"""税额引擎单元测试（TDD）。运行：pytest -q"""
from decimal import Decimal

import pytest

from kingdee_star import Invoice, tax_engine as te


# ---------------- 基础票种 ----------------

def test_special_takes_face():
    inv = Invoice("S1", Decimal("11300"), title="增值税专用发票",
                  face_tax=Decimal("1300"), face_net=Decimal("10000"))
    tax, net, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("1300.00") and net == Decimal("10000.00") and ded


def test_railway_9pct():
    inv = Invoice("R1", Decimal("109.00"), category_hint="铁路")
    tax, net, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("9.00") and net == Decimal("100.00") and ded
    te.validate_amount(te.taxable_base(inv), tax, net)


def test_road_water_3pct():
    inv = Invoice("C1", Decimal("103.00"), category_hint="公路客运")
    tax, net, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("3.00") and net == Decimal("100.00") and ded


def test_passenger_takes_face_tax():
    inv = Invoice("P1", Decimal("218.00"), category_hint="旅客运输服务",
                  face_tax=Decimal("18.00"), passenger="李四")
    tax, net, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("18.00") and net == Decimal("200.00") and ded


def test_general_other_not_deductible():
    inv = Invoice("G1", Decimal("100.00"), category_hint="餐饮")
    tax, net, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("0.00") and net == Decimal("100.00") and not ded


def test_passenger_without_traveler_flagged():
    inv = Invoice("R2", Decimal("109.00"), category_hint="铁路")  # 无出行人
    issues = te.check_deduction_compliance(inv, deductible=True)
    assert issues and "出行人" in issues[0]


def test_amount_validation_fails():
    with pytest.raises(ValueError):
        te.validate_amount(Decimal("109"), Decimal("9"), Decimal("90"))


# ---------------- 回归：P1-3 航空燃油附加费 ----------------

def test_air_without_fuel():
    inv = Invoice("A0", Decimal("1090.00"), category_hint="机票", passenger="李四")
    tax, net, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("90.00") and net == Decimal("1000.00") and ded
    te.validate_amount(te.taxable_base(inv), tax, net)


def test_air_with_fuel_uses_taxable_base_not_total():
    """回归 P1-3：含燃油费的机票以前必然抛『金额校验失败』。"""
    inv = Invoice("A1", Decimal("1000.00"), category_hint="机票",
                  passenger="李四", fuel=Decimal("90.00"))
    tax, net, ded, note = te.compute_tax(inv)
    assert te.taxable_base(inv) == Decimal("1090.00")
    assert tax == Decimal("90.00") and net == Decimal("1000.00")
    te.validate_amount(te.taxable_base(inv), tax, net)   # 不再抛异常
    assert "燃油" in note


def test_taxable_base_equals_total_for_non_air():
    inv = Invoice("R3", Decimal("109.00"), category_hint="铁路", fuel=Decimal("50"))
    assert te.taxable_base(inv) == Decimal("109.00")     # 非航空票忽略 fuel


# ---------------- 回归：P1-4 旅客运输误判为 3% ----------------

def test_passenger_hint_not_misclassified_as_road_water():
    """回归 P1-4：『旅客运输服务』含子串『客运』，以前会掉进 3% 分支。"""
    inv = Invoice("P2", Decimal("218.00"), category_hint="旅客运输服务")  # 无 face_tax
    assert te.classify(inv) == "passenger"
    with pytest.raises(ValueError) as ei:
        te.compute_tax(inv)
    assert "face_tax" in str(ei.value)


def test_explicit_road_water_kind_still_works():
    inv = Invoice("C2", Decimal("103.00"), category_hint="旅客运输服务", kind="road_water")
    tax, _, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("3.00") and ded


# ---------------- 回归：P2-5 专票静默变不可抵扣 ----------------

def test_face_tax_on_general_other_is_flagged_not_silent():
    """回归 P2-5：票面有税额却识别成其他普票时，必须抛出提示而不是静默按 0。"""
    inv = Invoice("S2", Decimal("113.00"), title="增值税发票",
                  face_tax=Decimal("13.00"), face_net=Decimal("100.00"))
    tax, _, ded, _ = te.compute_tax(inv)
    assert tax == Decimal("0.00") and not ded
    issues = te.check_deduction_compliance(inv, ded)
    assert issues and "人工确认票种" in issues[0]


def test_clean_general_other_has_no_issues():
    inv = Invoice("G2", Decimal("100.00"), category_hint="餐饮")
    assert te.check_deduction_compliance(inv, deductible=False) == []


# ---------------- 回归：P2-6 负数发票 ----------------

def test_negative_total_rejected():
    inv = Invoice("N1", Decimal("-109.00"), category_hint="铁路")
    with pytest.raises(ValueError) as ei:
        te.compute_tax(inv)
    assert "红字" in str(ei.value)


def test_zero_total_ok():
    inv = Invoice("Z1", Decimal("0.00"), category_hint="铁路")
    tax, net, _, _ = te.compute_tax(inv)
    assert tax == Decimal("0.00") and net == Decimal("0.00")


# ---------------- 取整一致性 ----------------

@pytest.mark.parametrize("hint", ["铁路", "公路客运", "机票"])
def test_rounding_consistency(hint):
    import random
    random.seed(7)
    for _ in range(500):
        total = Decimal(str(round(random.uniform(0.01, 99999.99), 2)))
        inv = Invoice("X", total, category_hint=hint, passenger="张三")
        tax, net, _, _ = te.compute_tax(inv)
        te.validate_amount(te.taxable_base(inv), tax, net)
