"""外站核验包（栖息地评估 → 外站签回 → 恢复验收回填）场景与规则测试。

覆盖任务叙事中的完整脚本：
导出甲10亩/乙20亩 → 签甲后断线重试（幂等）→ 乙边界更正 →
另一站提交乙旧范围（遇雨半测）→ 更正范围冒充原包被拒 → 非指定人员被拒 →
甲10亩无争议先行实质验收并回填栖息地接续记录 → 乙待补测验收被驳回 →
整包结论覆盖两地块 → 雨停在原包接续乙并完整签认 → 旧签回重复导入只记一次 →
整包齐备结论 → 乙按旧范围20亩验收（更正边界不溯及）。
"""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from app.seed import SEED_ROWS
from app.services.verification_service import VerificationError, verification_service
from app.store import store


@pytest.fixture(autouse=True)
def clean_domain():
    """每个用例前后把核验领域状态与主种子仓库恢复到初始态。"""
    verification_service.reset()
    store._tables = {name: [copy.deepcopy(row) for row in rows] for name, rows in SEED_ROWS.items()}
    yield
    verification_service.reset()
    store._tables = {name: [copy.deepcopy(row) for row in rows] for name, rows in SEED_ROWS.items()}


def _export_package(client: TestClient, habitat_id: int = 4) -> dict:
    resp = client.post("/api/verification/packages/export", json={"habitat_id": habitat_id})
    assert resp.status_code == 200, resp.text
    return resp.json()["package"]


class TestExportAndBoundarySnapshot:
    def test_export_pins_jia10_yi20_at_issuance_boundary(self, client: TestClient):
        body = client.post("/api/verification/packages/export", json={"habitat_id": 4}).json()
        assert body["ok"] is True
        pkg = body["package"]
        assert pkg["package_code"].startswith("EVP-")
        plots = {p["plot_code"]: p for p in pkg["plots"]}
        assert set(plots) == {"JIA", "YI"}
        assert plots["JIA"]["scope_area_mu"] == 10
        assert plots["YI"]["scope_area_mu"] == 20
        assert plots["JIA"]["snapshot"]["boundary_version_id"] == "BV-JIA-V1"
        assert plots["YI"]["snapshot"]["boundary_version_id"] == "BV-YI-V1"
        assert plots["JIA"]["snapshot"]["boundary_sha256"].startswith("sha256:")
        assert plots["YI"]["snapshot"]["boundary_sha256"].startswith("sha256:")
        assert body["reconciliation"]["totals"]["scope_area_mu"] == 30

    def test_package_file_download_matches_snapshot(self, client: TestClient):
        pkg = _export_package(client)
        resp = client.get(f"/api/verification/packages/{pkg['package_id']}/file")
        assert resp.status_code == 200
        assert "attachment" in resp.headers["content-disposition"]
        assert "外站核验包" in unquote(resp.headers["content-disposition"])
        manifest = resp.json()
        assert manifest["manifest_kind"] == "habitat-external-verification-package"
        assert len(manifest["plots"]) == 2
        assert manifest["plots"][1]["boundary_version_id"] == "BV-YI-V1"
        # 清单自带整体哈希，且与包内 manifest 一致
        detail = client.get(f"/api/verification/packages/{pkg['package_id']}").json()
        assert manifest["package_manifest_sha256"] == detail["package"]["manifest_sha256"]

    def test_one_step_get_export_creates_and_downloads(self, client: TestClient):
        resp = client.get("/api/verification/habitat/4/export-package")
        assert resp.status_code == 200
        assert resp.json()["plots"][0]["area_mu"] == 10
        listed = client.get("/api/verification/packages").json()["packages"]
        assert len(listed) == 1

    def test_alias_prefixes_are_mounted(self, client: TestClient):
        _export_package(client)
        for prefix in ("/api/verification", "/api/external-verification", "/api/external_verification"):
            resp = client.get(f"{prefix}/packages")
            assert resp.status_code == 200, prefix
            assert len(resp.json()["packages"]) == 1


