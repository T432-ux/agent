# Apex 统一配置前端交接说明

> 2026-11-03：本文保留 schema v1 的历史接入说明。解耦版本 Core schema 已为 3，
> Camera/Tool 字段、revision、保存和应用改用独立接口；请先阅读
> [配置解耦前端 API](APEX_MODULE_CONFIG_FRONTEND_API.md)，勿照旧相机/工具示例向新版 Core 写入。

文档版本：1.9
更新时间：2026-09-15
Backend Schema：v1
运行时基线：Pro 当前分支、Gento Apex_Deploy `v1.0.6.99g`、Apex_Tools `1.0.7.83dex`

## 1. 接入目标

Backend 将客户常用配置统一管理在：

```text
/home/<实际安装用户>/.tj_config/apex-core/config.yaml
```

前端不能直接覆盖 `/etc/apex/apex.env`，也不能提交 ROS YAML 文件名或任意参数路径。前端只处理 Backend 返回的逻辑字段和 JSON Schema；Backend 负责校验、臂型路由、数值归一化、原子保存、运行时 YAML 生成、模块重启和失败恢复。

生产环境的六个模块均运行在统一 Docker Compose project。客户目录挂载为
`/config`；每次模块 restart 都会重新解析 `apex.env + current runtime.env` 并强制
重建目标容器，前端无需感知 Docker mount，也无需要求客户重新安装 DEB。
前端修改存储路径时使用 Schema 返回的 `storage.bag_storage_root`，不要直接修改
`apex.env`。该字段 apply 会影响 `teleop`、`camera` 和 `backend`，仍须走既有安全检查和
二次确认流程。

Pro 数据录制白名单使用 `recording.pro.allowed_topics` 和
`recording.pro.global_topics`。前端必须从实时 Schema 生成数组编辑器；`global_topics`
必须是 `allowed_topics` 子集。修改后 `affected_modules=["teleop"]`，详细合同见
[API_UPDATE_20260915_pro_recording_topic_whitelist.md](api_updates/API_UPDATE_20260915_pro_recording_topic_whitelist.md)。

同一根目录下的 `state.json` 与 `generated/current/runtime.env` 也由 Backend 使用。
前端不得再读取或写入旧的 `~/.tj_config/apex`。DDS Apply 返回后 Backend 会短暂
断开；前端应自动重连，重新 GET Config，并以 `pending_restart=[]` 且
`applied_revision==revision` 作为完成条件。

## 2. 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/v1/config` | 当前配置、当前臂型、revision、待重启模块 |
| `GET` | `/api/v1/config/schema` | 当前平台/臂型的 Draft-07 JSON Schema |
| `POST` | `/api/v1/config/validate` | 只验证和预览，不保存、不重启 |
| `PATCH` | `/api/v1/config` | 原子保存并生成运行时 revision，不重启 |
| `GET` | `/api/v1/config/apply-readiness` | 查询待应用模块及机器人安全门禁状态 |
| `POST` | `/api/v1/config/apply` | 客户确认后应用当前 revision |
| `GET` | `/api/v1/config/history` | 查询历史 revision |
| `POST` | `/api/v1/config/rollback` | 将历史配置恢复为一个新 revision |

成功响应统一为 `{"ok":true,"data":{}}`。

## 3. 前端标准流程

1. 页面打开先 GET Schema，再 GET Config。
2. 使用 Config 当前值填表，不能用前端硬编码默认值回写。
3. 保存前调用 validate，展示影响模块和错误。
4. validate 成功后用同一 payload 调用 PATCH。
5. 显示 `pending_restart`，持续查询 apply-readiness；只有 `ready=true` 才允许客户确认应用。
6. `ready=false` 时按 `blockers[].code/message` 提示，不得绕过门禁直接重试 apply。
7. DDS、ROS Domain 等修改会使 Backend 在响应发送后重启；页面应显示“正在重新连接”，然后重新握手并读取配置。

## 4. GET Config 关键字段

```json
{
  "ok": true,
  "data": {
    "schema_version": 1,
    "revision": 23,
    "applied_revision": 22,
    "active": {
      "robot_platform": "pro",
      "robot_model": "pro_m6s_696_new",
      "arm_model": "m6s_696"
    },
    "config": {},
    "active_profile": {},
    "pending_restart": ["teleop"]
  }
}
```

