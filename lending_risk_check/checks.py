from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from .model import SCALE, SECONDS_PER_YEAR, Finding

BPS = Decimal(10000)


def fmt(d: Decimal) -> str:
    return "{:.6f}".format(d)


def add(out: List[Finding], where: str, check: str, severity: str, message: str) -> None:
    out.append(Finding(where, check, severity, message))


def differs(stated: Decimal, expected: Decimal, tol: Decimal) -> bool:
    return abs(stated - expected) > tol


def compare(out: List[Finding], where: str, check: str, label: str, st: Dict[str, Any], expected: Decimal, tol: Decimal, note: str = "") -> None:
    if label in st and differs(st[label], expected, tol):
        add(out, where, check, "error", label + " stated " + fmt(st[label]) + ", expected " + fmt(expected) + note)


def per_second(rate: Decimal) -> int:
    num, den = rate.as_integer_ratio()
    return (num * SCALE) // (den * SECONDS_PER_YEAR)


def reserve_guards(r: Dict[str, Any], kind: str, out: List[Finding]) -> None:
    where = kind + ":" + r["id"]
    ltv, lt, bonus = r["ltv_bps"], r["lt_bps"], r["bonus_bps"]
    if ltv > lt:
        add(out, where, "param-guards", "error", "ltv_bps " + str(ltv) + " is above lt_bps " + str(lt))
    if lt > 0:
        exact = Decimal(lt * bonus) / Decimal(10 ** 8)
        rounded = (lt * bonus + 5000) // 10000
        if bonus <= 10000:
            add(out, where, "param-guards", "error", "bonus_bps " + str(bonus) + " must be above 10000 when lt_bps is above 0")
        if rounded > 10000:
            add(out, where, "param-guards", "error", "lt x bonus is " + fmt(exact) + " exact and " + str(rounded) + " rounded half up, limit 10000")
        elif exact > 1:
            add(out, where, "param-guards", "info", "lt x bonus is " + fmt(exact) + " exact but " + str(rounded) + " rounded half up, which passes the on-chain check")
    elif bonus != 0:
        add(out, where, "param-guards", "error", "bonus_bps must be 0 when lt_bps is 0")
    if kind == "emode":
        if ltv == 0:
            add(out, where, "param-guards", "error", "emode ltv_bps must not be 0")
        if lt == 0:
            add(out, where, "param-guards", "error", "emode lt_bps must not be 0")
    rate = r.get("rate")
    if rate is not None:
        opt, s1, s2 = rate["optimal_bps"], rate["slope1_bps"], rate["slope2_bps"]
        if opt < 100 or opt > 9900:
            add(out, where, "param-guards", "error", "optimal_bps " + str(opt) + " is outside 100 to 9900")
        if s1 > s2:
            add(out, where, "param-guards", "error", "slope1_bps " + str(s1) + " is above slope2_bps " + str(s2))
        if rate["base_bps"] + s1 + s2 > 100000:
            add(out, where, "param-guards", "error", "base + slope1 + slope2 is " + str(rate["base_bps"] + s1 + s2) + ", limit 100000")


def asset_guards(a: Dict[str, Any], out: List[Finding]) -> None:
    where = "comet-asset:" + a["id"]
    b, ell, f = a["borrow_cf"], a["liquidate_cf"], a["liquidation_factor"]
    if b >= ell:
        add(out, where, "param-guards", "error", "borrow_cf " + fmt(b) + " is not below liquidate_cf " + fmt(ell))
    elif int(b * 10000) >= int(ell * 10000):
        add(out, where, "param-guards", "error", "borrow_cf and liquidate_cf are equal after truncation to 4 decimals")
    if ell > 1:
        add(out, where, "param-guards", "error", "liquidate_cf " + fmt(ell) + " is above 1")
    if f < ell:
        add(out, where, "param-guards", "warning", "liquidation_factor " + fmt(f) + " is below liquidate_cf " + fmt(ell) + "; the shortfall at the liquidation line is absorbed by reserves")


