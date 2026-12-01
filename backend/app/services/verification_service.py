"""外站核验包领域服务。

业务链路
--------
栖息地评估携带「评估地块清单」导出外站核验包（出件时冻结边界版本快照）
→ 本单位指定的外站调查员在现场按包内边界实测并签回
→ 同一份签认重复导入（含断线重试）幂等只记一次
→ 遇雨未完成的地块在原包内接续补测
→ 外站对同一次派出的整包地块出具覆盖全部地块的结论
→ 植被恢复组在恢复列表办理确认验收时，核对包内实际签认面积，
  按地块独立办理实质验收（无争议且完整签认的地块可先行验收）
→ 验收结果回填到栖息地评估的「接续办理记录」。

不可破坏的不变量
~~~~~~~~~~~~~~~~
1. 包内每笔测量都能回到出件时的边界：签回只接受包内快照的边界版本；
2. 边界改录只产生新版本，永不回写已出件包，改录后的不同范围不能冒充原包范围；
3. 未完整签认的面积不得作为已验收面积；
4. 只有 ``designated=True`` 的本单位外站人员可以提交现场确认；
5. 验收以核验包为准，验收动作与回填记录全部留痕。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from copy import deepcopy
from datetime import datetime
from typing import Any

from app.store import store

#: 签认完成情况取值（内部码 → 中文标签）
COMPLETION_LABELS = {
    "complete": "整块完整实测签认",
    "partial": "部分实测（待补测）",
}

#: 地块签认状态
STATE_UNSIGNED = "待签认"
STATE_PARTIAL = "待补测（部分签认）"
STATE_COMPLETE = "已完整签认"


class VerificationError(Exception):
    """业务规则冲突；``status_code`` 决定路由层返回的 HTTP 状态。"""

    def __init__(
        self,
        status_code: int,
        message: str,
        extra: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message
        self.extra = extra or {}


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def canonical_hash(payload: Any) -> str:
    """对任意 JSON 可序列化对象计算稳定 sha256（键排序、无空白差异）。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_area_mu(value: Any) -> float:
    """从 ``10``、``"10"``、``"10亩"``、``"10.5 亩"`` 等写法解析亩数。"""
    if isinstance(value, bool):
        raise VerificationError(400, f"面积取值非法：{value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    if not match:
        raise VerificationError(400, f"无法识别面积：{value!r}")
    return float(match.group())


def _square_ring(lon0: float, lat0: float, dlon: float, dlat: float) -> dict[str, Any]:
    """构造一个闭合的示意多边形环（GeoJSON Polygon）。"""
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [lon0, lat0],
                [lon0 + dlon, lat0],
                [lon0 + dlon, lat0 + dlat],
                [lon0, lat0 + dlat],
                [lon0, lat0],
            ]
        ],
    }


def _seed_signers() -> list[dict[str, Any]]:
    """本单位指定的外站人员名册（含一名未备案人员用于权限反例）。"""
    return [
        {
            "signer_id": "EXT-YD-01",
            "name": "周岭",
            "station": "云顶外站",
            "role": "外站调查员",
            "designated": True,
            "phone": "138-0000-1001",
            "assigned_plot_codes": ["JIA"],
            "remark": "本单位指定外站核验人员，负责甲点现场实测签回",
        },
        {
            "signer_id": "EXT-QS-02",
            "name": "林雨",
            "station": "清水河外站",
            "role": "外站调查员",
            "designated": True,
            "phone": "138-0000-2002",
            "assigned_plot_codes": ["YI"],
            "remark": "本单位指定外站核验人员，负责乙点现场实测与雨停接续补测",
        },
        {
            "signer_id": "EXT-DD-03",
            "name": "何各庄",
            "station": "管理局外站调度组",
            "role": "外站核验负责人",
            "designated": True,
            "phone": "138-0000-3003",
            "assigned_plot_codes": ["JIA", "YI"],
            "remark": "指定负责人，可对同一次派出的整包地块出具结论",
        },
        {
            "signer_id": "EXT-TMP-99",
            "name": "赵外来",
            "station": "未备案外协队",
            "role": "临时协助人员",
            "designated": False,
            "phone": "139-0000-9999",
            "assigned_plot_codes": [],
            "remark": "非本单位指定外站人员，不得提交现场确认",
        },
    ]


def _seed_plots() -> dict[str, dict[str, Any]]:
    """核验地块台账：甲点 10 亩、乙点 20 亩（出件时均为 V1 边界）。"""
    jia_v1 = {
        "boundary_version_id": "BV-JIA-V1",
        "version_label": "甲点出件边界 V1（无争议）",
        "area_mu": 10.0,
        "geometry": _square_ring(102.8410, 30.6120, 0.0022, 0.0018),
        "created_at": "2026-09-18T09:00:00",
        "note": "栖息地评估勘界边界，甲点边界无更正、无范围争议",
        "is_current": True,
    }
    jia_v1["boundary_sha256"] = canonical_hash(
        {k: jia_v1[k] for k in ("boundary_version_id", "area_mu", "geometry")}
    )
    yi_v1 = {
        "boundary_version_id": "BV-YI-V1",
        "version_label": "乙点出件边界 V1（旧范围 20 亩）",
        "area_mu": 20.0,
        "geometry": _square_ring(102.8560, 30.6010, 0.0040, 0.0030),
        "created_at": "2026-09-22T09:00:00",
        "note": "乙点出件时边界；遇雨仅走完一半，随后该边界有一版勘界更正",
        "is_current": True,
    }
    yi_v1["boundary_sha256"] = canonical_hash(
        {k: yi_v1[k] for k in ("boundary_version_id", "area_mu", "geometry")}
    )
    return {
        "JIA": {
            "plot_code": "JIA",
            "plot_name": "甲点",
            "display_name": "甲点（云顶山北坡1号地块）",
            "habitat_id": 4,
            "boundary_versions": [jia_v1],
        },
        "YI": {
            "plot_code": "YI",
            "plot_name": "乙点",
            "display_name": "乙点（清水河湿地北缘2号地块）",
            "habitat_id": 4,
            "boundary_versions": [yi_v1],
        },
    }


