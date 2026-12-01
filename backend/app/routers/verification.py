"""外站核验包 API 路由。

主前缀 ``/api/verification``；同时以别名前缀
``/api/external-verification`` 与 ``/api/external_verification`` 挂载同一组端点，
方便按不同命名习惯的调用方接入。领域规则全部在
``app.services.verification_service`` 中，路由层不做业务判断。
"""
from __future__ import annotations

import json
from urllib.parse import quote
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.services.verification_service import (
    VerificationError,
    verification_service,
)


# ---------------------------------------------------------------- 请求模型
class ExportPackageIn(BaseModel):
    habitat_id: int = Field(default=4, description="栖息地评估记录 ID")
    plot_codes: list[str] | None = Field(default=None, description="指定地块编码；缺省导出该评估下全部地块")
    exported_by: str = Field(default="保护站站长刘涛")


class BoundaryCorrectionIn(BaseModel):
    area_mu: float | str = Field(..., description="更正后面积（亩）")
    geometry: dict[str, Any] | None = Field(default=None, description="更正边界 GeoJSON；缺省生成示意边界")
    note: str | None = None
    operator: str = "保护站站长刘涛"
    at: str | None = None


class SignbackIn(BaseModel):
    signer_id: str = Field(..., description="本单位指定外站人员编号")
    plot_code: str = Field(..., description="地块编码：JIA=甲点，YI=乙点")
    measured_area_mu: float | str = Field(..., description="本次现场实测面积（亩）")
    completion: str = Field(..., description="complete=整块完整签认；partial=部分实测待补测")
    boundary_version_id: str | None = Field(default=None, description="签回所依据的边界版本；缺省使用包内出件快照")
    submission_id: str | None = Field(default=None, description="客户端幂等键，断线重试时保持不变")
    note: str | None = None
    signed_at: str | None = None


class ContinueIn(BaseModel):
    signer_id: str
    measured_area_mu: float | str
    completion: str = "complete"
    boundary_version_id: str | None = None
    submission_id: str | None = None
    note: str | None = None
    signed_at: str | None = None


class ConclusionIn(BaseModel):
    signer_id: str
    note: str | None = None
    at: str | None = None


class AcceptanceIn(BaseModel):
    restoration_id: int = Field(..., description="植被恢复记录 ID")
    plot_code: str | None = Field(default=None, description="地块编码；缺省取恢复记录关联的 verification_plot_code")
    package_id: int | None = Field(default=None, description="核验包 ID；缺省取包含该地块的最新包")
    operator: str = "植被恢复组孙建平"
    accepted_area_mu: float | str | None = Field(default=None, description="指定验收面积；缺省按申报面积与签认面积取小")
    remark: str | None = None


def _error_response(exc: VerificationError) -> JSONResponse:
    content: dict[str, Any] = {"ok": False, "message": exc.message}
    if exc.extra:
        content.update(exc.extra)
    return JSONResponse(status_code=exc.status_code, content=content)


def _package_file_response(manifest: dict[str, Any], package_code: str) -> Response:
    body = json.dumps(manifest, ensure_ascii=False, indent=2)
    filename = quote(f"外站核验包-{package_code}.json")
    return Response(
        content=body.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Package-Code": package_code,
        },
    )