def health_factor(pos: Dict[str, Any], reserves: Dict[str, Dict[str, Any]], emode: Optional[Dict[str, Any]], every: bool = False) -> Optional[Decimal]:
    debt = sum((d["value"] for d in pos["debt"]), Decimal(0))
    if debt == 0:
        return None
    total = Decimal(0)
    for c in pos["collateral"]:
        lt = reserves[c["reserve"]]["lt_bps"]
        if emode is not None and (every or c["reserve"] in emode["collateral"]):
            lt = emode["lt_bps"]
        total += c["value"] * lt / BPS
    return total / debt


def max_debt(hf: Optional[Decimal], res_coll: Decimal, res_debt: Decimal, total_debt: Decimal, const: Dict[str, Decimal]) -> Decimal:
    limited = res_coll >= const["min_base_max_close"] and res_debt >= const["min_base_max_close"] and (hf is None or hf > const["hf_threshold"])
    return min(res_debt, const["close_factor"] * total_debt) if limited else res_debt


def seize(cover: Decimal, debt_price: Decimal, coll_price: Decimal, bonus_bps: int, balance: Decimal, fee_bps: int) -> Dict[str, Decimal]:
    bonus = Decimal(bonus_bps) / BPS
    seized = cover * debt_price / coll_price * bonus
    repaid = cover
    if seized > balance:
        seized = balance
        repaid = balance * coll_price / (debt_price * bonus)
    fee = (seized - seized / bonus) * fee_bps / BPS
    return {"seized": seized, "debt_repaid": repaid, "protocol_fee": fee, "liquidator": seized - fee}


def hf_text(hf: Optional[Decimal]) -> str:
    return "inf" if hf is None else fmt(hf)


def audit_position(p: Dict[str, Any], data: Dict[str, Any], out: List[Finding]) -> None:
    where = "position:" + p["id"]
    tol = data["tol"]
    reserves = {r["id"]: r for r in data["reserves"]}
    emode = {e["id"]: e for e in data["emodes"]}.get(p["emode"]) if p["emode"] is not None else None
    hf = health_factor(p, reserves, emode)
    st = p["stated"]
    if "health_factor" in st:
        s = st["health_factor"]
        wrong = (s != "inf") if hf is None else (s == "inf" or differs(s, hf, tol))
        if wrong:
            note = ""
            if emode is not None and hf is not None:
                every = health_factor(p, reserves, emode, True)
                if every is not None and s != "inf" and not differs(s, every, tol):
                    note = "; the stated value uses the emode lt_bps for a reserve outside the category"
            add(out, where, "health-factor", "error", "health_factor stated " + (s if s == "inf" else fmt(s)) + ", expected " + hf_text(hf) + note)
    liq = p["liquidation"]
    if liq is None:
        return
    const = data["const"]
    coll = reserves[liq["collateral_reserve"]]
    res_coll = sum((c["value"] for c in p["collateral"] if c["reserve"] == liq["collateral_reserve"]), Decimal(0))
    res_debt = sum((d["value"] for d in p["debt"] if d["reserve"] == liq["debt_reserve"]), Decimal(0))
    total_debt = sum((d["value"] for d in p["debt"]), Decimal(0))
    top = max_debt(hf, res_coll, res_debt, total_debt, const)
    bonus_bps = emode["bonus_bps"] if emode is not None and liq["collateral_reserve"] in emode["collateral"] else coll["bonus_bps"]
    got = seize(liq["debt_to_cover"], liq["debt_price"], liq["collateral_price"], bonus_bps, liq["collateral_balance"], coll["protocol_fee_bps"])
    lw = where + ":liquidation"
    ls = liq["stated"]
    compare(out, lw, "liquidation", "max_debt", ls, top, tol)
    for k in ("debt_repaid", "seized", "protocol_fee", "liquidator"):
        compare(out, lw, "liquidation", k, ls, got[k], tol)
    if liq["debt_to_cover"] * liq["debt_price"] > top + tol:
        add(out, lw, "liquidation", "error", "debt_to_cover is worth " + fmt(liq["debt_to_cover"] * liq["debt_price"]) + ", above the maximum " + fmt(top))
    debt_left = res_debt - got["debt_repaid"] * liq["debt_price"]
    coll_left = (liq["collateral_balance"] - got["seized"]) * liq["collateral_price"]
    if debt_left > tol and coll_left > tol and (debt_left < const["min_leftover"] or coll_left < const["min_leftover"]):
        add(out, lw, "liquidation", "error", "dust: leftover debt " + fmt(debt_left) + " and leftover collateral " + fmt(coll_left) + ", minimum " + fmt(const["min_leftover"]))