class VerificationPackageService:
    """外站核验包的全部领域行为；路由层只做参数搬运与异常转换。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.reset()

    # ------------------------------------------------------------------ 重置
    def reset(self) -> None:
        """恢复到种子态（测试与场景演练使用；不影响 SEED_ROWS 主仓库）。"""
        with self._lock:
            self._signers: list[dict[str, Any]] = _seed_signers()
            self._plots: dict[str, dict[str, Any]] = _seed_plots()
            self._packages: dict[int, dict[str, Any]] = {}
            self._package_codes: dict[str, int] = {}
            self._acceptances: list[dict[str, Any]] = []
            self._pkg_seq = 0
            self._receipt_seq = 0
            self._conclusion_seq = 0
            self._accept_seq = 0

    # ------------------------------------------------------------- 基础查询
    def list_personnel(self) -> list[dict[str, Any]]:
        return deepcopy(self._signers)

    def list_plots(self) -> list[dict[str, Any]]:
        result = []
        for plot in self._plots.values():
            item = deepcopy(plot)
            for version in item["boundary_versions"]:
                version["is_current"] = version["boundary_version_id"] == self.current_boundary(
                    plot["plot_code"]
                )["boundary_version_id"]
            result.append(item)
        return result

    def get_signer(self, signer_id: str) -> dict[str, Any] | None:
        return next((s for s in self._signers if s["signer_id"] == signer_id), None)

    def _require_designated_signer(self, signer_id: str) -> dict[str, Any]:
        signer = self.get_signer(signer_id)
        if signer is None:
            raise VerificationError(
                403,
                f"外站人员 {signer_id!r} 不在本单位指定外站名册中，无权提交现场确认",
            )
        if not signer.get("designated"):
            raise VerificationError(
                403,
                f"{signer['name']}（{signer_id}，{signer.get('station', '')}）不是本单位指定的外站人员，"
                "其现场签认不予受理",
            )
        return signer

    def current_boundary(self, plot_code: str) -> dict[str, Any]:
        plot = self._plots.get(plot_code)
        if plot is None:
            raise VerificationError(404, f"核验地块 {plot_code} 不存在")
        for version in reversed(plot["boundary_versions"]):
            if version.get("is_current"):
                return version
        return plot["boundary_versions"][-1]

    def _get_plot(self, plot_code: str) -> dict[str, Any]:
        plot = self._plots.get(plot_code)
        if plot is None:
            raise VerificationError(404, f"核验地块 {plot_code} 不存在（可用：{'、'.join(self._plots)}）")
        return plot

    def _get_package(self, package_id: int) -> dict[str, Any]:
        pkg = self._packages.get(int(package_id))
        if pkg is None:
            raise VerificationError(404, f"外站核验包 {package_id} 不存在")
        return pkg

    def _get_package_plot(self, pkg: dict[str, Any], plot_code: str) -> dict[str, Any]:
        for plot in pkg["plots"]:
            if plot["plot_code"] == plot_code:
                return plot
        raise VerificationError(
            404,
            f"地块 {plot_code} 不在核验包 {pkg['package_code']} 内（本包地块："
            f"{'、'.join(p['plot_code'] for p in pkg['plots'])}）",
        )

    # ----------------------------------------------------------- 边界版本管理
    def correct_boundary(
        self,
        plot_code: str,
        *,
        area_mu: float | str,
        geometry: dict[str, Any] | None = None,
        note: str = "边界勘界更正（改录产生新版本，不回写已出件核验包）",
        operator: str = "保护站站长刘涛",
        at: str | None = None,
    ) -> dict[str, Any]:
        """为地块登记一版更正边界；旧版本与已出件包快照保持不变。"""
        with self._lock:
            plot = self._get_plot(plot_code)
            area = parse_area_mu(area_mu)
            current = self.current_boundary(plot_code)
            if geometry is None:
                geometry = _scaled_ring(current["geometry"], 0.86)
            version_no = len(plot["boundary_versions"]) + 1
            version_id = f"BV-{plot_code}-V{version_no}"
            version = {
                "boundary_version_id": version_id,
                "version_label": f"{plot['plot_name']}边界更正版 V{version_no}",
                "area_mu": area,
                "geometry": deepcopy(geometry),
                "created_at": at or now_iso(),
                "note": note,
                "corrected_by": operator,
                "is_current": True,
            }
            version["boundary_sha256"] = canonical_hash(
                {k: version[k] for k in ("boundary_version_id", "area_mu", "geometry")}
            )
            for old in plot["boundary_versions"]:
                old["is_current"] = False
            plot["boundary_versions"].append(version)
            return deepcopy(version)

    # ------------------------------------------------------------- 导出核验包
    def export_package(
        self,
        *,
        habitat_id: int = 4,
        plot_codes: list[str] | None = None,
        exported_by: str = "保护站站长刘涛",
        at: str | None = None,
    ) -> dict[str, Any]:
        """从栖息地评估记录的地块清单导出一个外站核验包，并冻结出件边界快照。"""
        with self._lock:
            habitat = store.find("habitat", int(habitat_id))
            if habitat is None:
                raise VerificationError(404, f"栖息地评估记录 {habitat_id} 不存在，无法导出核验包")

            if plot_codes:
                codes = [str(code).strip() for code in plot_codes if str(code).strip()]
                for code in codes:
                    self._get_plot(code)
            else:
                codes = [code for code, plot in self._plots.items() if plot["habitat_id"] == habitat_id]
            if not codes:
                raise VerificationError(400, f"栖息地评估 {habitat_id} 下没有可导出的评估地块清单")

            self._pkg_seq += 1
            package_id = self._pkg_seq
            issued_at = at or now_iso()
            day = issued_at[:10].replace("-", "")
            package_code = f"EVP-{day}-{package_id:03d}"

            package_plots: list[dict[str, Any]] = []
            manifest_plots: list[dict[str, Any]] = []
            for code in codes:
                plot = self._get_plot(code)
                current = self.current_boundary(code)
                snapshot = {
                    key: deepcopy(current[key])
                    for key in (
                        "boundary_version_id",
                        "version_label",
                        "area_mu",
                        "geometry",
                        "boundary_sha256",
                        "created_at",
                        "note",
                    )
                }
                package_plots.append(
                    {
                        "plot_code": code,
                        "plot_name": plot["plot_name"],
                        "display_name": plot["display_name"],
                        "scope_area_mu": float(snapshot["area_mu"]),
                        "snapshot": snapshot,
                        "sign_state": STATE_UNSIGNED,
                        "receipts": [],
                        "rejected_attempts": [],
                    }
                )
                manifest_plots.append(
                    {
                        "plot_code": code,
                        "plot_name": plot["plot_name"],
                        "display_name": plot["display_name"],
                        "area_mu": float(snapshot["area_mu"]),
                        "boundary_version_id": snapshot["boundary_version_id"],
                        "boundary_sha256": snapshot["boundary_sha256"],
                        "boundary_geometry": snapshot["geometry"],
                        "boundary_issued_at": snapshot["created_at"],
                        "field_instruction": (
                            "外站调查员须按本快照边界现场实测并签回实测面积与完成情况；"
                            "边界后续如有更正，不得用更正范围替代本包出件范围。"
                        ),
                    }
                )

            manifest = {
                "manifest_kind": "habitat-external-verification-package",
                "schema_version": "1.0",
                "package_code": package_code,
                "issued_at": issued_at,
                "issued_by": exported_by,
                "source": {
                    "module": "habitat",
                    "habitat_id": int(habitat_id),
                    "评估区域": habitat.get("评估区域", ""),
                    "评估人员": habitat.get("评估人员", ""),
                },
                "plots": manifest_plots,
            }
            manifest["package_manifest_sha256"] = canonical_hash(
                {k: v for k, v in manifest.items() if k != "package_manifest_sha256"}
            )

            package = {
                "package_id": package_id,
                "package_code": package_code,
                "habitat_id": int(habitat_id),
                "habitat_ref": f"栖息地评估#{habitat_id}（{habitat.get('评估区域', '')}）",
                "exported_at": issued_at,
                "exported_by": exported_by,
                "status": "已出件待回传",
                "plots": package_plots,
                "manifest": manifest,
                "manifest_sha256": manifest["package_manifest_sha256"],
                "receipts": [],
                "conclusions": [],
                "acceptances": [],
                "submission_index": {},
                "import_log": [
                    {
                        "at": issued_at,
                        "event": "package_exported",
                        "message": f"从栖息地评估#{habitat_id}导出核验包 {package_code}，含 {len(codes)} 个地块：{'、'.join(codes)}",
                    }
                ],
            }
            self._packages[package_id] = package
            self._package_codes[package_code] = package_id

            # 出件留痕到栖息地评估的接续办理记录
            self._append_habitat_log(
                int(habitat_id),
                stage="外站核验包出件",
                summary=(
                    f"导出外站核验包 {package_code}，地块清单："
                    + "、".join(
                        f"{p['plot_name']} {p['scope_area_mu']:g}亩（{p['snapshot']['boundary_version_id']}）"
                        for p in package_plots
                    )
                ),
                package_id=package_id,
                package_code=package_code,
                operator=exported_by,
            )
            habitat["外站核验包编号"] = package_code
            habitat.setdefault("外站核验包列表", []).append(package_code)
            return deepcopy(package)

    def get_package(self, package_id: int) -> dict[str, Any]:
        return deepcopy(self._get_package(package_id))

    def get_package_by_code(self, package_code: str) -> dict[str, Any]:
        pid = self._package_codes.get(package_code)
        if pid is None:
            raise VerificationError(404, f"外站核验包编号 {package_code} 不存在")
        return deepcopy(self._get_package(pid))

    def list_packages(self) -> list[dict[str, Any]]:
        summaries = []
        for pkg in sorted(self._packages.values(), key=lambda p: p["package_id"]):
            recon = self.reconcile(pkg)
            latest_conclusion = pkg["conclusions"][-1] if pkg["conclusions"] else None
            summaries.append(
                {
                    "package_id": pkg["package_id"],
                    "package_code": pkg["package_code"],
                    "habitat_id": pkg["habitat_id"],
                    "habitat_ref": pkg["habitat_ref"],
                    "exported_at": pkg["exported_at"],
                    "exported_by": pkg["exported_by"],
                    "status": pkg["status"],
                    "plot_count": len(pkg["plots"]),
                    "plots_complete": recon["totals"]["plots_complete"],
                    "plots_pending": recon["totals"]["plots_pending"],
                    "scope_area_mu": recon["totals"]["scope_area_mu"],
                    "signed_verifiable_area_mu": recon["totals"]["signed_verifiable_area_mu"],
                    "latest_conclusion_verdict": (
                        latest_conclusion["verdict"] if latest_conclusion else None
                    ),
                    "acceptance_count": len(pkg["acceptances"]),
                }
            )
        return summaries

    def package_manifest(self, package_id: int) -> dict[str, Any]:
        return deepcopy(self._get_package(package_id)["manifest"])

    # ------------------------------------------------------------- 对账视图
    def reconcile(self, package: dict[str, Any] | int) -> dict[str, Any]:
        """计算包内每个地块相对「出件快照」的实际签认面积与争议状态。"""
        pkg = self._get_package(package) if isinstance(package, int) else package
        plot_views: list[dict[str, Any]] = []
        totals = {
            "plots_total": len(pkg["plots"]),
            "plots_complete": 0,
            "plots_pending": 0,
            "scope_area_mu": 0.0,
            "signed_verifiable_area_mu": 0.0,
            "partial_evidence_area_mu": 0.0,
            "rejected_attempts": 0,
        }
        for plot in pkg["plots"]:
            snapshot = plot["snapshot"]
            code = plot["plot_code"]
            current = self.current_boundary(code)
            changed = current["boundary_version_id"] != snapshot["boundary_version_id"]
            complete_receipts = [r for r in plot["receipts"] if r["completion"] == "complete"]
            partial_receipts = [r for r in plot["receipts"] if r["completion"] == "partial"]
            fully_signed = bool(complete_receipts)
            verifiable = float(snapshot["area_mu"]) if fully_signed else 0.0
            partial_area = sum(float(r["measured_area_mu"]) for r in partial_receipts)
            if fully_signed:
                sign_state = STATE_COMPLETE
                totals["plots_complete"] += 1
            elif plot["receipts"]:
                sign_state = STATE_PARTIAL
                totals["plots_pending"] += 1
            else:
                sign_state = STATE_UNSIGNED
                totals["plots_pending"] += 1
            totals["scope_area_mu"] += float(snapshot["area_mu"])
            totals["signed_verifiable_area_mu"] += verifiable
            totals["partial_evidence_area_mu"] += partial_area
            totals["rejected_attempts"] += len(plot["rejected_attempts"])
            plot_views.append(
                {
                    "plot_code": code,
                    "plot_name": plot["plot_name"],
                    "display_name": plot["display_name"],
                    "sign_state": sign_state,
                    "fully_signed": fully_signed,
                    "pinned_boundary_version": snapshot["boundary_version_id"],
                    "pinned_boundary_hash": snapshot["boundary_sha256"],
                    "scope_area_mu": float(snapshot["area_mu"]),
                    "current_boundary_version": current["boundary_version_id"],
                    "current_area_mu": float(current["area_mu"]),
                    "boundary_changed_after_export": changed,
                    "verifiable_area_mu": verifiable,
                    "partial_measured_area_mu": round(partial_area, 4),
                    "receipt_count": len(plot["receipts"]),
                    "complete_receipt_count": len(complete_receipts),
                    "partial_receipt_count": len(partial_receipts),
                    "rejected_attempt_count": len(plot["rejected_attempts"]),
                    "receipts": deepcopy(plot["receipts"]),
                    "rejected_attempts": deepcopy(plot["rejected_attempts"]),
                }
            )
        all_complete = totals["plots_total"] > 0 and totals["plots_complete"] == totals["plots_total"]
        return {
            "package_id": pkg["package_id"],
            "package_code": pkg["package_code"],
            "status": pkg["status"],
            "all_plots_complete": all_complete,
            "package_return_complete": all_complete,
            "totals": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in totals.items()},
            "plots": plot_views,
            "latest_conclusion": deepcopy(pkg["conclusions"][-1]) if pkg["conclusions"] else None,
        }

    def package_detail(self, package_id: int) -> dict[str, Any]:
        pkg = self._get_package(package_id)
        return {"package": deepcopy(pkg), "reconciliation": self.reconcile(pkg)}

    # ------------------------------------------------------------- 签回导入
    def submit_signback(
        self,
        package_id: int,
        *,
        signer_id: str,
        plot_code: str,
        measured_area_mu: float | str,
        completion: str,
        boundary_version_id: str | None = None,
        submission_id: str | None = None,
        note: str | None = None,
        signed_at: str | None = None,
        phase: str = "initial",
    ) -> tuple[dict[str, Any], bool]:
        """导入一份现场签认。返回 ``(签收回执, 是否重复导入)``。

        幂等两层：
        - ``submission_id``（客户端断线重试键）命中 → 原样返回首条回执；
        - 内容指纹（包/地块/签人/边界版本/实测面积/完成情况/备注）命中 → 视为同一份签认文件重复导入。
        """
        with self._lock:
            pkg = self._get_package(package_id)
            signer = self._require_designated_signer(signer_id)
            plot = self._get_package_plot(pkg, plot_code)
            if completion not in COMPLETION_LABELS:
                raise VerificationError(
                    400, f"完成情况 completion 只能是 complete（完整）或 partial（部分），收到 {completion!r}"
                )
            measured = parse_area_mu(measured_area_mu)
            if measured <= 0:
                raise VerificationError(400, "现场实测面积必须大于 0")

            expected_vid = plot["snapshot"]["boundary_version_id"]
            used_vid = boundary_version_id or expected_vid

            # 第一层：客户端幂等键（断线重试）
            if submission_id:
                existed_id = pkg["submission_index"].get(submission_id)
                if existed_id:
                    existing = self._find_receipt(pkg, existed_id)
                    if existing is not None:
                        self._log_import(
                            pkg,
                            event="duplicate_retry_ignored",
                            message=(
                                f"断线重试携带同一 submission_id={submission_id}，"
                                f"回执 {existing['receipt_id']} 已存在，只记一次"
                            ),
                            receipt_id=existing["receipt_id"],
                            submission_id=submission_id,
                        )
                        return deepcopy(existing), True

            fingerprint_payload = {
                "package_id": pkg["package_id"],
                "plot_code": plot_code,
                "signer_id": signer_id,
                "boundary_version_id": used_vid,
                "measured_area_mu": round(measured, 6),
                "completion": completion,
                "note": note or "",
            }
            fingerprint = canonical_hash(fingerprint_payload)

            # 第二层：同一份签认文件重复导入（无幂等键也能去重）
            for existing in pkg["receipts"]:
                if existing.get("content_fingerprint") == fingerprint:
                    if submission_id:
                        pkg["submission_index"][submission_id] = existing["receipt_id"]
                    self._log_import(
                        pkg,
                        event="duplicate_import_ignored",
                        message=(
                            f"同一份签认（回执 {existing['receipt_id']}，"
                            f"指纹 {fingerprint[:19]}…）重复导入，只记一次"
                        ),
                        receipt_id=existing["receipt_id"],
                        content_fingerprint=fingerprint,
                    )
                    return deepcopy(existing), True

            # 边界范围校验：签回必须回到出件快照边界
            if used_vid != expected_vid:
                attempt = {
                    "at": now_iso(),
                    "signer_id": signer_id,
                    "signer_name": signer["name"],
                    "station": signer["station"],
                    "plot_code": plot_code,
                    "attempted_boundary_version": used_vid,
                    "expected_boundary_version": expected_vid,
                    "measured_area_mu": measured,
                    "completion": completion,
                    "submission_id": submission_id,
                    "reason": (
                        f"签回边界 {used_vid} 不是本包出件边界 {expected_vid}；"
                        "改录后产生的不同范围不能冒充原包范围，该签回不予计入核验包"
                    ),
                }
                plot["rejected_attempts"].append(attempt)
                self._log_import(
                    pkg,
                    event="scope_mismatch_rejected",
                    message=attempt["reason"],
                    plot_code=plot_code,
                    attempted_boundary_version=used_vid,
                    expected_boundary_version=expected_vid,
                )
                raise VerificationError(
                    409,
                    attempt["reason"]
                    + "（如确需核验更正后边界，请对新边界另行导出核验包）",
                    extra={"rejected_attempt": attempt},
                )

            self._receipt_seq += 1
            receipt_id = f"SB-{self._receipt_seq:05d}"
            receipt = {
                "receipt_id": receipt_id,
                "kind": "continuation" if phase == "continuation" else "initial",
                "kind_label": "雨停接续补测" if phase == "continuation" else "现场签认",
                "package_id": pkg["package_id"],
                "package_code": pkg["package_code"],
                "signer_id": signer_id,
                "signer_name": signer["name"],
                "station": signer["station"],
                "role": signer["role"],
                "plot_code": plot_code,
                "plot_name": plot["plot_name"],
                "boundary_version_id": expected_vid,
                "boundary_sha256": plot["snapshot"]["boundary_sha256"],
                "scope_area_mu": float(plot["snapshot"]["area_mu"]),
                "measured_area_mu": measured,
                "completion": completion,
                "completion_label": COMPLETION_LABELS[completion],
                "measured_ratio": round(measured / float(plot["snapshot"]["area_mu"]), 4),
                "note": note or "",
                "submission_id": submission_id,
                "content_fingerprint": fingerprint,
                "signed_at": signed_at or now_iso(),
                "imported_at": now_iso(),
            }
            plot["receipts"].append(receipt)
            pkg["receipts"].append(receipt)
            if submission_id:
                pkg["submission_index"][submission_id] = receipt_id
            self._refresh_package_status(pkg)
            self._log_import(
                pkg,
                event="signback_recorded",
                message=(
                    f"已记录{signer['name']}（{signer['station']}）对{plot['plot_name']}的"
                    f"{'接续补测' if phase == 'continuation' else '现场签认'}："
                    f"边界 {expected_vid}，实测 {measured:g} 亩，{COMPLETION_LABELS[completion]}"
                ),
                receipt_id=receipt_id,
            )
            return deepcopy(receipt), False

    def continue_unfinished_plot(
        self,
        package_id: int,
        plot_code: str,
        *,
        signer_id: str,
        measured_area_mu: float | str,
        completion: str = "complete",
        boundary_version_id: str | None = None,
        submission_id: str | None = None,
        note: str | None = None,
        signed_at: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """雨停后在「原核验包」内接续未完成地块；不新建包、不换边界。"""
        with self._lock:
            pkg = self._get_package(package_id)
            plot = self._get_package_plot(pkg, plot_code)

            # 断线/重试优先：同一接续幂等键必须原样返回首条回执，不能被“已完整”守卫拦下
            if submission_id:
                existed_id = pkg["submission_index"].get(submission_id)
                if existed_id:
                    existing = self._find_receipt(pkg, existed_id)
                    if existing is not None:
                        self._log_import(
                            pkg,
                            event="duplicate_retry_ignored",
                            message=(
                                f"接续补测重试携带同一 submission_id={submission_id}，"
                                f"回执 {existing['receipt_id']} 已存在，只记一次"
                            ),
                            receipt_id=existing["receipt_id"],
                            submission_id=submission_id,
                        )
                        return deepcopy(existing), True

            if any(r["completion"] == "complete" for r in plot["receipts"]):
                raise VerificationError(
                    409,
                    f"{plot['plot_name']}已按出件边界完整签认，无需接续补测；"
                    "如需追加测量请使用签回导入并说明",
                )
            return self.submit_signback(
                package_id,
                signer_id=signer_id,
                plot_code=plot_code,
                measured_area_mu=measured_area_mu,
                completion=completion,
                boundary_version_id=boundary_version_id,
                submission_id=submission_id,
                note=note or "雨停后在原外站核验包内接续未完成地块补测",
                signed_at=signed_at,
                phase="continuation",
            )

    @staticmethod
    def _find_receipt(pkg: dict[str, Any], receipt_id: str) -> dict[str, Any] | None:
        return next((r for r in pkg["receipts"] if r["receipt_id"] == receipt_id), None)

    @staticmethod
    def _plot_sign_state(plot: dict[str, Any]) -> str:
        if any(r["completion"] == "complete" for r in plot["receipts"]):
            return STATE_COMPLETE
        if plot["receipts"]:
            return STATE_PARTIAL
        return STATE_UNSIGNED

    def _refresh_package_status(self, pkg: dict[str, Any]) -> None:
        for plot in pkg["plots"]:
            plot["sign_state"] = self._plot_sign_state(plot)
        recon = self.reconcile(pkg)
        if recon["all_plots_complete"]:
            pkg["status"] = "回传齐备"
        elif pkg["receipts"]:
            pkg["status"] = "部分回传"
        else:
            pkg["status"] = "已出件待回传"

    def _log_import(self, pkg: dict[str, Any], *, event: str, message: str, **extra: Any) -> None:
        entry = {"at": now_iso(), "event": event, "message": message, **extra}
        pkg["import_log"].append(entry)

    # --------------------------------------------------------------- 整包结论
    def issue_conclusion(
        self,
        package_id: int,
        *,
        signer_id: str,
        note: str | None = None,
        at: str | None = None,
    ) -> dict[str, Any]:
        """外站对同一次派出的整包地块出具一个覆盖全部地块的结论。"""
        with self._lock:
            pkg = self._get_package(package_id)
            signer = self._require_designated_signer(signer_id)
            recon = self.reconcile(pkg)
            self._conclusion_seq += 1
            conclusion_id = f"CON-{self._conclusion_seq:03d}"
            if recon["all_plots_complete"]:
                verdict_code = "complete"
                verdict = (
                    f"整包 {pkg['package_code']} 共 {recon['totals']['plots_total']} 个地块均已按出件边界"
                    f"完整签认，实际签认面积合计 {recon['totals']['signed_verifiable_area_mu']:g} 亩，"
                    "回包齐备，植被恢复组可按地块签认面积认领可验面积。"
                )
            else:
                pending_names = [
                    f"{p['plot_name']}（{p['sign_state']}）"
                    for p in recon["plots"]
                    if not p["fully_signed"]
                ]
                verdict_code = "partial"
                verdict = (
                    f"整包 {pkg['package_code']} 为同一次派出任务，结论覆盖全部 "
                    f"{recon['totals']['plots_total']} 个地块；其中 {'、'.join(pending_names)} 尚未完整签认，"
                    "仍需补测，未签认面积不得作为已验收；已完整签认且无范围争议的地块可由恢复组先行实质验收。"
                )
            conclusion = {
                "conclusion_id": conclusion_id,
                "package_id": pkg["package_id"],
                "package_code": pkg["package_code"],
                "scope": "whole_package",
                "covers_plot_codes": [p["plot_code"] for p in pkg["plots"]],
                "issued_by": signer["name"],
                "issuer_id": signer["signer_id"],
                "issuer_station": signer["station"],
                "issued_at": at or now_iso(),
                "verdict_code": verdict_code,
                "verdict": verdict,
                "summary": recon["totals"],
                "note": note or "",
            }
            pkg["conclusions"].append(conclusion)
            pkg["latest_conclusion_id"] = conclusion_id
            self._log_import(
                pkg,
                event="package_conclusion_issued",
                message=f"{signer['name']}出具整包结论 {conclusion_id}（{verdict_code}）",
                conclusion_id=conclusion_id,
            )
            return deepcopy(conclusion)

    # ------------------------------------------------------------- 恢复验收回填
    def accept_restoration(
        self,
        *,
        restoration_id: int,
        plot_code: str | None = None,
        package_id: int | None = None,
        operator: str = "植被恢复组孙建平",
        accepted_area_mu: float | str | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any], bool, dict[str, Any] | None]:
        """恢复组核对核验包实际签认面积后办理地块级实质验收，并回填栖息地接续记录。

        返回 ``(验收记录, 是否幂等重复, 回填的栖息地接续记录)``。
        """
        with self._lock:
            resto = store.find("restoration", int(restoration_id))
            if resto is None:
                raise VerificationError(404, f"植被恢复记录 {restoration_id} 不存在")

            code = plot_code or resto.get("verification_plot_code")
            if not code:
                raise VerificationError(
                    400,
                    "恢复记录未关联外站核验地块，请显式指定 plot_code（甲点 JIA / 乙点 YI）",
                )
            code = str(code)
            self._get_plot(code)

            if package_id is None:
                candidates = [
                    pkg
                    for pkg in self._packages.values()
                    if any(p["plot_code"] == code for p in pkg["plots"])
                ]
                if not candidates:
                    raise VerificationError(
                        404,
                        f"尚未找到包含地块 {code} 的外站核验包，请先从栖息地评估导出核验包",
                    )
                pkg = max(candidates, key=lambda p: p["package_id"])
            else:
                pkg = self._get_package(package_id)
                if not any(p["plot_code"] == code for p in pkg["plots"]):
                    raise VerificationError(
                        400, f"核验包 {pkg['package_code']} 不包含地块 {code}"
                    )

            recon = self.reconcile(pkg)
            plot_view = next(p for p in recon["plots"] if p["plot_code"] == code)

            # 幂等：同一恢复记录 + 同一包 + 同一地块的通过验收只办理一次
            for acc in pkg["acceptances"]:
                if (
                    acc["restoration_id"] == int(restoration_id)
                    and acc["plot_code"] == code
                    and acc["result"] in ("通过", "部分通过")
                ):
                    habitat_log = self._latest_log_for_acceptance(
                        pkg["habitat_id"], acc["acceptance_id"]
                    )
                    return deepcopy(acc), True, habitat_log

            claim_area = parse_area_mu(resto.get("恢复面积", "0"))
            verified_area = float(plot_view["verifiable_area_mu"])
            self._accept_seq += 1
            acceptance_id = f"ACC-{self._accept_seq:04d}"
            base = {
                "acceptance_id": acceptance_id,
                "package_id": pkg["package_id"],
                "package_code": pkg["package_code"],
                "restoration_id": int(restoration_id),
                "restoration_area": resto.get("恢复区域", ""),
                "plot_code": code,
                "plot_name": plot_view["plot_name"],
                "habitat_id": pkg["habitat_id"],
                "operator": operator,
                "accepted_at": now_iso(),
                "claim_area_mu": claim_area,
                "pinned_boundary_version": plot_view["pinned_boundary_version"],
                "pinned_boundary_hash": plot_view["pinned_boundary_hash"],
                "scope_area_mu": plot_view["scope_area_mu"],
                "signed_verifiable_area_mu": verified_area,
                "boundary_changed_after_export": plot_view["boundary_changed_after_export"],
                "remark": remark or "",
            }

            # 未完整签认：一律驳回，不动恢复记录状态，回填一条驳回记录
            if not plot_view["fully_signed"] or verified_area <= 0:
                reason = (
                    f"地块{plot_view['plot_name']}在核验包 {pkg['package_code']} 中状态为"
                    f"「{plot_view['sign_state']}」，尚无按出件边界 "
                    f"{plot_view['pinned_boundary_version']} 的完整签认；"
                    "未签认面积不得作为已验收，本次实质验收不予通过"
                )
                acceptance = {**base, "accepted_area_mu": 0.0, "result": "驳回", "reason": reason}
                pkg["acceptances"].append(acceptance)
                self._acceptances.append(acceptance)
                habitat_log = self._append_habitat_log(
                    pkg["habitat_id"],
                    stage="恢复验收回填（不予验收）",
                    summary=(
                        f"恢复记录#{restoration_id}「{resto.get('恢复区域', '')}」申请验收"
                        f"{plot_view['plot_name']}（申报 {claim_area:g} 亩）；核对核验包 "
                        f"{pkg['package_code']} 实际签认面积为 {verified_area:g} 亩，"
                        f"地块状态 {plot_view['sign_state']}，结果：不予验收。{reason}"
                    ),
                    acceptance_id=acceptance_id,
                    package_code=pkg["package_code"],
                    plot_code=code,
                    result="不予验收",
                    operator=operator,
                )
                raise VerificationError(
                    409,
                    reason,
                    extra={"acceptance": deepcopy(acceptance), "habitat_continuation_record": habitat_log},
                )

            requested = claim_area if accepted_area_mu is None else parse_area_mu(accepted_area_mu)
            accepted_area = round(min(requested, verified_area), 4)
            if accepted_area <= 0:
                raise VerificationError(400, "可验收面积为 0，无法办理实质验收")

            boundary_note = ""
            if plot_view["boundary_changed_after_export"]:
                boundary_note = (
                    f"该地块当前边界已更正为 {plot_view['current_boundary_version']}"
                    f"（{plot_view['current_area_mu']:g} 亩），但本核验包出件边界为 "
                    f"{plot_view['pinned_boundary_version']}（{plot_view['scope_area_mu']:g} 亩）；"
                    "本次验收仅认包内旧范围签认，乙的旧签回始终只作当时范围的证据，"
                    "更正后范围不能冒充原包范围。"
                )
            if abs(accepted_area - claim_area) < 1e-6:
                result = "通过"
            else:
                result = "部分通过"

            acceptance = {
                **base,
                "accepted_area_mu": accepted_area,
                "result": result,
                "boundary_scope_note": boundary_note,
                "package_return_complete": recon["all_plots_complete"],
                "other_pending_plots": [
                    p["plot_name"]
                    for p in recon["plots"]
                    if not p["fully_signed"] and p["plot_code"] != code
                ],
                "first_acceptance_before_package_complete": not recon["all_plots_complete"],
            }
            pkg["acceptances"].append(acceptance)
            self._acceptances.append(acceptance)

            # 回填植被恢复记录本身
            resto["status"] = "已验收"
            resto["pending"] = False
            resto["abnormal"] = False
            resto["核验验收面积"] = f"{accepted_area:g}亩"
            resto["外站核验包编号"] = pkg["package_code"]
            resto["核验边界版本"] = plot_view["pinned_boundary_version"]
            resto["验收结论"] = result
            resto["验收经办人"] = operator
            if boundary_note:
                resto["核验范围说明"] = boundary_note

            # 回填栖息地评估的接续办理记录
            habitat_log = self._append_habitat_log(
                pkg["habitat_id"],
                stage="恢复验收回填",
                summary=(
                    f"植被恢复组（{operator}）打开植被恢复列表办理确认验收，核对核验包 "
                    f"{pkg['package_code']} 中{plot_view['plot_name']}（{code}）的实际签认面积："
                    f"出件边界 {plot_view['pinned_boundary_version']} 范围内完整签认 "
                    f"{verified_area:g} 亩，申报 {claim_area:g} 亩，实质验收 {accepted_area:g} 亩，"
                    f"结果「{result}」。"
                    + (
                        f" 核验包尚有地块待补测（{'、'.join(acceptance['other_pending_plots'])}），"
                        "本地块无范围争议，按地块先行验收，不须等整包回包齐备。"
                        if acceptance["first_acceptance_before_package_complete"]
                        else " 整包地块均已签认齐备。"
                    )
                    + (f" {boundary_note}" if boundary_note else "")
                ),
                acceptance_id=acceptance_id,
                restoration_id=int(restoration_id),
                package_id=pkg["package_id"],
                package_code=pkg["package_code"],
                plot_code=code,
                boundary_version=plot_view["pinned_boundary_version"],
                signed_area_mu=verified_area,
                accepted_area_mu=accepted_area,
                result=result,
                operator=operator,
            )
            self._log_import(
                pkg,
                event="restoration_acceptance_backfilled",
                message=(
                    f"恢复记录#{restoration_id} 对{plot_view['plot_name']}办理{result}："
                    f"验收 {accepted_area:g} 亩，并已回填栖息地评估#{pkg['habitat_id']}接续办理记录"
                ),
                acceptance_id=acceptance_id,
            )
            return deepcopy(acceptance), False, habitat_log

    def list_continuation_records(self, habitat_id: int) -> list[dict[str, Any]]:
        habitat = store.find("habitat", int(habitat_id))
        if habitat is None:
            raise VerificationError(404, f"栖息地评估记录 {habitat_id} 不存在")
        return deepcopy(habitat.get("接续办理记录", []))

    @staticmethod
    def _latest_log_for_acceptance(habitat_id: int, acceptance_id: str) -> dict[str, Any] | None:
        habitat = store.find("habitat", int(habitat_id))
        if habitat is None:
            return None
        for record in reversed(habitat.get("接续办理记录", [])):
            if record.get("acceptance_id") == acceptance_id:
                return deepcopy(record)
        return None

    def _append_habitat_log(self, habitat_id: int, *, stage: str, summary: str, **fields: Any) -> dict[str, Any]:
        habitat = store.find("habitat", int(habitat_id))
        if habitat is None:
            raise VerificationError(404, f"栖息地评估记录 {habitat_id} 不存在")
        logs = habitat.setdefault("接续办理记录", [])
        record = {
            "记录编号": f"HJ-JL-{habitat_id}-{len(logs) + 1:03d}",
            "时间": now_iso(),
            "环节": stage,
            "办理内容": summary,
            **fields,
        }
        logs.append(record)
        return record

    # ------------------------------------------------------------- 场景演练
    def run_scenario(self) -> dict[str, Any]:
        """按任务叙事跑一遍完整脚本，返回逐步结果（供脚本/前端演练与自测复用）。

        注意：会在当前服务单例与主仓库上产生数据；测试中请先 ``reset()`` 并重置种子仓库。
        """
        steps: list[dict[str, Any]] = []

        def step(name: str, ok: bool, detail: str, **data: Any) -> None:
            steps.append({"step": name, "ok": ok, "detail": detail, **data})

        self.reset()
        # 1. 导出甲10亩、乙20亩
        pkg = self.export_package(habitat_id=4)
        pid = pkg["package_id"]
        jia = next(p for p in pkg["plots"] if p["plot_code"] == "JIA")
        yi = next(p for p in pkg["plots"] if p["plot_code"] == "YI")
        step(
            "导出核验包（甲10亩/乙20亩）",
            jia["scope_area_mu"] == 10 and yi["scope_area_mu"] == 20
            and jia["snapshot"]["boundary_version_id"] == "BV-JIA-V1"
            and yi["snapshot"]["boundary_version_id"] == "BV-YI-V1",
            f"{pkg['package_code']} 冻结边界 "
            f"甲={jia['snapshot']['boundary_version_id']} 10亩、"
            f"乙={yi['snapshot']['boundary_version_id']} 20亩",
            package_code=pkg["package_code"],
        )

        # 2. 签甲；断线重试同一 submission_id
        r1, dup1 = self.submit_signback(
            pid, signer_id="EXT-YD-01", plot_code="JIA", measured_area_mu=10,
            completion="complete", submission_id="jia-sign-001",
            signed_at="2026-12-01T10:05:00",
        )
        r1b, dup1b = self.submit_signback(
            pid, signer_id="EXT-YD-01", plot_code="JIA", measured_area_mu=10,
            completion="complete", submission_id="jia-sign-001",
            signed_at="2026-12-01T10:05:00",
        )
        step(
            "甲点签回 + 断线重试",
            dup1 is False and dup1b is True and r1["receipt_id"] == r1b["receipt_id"]
            and len(self.get_package(pid)["receipts"]) == 1,
            f"首条回执 {r1['receipt_id']}；重试返回同一回执且 duplicate=true，包内回执仍为 1 条",
            receipt_id=r1["receipt_id"], duplicate_retry=dup1b,
        )

        # 3. 乙点边界更正（改录 V2）
        v2 = self.correct_boundary("YI", area_mu=18.6, note="乙点边界更正版：湿地北缘裁弯取直，18.6亩")
        step(
            "乙点边界改录更正 V2",
            v2["boundary_version_id"] == "BV-YI-V2" and v2["area_mu"] == 18.6,
            f"当前边界变为 {v2['boundary_version_id']}（18.6亩）；核验包仍冻结 BV-YI-V1（20亩）",
            new_version=v2["boundary_version_id"],
        )

        # 4. 另一站（清水河外站林雨）提交乙的旧范围签回：遇雨只走一半，实测 10 亩、部分
        rb, dupb = self.submit_signback(
            pid, signer_id="EXT-QS-02", plot_code="YI", measured_area_mu=10,
            completion="partial", submission_id="yi-oldscope-partial-001",
            note="按出件文件 BV-YI-V1 旧边界踏勘，遇雨仅走完一半，实测约10亩，待雨停补测",
            signed_at="2026-12-01T11:20:00",
        )
        step(
            "另一站提交乙旧范围部分签回",
            dupb is False and rb["boundary_version_id"] == "BV-YI-V1"
            and rb["completion"] == "partial",
            f"回执 {rb['receipt_id']} 锚定 {rb['boundary_version_id']}（旧范围20亩），"
            "本次实测10亩，地块状态=待补测",
            receipt_id=rb["receipt_id"],
        )

        # 5. 用更正后 V2 冒充原包范围 → 必须拒绝
        try:
            self.submit_signback(
                pid, signer_id="EXT-QS-02", plot_code="YI", measured_area_mu=18.6,
                completion="complete", boundary_version_id="BV-YI-V2",
                submission_id="yi-newscope-fake-001",
            )
            rejected_ok = False
            reject_msg = "V2 签回应被拒绝但未拒绝"
        except VerificationError as exc:
            rejected_ok = exc.status_code == 409
            reject_msg = exc.message
        step("更正后范围冒充原包范围被拒", rejected_ok, reject_msg)

        # 6. 非指定人员提交 → 403
        try:
            self.submit_signback(
                pid, signer_id="EXT-TMP-99", plot_code="JIA", measured_area_mu=10,
                completion="complete",
            )
            auth_ok = False
            auth_msg = "非指定人员应被拒绝"
        except VerificationError as exc:
            auth_ok = exc.status_code == 403
            auth_msg = exc.message
        step("非本单位指定外站人员被拒", auth_ok, auth_msg)

        # 7. 恢复组对无争议甲10亩办理实质验收（此时乙仍待补测、整包未齐备）
        acc_a, dup_acc_a, log_a = self.accept_restoration(
            restoration_id=4, operator="植被恢复组孙建平",
        )
        recon = self.reconcile(pid)
        yi_view = next(p for p in recon["plots"] if p["plot_code"] == "YI")
        step(
            "甲10亩先行实质验收并回填栖息地记录",
            acc_a["result"] == "通过" and acc_a["accepted_area_mu"] == 10
            and acc_a["package_return_complete"] is False
            and acc_a["first_acceptance_before_package_complete"] is True
            and log_a is not None and log_a["环节"] == "恢复验收回填",
            f"甲点验收 {acc_a['accepted_area_mu']:g} 亩（{acc_a['acceptance_id']}）；"
            "乙仍待补测，甲不须等回包齐备，结果已回填栖息地评估#4接续办理记录",
            acceptance_id=acc_a["acceptance_id"],
            habitat_log_id=log_a["记录编号"] if log_a else None,
        )

        # 8. 乙未完整签认 → 验收被驳回
        try:
            self.accept_restoration(restoration_id=5, operator="植被恢复组孙建平")
            accept_b_ok = False
            accept_b_msg = "乙点验收应被驳回"
        except VerificationError as exc:
            accept_b_ok = exc.status_code == 409
            accept_b_msg = exc.message
        step("乙待补测时验收被驳回（未签认面积不得验收）", accept_b_ok, accept_b_msg)

        # 9. 外站对整包出具结论（部分回传）
        con1 = self.issue_conclusion(pid, signer_id="EXT-DD-03", note="两站分头回传，乙待雨停补测")
        step(
            "出具整包结论（部分回传）",
            con1["verdict_code"] == "partial" and set(con1["covers_plot_codes"]) == {"JIA", "YI"},
            f"{con1['conclusion_id']} 覆盖整包两地块：{con1['verdict'][:60]}…",
            conclusion_id=con1["conclusion_id"],
        )

        # 10. 雨停后在原包内接续乙点补测并完整签认（仍锚定 V1）
        rc, dup_c = self.continue_unfinished_plot(
            pid, "YI", signer_id="EXT-QS-02", measured_area_mu=20,
            completion="complete", submission_id="yi-continue-rainstop-001",
            note="雨停后在原核验包内接续乙点剩余测量，按出件 BV-YI-V1 边界完成全块实测",
            signed_at="2026-12-02T09:30:00",
        )
        rc_retry, dup_c_retry = self.continue_unfinished_plot(
            pid, "YI", signer_id="EXT-QS-02", measured_area_mu=20,
            completion="complete", submission_id="yi-continue-rainstop-001",
        )
        step(
            "雨停后原包内接续乙点并完整签认（重试幂等）",
            rc["boundary_version_id"] == "BV-YI-V1" and rc["kind"] == "continuation"
            and dup_c is False and dup_c_retry is True
            and self.reconcile(pid)["all_plots_complete"],
            f"接续回执 {rc['receipt_id']} 锚定 BV-YI-V1 实测20亩；重试同键返回同一回执",
            receipt_id=rc["receipt_id"],
        )

        # 11. 再次导入乙的旧签回（同内容）→ 只记一次
        rb2, dup_b2 = self.submit_signback(
            pid, signer_id="EXT-QS-02", plot_code="YI", measured_area_mu=10,
            completion="partial",
            note="按出件文件 BV-YI-V1 旧边界踏勘，遇雨仅走完一半，实测约10亩，待雨停补测",
            signed_at="2026-12-01T11:20:00",
        )
        yi_receipts = self.get_package(pid)["plots"][1]["receipts"]
        step(
            "乙旧签回文件重复导入只记一次",
            dup_b2 is True and rb2["receipt_id"] == rb["receipt_id"]
            and len(yi_receipts) == 2,  # 原始 partial + 雨停 continuation complete
            f"重复导入命中指纹 {rb['content_fingerprint'][:19]}…，乙未新增重复回执",
            duplicate=dup_b2,
        )

        # 12. 整包齐备后再次出具结论
        con2 = self.issue_conclusion(pid, signer_id="EXT-DD-03")
        step(
            "回包齐备后出具整包结论",
            con2["verdict_code"] == "complete",
            f"{con2['conclusion_id']}：{con2['verdict'][:60]}…",
            conclusion_id=con2["conclusion_id"],
        )

        # 13. 乙恢复记录按旧包范围 20 亩验收（保留边界更正警示）
        acc_b, dup_acc_b, log_b = self.accept_restoration(
            restoration_id=5, operator="植被恢复组孙建平",
        )
        step(
            "乙按出件旧范围20亩验收（旧签回仅作当时范围证据）",
            acc_b["result"] == "通过" and acc_b["accepted_area_mu"] == 20
            and acc_b["boundary_changed_after_export"] is True
            and "BV-YI-V2" in acc_b["boundary_scope_note"]
            and log_b is not None,
            f"乙验收 {acc_b['accepted_area_mu']:g} 亩，明确不溯及更正版 BV-YI-V2；回填栖息地记录",
            acceptance_id=acc_b["acceptance_id"],
        )

        final_recon = self.reconcile(pid)
        all_traced = all(
            r["boundary_version_id"] == p["snapshot"]["boundary_version_id"]
            for p in self.get_package(pid)["plots"]
            for r in p["receipts"]
        )
        step(
            "包内每笔测量均可回到出件边界",
            all_traced and final_recon["totals"]["signed_verifiable_area_mu"] == 30,
            f"甲10 + 乙20 = 可验签认面积 {final_recon['totals']['signed_verifiable_area_mu']:g} 亩；"
            "V2 仅出现在被拒尝试与当前边界台账中",
        )
        return {
            "package_code": pkg["package_code"],
            "package_id": pid,
            "steps": steps,
            "all_passed": all(s["ok"] for s in steps),
            "reconciliation": final_recon,
            "habitat_records": store.find("habitat", 4).get("接续办理记录", []),
        }


def _scaled_ring(geometry: dict[str, Any], factor: float) -> dict[str, Any]:
    """以环中心为基准对多边形做确定性缩放，生成与旧版不同的示意边界。"""
    ring = geometry["coordinates"][0]
    xs = [point[0] for point in ring[:-1]]
    ys = [point[1] for point in ring[:-1]]
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    scaled = [
        [round(cx + (x - cx) * factor, 7), round(cy + (y - cy) * factor, 7)]
        for x, y in ring
    ]
    return {"type": "Polygon", "coordinates": [scaled]}


# 模块级单例：路由与测试共用同一领域状态
verification_service = VerificationPackageService()