- `config`：完整持久化配置。
- `active_profile`：当前平台、当前臂型 profile 的便捷视图。
- `revision`：当前已保存版本。
- `applied_revision`：全部相关模块已成功应用的版本。
- 两者不同或 `pending_restart` 非空，表示已保存但未完全生效。

## 5. 当前臂型路由

以 `pro_m6s_696_new` 为例，提交：

```json
{"active_profile":{"teleop":{"arm_length_scale":1.05}}}
```

Backend 自动写入：

```text
profiles.pro.m6s_696.teleop.arm_length_scale
```

前端不得拼接 `robot_param_m6s_696.yaml`，也不得直接提交任意 profile 路径。每次写请求必须带页面读取时的 `expected_robot_model`；型号已变化时 Backend 返回 409，防止 PD、Home、QP 写错臂型。

Gento 同样使用 `active_profile` 路由：`Gento_luna_v2`、`Gento_luna_v3_615`、
`Gento_luna_v3_680`、`Gento_luna_v3_750`、`Gento_skye_v1`、`Gento_skye_v2_920` 分别保存独立的
Robot IP、左右臂 PD、机身 PD、末端工具动力学参数、PD 指令周期、速度比例和
加速度比例。前端不需要知道 `robot_param_luna_v2.yaml` 或
`robot_param_skye_v1.yaml`；切换型号后必须重新读取 Schema 和 Config。

Gento 当前可编辑字段：

| 路径（相对 `active_profile.robot_control`） | 类型/长度 | 单位或范围 | 生效模块 |
|---|---:|---|---|
| `robot_ip` | IPv4 string | 合法 IPv4 | Robot |
| `pd_cmd_cycle_time_ms` | integer | 1–1000 ms | Robot |
| `publish_cmd_pos_debug` | boolean | true/false | Robot |
| `check_cmd_timestamp` | boolean | true/false | Robot |
| `impedance.left.k/d` | number[7] | 非负 | Robot |
| `impedance.right.k/d` | number[7] | 非负 | Robot |
| `impedance.body.k/d` | number[6] | 非负 | Robot |
| `tool_parameters.left/right` | number[10] | 按 Schema 顺序 | Robot |
| `speed_ratio` | integer | 1–100 % | Robot |
| `accel_ratio` | integer | 1–100 % | Robot |

关节名称、`mode1_targets`、`mode3_targets` 和支持的控制模式数组仍由 Gento
出厂配置提供，本期不开放给前端修改，避免破坏控制拓扑。

切换平台/型号与编辑 `active_profile` 必须分两次：先保存型号，重新获取 Schema/Config，再编辑新型号 profile。

命名支架的肩宽和高度由 Backend 按型号计算，Schema 标记为只读。切换到
`*_user` 型号时，必须在同一个 `deployment` patch 中提交
`stand.shoulder_width_m` 和 `stand.height_m`，单位均为 m。

### 5.1 相机槽位

`camera.slots` 固定包含 `head_left`、`head_right`、`wrist_left`、
`wrist_right`。每路提供：

- `enabled:boolean`：关闭时 Backend 生成 `source:none`；重新打开时恢复安装配置中
  的 CSI/V4L2 source，前端不提交设备编号；
- `flip_180:boolean`：映射 GMSL `flip_method`，控制旋转 180°。

至少保留一路启用。相机字段保存后 `affected_modules=["camera"]`，apply 时重启
Camera。

前端必须以 `GET /api/v1/config` 返回值和 Schema 的 `default` 渲染初始状态，不要
自行假定四路均翻转。旧配置缺少该字段时，Backend 会按已安装平台/腕部相机类型
补齐正确的挂载方向。

## 6. validate 和 PATCH 请求

```json
{
  "base_revision": 23,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "active_profile": {
      "robot_control": {
        "impedance": {
          "left": {"k": [6, 6, 6, 5, 3, 2, 2]}
        }
      },
      "teleop": {
        "use_incremental_control": true,
        "arm_length_scale": 1.05
      }
    }
  }
}
```

JSON 的 `6` 和 `6.0` 都是 number。Backend 根据 `x-runtime-type: float64` 生成 ROS double；字符串 `"6.0"` 会被拒绝。

PATCH 只提交变化字段。值为 `null` 表示恢复当前 Backend 版本的出厂默认值，不表示写入 YAML null。

validate 响应包含：

