"""신규 고객 30일 재구매 대시보드(outputs/dashboard.html)를 만든다.

input/data/가 새 달 데이터로 바뀌면 이 스크립트를 다시 돌리면 된다.
계산 정의는 cohort_repurchase.py(= input/context.md 공식 정의)를 그대로 쓴다.
화면 틀은 analysis/dashboard_template.html, 숫자는 여기서 집계해 JSON으로 끼워 넣는다.

실행: C:\\Users\\Admin\\anaconda3\\python.exe analysis/build_dashboard.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cohort_repurchase import DATA_END, WINDOW, build_cohort, load_valid_orders  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "analysis" / "dashboard_template.html"
OUT = ROOT / "outputs" / "dashboard.html"

# 색은 고객 유형(엔터티)을 따라간다. 순서를 바꾸면 색도 바뀌므로 새 유형은 끝에 붙인다.
SEGMENT_ORDER = ["organic", "search_ad", "referral", "social_ad", "social_ad + FALL_FIRST"]


def main():
    v = load_valid_orders()
    c = build_cohort(v)

    segments = SEGMENT_ORDER + sorted(set(c["segment"]) - set(SEGMENT_ORDER))
    cells = (c.groupby(["cohort", "segment"])
             .agg(n=("repurchase_30d", "size"), k=("repurchase_30d", "sum"),
                  observed=("observed_30d", "sum"), amount=("first_amount", "sum"))
             .reset_index())
    cohorts = (c.groupby("cohort")
               .agg(n=("observed_30d", "size"), observed=("observed_30d", "sum"))
               .reset_index())
    cohorts["complete"] = cohorts["n"] == cohorts["observed"]

    payload = {
        "asof": v["order_ts"].max().strftime("%Y-%m-%d"),
        "data_start": v["order_ts"].min().strftime("%Y-%m-%d"),
        "observe_until": (DATA_END - WINDOW).strftime("%Y-%m-%d %H:%M"),
        "exclusion": v.attrs["exclusion"],
        "n_members": int(len(c)),
        "segments": segments,
        "cohorts": [
            {"cohort": r.cohort, "n": int(r.n), "observed": int(r.observed), "complete": bool(r.complete)}
            for r in cohorts.itertuples()
        ],
        "cells": [
            {"cohort": r.cohort, "segment": r.segment, "n": int(r.n), "k": int(r.k),
             "observed": int(r.observed), "amount": int(r.amount)}
            for r in cells.itertuples()
        ],
    }
    data_js = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", data_js)
    OUT.write_text(html, encoding="utf-8")
    print(f"\n대시보드 저장: {OUT.relative_to(ROOT)} (데이터 기준일 {payload['asof']})")


if __name__ == "__main__":
    main()
