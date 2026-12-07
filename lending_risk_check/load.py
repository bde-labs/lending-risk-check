import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Sequence

from .model import BIG, DEFAULT_CONSTANTS, DEFAULT_TOLERANCE, MAX_BPS, MAX_ITEMS, InputError

RESERVE_BPS = ("ltv_bps", "lt_bps", "bonus_bps", "protocol_fee_bps")
RATE_BPS = ("optimal_bps", "base_bps", "slope1_bps", "slope2_bps", "reserve_factor_bps")
COMET_RATES = ("supply_kink", "supply_base", "supply_low", "supply_high", "borrow_kink", "borrow_base", "borrow_low", "borrow_high")
LIQ_STATED = ("max_debt", "debt_repaid", "seized", "protocol_fee", "liquidator")
COMET_STATED = ("utilization", "borrow_rate", "supply_rate", "borrow_per_second", "supply_per_second")


def read_text(raw: bytes, limit: int) -> str:
    if len(raw) > limit:
        raise InputError("larger than " + str(limit) + " bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not valid UTF-8")


def bad(where: str, why: str) -> InputError:
    return InputError(where + ": " + why)


def obj(v: Any, where: str, required: Sequence[str], optional: Sequence[str] = ()) -> Dict[str, Any]:
    if not isinstance(v, dict):
        raise bad(where, "must be an object")
    for k in required:
        if k not in v:
            raise bad(where, "missing key " + k)
    for k in v:
        if k not in required and k not in optional:
            raise bad(where, "unknown key " + str(k)[:40])
    return dict(v)


def items(v: Any, where: str) -> List[Any]:
    if not isinstance(v, list):
        raise bad(where, "must be a list")
    if len(v) > MAX_ITEMS:
        raise bad(where, "more than " + str(MAX_ITEMS) + " items")
    return v


def dec(v: Any, where: str, positive: bool = False) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, Decimal, str)):
        raise bad(where, "must be a number")
    if isinstance(v, str) and (v == "" or not v.isascii() or "_" in v or v != v.strip()):
        raise bad(where, "must be a number")
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise bad(where, "must be a number")
    if not d.is_finite():
        raise bad(where, "must be a number")
    if d < 0:
        raise bad(where, "must not be negative")
    if d > BIG:
        raise bad(where, "above 10^18")
    if positive and d == 0:
        raise bad(where, "must be above 0")
    if int(d.as_tuple().exponent) < -30:
        raise bad(where, "more than 30 decimal places")
    return d