```json
{
  "valid": true,
  "changed_paths": [
    "profiles.pro.m6s_696.robot_control.impedance.left.k"
  ],
  "affected_modules": ["robot"],
  "restart_required": ["apex-robot.service"],
  "warnings": []
}
```

### 6.1 Gento 修改示例

```json
{
  "base_revision": 23,
  "schema_version": 1,
  "expected_robot_model": "Gento_skye_v1",
  "patch": {
    "active_profile": {
      "robot_control": {
        "robot_ip": "6.6.7.190",
        "pd_cmd_cycle_time_ms": 2,
        "impedance": {
          "left": {
            "k": [3, 3, 2.4, 2.4, 1.8, 1.8, 1.8],
            "d": [0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18]
          }
        },
        "speed_ratio": 100,
        "accel_ratio": 100
      }
    }
  }
}
```

上述 PATCH 只更新 Skye profile；Luna 的参数不会变化。保存成功后
`pending_restart` 包含 `robot`，必须由客户确认后再调用 apply。

### 6.2 DM Tool 修改示例

```json
{
  "base_revision": 24,
  "schema_version": 1,
  "expected_robot_model": "Gento_skye_v1",
  "patch": {
    "tools": {
      "dm": {
        "left_can_interface": "can0",
        "right_can_interface": "can1",
        "rx_frames_per_cycle": 32,
        "kp": 3.0,
        "kd": 0.12,
        "motor1_min_position": 0.0,
        "motor1_max_position": 1.6
      }
    }
  }
}
```

前端只使用 Schema 中的小写逻辑字段。Backend 会在运行时转换为 Apex_Tools
所需的 `Motor1_min_pos`、`Motor1_max_pos` 等键；前端不要提交这些 ROS 键名。

## 7. 应用与安全顺序

应用前先查询：

```http
GET /api/v1/config/apply-readiness
```

机器人或遥操配置只有同时满足以下条件才返回 `ready=true`：Robot service
未运行，或 Robot service 正常且 `current_mode=0`、joint input=idle、IK
input=idle、Go Home 未运行、回放未运行、关节速度反馈新鲜，并且所有关节速度
连续至少 1 秒不超过 0.02 rad/s。Tool 配置要求先停止 Tool service。Camera
等非运动配置不依赖机器人状态。

典型阻断响应：

```json
{
  "ok": true,
  "data": {
    "revision": 24,
    "modules": ["teleop"],
    "ready": false,
    "blockers": [{
      "code": "robot_moving",
      "message": "Robot joint velocity has not remained below the safety threshold"
    }],
    "checked_modules": ["teleop"],
    "state": {}
  }
}
```

前端准备动作是先停止轨迹/Go Home，将 joint input、IK input 和 Robot mode
依次切到 0，等待 readiness 变为 true。Backend 会在 apply 时再次检查；GET
readiness 只是预览，不能当成授权缓存。

```http
POST /api/v1/config/apply
Content-Type: application/json

{"revision":24,"confirm":true}
```

- `confirm` 必须明确为 true。
- 安全门禁不通过时返回 `423 robot_busy`，不会切换运行时 revision，也不会重启模块。
- PATCH/rollback 只生成候选文件；`generated/current` 在 apply 前保持上一份已应用
  revision，避免意外服务重启绕过客户确认。
- Robot 参数变化时先停止 Teleop，再重启 Robot，最后恢复 Teleop。
- Camera、Tool 按固定 Compose service 白名单重启；前端不能提交 unit、容器名或
  Compose 参数。
- 模块失败时切回上一份已应用的 `generated/current`，并尝试以旧参数恢复。
- Backend 自身需要重启时安排在 HTTP 响应发送后；前端需要自动重连。

## 8. Schema 扩展字段

| 字段 | 前端行为 |
|---|---|
| `title`、`description` | 标题和帮助说明 |
| `enum`、`enumNames` | 枚举值和中文显示名 |
| `minimum`、`maximum` | 输入约束，Backend 仍会复检 |
| `minItems`、`maxItems` | 固定长度数组 |
| `x-unit` | 单位 |
| `x-runtime-type` | 运行时类型提示，不要转成字符串 |
| `x-restart-modules` | 影响模块提示 |
| `x-danger-level` | `normal`、`high`，以后可增加 `safety-critical` |
| `x-active-model-scoped` | 属于当前臂型 |
| `x-field-version` | 字段首次出现的 schema version |
| `x-models-by-platform` | 按当前平台过滤机器人型号选项 |
| `x-read-only` | 只展示，不允许编辑或回写 |
| `x-order` | 子字段稳定展示顺序 |
| `x-item-labels` | 固定长度数组各项标签；Gento BodyJoint1..6 是稳定序号标签 |
| `default` | 当前 Backend 版本的出厂默认值；仅用于“恢复默认”预览，页面当前值仍以 GET Config 为准 |

