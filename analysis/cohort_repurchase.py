"""신규 고객 코호트별 30일 재구매율과 9월 코호트 분해.

정의는 input/context.md(재무팀·CRM팀 합의)를 따른다.
- 고객: member_id (customer_id는 주문마다 새로 붙으므로 customers.csv로 member_id에 연결)
- 유효 주문: ① status=canceled ② C로 시작하는 취소 전표 ③ 취소 전표가 상쇄한 원 주문 — 모두 제외
- 코호트: 첫 유효 주문 시각의 달
- 30일 재구매: 첫 주문 시각 < t <= 첫 주문 시각 + 30일 에 유효 주문 1건 이상
- 비교 대상: 데이터 마지막 날까지 30일 관찰이 끝난 코호트만

실행: C:\\Users\\Admin\\anaconda3\\python.exe analysis/cohort_repurchase.py
"""
import sys
from math import sqrt
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
pd.set_option("display.width", 200)

DATA = Path(__file__).resolve().parents[1] / "input" / "data"
WINDOW = pd.Timedelta(days=30)
DATA_END = pd.Timestamp("2026-11-01")  # 데이터 마지막 날(2026-10-31)이 끝나는 시각


def load_valid_orders():
    orders = pd.read_csv(DATA / "orders.csv", dtype=str, keep_default_na=False)
    customers = pd.read_csv(DATA / "customers.csv", dtype=str)
    items = pd.read_csv(DATA / "order_items.csv", dtype={"order_id": str})

    # 제외 기준은 데이터 전체에 먼저 적용한다(취소 전표와 원 주문의 달이 다를 수 있음).
    is_canceled = orders["status"] == "canceled"
    is_slip = orders["order_id"].str.startswith("C")
    slip_refs = set(orders.loc[is_slip, "ref_order_id"]) - {""}
    is_offset = orders["order_id"].isin(slip_refs)
    excluded = is_canceled | is_slip | is_offset
    print(f"전체 주문 {len(orders):,}건 → 제외 {excluded.sum():,}건 "
          f"(① canceled {is_canceled.sum()}, ② C 전표 {(is_slip & ~is_canceled).sum()}, "
          f"③ 상쇄 원주문 {(is_offset & ~is_canceled & ~is_slip).sum()}; "
          f"①·② 겹침 {(is_canceled & is_slip).sum()}건은 ①에 셈) "
          f"→ 유효 주문 {(~excluded).sum():,}건")

    v = orders[~excluded].copy()
    v["order_ts"] = pd.to_datetime(v["order_ts"], format="mixed")
    v["campaign_code"] = v["campaign_code"].replace("", pd.NA)
    v = v.merge(customers, on="customer_id", how="left", validate="one_to_one")
    assert v["member_id"].notna().all()

    items["amount"] = items["qty"] * items["unit_price"]
    amt = items.groupby("order_id")["amount"].sum()
    v["amount"] = v["order_id"].map(amt)
    v.attrs["exclusion"] = {
        "total": int(len(orders)),
        "canceled": int(is_canceled.sum()),
        "slip_only": int((is_slip & ~is_canceled).sum()),
        "offset_only": int((is_offset & ~is_canceled & ~is_slip).sum()),
        "canceled_and_slip": int((is_canceled & is_slip).sum()),
        "valid": int((~excluded).sum()),
    }
    return v


def build_cohort(v):
    members = pd.read_csv(DATA / "members.csv", dtype=str)
    v = v.sort_values(["member_id", "order_ts"])
    first = v.groupby("member_id").head(1).set_index("member_id")
    c = pd.DataFrame({
        "first_ts": first["order_ts"],
        "first_campaign": first["campaign_code"].fillna("(없음)"),
        "first_amount": first["amount"],
    })
    c["cohort"] = c["first_ts"].dt.to_period("M").astype(str)

    v = v.join(c["first_ts"], on="member_id")
    in_window = (v["order_ts"] > v["first_ts"]) & (v["order_ts"] <= v["first_ts"] + WINDOW)
    c["repurchase_30d"] = c.index.isin(v.loc[in_window, "member_id"])
    c["observed_30d"] = c["first_ts"] + WINDOW <= DATA_END

    c = c.join(members.set_index("member_id")[["signup_channel", "region"]])
    c["segment"] = c["signup_channel"] + c["first_campaign"].map(
        lambda x: " + FALL_FIRST" if x == "FALL_FIRST" else "")
    return c


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return centre - half, centre + half