def create_router(prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["外站核验包"])
    svc = verification_service

    @router.get("/personnel")
    def list_personnel() -> dict[str, Any]:
        """本单位指定的外站人员名册（含指定状态）。"""
        signers = svc.list_personnel()
        return {
            "ok": True,
            "signers": signers,
            "designated_signer_ids": [s["signer_id"] for s in signers if s["designated"]],
        }

    @router.get("/plots")
    def list_plots() -> dict[str, Any]:
        """核验地块台账及其全部边界版本（当前版本与历史更正）。"""
        return {"ok": True, "plots": svc.list_plots()}

    @router.post("/plots/{plot_code}/boundary-corrections")
    def correct_boundary(plot_code: str, payload: BoundaryCorrectionIn) -> dict[str, Any]:
        """登记地块边界更正：产生新版本，不影响任何已出件核验包的快照。"""
        try:
            version = svc.correct_boundary(
                plot_code,
                area_mu=payload.area_mu,
                geometry=payload.geometry,
                note=payload.note or "边界勘界更正（改录产生新版本，不回写已出件核验包）",
                operator=payload.operator,
                at=payload.at,
            )
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return {"ok": True, "message": f"地块 {plot_code} 已登记更正边界 {version['boundary_version_id']}", "boundary_version": version}

    @router.post("/packages/export")
    def export_package(payload: ExportPackageIn) -> dict[str, Any]:
        """从栖息地评估地块清单导出外站核验包（服务端冻结出件边界快照）。"""
        try:
            package = svc.export_package(
                habitat_id=payload.habitat_id,
                plot_codes=payload.plot_codes,
                exported_by=payload.exported_by,
            )
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        recon = svc.reconcile(package)
        return {
            "ok": True,
            "message": f"已导出外站核验包 {package['package_code']}，含 {len(package['plots'])} 个地块，边界快照已冻结",
            "package": package,
            "reconciliation": recon,
            "file_download_url": f"{prefix}/packages/{package['package_id']}/file",
        }

    @router.get("/habitat/{habitat_id}/export-package")
    def export_package_file(habitat_id: int, plot_codes: str | None = None, exported_by: str = "保护站站长刘涛") -> Response:
        """一步导出并下载核验包文件（GET，与通用 CSV 导出习惯一致）。"""
        codes = [c.strip() for c in plot_codes.split(",") if c.strip()] if plot_codes else None
        try:
            package = svc.export_package(habitat_id=habitat_id, plot_codes=codes, exported_by=exported_by)
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return _package_file_response(package["manifest"], package["package_code"])

    @router.get("/habitat/{habitat_id}/continuation-records")
    def continuation_records(habitat_id: int) -> dict[str, Any]:
        """读取栖息地评估的接续办理记录（含出件与验收回填）。"""
        try:
            records = svc.list_continuation_records(habitat_id)
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return {"ok": True, "habitat_id": habitat_id, "records": records, "total": len(records)}

    @router.get("/packages")
    def list_packages() -> dict[str, Any]:
        return {"ok": True, "packages": svc.list_packages()}

    @router.get("/packages/{package_id}")
    def get_package(package_id: int) -> dict[str, Any]:
        try:
            detail = svc.package_detail(package_id)
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return {"ok": True, **detail}

    @router.get("/packages/{package_id}/file")
    def download_package_file(package_id: int) -> Response:
        """下载出件时的核验包清单文件（内容与包内冻结快照一致）。"""
        try:
            manifest = svc.package_manifest(package_id)
            package = svc.get_package(package_id)
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return _package_file_response(manifest, package["package_code"])

    @router.post("/packages/{package_id}/signbacks")
    def submit_signback(package_id: int, payload: SignbackIn) -> dict[str, Any]:
        """导入/回传一份现场签认；重复导入（同幂等键或同内容指纹）只记一次。"""
        try:
            receipt, duplicate = svc.submit_signback(
                package_id,
                signer_id=payload.signer_id,
                plot_code=payload.plot_code,
                measured_area_mu=payload.measured_area_mu,
                completion=payload.completion,
                boundary_version_id=payload.boundary_version_id,
                submission_id=payload.submission_id,
                note=payload.note,
                signed_at=payload.signed_at,
            )
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        recon = svc.reconcile(svc.get_package(package_id))
        message = (
            f"同一份签认 {receipt['receipt_id']} 重复导入，只记一次"
            if duplicate
            else f"签认 {receipt['receipt_id']} 已记入核验包，锚定边界 {receipt['boundary_version_id']}"
        )
        return {
            "ok": True,
            "duplicate": duplicate,
            "message": message,
            "receipt": receipt,
            "reconciliation": recon,
        }

    @router.post("/packages/{package_id}/plots/{plot_code}/continue")
    def continue_plot(package_id: int, plot_code: str, payload: ContinueIn) -> dict[str, Any]:
        """雨停后在原核验包内接续未完成地块的补测签认。"""
        try:
            receipt, duplicate = svc.continue_unfinished_plot(
                package_id,
                plot_code,
                signer_id=payload.signer_id,
                measured_area_mu=payload.measured_area_mu,
                completion=payload.completion,
                boundary_version_id=payload.boundary_version_id,
                submission_id=payload.submission_id,
                note=payload.note,
                signed_at=payload.signed_at,
            )
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        recon = svc.reconcile(svc.get_package(package_id))
        return {
            "ok": True,
            "duplicate": duplicate,
            "message": f"已在原核验包内接续 {plot_code} 补测，回执 {receipt['receipt_id']}",
            "receipt": receipt,
            "reconciliation": recon,
        }

    @router.post("/packages/{package_id}/conclusion")
    def issue_conclusion(package_id: int, payload: ConclusionIn) -> dict[str, Any]:
        """外站对同一次派出的整包地块出具结论（覆盖包内全部地块）。"""
        try:
            conclusion = svc.issue_conclusion(
                package_id, signer_id=payload.signer_id, note=payload.note, at=payload.at
            )
            package = svc.get_package(package_id)
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return {
            "ok": True,
            "message": f"整包结论 {conclusion['conclusion_id']} 已出具（{conclusion['verdict_code']}）",
            "conclusion": conclusion,
            "package": package,
            "reconciliation": svc.reconcile(package),
        }

    @router.post("/acceptances")
    def accept_restoration(payload: AcceptanceIn) -> dict[str, Any]:
        """恢复组核对核验包实际签认面积，办理地块实质验收并回填栖息地接续记录。"""
        try:
            acceptance, duplicate, habitat_log = svc.accept_restoration(
                restoration_id=payload.restoration_id,
                plot_code=payload.plot_code,
                package_id=payload.package_id,
                operator=payload.operator,
                accepted_area_mu=payload.accepted_area_mu,
                remark=payload.remark,
            )
        except VerificationError as exc:
            return _error_response(exc)  # type: ignore[return-value]
        return {
            "ok": True,
            "duplicate": duplicate,
            "message": (
                f"恢复记录#{acceptance['restoration_id']} 的{acceptance['plot_name']}"
                f"已办理{acceptance['result']}，验收面积 {acceptance['accepted_area_mu']:g} 亩"
                + ("（重复办理，返回原验收记录）" if duplicate else "，验收结果已回填栖息地评估接续办理记录")
            ),
            "acceptance": acceptance,
            "habitat_continuation_record": habitat_log,
        }

    @router.post("/reset")
    def reset_domain() -> dict[str, Any]:
        """重置外站核验包领域状态（仅本地演示/测试使用；不影响种子业务表）。"""
        svc.reset()
        return {"ok": True, "message": "外站核验包领域状态已重置"}

    @router.post("/scenario/run")
    def run_scenario() -> dict[str, Any]:
        """一键执行甲10亩/乙20亩完整任务脚本，返回每一步的断言结果（演示与核验用）。"""
        result = svc.run_scenario()
        return {"ok": bool(result.get("all_passed")), **result}

    return router


#: 主路由
router = create_router("/api/verification")
#: 命名别名（同一组端点）
alias_router = create_router("/api/external-verification")
underscore_alias_router = create_router("/api/external_verification")