def bps(v: Any, where: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise bad(where, "must be a whole number")
    if v < 0:
        raise bad(where, "must not be negative")
    if v > MAX_BPS:
        raise bad(where, "above " + str(MAX_BPS))
    return v


def name(v: Any, where: str) -> str:
    if not isinstance(v, str) or v == "" or len(v) > 64 or not v.isascii() or not v.isprintable():
        raise bad(where, "must be a short ASCII name")
    return v


def records(v: Any, where: str, required: Sequence[str], optional: Sequence[str] = (), key: str = "id") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for i, raw in enumerate(items(v, where)):
        w = where + "[" + str(i) + "]"
        o = obj(raw, w, required, optional)
        o[key] = name(o[key], w + "." + key)
        if o[key] in seen:
            raise bad(w, "duplicate " + key)
        seen.add(o[key])
        o["w"] = w
        out.append(o)
    return out


def convert(o: Dict[str, Any], bkeys: Sequence[str] = (), dkeys: Sequence[str] = (), pkeys: Sequence[str] = ()) -> None:
    for k in bkeys:
        o[k] = bps(o[k], o["w"] + "." + k)
    for k in dkeys:
        o[k] = dec(o[k], o["w"] + "." + k)
    for k in pkeys:
        o[k] = dec(o[k], o["w"] + "." + k, True)


def stated(v: Any, where: str, keys: Sequence[str]) -> Dict[str, Any]:
    o = obj(v if v is not None else {}, where, (), keys)
    out: Dict[str, Any] = {}
    for k, x in o.items():
        if k == "health_factor" and isinstance(x, str) and x.lower() == "inf":
            out[k] = "inf"
        else:
            out[k] = dec(x, where + "." + k)
    return out


def lines(v: Any, where: str, known: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, raw in enumerate(items(v, where)):
        w = where + "[" + str(i) + "]"
        o = obj(raw, w, ("reserve", "value"))
        o["w"] = w
        if name(o["reserve"], w + ".reserve") not in known:
            raise bad(w, "unknown reserve")
        convert(o, dkeys=("value",))
        out.append(o)
    return out


def load_input(text: str) -> Dict[str, Any]:
    try:
        raw = json.loads(text, parse_float=Decimal)
    except (ValueError, RecursionError, InvalidOperation):
        raise InputError("invalid JSON")
    top = obj(raw, "file", (), ("constants", "aave", "comet", "tolerance"))
    tol = dec(top.get("tolerance", DEFAULT_TOLERANCE), "tolerance")
    craw = obj(top.get("constants", {}), "constants", (), tuple(DEFAULT_CONSTANTS))
    const = {k: dec(craw.get(k, d), "constants." + k, True) for k, d in DEFAULT_CONSTANTS.items()}
    if const["close_factor"] > 1:
        raise bad("constants.close_factor", "above 1")
    araw = obj(top.get("aave", {}), "aave", (), ("reserves", "emode", "positions", "markets"))
    reserves = records(araw.get("reserves", []), "aave.reserves", ("id",) + RESERVE_BPS, ("rate",))
    known = {r["id"]: r for r in reserves}
    for r in reserves:
        convert(r, RESERVE_BPS)
        if "rate" in r:
            r["rate"] = obj(r["rate"], r["w"] + ".rate", RATE_BPS)
            r["rate"]["w"] = r["w"] + ".rate"
            convert(r["rate"], RATE_BPS)
            if r["rate"]["reserve_factor_bps"] > 10000:
                raise bad(r["w"] + ".rate.reserve_factor_bps", "above 10000")
    emodes = records(araw.get("emode", []), "aave.emode", ("id", "ltv_bps", "lt_bps", "bonus_bps", "collateral"))
    emap = {e["id"]: e for e in emodes}
    for e in emodes:
        convert(e, ("ltv_bps", "lt_bps", "bonus_bps"))
        e["collateral"] = [name(c, e["w"] + ".collateral") for c in items(e["collateral"], e["w"] + ".collateral")]
        if any(c not in known for c in e["collateral"]):
            raise bad(e["w"], "unknown reserve in collateral")
    positions = records(araw.get("positions", []), "aave.positions", ("id", "collateral", "debt"), ("emode", "liquidation", "stated"))
    for p in positions:
        p["collateral"] = lines(p["collateral"], p["w"] + ".collateral", known)
        p["debt"] = lines(p["debt"], p["w"] + ".debt", known)
        if p.get("emode") is not None and name(p["emode"], p["w"] + ".emode") not in emap:
            raise bad(p["w"], "unknown emode")
        p["emode"] = p.get("emode")
        p["stated"] = stated(p.get("stated"), p["w"] + ".stated", ("health_factor",))
        liq = p.get("liquidation")
        if liq is not None:
            liq = obj(liq, p["w"] + ".liquidation", ("collateral_reserve", "debt_reserve", "debt_to_cover", "collateral_balance", "collateral_price", "debt_price"), ("stated",))
            liq["w"] = p["w"] + ".liquidation"
            for k in ("collateral_reserve", "debt_reserve"):
                if name(liq[k], liq["w"] + "." + k) not in known:
                    raise bad(liq["w"], "unknown reserve")
            use_emode = p["emode"] is not None and liq["collateral_reserve"] in emap[p["emode"]]["collateral"]
            if use_emode:
                if emap[p["emode"]]["bonus_bps"] == 0:
                    raise bad(liq["w"], "emode needs bonus_bps above 0")
            elif known[liq["collateral_reserve"]]["bonus_bps"] == 0:
                raise bad(liq["w"], "collateral reserve needs bonus_bps above 0")
            convert(liq, dkeys=("debt_to_cover", "collateral_balance"), pkeys=("collateral_price", "debt_price"))
            liq["stated"] = stated(liq.get("stated"), liq["w"] + ".stated", LIQ_STATED)
        p["liquidation"] = liq
    markets = records(araw.get("markets", []), "aave.markets", ("reserve", "debt", "available"), ("unbacked", "stated"), "reserve")
    for m in markets:
        if m["reserve"] not in known or "rate" not in known[m["reserve"]]:
            raise bad(m["w"], "reserve is unknown or has no rate")
        m["unbacked"] = m.get("unbacked", 0)
        convert(m, dkeys=("debt", "available", "unbacked"))
        m["stated"] = stated(m.get("stated"), m["w"] + ".stated", ("borrow_rate", "supply_rate"))
    caw = obj(top.get("comet", {}), "comet", (), ("assets", "store_front_price_factor", "rates", "markets"))
    assets = records(caw.get("assets", []), "comet.assets", ("id", "borrow_cf", "liquidate_cf", "liquidation_factor"))
    for a in assets:
        convert(a, dkeys=("borrow_cf", "liquidate_cf", "liquidation_factor"))
    sfp = dec(caw["store_front_price_factor"], "comet.store_front_price_factor") if "store_front_price_factor" in caw else None
    rates = None
    if "rates" in caw:
        rates = obj(caw["rates"], "comet.rates", COMET_RATES)
        rates["w"] = "comet.rates"
        convert(rates, dkeys=COMET_RATES)
    cmarkets = records(caw.get("markets", []), "comet.markets", ("id", "total_supply", "total_borrow"), ("stated",))
    if cmarkets and rates is None:
        raise bad("comet", "markets need rates")
    for m in cmarkets:
        convert(m, dkeys=("total_supply", "total_borrow"))
        m["stated"] = stated(m.get("stated"), m["w"] + ".stated", COMET_STATED)
    return {"tol": tol, "const": const, "reserves": reserves, "emodes": emodes, "positions": positions, "markets": markets, "assets": assets, "sfp": sfp, "rates": rates, "cmarkets": cmarkets}
