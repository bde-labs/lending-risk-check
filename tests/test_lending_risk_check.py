import contextlib
import io
import json
import os
import unittest
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from lending_risk_check import cli
from lending_risk_check.checks import audit, max_debt, per_second, seize
from lending_risk_check.load import load_input
from lending_risk_check.model import DEFAULT_CONSTANTS, Finding, InputError

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(os.path.dirname(HERE), "samples")
NL = chr(10)
CONST = {k: Decimal(v) for k, v in DEFAULT_CONSTANTS.items()}
RATE = {"optimal_bps": 8000, "base_bps": 0, "slope1_bps": 400, "slope2_bps": 6000, "reserve_factor_bps": 1000}
COMET = {"supply_kink": "0.8", "supply_base": "0", "supply_low": "0.0325", "supply_high": "0.4", "borrow_kink": "0.8", "borrow_base": "0.015", "borrow_low": "0.035", "borrow_high": "0.25"}


def res(rid: str = "a", ltv: int = 7000, lt: int = 8000, bonus: int = 10500, fee: int = 1000, rate: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"id": rid, "ltv_bps": ltv, "lt_bps": lt, "bonus_bps": bonus, "protocol_fee_bps": fee}
    if rate is not None:
        out["rate"] = rate
    return out


def aave(**parts: Any) -> Dict[str, Any]:
    return {"aave": parts}


def finds(doc: Dict[str, Any]) -> List[Finding]:
    return audit(load_input(json.dumps(doc)))


def kinds(doc: Dict[str, Any]) -> List[Tuple[str, str]]:
    return [(f.severity, f.where) for f in finds(doc)]


def msgs(doc: Dict[str, Any]) -> str:
    return " | ".join(f.message for f in finds(doc))


def run(argv: List[str], data: Optional[Dict[str, bytes]] = None) -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()

    def reader(path: str) -> bytes:
        if data is None or path not in data:
            raise OSError(path)
        return data[path]

    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv, reader if data is not None else None)
    return code, out.getvalue(), err.getvalue()


def run_doc(doc: Dict[str, Any], flags: Optional[List[str]] = None) -> Tuple[int, str, str]:
    return run((flags or []) + ["t.json"], {"t.json": json.dumps(doc).encode()})


def sample(name: str) -> Tuple[int, str, str]:
    return run([os.path.join(SAMPLES, name)])