class TestSignbackIdempotencyAndAuth:
    def test_retry_same_submission_id_counts_once(self, client: TestClient):
        pkg = _export_package(client)
        url = f"/api/verification/packages/{pkg['package_id']}/signbacks"
        payload = {
            "signer_id": "EXT-YD-01", "plot_code": "JIA", "measured_area_mu": 10,
            "completion": "complete", "submission_id": "jia-retry-key",
        }
        first = client.post(url, json=payload)
        assert first.status_code == 200 and first.json()["duplicate"] is False
        retry = client.post(url, json=payload)
        assert retry.status_code == 200
        assert retry.json()["duplicate"] is True
        assert retry.json()["receipt"]["receipt_id"] == first.json()["receipt"]["receipt_id"]
        detail = client.get(f"/api/verification/packages/{pkg['package_id']}").json()
        jia = next(p for p in detail["reconciliation"]["plots"] if p["plot_code"] == "JIA")
        assert jia["receipt_count"] == 1
        assert detail["package"]["receipts"].__len__() == 1

    def test_same_signoff_file_reimport_without_key_dedupes_by_fingerprint(self, client: TestClient):
        pkg = _export_package(client)
        url = f"/api/verification/packages/{pkg['package_id']}/signbacks"
        payload = {
            "signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 10,
            "completion": "partial",
            "note": "遇雨只走一半，实测约10亩",
        }
        assert client.post(url, json=payload).json()["duplicate"] is False
        again = client.post(url, json=payload).json()
        assert again["duplicate"] is True
        detail = client.get(f"/api/verification/packages/{pkg['package_id']}").json()
        yi = next(p for p in detail["reconciliation"]["plots"] if p["plot_code"] == "YI")
        assert yi["receipt_count"] == 1

    def test_non_designated_signer_forbidden(self, client: TestClient):
        pkg = _export_package(client)
        resp = client.post(
            f"/api/verification/packages/{pkg['package_id']}/signbacks",
            json={"signer_id": "EXT-TMP-99", "plot_code": "JIA", "measured_area_mu": 10,
                  "completion": "complete"},
        )
        assert resp.status_code == 403
        assert "指定" in resp.json()["message"]

    def test_unknown_signer_forbidden(self, client: TestClient):
        pkg = _export_package(client)
        resp = client.post(
            f"/api/verification/packages/{pkg['package_id']}/signbacks",
            json={"signer_id": "NOPE", "plot_code": "JIA", "measured_area_mu": 10,
                  "completion": "complete"},
        )
        assert resp.status_code == 403


class TestBoundaryVersionImmutability:
    def test_correction_creates_new_version_but_package_keeps_old_scope(self, client: TestClient):
        pkg = _export_package(client)
        corr = client.post(
            "/api/verification/plots/YI/boundary-corrections",
            json={"area_mu": 18.6, "note": "乙点边界更正"},
        )
        assert corr.status_code == 200
        assert corr.json()["boundary_version"]["boundary_version_id"] == "BV-YI-V2"

        detail = client.get(f"/api/verification/packages/{pkg['package_id']}").json()
        yi = next(p for p in detail["reconciliation"]["plots"] if p["plot_code"] == "YI")
        assert yi["pinned_boundary_version"] == "BV-YI-V1"
        assert yi["scope_area_mu"] == 20
        assert yi["current_boundary_version"] == "BV-YI-V2"
        assert yi["current_area_mu"] == 18.6
        assert yi["boundary_changed_after_export"] is True
        # 包快照本身不变
        assert detail["package"]["plots"][1]["snapshot"]["boundary_version_id"] == "BV-YI-V1"

    def test_signback_against_corrected_scope_is_rejected_and_not_counted(self, client: TestClient):
        pkg = _export_package(client)
        client.post("/api/verification/plots/YI/boundary-corrections", json={"area_mu": 18.6})
        resp = client.post(
            f"/api/verification/packages/{pkg['package_id']}/signbacks",
            json={"signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 18.6,
                  "completion": "complete", "boundary_version_id": "BV-YI-V2"},
        )
        assert resp.status_code == 409
        body = resp.json()
        assert "不能冒充原包范围" in body["message"]
        detail = client.get(f"/api/verification/packages/{pkg['package_id']}").json()
        yi = next(p for p in detail["reconciliation"]["plots"] if p["plot_code"] == "YI")
        assert yi["receipt_count"] == 0
        assert yi["rejected_attempt_count"] == 1
        assert yi["rejected_attempts"][0]["attempted_boundary_version"] == "BV-YI-V2"

    def test_old_scope_signback_anchors_pinned_version(self, client: TestClient):
        pkg = _export_package(client)
        client.post("/api/verification/plots/YI/boundary-corrections", json={"area_mu": 18.6})
        resp = client.post(
            f"/api/verification/packages/{pkg['package_id']}/signbacks",
            json={"signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 10,
                  "completion": "partial",
                  "note": "按出件旧边界踏勘，遇雨一半"},
        )
        assert resp.status_code == 200
        receipt = resp.json()["receipt"]
        assert receipt["boundary_version_id"] == "BV-YI-V1"
        assert receipt["boundary_sha256"] == pkg["plots"][1]["snapshot"]["boundary_sha256"]