def aave_rates(rate: Dict[str, Any], debt: Decimal, available: Decimal, unbacked: Decimal) -> Tuple[Decimal, Decimal, Decimal, Decimal]:
    opt = Decimal(rate["optimal_bps"]) / BPS
    base, s1, s2 = Decimal(rate["base_bps"]) / BPS, Decimal(rate["slope1_bps"]) / BPS, Decimal(rate["slope2_bps"]) / BPS
    keep = 1 - Decimal(rate["reserve_factor_bps"]) / BPS
    total = available + debt
    u = debt / total if total > 0 else Decimal(0)
    if u <= opt:
        borrow = base + (s1 * u / opt if opt > 0 else Decimal(0))
    else:
        borrow = base + s1 + s2 * (u - opt) / (1 - opt)
    wide = available + debt + unbacked
    supply = borrow * debt / wide * keep if wide > 0 else Decimal(0)
    return u, borrow, supply, borrow * u * keep


def audit_market(m: Dict[str, Any], data: Dict[str, Any], out: List[Finding]) -> None:
    where = "aave-market:" + m["reserve"]
    rate = {r["id"]: r for r in data["reserves"]}[m["reserve"]]["rate"]
    u, borrow, supply, bound = aave_rates(rate, m["debt"], m["available"], m["unbacked"])
    st = m["stated"]
    compare(out, where, "rate-curve", "borrow_rate", st, borrow, data["tol"], " at utilization " + fmt(u))
    note = ""
    if "supply_rate" in st and st["supply_rate"] > bound + data["tol"]:
        note = "; above the bound borrow x U x (1 - reserve factor) = " + fmt(bound)
    compare(out, where, "rate-curve", "supply_rate", st, supply, data["tol"], note)


def comet_rates(rt: Dict[str, Any], supply: Decimal, borrow: Decimal) -> Tuple[Decimal, Decimal, Decimal]:
    u = borrow / supply if supply > 0 else Decimal(0)

    def curve(kink: Decimal, base: Decimal, low: Decimal, high: Decimal) -> Decimal:
        return base + low * u if u <= kink else base + low * kink + high * (u - kink)

    return u, curve(rt["borrow_kink"], rt["borrow_base"], rt["borrow_low"], rt["borrow_high"]), curve(rt["supply_kink"], rt["supply_base"], rt["supply_low"], rt["supply_high"])


def audit_comet_market(m: Dict[str, Any], data: Dict[str, Any], out: List[Finding]) -> None:
    where = "comet-market:" + m["id"]
    tol = data["tol"]
    u, borrow, supply = comet_rates(data["rates"], m["total_supply"], m["total_borrow"])
    st = m["stated"]
    compare(out, where, "rate-curve", "utilization", st, u, tol)
    compare(out, where, "rate-curve", "borrow_rate", st, borrow, tol)
    compare(out, where, "rate-curve", "supply_rate", st, supply, tol)
    for key, rate in (("borrow_per_second", borrow), ("supply_per_second", supply)):
        if key in st and st[key] != per_second(rate):
            add(out, where, "rate-curve", "error", key + " stated " + str(st[key]) + ", expected " + str(per_second(rate)))
    if borrow * u < supply:
        add(out, where, "rate-curve", "warning", "borrow rate x U is " + fmt(borrow * u) + ", below the supply rate " + fmt(supply) + "; reserves shrink")


def audit(data: Dict[str, Any]) -> List[Finding]:
    out: List[Finding] = []
    for r in data["reserves"]:
        reserve_guards(r, "reserve", out)
    for e in data["emodes"]:
        reserve_guards(e, "emode", out)
    for a in data["assets"]:
        asset_guards(a, out)
    if data["sfp"] is not None and data["sfp"] > 1:
        add(out, "comet", "param-guards", "error", "store_front_price_factor " + fmt(data["sfp"]) + " is above 1")
    for p in data["positions"]:
        audit_position(p, data, out)
    for m in data["markets"]:
        audit_market(m, data, out)
    for m in data["cmarkets"]:
        audit_comet_market(m, data, out)
    return out