def position(lt: int, coll: str, debt: str, emode: Optional[str] = None, stated: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    p: Dict[str, Any] = {"id": "p", "collateral": [{"reserve": "a", "value": coll}], "debt": [{"reserve": "b", "value": debt}]}
    if emode is not None:
        p["emode"] = emode
    if stated is not None:
        p["stated"] = stated
    return p


def liq_doc(stated: Dict[str, str], cover: str = "7000", balance: str = "10", debt: str = "9000", lt: int = 7000) -> Dict[str, Any]:
    p = position(lt, "17000", debt)
    p["liquidation"] = {"collateral_reserve": "a", "debt_reserve": "b", "debt_to_cover": cover, "collateral_balance": balance, "collateral_price": "1700", "debt_price": "1", "stated": stated}
    return aave(reserves=[res("a", ltv=0, lt=lt), res("b")], positions=[p])


class GuardTests(unittest.TestCase):
    def test_aave_rounding_passes_with_info(self) -> None:
        doc = aave(reserves=[res("a", 8000, 9524, 10500), res("b", 8000, 9302, 10750)])
        self.assertEqual(kinds(doc), [("info", "reserve:a")])
        self.assertIn("1.000020 exact but 10000 rounded", msgs(doc))

    def test_aave_rounding_fails(self) -> None:
        doc = aave(reserves=[res("a", 8000, 9525, 10500)])
        self.assertEqual(kinds(doc), [("error", "reserve:a")])
        self.assertIn("1.000125 exact and 10001 rounded half up", msgs(doc))

    def test_aave_ltv_above_lt(self) -> None:
        doc = aave(reserves=[res("a", 8100, 8000, 10500)])
        self.assertIn("ltv_bps 8100 is above lt_bps 8000", msgs(doc))

    def test_aave_bonus_rules(self) -> None:
        self.assertIn("bonus_bps must be 0 when lt_bps is 0", msgs(aave(reserves=[res("a", 0, 0, 10500)])))
        self.assertIn("must be above 10000", msgs(aave(reserves=[res("a", 7000, 8000, 10000)])))
        self.assertEqual(kinds(aave(reserves=[res("a", 0, 0, 0)])), [])

    def test_emode_guards(self) -> None:
        doc = aave(reserves=[res("a")], emode=[{"id": "e", "ltv_bps": 0, "lt_bps": 0, "bonus_bps": 0, "collateral": ["a"]}])
        self.assertEqual(msgs(doc), "emode ltv_bps must not be 0 | emode lt_bps must not be 0")
        ok = aave(reserves=[res("a")], emode=[{"id": "e", "ltv_bps": 9300, "lt_bps": 9500, "bonus_bps": 10100, "collateral": ["a"]}])
        self.assertEqual(kinds(ok), [])

    def test_rate_param_guards(self) -> None:
        self.assertIn("optimal_bps 9950 is outside", msgs(aave(reserves=[res("a", rate=dict(RATE, optimal_bps=9950))])))
        self.assertIn("optimal_bps 50 is outside", msgs(aave(reserves=[res("a", rate=dict(RATE, optimal_bps=50))])))
        self.assertIn("slope1_bps 7000 is above slope2_bps 6000", msgs(aave(reserves=[res("a", rate=dict(RATE, slope1_bps=7000))])))
        self.assertIn("is 100400, limit 100000", msgs(aave(reserves=[res("a", rate=dict(RATE, base_bps=40000, slope2_bps=60000))])))
        self.assertEqual(kinds(aave(reserves=[res("a", rate=dict(RATE, optimal_bps=9900))])), [])

    def test_comet_factor_guards(self) -> None:
        def asset(b: str, c: str, f: str) -> Dict[str, Any]:
            return {"comet": {"assets": [{"id": "x", "borrow_cf": b, "liquidate_cf": c, "liquidation_factor": f}]}}

        self.assertEqual(kinds(asset("0.825", "0.895", "0.95")), [])
        self.assertIn("not below liquidate_cf", msgs(asset("0.90", "0.90", "0.95")))
        self.assertIn("liquidate_cf 1.010000 is above 1", msgs(asset("0.825", "1.01", "1.01")))
        self.assertIn("equal after truncation to 4 decimals", msgs(asset("0.90001", "0.90009", "0.95")))

    def test_comet_liquidation_factor_warning(self) -> None:
        doc = {"comet": {"assets": [{"id": "x", "borrow_cf": "0.825", "liquidate_cf": "0.895", "liquidation_factor": "0.85"}]}}
        self.assertEqual(kinds(doc), [("warning", "comet-asset:x")])

    def test_store_front_price_factor(self) -> None:
        self.assertEqual(kinds({"comet": {"store_front_price_factor": "1"}}), [])
        self.assertEqual(kinds({"comet": {"store_front_price_factor": "1.2"}}), [("error", "comet")])


class HealthTests(unittest.TestCase):
    def check(self, lt: int, coll: str, debt: str, stated: str, emode: Optional[str] = None, listed: bool = True) -> List[Finding]:
        emodes = [{"id": "e", "ltv_bps": 9000, "lt_bps": 9300, "bonus_bps": 10100, "collateral": ["a" if listed else "b"]}]
        p = position(lt, coll, debt, emode, {"health_factor": stated})
        return finds(aave(reserves=[res("a", lt=lt), res("b")], emode=emodes, positions=[p]))

    def test_simple_health_factor(self) -> None:
        self.assertEqual(self.check(8000, "10000", "6000", "1.333333"), [])
        self.assertIn("expected 1.333333", self.check(8000, "10000", "6000", "1.4")[0].message)

    def test_two_reserves(self) -> None:
        p = {"id": "p", "collateral": [{"reserve": "a", "value": "10000"}, {"reserve": "b", "value": "5000"}], "debt": [{"reserve": "c", "value": "9000"}], "stated": {"health_factor": "1.35"}}
        self.assertEqual(finds(aave(reserves=[res("a", lt=8250), res("b", lt=7800), res("c")], positions=[p])), [])

    def test_emode_applies_to_listed_reserve(self) -> None:
        self.assertEqual(self.check(8000, "10000", "9000", "1.033333", "e"), [])
        bad = self.check(8000, "10000", "9000", "0.888889", "e")
        self.assertIn("expected 1.033333", bad[0].message)

    def test_emode_not_applied_to_unlisted_reserve(self) -> None:
        bad = self.check(8000, "10000", "9000", "1.033333", "e", listed=False)
        self.assertEqual(len(bad), 1)
        self.assertIn("expected 0.888889; the stated value uses the emode", bad[0].message)
        self.assertEqual(self.check(8000, "10000", "9000", "0.888889", "e", listed=False), [])

    def test_no_debt_is_inf(self) -> None:
        p = {"id": "p", "collateral": [{"reserve": "a", "value": "10"}], "debt": [], "stated": {"health_factor": "inf"}}
        self.assertEqual(finds(aave(reserves=[res("a")], positions=[p])), [])
        p["stated"] = {"health_factor": "5"}
        self.assertIn("expected inf", msgs(aave(reserves=[res("a")], positions=[p])))
        q = position(8000, "10", "5", None, {"health_factor": "inf"})
        self.assertIn("stated inf, expected 1.600000", msgs(aave(reserves=[res("a"), res("b")], positions=[q])))


class LiquidationTests(unittest.TestCase):
    def test_close_factor_applies(self) -> None:
        self.assertEqual(max_debt(Decimal("0.96"), Decimal(10000), Decimal(8000), Decimal(8000), CONST), 4000)

    def test_close_factor_off_at_threshold(self) -> None:
        self.assertEqual(max_debt(Decimal("0.95"), Decimal(10000), Decimal(8000), Decimal(8000), CONST), 8000)

    def test_small_reserve_debt_is_whole(self) -> None:
        self.assertEqual(max_debt(Decimal("0.98"), Decimal(10000), Decimal(1500), Decimal(1500), CONST), 1500)
        self.assertEqual(max_debt(Decimal("0.98"), Decimal(1999), Decimal(8000), Decimal(8000), CONST), 8000)

    def test_max_debt_is_capped_by_reserve_debt(self) -> None:
        self.assertEqual(max_debt(Decimal("0.97"), Decimal(12000), Decimal(3000), Decimal(10000), CONST), 3000)
        self.assertEqual(max_debt(None, Decimal(12000), Decimal(3000), Decimal(10000), CONST), 3000)

    def test_seized_amounts(self) -> None:
        got = seize(Decimal(7000), Decimal(1), Decimal(1700), 10500, Decimal(10), 1000)
        self.assertEqual([fmt6(got[k]) for k in ("seized", "protocol_fee", "liquidator")], ["4.323529", "0.020588", "4.302941"])
        doc = liq_doc({"seized": "4.323529", "protocol_fee": "0.020588", "liquidator": "4.302941", "debt_repaid": "7000"}, lt=5000)
        self.assertEqual(finds(doc), [])
        self.assertIn("seized stated 4.4", msgs(liq_doc({"seized": "4.4"}, lt=5000)))

    def test_collateral_is_capped_at_balance(self) -> None:
        got = seize(Decimal(7000), Decimal(1), Decimal(1700), 10500, Decimal(4), 1000)
        self.assertEqual((got["seized"], fmt6(got["debt_repaid"])), (4, "6476.190476"))
        doc = liq_doc({"seized": "4", "debt_repaid": "6476.190476"}, balance="4", lt=5000)
        self.assertEqual(finds(doc), [])

    def test_dust_error(self) -> None:
        doc = liq_doc({}, cover="2000", debt="2500", lt=1324)
        self.assertEqual(kinds(doc), [("error", "position:p:liquidation")])
        self.assertIn("dust: leftover debt 500.000000", msgs(doc))
        self.assertEqual(kinds(liq_doc({}, cover="2500", debt="2500", lt=1324)), [])

    def test_cover_above_max_is_error(self) -> None:
        doc = liq_doc({}, cover="5000", debt="9000", lt=7600)
        self.assertIn("debt_to_cover is worth 5000.000000, above the maximum 4500.000000", msgs(doc))

    def test_stated_max_debt(self) -> None:
        self.assertEqual(finds(liq_doc({"max_debt": "4500"}, cover="4500", lt=7600)), [])
        self.assertIn("max_debt stated 9000.000000, expected 4500.000000", msgs(liq_doc({"max_debt": "9000"}, cover="4500", lt=7600)))

    def test_emode_liquidation_uses_category_bonus_for_eligible_collateral(self) -> None:
        def make(listed: bool, stated: Dict[str, str], reserve_bonus: int = 10500, emode_bonus: int = 10100) -> Dict[str, Any]:
            p = position(5000, "17000", "9000", emode="e")
            p["liquidation"] = {
                "collateral_reserve": "a",
                "debt_reserve": "b",
                "debt_to_cover": "4500",
                "collateral_balance": "10",
                "collateral_price": "1700",
                "debt_price": "1",
                "stated": stated,
            }
            emodes = [{"id": "e", "ltv_bps": 7000, "lt_bps": 7500, "bonus_bps": emode_bonus, "collateral": ["a" if listed else "b"]}]
            return aave(reserves=[res("a", ltv=0, lt=5000, bonus=reserve_bonus), res("b")], emode=emodes, positions=[p])

        self.assertEqual(finds(make(True, {"seized": "2.673529", "debt_repaid": "4500"})), [])
        self.assertIn("seized stated 2.779412, expected 2.673529", msgs(make(True, {"seized": "2.779412"})))
        self.assertEqual(finds(make(False, {"seized": "2.779412", "debt_repaid": "4500"})), [])
        self.assertEqual([f for f in finds(make(True, {"seized": "2.673529"}, reserve_bonus=0)) if f.check == "liquidation"], [])
        with self.assertRaises(InputError) as ctx:
            load_input(json.dumps(make(True, {}, emode_bonus=0)))
        self.assertIn("needs bonus_bps above 0", str(ctx.exception))


def fmt6(d: Decimal) -> str:
    return "{:.6f}".format(d)


class RateTests(unittest.TestCase):
    def market(self, debt: str, avail: str, stated: Optional[Dict[str, str]] = None, unbacked: str = "0", rate: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
        m: Dict[str, Any] = {"reserve": "a", "debt": debt, "available": avail, "unbacked": unbacked}
        if stated is not None:
            m["stated"] = stated
        return aave(reserves=[res("a", rate=rate or RATE)], markets=[m])

    def test_aave_curve_points(self) -> None:
        for debt, avail, borrow, supply in (("40", "60", "0.02", "0.0072"), ("80", "20", "0.04", "0.0288"), ("90", "10", "0.34", "0.2754"), ("100", "0", "0.64", "0.576")):
            self.assertEqual(finds(self.market(debt, avail, {"borrow_rate": borrow, "supply_rate": supply})), [], debt)

    def test_aave_stated_supply_error(self) -> None:
        got = finds(self.market("40", "60", {"borrow_rate": "0.02", "supply_rate": "0.0080"}))
        self.assertEqual(len(got), 1)
        self.assertIn("supply_rate stated 0.008000, expected 0.007200; above the bound", got[0].message)

    def test_aave_no_debt(self) -> None:
        self.assertEqual(finds(self.market("0", "50", {"borrow_rate": "0.01", "supply_rate": "0"}, rate=dict(RATE, base_bps=100))), [])
        self.assertIn("borrow_rate stated 0.000000, expected 0.010000", msgs(self.market("0", "50", {"borrow_rate": "0"}, rate=dict(RATE, base_bps=100))))
        self.assertEqual(finds(self.market("0", "0", {"borrow_rate": "0", "supply_rate": "0"})), [])

    def test_aave_unbacked_lowers_supply(self) -> None:
        self.assertEqual(finds(self.market("40", "60", {"supply_rate": "0.00654545"}, unbacked="10")), [])

    def comet(self, supply: str, borrow: str, stated: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        m: Dict[str, Any] = {"id": "m", "total_supply": supply, "total_borrow": borrow}
        if stated is not None:
            m["stated"] = stated
        return {"comet": {"rates": COMET, "markets": [m]}}

    def test_comet_curve_without_warning(self) -> None:
        self.assertEqual(finds(self.comet("100", "80", {"utilization": "0.8", "borrow_rate": "0.043", "supply_rate": "0.026"})), [])

    def test_comet_reserves_shrink_warning(self) -> None:
        for borrow, b_rate, s_rate in (("90", "0.068", "0.066"), ("40", "0.029", "0.013")):
            got = finds(self.comet("100", borrow, {"borrow_rate": b_rate, "supply_rate": s_rate}))
            self.assertEqual([(f.severity, f.check) for f in got], [("warning", "rate-curve")], borrow)

    def test_comet_per_second(self) -> None:
        self.assertEqual(per_second(Decimal("0.01")), 317097919)
        doc = self.comet("100", "80", {"borrow_per_second": "1363521055", "supply_per_second": "824454591"})
        self.assertEqual(finds(doc), [])
        self.assertIn("supply_per_second stated 5, expected 824454591", msgs(self.comet("100", "80", {"supply_per_second": "5"})))

    def test_comet_stated_mismatch_and_zero_supply(self) -> None:
        self.assertIn("utilization stated 0.900000, expected 0.800000", msgs(self.comet("100", "80", {"utilization": "0.9"})))
        self.assertEqual(finds(self.comet("0", "0", {"utilization": "0", "borrow_rate": "0.015", "supply_rate": "0"})), [])

    def test_comet_large_per_second_rate_does_not_overflow_decimal(self) -> None:
        rates = dict(COMET, borrow_high="1e18")
        doc = {"comet": {"rates": rates, "markets": [{"id": "big", "total_supply": "1e-30", "total_borrow": "1e18", "stated": {"borrow_per_second": "0"}}]}}
        code, out, err = run_doc(doc)
        self.assertEqual((code, err), (1, ""))
        self.assertIn("borrow_per_second stated 0, expected ", out)


class SampleTests(unittest.TestCase):
    def test_valid_sample_is_clean(self) -> None:
        code, out, err = sample("valid.json")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("errors: 0, warnings: 3, infos: 1", out)

    def test_fail_sample_has_one_record_per_error(self) -> None:
        code, out, err = sample("fail.json")
        self.assertEqual((code, err), (1, ""))
        self.assertEqual(out.count(" error: "), 17)
        self.assertIn("errors: 17, warnings: 0, infos: 0", out)

    def test_json_output(self) -> None:
        code, out, err = run_doc(aave(reserves=[res("a", 8000, 9525, 10500)]), ["--json"])
        data = json.loads(out)
        self.assertEqual((code, data["errors"], data["findings"][0]["check"]), (1, 1, "param-guards"))

    def test_tolerance_is_an_input(self) -> None:
        doc = aave(reserves=[res("a", rate=RATE)], markets=[{"reserve": "a", "debt": "40", "available": "60", "stated": {"borrow_rate": "0.0201"}}])
        self.assertEqual(run_doc(doc)[0], 1)
        doc["tolerance"] = "0.001"
        self.assertEqual(run_doc(doc)[0], 0)

    def test_constants_are_overridable(self) -> None:
        doc = liq_doc({"max_debt": "4500"}, cover="4500", lt=7600)
        doc["constants"] = {"close_factor": "0.4"}
        self.assertIn("max_debt stated 4500.000000, expected 3600.000000", run_doc(doc)[1])


class InputTests(unittest.TestCase):
    def bad(self, doc: Any) -> str:
        with self.assertRaises(InputError) as ctx:
            load_input(doc if isinstance(doc, str) else json.dumps(doc))
        return str(ctx.exception)

    def test_invalid_json_exits_2(self) -> None:
        self.assertEqual(run(["a"], {"a": b"{"}), (2, "", "error: a: invalid JSON" + NL))
        self.assertEqual(run(["a"], {"a": b'{"tolerance":1e10000000000000000000}'}), (2, "", "error: a: invalid JSON" + NL))
        self.assertEqual(run(["a"], {"a": b'{"tolerance":1e-10000000000000000000}'}), (2, "", "error: a: invalid JSON" + NL))

    def test_negative_debt_exits_2(self) -> None:
        p = {"id": "p", "collateral": [], "debt": [{"reserve": "a", "value": "-1"}]}
        code, out, err = run_doc(aave(reserves=[res("a")], positions=[p]))
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "error: t.json: aave.positions[0].debt[0].value: must not be negative" + NL)

    def test_bps_above_limit_exits_2(self) -> None:
        code, out, err = run_doc(aave(reserves=[res("a", 7000, 70000, 10500)]))
        self.assertEqual((code, out, err), (2, "", "error: t.json: aave.reserves[0].lt_bps: above 65535" + NL))

    def test_missing_and_unknown_keys(self) -> None:
        self.assertEqual(self.bad(aave(reserves=[{"id": "a"}])), "aave.reserves[0]: missing key ltv_bps")
        self.assertEqual(self.bad({"zzz": 1}), "file: unknown key zzz")
        self.assertEqual(self.bad([1]), "file: must be an object")

    def test_bad_values(self) -> None:
        self.assertIn("must be a number", self.bad({"tolerance": True}))
        self.assertIn("must be a number", self.bad({"tolerance": "1_0"}))
        self.assertIn("must be a number", self.bad('{"tolerance": NaN}'))
        self.assertIn("above 10^18", self.bad({"tolerance": "1e19"}))
        self.assertIn("more than 30 decimal places", self.bad({"tolerance": "0." + "0" * 30 + "1"}))
        self.assertIn("must be a whole number", self.bad(aave(reserves=[res("a", 7000, 8000.5, 10500)])))
        self.assertIn("close_factor: above 1", self.bad({"constants": {"close_factor": "2"}}))
        self.assertIn("duplicate id", self.bad(aave(reserves=[res("a"), res("a")])))
        self.assertIn("must be a short ASCII name", self.bad(aave(reserves=[res("")])))

    def test_bad_references(self) -> None:
        p = {"id": "p", "collateral": [{"reserve": "zz", "value": "1"}], "debt": []}
        self.assertIn("unknown reserve", self.bad(aave(reserves=[res("a")], positions=[p])))
        self.assertIn("unknown emode", self.bad(aave(reserves=[res("a")], positions=[dict(p, collateral=[], emode="q")])))
        self.assertIn("has no rate", self.bad(aave(reserves=[res("a")], markets=[{"reserve": "a", "debt": "1", "available": "1"}])))
        self.assertIn("markets need rates", self.bad({"comet": {"markets": [{"id": "m", "total_supply": "1", "total_borrow": "1"}]}}))
        self.assertIn("needs bonus_bps above 0", self.bad(self.zero_bonus()))

    def zero_bonus(self) -> Dict[str, Any]:
        doc = liq_doc({}, lt=7000)
        doc["aave"]["reserves"][0]["bonus_bps"] = 0
        return doc

    def test_file_errors(self) -> None:
        self.assertEqual(run(["a"], {"a": bytes([255, 254])}), (2, "", "error: a: not valid UTF-8" + NL))
        self.assertEqual(run(["a"], {"a": b"x" * 1000001}), (2, "", "error: a: larger than 1000000 bytes" + NL))
        self.assertEqual(run(["b"], {"a": b"{}"}), (2, "", "error: b: cannot read file" + NL))
        self.assertEqual(run(["a"], {"a": b"{}"}), (0, "files: 1, errors: 0, warnings: 0, infos: 0" + NL, ""))

    def test_usage_errors(self) -> None:
        for argv in ([], ["--bogus"], [""], ["--json"], ["--json", "--json", "a"]):
            self.assertEqual(run(argv, {"a": b"{}"}), (2, "", "error: expected [--json] FILE..." + NL))