class TestConcurrentSubmissions:
    def test_a_retry_and_b_sign_arrive_together(self):
        """乙签回与甲的确认重试同时提交：锁内串行、幂等互不污染。"""
        pkg = verification_service.export_package(habitat_id=4)
        pid = pkg["package_id"]
        r_a1, dup_a1 = verification_service.submit_signback(
            pid, signer_id="EXT-YD-01", plot_code="JIA", measured_area_mu=10,
            completion="complete", submission_id="jia-concurrent-key",
        )
        assert dup_a1 is False

        def retry_a():
            return verification_service.submit_signback(
                pid, signer_id="EXT-YD-01", plot_code="JIA", measured_area_mu=10,
                completion="complete", submission_id="jia-concurrent-key",
            )

        def sign_b():
            return verification_service.submit_signback(
                pid, signer_id="EXT-QS-02", plot_code="YI", measured_area_mu=10,
                completion="partial", submission_id="yi-concurrent-key",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(retry_a)
            fut_b = pool.submit(sign_b)
            (ra, dup_a2), (rb, dup_b) = fut_a.result(), fut_b.result()

        assert dup_a2 is True and ra["receipt_id"] == r_a1["receipt_id"]
        assert dup_b is False and rb["boundary_version_id"] == "BV-YI-V1"
        detail = verification_service.get_package(pid)
        assert len(detail["receipts"]) == 2
        jia = next(p for p in detail["plots"] if p["plot_code"] == "JIA")
        yi = next(p for p in detail["plots"] if p["plot_code"] == "YI")
        assert len(jia["receipts"]) == 1 and len(yi["receipts"]) == 1
        assert yi["sign_state"] == "待补测（部分签认）"


class TestRestorationAcceptance:
    def _setup_a_signed_b_partial(self, client: TestClient) -> int:
        pkg = _export_package(client)
        pid = pkg["package_id"]
        assert client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-YD-01", "plot_code": "JIA", "measured_area_mu": 10,
                  "completion": "complete", "submission_id": "jia-ok"},
        ).status_code == 200
        assert client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 10,
                  "completion": "partial", "submission_id": "yi-half"},
        ).status_code == 200
        return pid

    def test_jia_10mu_accepted_first_while_yi_pending(self, client: TestClient):
        self._setup_a_signed_b_partial(client)
        resp = client.post("/api/verification/acceptances", json={"restoration_id": 4})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        acc = body["acceptance"]
        assert acc["result"] == "通过"
        assert acc["accepted_area_mu"] == 10
        assert acc["signed_verifiable_area_mu"] == 10
        assert acc["first_acceptance_before_package_complete"] is True
        assert acc["package_return_complete"] is False
        assert acc["other_pending_plots"] == ["乙点"]
        assert body["habitat_continuation_record"]["环节"] == "恢复验收回填"
        assert body["habitat_continuation_record"]["accepted_area_mu"] == 10

        # 恢复记录状态被回填为已验收
        resto = client.get("/api/restoration/4").json()
        assert resto["status"] == "已验收"
        assert resto["核验验收面积"] == "10亩"
        assert resto["外站核验包编号"].startswith("EVP-")

        # 栖息地评估的接续办理记录可查
        habitat = client.get("/api/habitat/4").json()
        stages = [log["环节"] for log in habitat["接续办理记录"]]
        assert "外站核验包出件" in stages
        assert "恢复验收回填" in stages
        backfill = [log for log in habitat["接续办理记录"] if log["环节"] == "恢复验收回填"][-1]
        assert backfill["plot_code"] == "JIA"
        assert backfill["result"] == "通过"

        # 整包仍未齐备
        pkgs = client.get("/api/verification/packages").json()["packages"]
        assert pkgs[0]["plots_complete"] == 1 and pkgs[0]["plots_pending"] == 1

    def test_acceptance_is_idempotent(self, client: TestClient):
        self._setup_a_signed_b_partial(client)
        first = client.post("/api/verification/acceptances", json={"restoration_id": 4}).json()
        second = client.post("/api/verification/acceptances", json={"restoration_id": 4}).json()
        assert second["duplicate"] is True
        assert second["acceptance"]["acceptance_id"] == first["acceptance"]["acceptance_id"]

    def test_yi_partial_cannot_be_accepted(self, client: TestClient):
        self._setup_a_signed_b_partial(client)
        resp = client.post("/api/verification/acceptances", json={"restoration_id": 5})
        assert resp.status_code == 409
        assert "未签认面积不得作为已验收" in resp.json()["message"]
        resto = client.get("/api/restoration/5").json()
        assert resto["status"] != "已验收"
        records = client.get("/api/verification/habitat/4/continuation-records").json()["records"]
        assert any(r["环节"] == "恢复验收回填（不予验收）" for r in records)

    def test_generic_restoration_action_enforces_package_check(self, client: TestClient):
        # 尚无核验包签认：通用「确认验收」按钮也必须被规则拦下（ok=False）
        _export_package(client)
        blocked = client.post("/api/restoration/4/actions", json={"action": "确认验收"})
        assert blocked.status_code == 200
        assert blocked.json()["ok"] is False
        assert "完整签认" in blocked.json()["message"]
        assert client.get("/api/restoration/4").json()["status"] == "待验收"

        # 甲签认后，同一按钮完成实质验收并回填
        pid = client.get("/api/verification/packages").json()["packages"][0]["package_id"]
        client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-YD-01", "plot_code": "JIA", "measured_area_mu": 10,
                  "completion": "complete"},
        )
        ok = client.post(
            "/api/restoration/4/actions",
            json={"action": "确认验收", "operator": "孙建平"},
        )
        assert ok.json()["ok"] is True
        assert "10 亩" in ok.json()["message"]
        assert client.get("/api/restoration/4").json()["status"] == "已验收"

    def test_unlinked_restoration_keeps_legacy_flow(self, client: TestClient):
        # 种子中未关联核验地块的恢复记录仍走通用状态流转
        resp = client.post("/api/restoration/1/actions", json={"action": "确认验收"})
        assert resp.json()["ok"] is True
        assert client.get("/api/restoration/1").json()["status"] == "已验收"