def rate_table(df, by):
    g = df.groupby(by, observed=True)["repurchase_30d"].agg(n="size", k="sum")
    g["rate"] = g["k"] / g["n"]
    ci = [wilson(k, n) for k, n in zip(g["k"], g["n"])]
    g["95% CI"] = [f"{lo:.1%}–{hi:.1%}" for lo, hi in ci]
    g["rate"] = g["rate"].map("{:.1%}".format)
    return g.rename(columns={"n": "고객수", "k": "재구매", "rate": "재구매율"})


def two_prop_z(k1, n1, k2, n2):
    p = (k1 + k2) / (n1 + n2)
    se = sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    return (k1 / n1 - k2 / n2) / se


def main():
    v = load_valid_orders()
    c = build_cohort(v)

    print(f"\n신규 고객 {len(c):,}명 (첫 유효 주문 기준). "
          f"30일 관찰 완료 조건: 첫 주문 시각 + 30일 ≤ {DATA_END:%Y-%m-%d %H:%M}")
    obs = c.groupby("cohort")["observed_30d"].agg(["size", "sum", "all"])
    print(obs.rename(columns={"size": "고객수", "sum": "관찰완료", "all": "코호트 전체 완료"}).to_string())
    comparable = obs.index[obs["all"]]
    cc = c[c["cohort"].isin(comparable)]

    print("\n" + "=" * 70)
    print("[1] 코호트별 30일 재구매율 (관찰 완료 코호트만)")
    print("=" * 70)
    print(rate_table(cc, "cohort").to_string())
    a, s = cc[cc.cohort == "2026-08"], cc[cc.cohort == "2026-09"]
    z = two_prop_z(s.repurchase_30d.sum(), len(s), a.repurchase_30d.sum(), len(a))
    print(f"\n9월 vs 8월: {s.repurchase_30d.mean():.1%} vs {a.repurchase_30d.mean():.1%}, "
          f"차이 {s.repurchase_30d.mean() - a.repurchase_30d.mean():+.1%}p, z = {z:.2f}")

    print("\n" + "=" * 70)
    print("[2] 9월 코호트 분해 — 구성(누가 들어왔나) vs 행동(같은 집단의 재구매가 변했나)")
    print("=" * 70)
    print("\n(a) 코호트 구성: 가입 채널 × 첫 주문 쿠폰 (고객수, 비중)")
    mix = pd.crosstab(cc["segment"], cc["cohort"])
    print(pd.concat([mix, (mix / mix.sum()).map("{:.0%}".format).add_suffix(" 비중")], axis=1).to_string())

    print("\n(b) 8월·9월 세그먼트별 30일 재구매율")
    t = rate_table(cc[cc.cohort.isin(["2026-08", "2026-09"])], ["segment", "cohort"])
    print(t.to_string())

    print("\n(c) 9월 코호트: FALL_FIRST 사용 여부")
    print(rate_table(s, "first_campaign").to_string())

    print("\n(d) FALL_FIRST 고객을 뺀 비교 (8월 전체 vs 9월 쿠폰 미사용)")
    s_nc = s[s.first_campaign != "FALL_FIRST"]
    z2 = two_prop_z(s_nc.repurchase_30d.sum(), len(s_nc), a.repurchase_30d.sum(), len(a))
    print(f"8월 {a.repurchase_30d.mean():.1%} (n={len(a)}) vs 9월 쿠폰 미사용 "
          f"{s_nc.repurchase_30d.mean():.1%} (n={len(s_nc)}), z = {z2:.2f}")

    print("\n(e) 표준화: 9월 세그먼트별 재구매율에 8월 구성비를 적용하면?")
    seg_rate_sep = s.groupby("segment")["repurchase_30d"].mean()
    w_aug = a["segment"].value_counts(normalize=True)
    common = w_aug.index.intersection(seg_rate_sep.index)
    std = (seg_rate_sep[common] * w_aug[common]).sum() / w_aug[common].sum()
    print(f"9월 실제 {s.repurchase_30d.mean():.1%} / 8월 구성으로 보정한 9월 {std:.1%} / 8월 실제 {a.repurchase_30d.mean():.1%}")
    gap = a.repurchase_30d.mean() - s.repurchase_30d.mean()
    mix_part = std - s.repurchase_30d.mean()
    print(f"→ 8월 대비 하락 {gap:.1%}p 중 구성 효과 {mix_part:.1%}p, 세그먼트 내부 변화 {gap - mix_part:.1%}p")

    print("\n(f) 참고: 첫 주문 금액(유효 주문 qty×unit_price, 쿠폰 할인 후)")
    print(cc[cc.cohort.isin(["2026-08", "2026-09"])]
          .groupby(["segment", "cohort"])["first_amount"].median().unstack().round(0).to_string())


if __name__ == "__main__":
    main()
