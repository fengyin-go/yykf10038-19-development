# 生态巡护协同台

保护站、巡护员和管理局协同记录巡护路线、上报动植物观测、跟踪违法线索、评估栖息地变化并进行年度统计归档。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 巡护路线 | `patrol_route` | 路线 | 路线名称、覆盖区域、路线长度 |
| 物种观测 | `observation` | 观测记录 | 观测物种、观测数量、发现位置 |
| 违法线索 | `illegal_clue` | 线索 | 线索编号、违法类型、发现地点 |
| 栖息地评估 | `habitat` | 评估记录 | 评估区域、植被覆盖率、水源情况 |
| 红外相机 | `camera_trap` | 相机 | 相机编号、安装位置、安装日期 |
| 样本采集 | `sample` | 样本 | 样本编号、样本类型、采集地点 |
| 突发事件 | `incident` | 事件 | 事件类型、发生地点、发生时间 |
| 社区共管 | `community` | 共管记录 | 社区名称、共管区域、共管事项 |
| 装备管理 | `equipment` | 装备 | 装备名称、型号规格、配备人员 |
| 培训管理 | `training` | 培训记录 | 培训主题、培训对象、培训日期 |
| 气象记录 | `meteorology` | 气象数据 | 记录站点、气温、降水量 |
| 防火监测 | `fire_prevention` | 监测记录 | 监测区域、监测方式、火险等级 |
| 访客管理 | `tourism` | 访客 | 访客姓名、到访日期、到访区域 |
| 科研合作 | `research` | 合作项目 | 项目名称、合作单位、研究方向 |
| 种质保存 | `seed_bank` | 保存记录 | 物种名称、采集地点、采集数量 |
| 资金使用 | `funding` | 资金单 | 资金编号、资金来源、拨付金额 |
| 年度报告 | `report` | 报告 | 报告年份、报告类型、报告内容 |
| 志愿者管理 | `volunteer` | 志愿者 | 姓名、专业背景、服务领域 |
| 疫病监测 | `disease` | 监测记录 | 监测物种、疑似症状、样本送检 |
| 植被恢复 | `restoration` | 恢复记录 | 恢复区域、恢复面积、种植物种 |

## 外站核验包（栖息地评估 → 外站签回 → 植被恢复验收回填）

栖息地评估可把「评估地块清单」导出为外站核验包文件，外站调查员在现场按出件边界实测签回；
植被恢复组在「植被恢复」列表页（或独立的**外站核验包**工作台 `/verification`）核对包内实际签认面积，
按地块办理实质验收，并把验收结果回填到栖息地评估的「接续办理记录」。

任务脚本内置种子场景（栖息地评估 `#4`、恢复记录 `#4` 甲点 10 亩 / `#5` 乙点 20 亩）：

1. 导出核验包：甲点 10 亩（`BV-JIA-V1`）、乙点 20 亩（`BV-YI-V1`），出件即冻结边界几何与 `sha256` 快照；
2. 甲点由指定外站人员周岭（`EXT-YD-01`）完整签认；断线后用同一 `submission_id` 重试，幂等只记一次；
3. 乙点边界改录更正为 `BV-YI-V2`（18.6 亩），但已出件包快照仍是 `BV-YI-V1`（20 亩）；
4. 另一站清水河外站林雨（`EXT-QS-02`）按乙的**旧范围**提交遇雨半测签回（实测 10 亩，`partial`，状态待补测）；
5. 以更正版 `BV-YI-V2` 冒充原包范围的签回返回 `409` 并记入被拒尝试；未指定人员（`EXT-TMP-99`）提交返回 `403`；
6. 恢复组对无范围争议、已完整签认的甲 10 亩先行实质验收（不等整包齐备），结果回填栖息地 `#4` 接续办理记录；
7. 乙仍待补测时验收恢复记录 `#5` 返回 `409`（未签认面积不得作为已验收），并留驳回记录；
8. 外站负责人（`EXT-DD-03`）对同一次派出的整包两地块出具结论（先 `partial`，齐备后 `complete`）；
9. 雨停后在**原核验包**内对乙点接续补测（同一 `package_id`，锚定 `BV-YI-V1` 完整签认 20 亩），重试幂等、不新建包；
10. 乙旧签回同内容再次导入按内容指纹去重；乙最终按出件旧范围 20 亩验收，回执明确 `BV-YI-V2` 更正范围不溯及。

核心不变量与实现位置：

- 领域规则全部在 `backend/app/services/verification_service.py`（`VerificationPackageService`），路由在 `backend/app/routers/verification.py`；
- 边界快照不可变：导出时深拷贝当前边界版本（版本号/面积/GeoJSON/哈希），签回只接受包内快照版本；边界更正只追加新版本；
- 幂等：`submission_id`（断线重试键）+ 内容指纹（包/地块/签人/边界版本/面积/完成情况/备注）两层去重；
- 授权：仅名册中 `designated=true` 的本单位外站人员可签回、出具结论；
- 验收：按地块对账，`complete` 签认才形成可验面积；验收面积不得超过包内实际签认面积；通过/驳回均写入栖息地 `接续办理记录`；
- 通用动作 `POST /api/restoration/{id}/actions {"action":"确认验收"}` 对关联核验地块的恢复记录同样强制执行上述核对。

主要接口（主前缀 `/api/verification`，另挂载别名 `/api/external-verification`、`/api/external_verification`）：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /personnel` | 指定外站人员名册 |
| `GET /plots` | 地块台账与边界版本历史 |
| `POST /plots/{code}/boundary-corrections` | 登记边界更正新版本（不回写已出件包） |
| `POST /packages/export` | 从栖息地评估导出核验包并冻结快照 |
| `GET /habitat/{id}/export-package` | 一步导出并下载核验包 JSON 文件 |
| `GET /packages` / `GET /packages/{id}` | 包列表 / 包详情与对账 |
| `GET /packages/{id}/file` | 下载出件时核验包清单文件 |
| `POST /packages/{id}/signbacks` | 导入现场签回（幂等去重、授权与边界校验） |
| `POST /packages/{id}/plots/{code}/continue` | 雨停后原包内接续补测 |
| `POST /packages/{id}/conclusion` | 外站出具覆盖整包全部地块的结论 |
| `POST /acceptances` | 恢复组核对签认面积办理验收并回填栖息地记录 |
| `GET /habitat/{id}/continuation-records` | 栖息地接续办理记录 |
| `POST /scenario/run` | 一键执行上述 14 步脚本并返回逐步结果 |

验证方式：

```bash
cd backend
.venv/bin/python -m pytest tests/test_verification_package.py -q   # 24 个场景/规则用例
.venv/bin/python scripts/verify_scenario.py                        # 经 HTTP 走完整叙事的 22 项断言
```

前端入口：左侧导航「外站核验包」（`/verification`），或「植被恢复」列表页顶部的「外站核验包核对验收」面板；
工作台内「一键演练甲10亩/乙20亩脚本」可直接在页面上复现整条链路。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个业务模块的领域逻辑位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