class TestPackageConclusionAndContinuation:
    def test_conclusion_covers_whole_package_and_updates_after_completion(self, client: TestClient):
        pkg = _export_package(client)
        pid = pkg["package_id"]
        client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-YD-01", "plot_code": "JIA", "measured_area_mu": 10,
                  "completion": "complete"},
        )
        # 只有甲签认时出具整包结论 → partial，且覆盖两个地块
        c1 = client.post(
            f"/api/verification/packages/{pid}/conclusion",
            json={"signer_id": "EXT-DD-03", "note": "两站分头回传"},
        ).json()["conclusion"]
        assert c1["verdict_code"] == "partial"
        assert set(c1["covers_plot_codes"]) == {"JIA", "YI"}
        assert c1["scope"] == "whole_package"

        # 雨停后在原包接续乙（同一 package_id，不新建包）
        cont = client.post(
            f"/api/verification/packages/{pid}/plots/YI/continue",
            json={"signer_id": "EXT-QS-02", "measured_area_mu": 20, "completion": "complete",
                  "submission_id": "rain-stop-yi"},
        )
        assert cont.status_code == 200
        assert cont.json()["receipt"]["kind"] == "continuation"
        assert cont.json()["receipt"]["boundary_version_id"] == "BV-YI-V1"
        # 接续重试幂等
        retry = client.post(
            f"/api/verification/packages/{pid}/plots/YI/continue",
            json={"signer_id": "EXT-QS-02", "measured_area_mu": 20, "completion": "complete",
                  "submission_id": "rain-stop-yi"},
        ).json()
        assert retry["duplicate"] is True

        c2 = client.post(
            f"/api/verification/packages/{pid}/conclusion", json={"signer_id": "EXT-DD-03"}
        ).json()["conclusion"]
        assert c2["verdict_code"] == "complete"
        pkgs = client.get("/api/verification/packages").json()["packages"]
        assert len(pkgs) == 1  # 接续没有产生新包

    def test_continue_complete_plot_rejected(self, client: TestClient):
        pkg = _export_package(client)
        pid = pkg["package_id"]
        client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 20,
                  "completion": "complete"},
        )
        resp = client.post(
            f"/api/verification/packages/{pid}/plots/YI/continue",
            json={"signer_id": "EXT-QS-02", "measured_area_mu": 20, "completion": "complete"},
        )
        assert resp.status_code == 409
        assert "无需接续" in resp.json()["message"]

    def test_conclusion_requires_designated_signer(self, client: TestClient):
        pkg = _export_package(client)
        resp = client.post(
            f"/api/verification/packages/{pkg['package_id']}/conclusion",
            json={"signer_id": "EXT-TMP-99"},
        )
        assert resp.status_code == 403


