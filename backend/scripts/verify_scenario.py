#!/usr/bin/env python3
"""外站核验包任务场景的端到端核验脚本（通过 HTTP 走完整叙事）。

用法（在 backend/ 目录下）：
    .venv/bin/python scripts/verify_scenario.py

脚本会重置内存数据，然后按任务描述的顺序调用 API：
导出甲10亩/乙20亩 → 签甲 + 断线重试 → 乙边界更正 → 另一站提交乙旧范围半测签回
→ 更正范围冒充原包被拒 → 非指定人员被拒 → 甲10亩先行实质验收并回填栖息地记录
→ 乙待补测验收被驳回 → 整包结论（部分）→ 雨停原包接续乙完整签认（重试幂等）
→ 乙旧签回重复导入只记一次 → 整包齐备结论 → 乙按旧范围20亩验收。
任何一步断言失败都会以非零退出码结束。
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

# 允许从任意目录运行：把 backend/ 根目录放进 sys.path
BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import SEED_ROWS  # noqa: E402
from app.services.verification_service import verification_service  # noqa: E402
from app.store import store  # noqa: E402


def reset_world() -> None:
    verification_service.reset()
    store._tables = {name: [copy.deepcopy(row) for row in rows] for name, rows in SEED_ROWS.items()}


def main() -> int:
    reset_world()
    client = TestClient(app)
    failures: list[str] = []

    def check(title: str, condition: bool, detail: str = "") -> None:
        mark = "PASS" if condition else "FAIL"
        print(f"[{mark}] {title}" + (f" — {detail}" if detail else ""))
        if not condition:
            failures.append(title)

    # 1. 导出核验包：甲10亩、乙20亩，边界快照冻结
    resp = client.post("/api/verification/packages/export", json={"habitat_id": 4})
    check("导出核验包 HTTP 200", resp.status_code == 200, str(resp.status_code))
    pkg = resp.json()["package"]
    pid = pkg["package_id"]
    plots = {p["plot_code"]: p for p in pkg["plots"]}
    check(
        "导出甲10亩(BV-JIA-V1)、乙20亩(BV-YI-V1)",
        plots["JIA"]["scope_area_mu"] == 10 and plots["YI"]["scope_area_mu"] == 20
        and plots["JIA"]["snapshot"]["boundary_version_id"] == "BV-JIA-V1"
        and plots["YI"]["snapshot"]["boundary_version_id"] == "BV-YI-V1",
        pkg["package_code"],
    )

    # 2. 签甲；断线后用同一 submission_id 重试
    sign_a = {
        "signer_id": "EXT-YD-01", "plot_code": "JIA", "measured_area_mu": 10,
        "completion": "complete", "submission_id": "jia-sign-001",
    }
    r1 = client.post(f"/api/verification/packages/{pid}/signbacks", json=sign_a)
    r1b = client.post(f"/api/verification/packages/{pid}/signbacks", json=sign_a)
    check("甲首次签认成功", r1.status_code == 200 and r1.json()["duplicate"] is False)
    check(
        "断线重试同一签认只记一次",
        r1b.status_code == 200 and r1b.json()["duplicate"] is True
        and r1b.json()["receipt"]["receipt_id"] == r1.json()["receipt"]["receipt_id"],
        f"回执 {r1.json()['receipt']['receipt_id']}",
    )

    # 3. 乙点边界更正（V2，18.6亩）
    corr = client.post(
        "/api/verification/plots/YI/boundary-corrections",
        json={"area_mu": 18.6, "note": "乙点边界勘界更正"},
    )
    check("乙边界更正登记 BV-YI-V2", corr.status_code == 200
          and corr.json()["boundary_version"]["boundary_version_id"] == "BV-YI-V2")

    # 4. 另一站（清水河外站林雨）提交乙的旧范围签回：遇雨半测，实测10亩
    r_yb = client.post(
        f"/api/verification/packages/{pid}/signbacks",
        json={
            "signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 10,
            "completion": "partial", "submission_id": "yi-old-partial-001",
            "note": "按出件 BV-YI-V1 旧边界踏勘，遇雨仅走完一半，实测约10亩，待雨停补测",
            "signed_at": "2026-12-01T11:20:00",
        },
    )
    check(
        "另一站提交乙旧范围半测签回",
        r_yb.status_code == 200
        and r_yb.json()["receipt"]["boundary_version_id"] == "BV-YI-V1"
        and r_yb.json()["receipt"]["completion"] == "partial",
        r_yb.json()["receipt"]["receipt_id"],
    )

    # 5. 用更正后 V2 范围签回 → 409
    r_fake = client.post(
        f"/api/verification/packages/{pid}/signbacks",
        json={"signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 18.6,
              "completion": "complete", "boundary_version_id": "BV-YI-V2"},
    )
    check("更正范围冒充原包范围被拒(409)", r_fake.status_code == 409
          and "不能冒充原包范围" in r_fake.json()["message"])

    # 6. 非指定外站人员 → 403
    r_auth = client.post(
        f"/api/verification/packages/{pid}/signbacks",
        json={"signer_id": "EXT-TMP-99", "plot_code": "JIA", "measured_area_mu": 10,
              "completion": "complete"},
    )
    check("非本单位指定人员提交被拒(403)", r_auth.status_code == 403
          and "指定" in r_auth.json()["message"])

    # 7. 恢复组对无范围争议的甲10亩办理实质验收（乙仍待补测、整包未齐备）
    r_acc_a = client.post("/api/verification/acceptances", json={"restoration_id": 4})
    acc_a = r_acc_a.json().get("acceptance", {})
    check(
        "甲10亩先行实质验收通过（不等整包齐备）",
        r_acc_a.status_code == 200 and acc_a.get("result") == "通过"
        and acc_a.get("accepted_area_mu") == 10
        and acc_a.get("first_acceptance_before_package_complete") is True,
        acc_a.get("acceptance_id", ""),
    )
    habitat = client.get("/api/habitat/4").json()
    logs = habitat.get("接续办理记录", [])
    check(
        "验收结果回填栖息地评估接续办理记录",
        any(log.get("环节") == "恢复验收回填" and log.get("plot_code") == "JIA"
            and log.get("accepted_area_mu") == 10 for log in logs),
        f"接续记录 {len(logs)} 条",
    )
    check("甲恢复记录状态=已验收", client.get("/api/restoration/4").json()["status"] == "已验收")

    # 8. 乙仍待补测 → 验收驳回
    r_acc_b = client.post("/api/verification/acceptances", json={"restoration_id": 5})
    check("乙待补测时验收被驳回(409)", r_acc_b.status_code == 409
          and "未签认面积不得作为已验收" in r_acc_b.json()["message"])
    check("乙恢复记录未被置为已验收",
          client.get("/api/restoration/5").json()["status"] != "已验收")

    # 9. 外站对整包出具结论（部分回传，覆盖两地块）
    r_con1 = client.post(
        f"/api/verification/packages/{pid}/conclusion",
        json={"signer_id": "EXT-DD-03", "note": "两站分头回传，乙待雨停补测"},
    )
    con1 = r_con1.json().get("conclusion", {})
    check("整包结论=部分回传且覆盖甲+乙",
          r_con1.status_code == 200 and con1.get("verdict_code") == "partial"
          and set(con1.get("covers_plot_codes", [])) == {"JIA", "YI"})

    # 10. 雨停后在原包内接续乙，按 V1 完整签认；重试幂等
    cont_payload = {"signer_id": "EXT-QS-02", "measured_area_mu": 20,
                    "completion": "complete", "submission_id": "yi-continue-001"}
    r_cont = client.post(f"/api/verification/packages/{pid}/plots/YI/continue", json=cont_payload)
    r_cont_retry = client.post(f"/api/verification/packages/{pid}/plots/YI/continue", json=cont_payload)
    check(
        "雨停在原包接续乙并完整签认（锚定旧边界V1）",
        r_cont.status_code == 200 and r_cont.json()["receipt"]["kind"] == "continuation"
        and r_cont.json()["receipt"]["boundary_version_id"] == "BV-YI-V1"
        and r_cont.json()["reconciliation"]["all_plots_complete"] is True,
    )
    check("接续重试同键幂等", r_cont_retry.status_code == 200
          and r_cont_retry.json()["duplicate"] is True)
    check("接续未新建核验包", len(client.get("/api/verification/packages").json()["packages"]) == 1)

    # 11. 乙旧签回同内容再次导入 → 只记一次
    r_reimport = client.post(
        f"/api/verification/packages/{pid}/signbacks",
        json={
            "signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 10,
            "completion": "partial",
            "note": "按出件 BV-YI-V1 旧边界踏勘，遇雨仅走完一半，实测约10亩，待雨停补测",
            "signed_at": "2026-12-01T11:20:00",
        },
    )
    check("乙旧签回重复导入只记一次", r_reimport.status_code == 200
          and r_reimport.json()["duplicate"] is True)

    # 12. 整包齐备后再次出具结论
    r_con2 = client.post(f"/api/verification/packages/{pid}/conclusion",
                          json={"signer_id": "EXT-DD-03"})
    check("回包齐备后整包结论=complete",
          r_con2.status_code == 200 and r_con2.json()["conclusion"]["verdict_code"] == "complete")

    # 13. 乙按出件旧范围 20 亩验收（更正 V2 不溯及）
    r_acc_b2 = client.post("/api/verification/acceptances", json={"restoration_id": 5})
    acc_b = r_acc_b2.json().get("acceptance", {})
    check(
        "乙按旧范围20亩验收且保留更正范围警示",
        r_acc_b2.status_code == 200 and acc_b.get("result") == "通过"
        and acc_b.get("accepted_area_mu") == 20
        and acc_b.get("pinned_boundary_version") == "BV-YI-V1"
        and "BV-YI-V2" in (acc_b.get("boundary_scope_note") or ""),
        acc_b.get("acceptance_id", ""),
    )

    # 14. 包内每笔有效测量都回到出件边界；可验面积合计 30 亩
    detail = client.get(f"/api/verification/packages/{pid}").json()
    all_traced = all(
        receipt["boundary_version_id"] == plot["snapshot"]["boundary_version_id"]
        for plot in detail["package"]["plots"] for receipt in plot["receipts"]
    )
    check("包内每笔测量均可回到出件边界", all_traced)
    check("实际签认可验面积合计=30亩",
          detail["reconciliation"]["totals"]["signed_verifiable_area_mu"] == 30)

    print("\n" + ("=" * 60))
    if failures:
        print(f"场景核验失败 {len(failures)} 项：{failures}")
        return 1
    print("外站核验包任务场景全部断言通过（22 项检查）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