前端必须忽略不认识的 `x-*` 字段，不能因 Backend 增加 UI 元数据而打不开页面。

## 9. 新增参数和版本兼容

### Backend 升级、旧配置

- 配置含整数 `schema_version`。
- Backend 用连续迁移函数执行 `v1 → v2 → v3`，不跨版本猜测。
- 同一 schema 中缺失的既有字段由 Backend 默认值补齐，已有客户值优先。
- 新增任何会持久化的配置字段都必须提升 schema version；只增加标题、说明等 UI 元数据时可以不升版本。
- 历史 revision 保存在 `history`，deb 升级不覆盖 `config.yaml`。
- 无版本旧配置的未知内容移入 `extensions.legacy_unversioned`，不静默删除。

### 旧 Backend、未来配置

文件 schema version 高于 Backend 支持版本时拒绝写入，要求先升级 Backend。禁止旧 Backend 降级保存，否则会丢失新参数。

### 新 Backend、旧前端

- 每次打开页面重新获取 Schema。
- 写请求携带 `schema_version`；不匹配返回 409，重新读取。
- PATCH 未出现字段保持不变，旧前端不会删除新字段。
- 旧 schema 缺失字段由 migration/default 补齐，不能由前端猜默认值。

### 并发页面

PATCH 必须带 `base_revision`。两个页面同时基于 revision 23 修改时，只有第一个成功；第二个收到 `409 revision_conflict`，必须重新读取并让用户确认，不能自动覆盖。

### 字段改名、单位或含义变化

1. 提升 schema version。
2. 新增新字段，旧字段保留至少一个兼容周期并标记 `deprecated: true`、`x-replaced-by`。
3. Migration 将旧值明确转换到新字段。
4. 前端优先显示新字段，但仍能查看旧 revision。

同一 schema version 内不允许改变字段含义、单位或数组顺序。

## 10. 错误处理

| 状态 | 含义 | 前端处理 |
|---|---|---|
| 400 | 类型、范围、数组长度、交叉约束或未知字段错误 | 定位 `detail.errors[].path` |
| 401 | 仅 token 模式：写 token 缺失或错误 | 重新获取部署凭据，不循环重试 |
| 409 | revision/schema/model 冲突，或已有配置写操作进行中 | 重新读取；操作繁忙时短暂等待后由用户重试 |
| 413 | 配置请求超过 256 KiB（可部署配置） | 只发送变化字段，禁止拆包绕过一次事务 |
| 423 | Robot/Teleop/Tool 应用安全条件不满足 | 显示 blockers，完成安全准备后重新检查 |
| 503 | 仅 token 模式下 token 未配置，或应用失败并尝试恢复旧运行时 | 禁止写入；提示部署人员修复或展示恢复结果 |

`detail.errors` 始终按数组处理；revision/model/schema 冲突的当前值位于
`detail.context`，例如 `{"current_revision":25}`。