class TestOldScopeEvidenceAndFinalAcceptance:
    def test_yi_old_signback_only_evidence_of_old_scope(self, client: TestClient):
        pkg = _export_package(client)
        pid = pkg["package_id"]
        # 甲完整签认
        client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-YD-01", "plot_code": "JIA", "measured_area_mu": 10,
                  "completion": "complete", "submission_id": "a"},
        )
        # 乙旧范围半测签回
        client.post(
            f"/api/verification/packages/{pid}/signbacks",
            json={"signer_id": "EXT-QS-02", "plot_code": "YI", "measured_area_mu": 10,
                  "completion": "partial", "submission_id": "b-half"},
        )
        # 乙边界更正为 V2
        client.post(
            "/api/verification/plots/YI/boundary-corrections",
            json={"area_mu": 18.6, "note": "乙点更正"},
        )
        # 雨停原包接续完成乙（仍按 V1 20 亩）
        client.post(
            f"/api/verification/packages/{pid}/plots/YI/continue",
            json={"signer_id": "EXT-QS-02", "measured_area_mu": 20, "completion": "complete",
                  "submission_id": "b-done"},
        )
        # 乙恢复记录按旧包范围验收 20 亩
        resp = client.post("/api/verification/acceptances", json={"restoration_id": 5})
        assert resp.status_code == 200, resp.text
        acc = resp.json()["acceptance"]
        assert acc["accepted_area_mu"] == 20
        assert acc["pinned_boundary_version"] == "BV-YI-V1"
        assert acc["boundary_changed_after_export"] is True
        assert "BV-YI-V2" in acc["boundary_scope_note"]
        assert "当时范围的证据" in acc["boundary_scope_note"]

        detail = client.get(f"/api/verification/packages/{pid}").json()
        # 包内所有有效回执都锚定出件快照版本
        for plot in detail["package"]["plots"]:
            pinned = plot["snapshot"]["boundary_version_id"]
            for receipt in plot["receipts"]:
                assert receipt["boundary_version_id"] == pinned
        recon = detail["reconciliation"]
        assert recon["totals"]["signed_verifiable_area_mu"] == 30
        assert recon["all_plots_complete"] is True


class TestScenarioRunner:
    def test_run_narrative_scenario_all_steps_pass(self):
        result = verification_service.run_scenario()
        failed = [s for s in result["steps"] if not s["ok"]]
        assert result["all_passed"], failed
        assert len(result["steps"]) == 14
        assert result["reconciliation"]["totals"]["signed_verifiable_area_mu"] == 30
        # 栖息地接续记录包含出件、甲驳回?/甲通过、乙驳回、乙通过等完整留痕
        stages = [r["环节"] for r in result["habitat_records"]]
        assert "外站核验包出件" in stages
        assert stages.count("恢复验收回填") >= 2
        assert "恢复验收回填（不予验收）" in stages

    def test_run_scenario_is_repeatable_after_reset(self):
        first = verification_service.run_scenario()
        assert first["all_passed"] is True
        second = verification_service.run_scenario()
        assert second["all_passed"] is True
        # 两次演练各自从一个新包开始，包编号序号在 reset 后重新计数
        assert second["package_code"] == first["package_code"]

    def test_scenario_run_endpoint_returns_step_results(self, client: TestClient):
        resp = client.post("/api/verification/scenario/run")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["all_passed"] is True
        assert len(body["steps"]) == 14
        assert body["reconciliation"]["totals"]["signed_verifiable_area_mu"] == 30
        # 别名前缀同样挂载
        assert client.post("/api/external-verification/scenario/run").json()["all_passed"] is True