错误示例：

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "Configuration validation failed",
    "errors": [{
      "path": "profiles.pro.m6s_696.robot_control.tool_parameters.left",
      "code": "array_length",
      "message": "必须包含 10 项"
    }]
  }
}
```

## 11. 写接口鉴权

当前现场默认是 `unsecured`，PATCH、apply、rollback 不发送 token。只有设备显式
配置为 token 模式时，三个写接口才必须携带：

```http
X-Apex-Config-Token: <token>
```

GET 和 validate 不需要 token。Schema 的 `security_mode`：

- `token`：已启用 token。
- `writes-disabled`：token 缺失或不符合 43–128 位 base64url/hex 格式；所有写接口返回 503，前端必须禁用保存、应用和回滚。
- `unsecured`：当前默认；`APEX_CONFIG_ALLOW_UNSECURED_WRITES=1`；三个写接口不读取 token
  Header，前端必须保持写入口可用。423/409/413、revision 和失败恢复不变。

安装脚本仍会生成 32 个随机字节并以 64 位 hex 保存到
`/etc/apex/apex.env`；文件权限为 `root:<安装用户组> 0640`，安装日志不打印
token。该 token 是显式启用 token 模式时的回退能力；当前局域网前端无需读取、
保存或发送。未来启用 token 模式后，通过现场配对/运维人员带外取得 token，并存入系统凭据库或仅
保存在进程内存；不能写入 URL、localStorage、普通配置文件、日志或错误上报。
升级时已有合规 token 保持不变；旧版弱 token 会被安装器安全轮换，前端需重新
配对。
当前 HTTP 方案只适用于受信任、隔离的现场局域网；平台化或跨不可信网络必须在
设备认证之外增加 TLS、用户身份、权限和审计。

## 12. 当前运行时映射

| 配置 | 生成文件 | 使用模块 |
|---|---|---|
| Robot IP、K/D、工具动力学 | `robot_control.yaml` | Pro Robot |
| Robot IP、双臂/机身 PD、工具动力学、周期/比例 | `robot_control.yaml` | Gento Luna/Skye Robot |
| 增量模式、臂长比例、Home | `teleop.yaml` | Pro Teleop/Planner |
| QP 权重、IK Task Cost | `qp_controller.yaml`、`qp_ik_tasks.yaml` | Pro QP |
| Camera、编码、WebRTC、录像 | `camera.yaml` | GMSL Camera |
| DM 参数 | `dm_gripper.yaml` | `gento-apex-tool` DM Gripper |
| 平台、型号、支架、ROS/DDS | `runtime.env` | Apex Compose 服务 |

Runtime Image 与版本化 ROS release 为只读发布物。`runtime.env` 不包含 Host 或
Container 专属绝对配置路径；Backend/容器入口分别派生路径。Camera 的 CSI/V4L2
source 也由 Backend 按 `compute_platform + wrist_camera` 生成，前端只提交 Schema
暴露的 `enabled/flip_180`。
`deployment.compute_platform` 为 `readOnly:true`，由 Humble/Orin 或 Jazzy/Thor
DEB 决定；前端只展示，不提供编辑入口。即使绕过 Schema 直接 PATCH 为另一平台，
Backend 也会以 `400 invalid_request` 拒绝。

Gento Robot 映射以 Apex_Deploy `v1.0.6.99g` 为基线：Backend 的
`robot_service.launch.py` 先加载该版本的 Luna/Skye 出厂 YAML，再以后加载的
`APEX_ROBOT_CONFIG_FILE` 覆盖可配置项；关节名称和控制模式拓扑仍由出厂 YAML
提供，前端不能修改。

Tool 映射以 Apex_Tools `1.0.7.83dex` 为基线。运行时同时导出通用别名
`APEX_TOOL_CONFIG_FILE` 和该版本原生读取的 `APEX_DM_GRIPPER_CONFIG`。生成的
DM YAML 保持真实节点名、`rx_frames_per_cycle` 以及区分大小写的
`Motor1_*` / `Motor2_*` 键，因此无需修改 Apex_Tools 源码。

## 13. 前端验收清单

- 切换臂型后重新取 Schema，PD/QP 不串到旧臂型。
- 输入整数 0 后 ROS double 输出为 0.0。
- 数组少一项时定位字段且不能保存。
- 两页面同时保存时正确处理 409。
- PATCH 后不自动重启；显示影响模块并二次确认。
- apply 导致 Backend 重启时自动重连。
- Backend 升级 schema 新增字段后，旧前端修改其他字段不会删除它。
- 未知 `x-*` 属性不影响页面渲染。
- `security_mode=token` 时写请求带 Header，日志不泄露 token。
- `security_mode=writes-disabled` 时三个写入口全部不可操作。
- `security_mode=unsecured` 时不要求 token，但仍完整处理 423、409、413。
- Robot/Teleop apply 在任一控制源非 idle、反馈过期或机器人运动时被 423 阻止。
- Tool service 未停止时 Tool apply 被 423 阻止。
- 两个写操作同时触发时只有一个进入，另一个得到 409，不发生交叉覆盖。
- 超过配置 body 上限时得到 413，Backend 不保存 revision。
- 模块状态 `runtime=docker-compose` 时继续沿用模块 ID；`service` 只是兼容字段。
- restart 后 `container_health=starting` 时继续轮询，不能立即报失败。

模块运行时字段、容器状态映射与升级回滚合同详见
[API_UPDATE_20260911_docker_module_runtime.md](api_updates/API_UPDATE_20260911_docker_module_runtime.md)。
