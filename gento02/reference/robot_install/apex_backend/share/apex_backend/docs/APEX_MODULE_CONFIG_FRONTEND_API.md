# Camera 和 Tool 配置解耦版本前端 API 对接说明

日期：2026-11-03。接收方：Apex 前端负责人。

本文按当前后端、Camera Provider、Tool Provider 源码描述**已实现的接口**，不是新增接口提案。
目标是让前端分别管理系统、Camera、Tool 三套配置，并正确处理保存、应用、历史恢复和运行状态。
示例地址为 `http://<设备主机>:8080`；所有 `/api/v1` 路径均相对此地址。
前端通过 Backend 访问 Provider，不直接执行宿主命令、不读写配置文件。

## 1. 接入变化和职责边界

| 页面 / 数据 | HTTP 根路径 | 配置归属 | 当前 schema_version |
| --- | --- | --- | ---: |
| 系统配置：机器人、遥操、公共 ROS、存储等 | `/api/v1/config` | Core | 3 |
| Camera 型号、接线、采集、编码、相机录像参数 | `/api/v1/modules/camera/config` | Camera 包 | 1 |
| Tool 类型、transport、驱动参数 | `/api/v1/modules/tool/config` | Tool 包 | 1 |

三套 revision、applied_revision、历史及应用操作**相互独立**。
Camera revision 5 和 Tool revision 5 没有先后或对应关系，不能复用 Core 的 revision。
Core schema 3 不能作为 Camera/Tool 请求的 schema_version。

版本字段也各有用途：HTTP 路径仍为 `/v1`；Core schema 的 `api_version` 当前是 `"1.0"`，
模块 schema 的 `api_version` 当前是 `"1"`；Provider 注册协议为 1；`provider_version` 是模块包版本。
不要用它们与前端版本、Deb 文件名进行字符串相等判断。

### 1.1 旧字段迁移

| 旧 Core 字段 / 行为 | 解耦后前端入口 |
| --- | --- |
| `camera.*`、`deployment.wrist_camera` | Camera 独立配置页，使用 Camera 原生参数树 |
| `deployment.tool_type` | Tool `config.tool_type` |
| `tools.dm.*` | Tool 对应 profile；旧 bridge 参数通常对应 `config.profiles.dm_bridge.*` |
| 从 Core 配置猜相机房间、视频地址 | Camera `GET config/runtime` |
| 根据 Tool 名字判断是否需要手套 | Tool runtime 的已应用能力；不在前端维护驱动判断表 |
| 修改相机参数后应用 Core | 保存并应用 Camera 自己的 revision |

**Robot 的 `active_profile.robot_control.tool_parameters.left/right` 继续归 Core。**
它表示机器人动力学中的工具质量、质心和惯量，不是 Tool 夹爪驱动参数。
Core 的联合录像存储配置也不等于 Camera 独立录像默认目录。

新版 Core 对旧字段返回 HTTP 422，示例：

```json
{
  "detail": {
    "code": "config_owner_moved",
    "message": "Camera configuration is owned by the independent Camera package",
    "errors": [],
    "context": {
      "config_url": "/api/v1/modules/camera/config"
    }
  }
}
```

Tool 的跳转地址相应为 `/api/v1/modules/tool/config`。
读取 `detail.context.config_url`，不要读取不存在的 `detail.config_url`。
混合提交“旧相机/工具字段 + 其他合法 Core 字段”也会整体拒绝，不会部分保存。

## 2. 新增接口清单

`{module}` 当前主要为 `camera`、`tool`；模块是否存在及支持什么操作由发现接口返回。

| 方法 | 路径 | 用途 | 配置 token | 运行影响 |
| --- | --- | --- | --- | --- |
| GET | `/api/v1/module-configs` | 发现独立配置 Provider | 不需要 | 不启动模块 |
| GET | `/api/v1/modules/{module}/config` | 读取候选配置及 revision | 不需要 | 不启动模块 |
| GET | `/api/v1/modules/{module}/config/schema` | 读取表单 schema、写入模式 | 不需要 | 不启动模块 |
| POST | `/api/v1/modules/{module}/config/validate` | 校验合并后的配置 | 不需要 | 不保存候选、不应用 |
| PATCH | `/api/v1/modules/{module}/config` | 保存候选配置 | token 模式需要 | 不重启模块 |
| GET | `/api/v1/modules/{module}/config/apply-readiness` | 查询应用阻塞条件 | 不需要 | 不启动模块 |
| POST | `/api/v1/modules/{module}/config/apply` | 应用当前候选 revision | token 模式需要 | 运行中可能重启该模块 |
| GET | `/api/v1/modules/{module}/config/history` | 查询当前和历史 revision | 不需要 | 不应用 |
| POST | `/api/v1/modules/{module}/config/rollback` | 历史内容恢复为候选 | token 模式需要 | 不应用、不重启 |
| GET | `/api/v1/modules/{module}/config/runtime` | 读取已应用配置的运行信息 | 不需要 | 不启动模块 |

这是“一条公共发现路由 + 每模块九项操作”。没有新增 `/config/save`、
`/config/lifecycle`、`/config/defaults`、`/config/diff`、应用任务查询或取消接口。
Provider 的内部能力 `lifecycle` 不代表存在同名 HTTP 配置路由。

Provider 普通 GET 可能初始化首次配置、补齐包升级后的默认字段或恢复中断应用的链接，
所以前端每次以返回的 revision 为准，不把 revision 永久缓存在本地。
这些读操作不会启动设备。

## 3. 发现、响应格式和鉴权

### 3.1 发现配置模块

```http
GET /api/v1/module-configs
```

示例：

```json
{
  "ok": true,
  "data": [
    {
      "module": "camera",
      "provider_api_version": "1",
      "state": "available",
      "provider_version": "1.0.2",
      "capabilities": ["read", "schema", "validate", "patch", "readiness", "apply", "history", "rollback", "runtime", "lifecycle"],
      "restart_on_context": ["deployment.ros."],
      "config_url": "/api/v1/modules/camera/config",
      "schema_url": "/api/v1/modules/camera/config/schema",
      "runtime_url": "/api/v1/modules/camera/config/runtime"
    }
  ]
}
```

这里只展示一个条目；实际可以同时返回 Camera、Tool 等多个 Provider。

| state / 情况 | 前端含义与处理 |
| --- | --- |
| `available` | 注册协议兼容；继续读取 schema/config，不代表模块运行或硬件健康 |
| `incompatible` | Provider 注册协议不支持，提示升级配套模块包 |
| `unavailable` | 注册存在但读取失败，展示 message；不要假装未安装 |
| 列表没有该模块 | 未注册独立配置 Provider；结合 Core schema 和模块状态判断兼容性 |
| 发现接口本身 404 | 可能为旧 Backend；核对 Core schema/OpenAPI，不能据此认定相机不存在 |
| 发现接口 503 | 控制通道不可用；展示服务错误，不回退覆盖旧配置 |

`capabilities` 是操作能力，`readiness` 对应 HTTP `/apply-readiness`，`patch` 对应 PATCH 根路径。
`restart_on_context` 是 Core 公共配置变化依赖，供说明使用，不要求前端据此自行重启模块。

`GET /api/v1/modules` 是**运行模块列表**，`GET /api/v1/module-configs` 是**配置 Provider 列表**。
两者不能互相替代：安装了可运行模块，不保证已安装兼容的独立配置 Provider。

### 3.2 响应格式

成功响应通常为 HTTP 200：

```json
{"ok": true, "data": {"module": "camera"}}
```

这是 envelope 结构示意，不是完整 snapshot。
`data` 可以是对象，也可以是发现列表、历史列表这样的数组。

配置 Provider 业务错误经网关转换为 HTTP 非 2xx 和 `{"detail": ...}`。
**HTTP 错误不保证带 `ok:false`，也不保证响应顶层有 `status_code`。**
HTTP 状态码用于判断成功/失败，`detail.code` 用于业务提示。

`GET /docs`、`GET /openapi.json` 可核对当前设备的 HTTP 路由。
通用网关在 OpenAPI 中的 payload/data 较宽泛，具体 Camera/Tool 表单结构仍需读取各自 config/schema，
不能只根据 Swagger 的通用 dict 定义生成型号参数表单。

### 3.3 配置鉴权

从相应 `GET config/schema` 的 `data.security_mode` 读取：

| security_mode | 前端处理 |
| --- | --- |
| `unsecured` | 配置写接口不要求 token，仍需遵守确认、revision 和安全门禁 |
| `token` | PATCH、apply、rollback 加 `X-Apex-Config-Token` |
| `writes-disabled` | 禁用写按钮，提示部署负责人配置写入凭据；读取和 validate 仍可用 |

token 模式请求头：

```http
Content-Type: application/json
X-Apex-Config-Token: <部署负责人提供的设备配置token>
```

不存在“读取明文配置 token”的前端 API。配置 token 也不是 ROS 凭据或通用用户登录 token。
现有模块 start/stop/restart 路由目前不检查这个配置 token；不要把配置鉴权扩展描述为所有 API 的统一鉴权。

浏览器跨域仍使用现有 CORS 配置。后端当前 `allow_credentials=false`，不要依赖 Cookie 携带配置凭据；
token 使用上述请求头。主机地址和端口取当前连接的设备，不固定为示例 IP。

## 4. 配置请求、返回与状态流程

### 4.1 读取候选快照

```http
GET /api/v1/modules/camera/config
```

以下 `config` 只节选编码字段；实际返回完整配置，不能将该节选当作完整默认配置：

```json
{
  "ok": true,
  "data": {
    "module": "camera",
    "schema_version": 1,
    "revision": 5,
    "applied_revision": 4,
    "provider_version": "1.0.2",
    "config": {
      "quad_csi_quickview": {
        "ros__parameters": {
          "outputs": {"h264_bitrate": 6000000}
        }
      }
    },
    "migration_notes": [],
    "pending_restart": ["camera"]
  }
}
```

| 字段 | 用途 |
| --- | --- |
| `module` | 配置所属模块 |
| `schema_version` | 本模块配置结构版本，写请求使用该值 |
| `revision` | 最新已保存候选版本；写请求的 `base_revision` 对比它 |
| `applied_revision` | 已应用版本；候选保存时不会自动变化 |
| `config` | 候选配置，表单初始值来源 |
| `pending_restart` | 已保存待应用模块，如 `["camera"]`、`["tool"]` |
| `provider_version` | Provider 包版本，仅供展示与排障 |
| `migration_notes` | 迁移来源与说明；可能包含诊断路径，不是前端文件操作入口 |
| `restored_from_revision` | 可能存在，表示候选来自哪一版历史 |

“有待应用配置”的判断：

```ts
const hasPending = snapshot.revision !== snapshot.applied_revision
  || snapshot.pending_restart.length > 0;
```

**本地未保存草稿**还需前端单独跟踪，不能与后端候选 revision 混为一项。

### 4.2 读取 JSON Schema

```http
GET /api/v1/modules/camera/config/schema
```

`data` 包含 `api_version`、`schema_version`、`schema`、`security_mode`。
`schema` 是模块 `config` 对象的 JSON Schema，不是外层 HTTP payload 的 schema。
Camera 当前声明 Draft-07。表单读取 `type`、`properties`、`enum`、`minimum/maximum`、
`readOnly`、数组约束等；默认值只作显示/明确恢复操作参考，不要拿出厂值覆盖已有快照。

Tool 完整 schema 的 `required` 不表示 PATCH 必须提交全部字段。后端先合并候选，再校验完整配置。
隐藏字段仍保留，仍参与完整配置校验。

### 4.3 validate 和 PATCH 的共同请求

```json
{
  "base_revision": 4,
  "schema_version": 1,
  "patch": {
    "quad_csi_quickview": {
      "ros__parameters": {
        "outputs": {"h264_bitrate": 6000000}
      }
    }
  }
}
```

- `base_revision` 来自最近读取的**该模块候选 revision**。
- 模块请求不需要 Core 的 `expected_robot_model`，也不需要额外的 `module` 字段。
- `patch` 相对 snapshot 的 `config` 根，不再嵌套一层 `config`。
- 使用递归对象合并；不是 RFC 6902 的操作数组，也不接受 dotted-key。
- 数组整体替换，不支持按下标局部更新。
- patch 及其递归对象不能是空对象；没有变化字段时前端直接跳过提交。
- 不提交只读/未知字段。JSON 数值发送 number，布尔发送 boolean，不发送数值字符串。
- **模块 API 的 null 不表示恢复默认或删除字段。** 不照搬旧 Core API 的 null 重置语义。

先校验：

```http
POST /api/v1/modules/camera/config/validate
```

成功示例：

```json
{
  "ok": true,
  "data": {
    "valid": true,
    "normalized_patch": {
      "quad_csi_quickview": {
        "ros__parameters": {"outputs": {"h264_bitrate": 6000000}}
      }
    },
    "changed_paths": [],
    "affected_modules": ["camera"],
    "restart_required": ["camera"],
    "warnings": []
  }
}
```

**当前 Camera/Tool 实现中的 `normalized_patch` 原样返回输入 patch，`changed_paths` 固定为 `[]`，
`restart_required` 固定含对应模块 ID。** 不据此判断“没有差异”，不把它当成已经归一化后的完整配置。
validate 也不检查相机是否接好、CAN 接口是否存在或录像盘是否真的挂载。

随后使用同一候选基线保存：

```http
PATCH /api/v1/modules/camera/config
```

PATCH 返回新的完整快照，而不是 apply 结果。
实际内容有变化才增加 revision；同值请求不增加 revision。
validate 后被其他客户端修改时，PATCH 仍会返回 409，校验成功不是写入预留锁。

### 4.4 查询应用条件

```http
GET /api/v1/modules/camera/config/apply-readiness
```

```json
{
  "ok": true,
  "data": {
    "revision": 5,
    "ready": false,
    "blockers": [
      {"code": "recording_active", "message": "Stop Camera recording before applying configuration"}
    ]
  }
}
```

Camera 会检查录制锁和其他采集占用；Tool 会检查 Teleop 已停止、状态是否可判定。
`ready=true` 不是硬件健康证明，也不保证稍后应用一定成功；apply 时后端再次检查。
前端展示 blockers；不能用一个“强制应用”字段绕过。

### 4.5 应用配置

```http
POST /api/v1/modules/camera/config/apply
```

```json
{"revision": 5, "confirm": true}
```

成功示例，Camera 原本运行：

```json
{
  "ok": true,
  "data": {
    "revision": 5,
    "applied_revision": 5,
    "pending_restart": [],
    "runtime_state": "running",
    "restarted": true,
    "skipped": []
  }
}
```

| 原状态 / 操作 | 行为 |
| --- | --- |
| 模块正在运行，应用新版本 | 只重启对应模块；Camera 会等待首帧就绪标记，Tool 等待 supervisor 装载版本 |
| 模块停止，应用新版本 | 更新 applied revision，保持停止；`restarted:false`、`skipped:["service_inactive"]` |
| 该 revision 已应用 | 不重复重启；`restarted:false`、`skipped:["already_applied"]` |
| confirm 不为 true | HTTP 400 `confirmation_required` |
| revision 已过期 | HTTP 409 `revision_conflict` |

Tool 运行中应用可能重新使能硬件。确认提示必须说明会重启 Tool；不要在用户只点“保存”时自动应用。
应用完成后重新读取 snapshot、runtime 和模块 status，不能仅更新本地 applied 数字。

### 4.6 应用失败时的两种恢复行为

Camera 返回 HTTP 503 `apply_failed` 时，恢复旧 active 配置并尝试重启旧版本：

```json
{
  "detail": {
    "code": "apply_failed",
    "message": "Previous Camera configuration restored",
    "context": {
      "restored_revision": 4,
      "recovery": {"success": false},
      "error": "Camera service failed to restart"
    }
  }
}
```

Tool 失败时恢复旧 active 配置并尝试停止 Tool，**不会自动重新使能旧驱动**。
其 `detail.context` 包含 `restored_revision`、`stopped`、`error`。
两种恢复都不能把“旧配置链接已恢复”等同“硬件已健康”；失败后刷新配置和状态，保留候选供用户处理。

网络超时/断开时，应用是否完成是不确定状态：先查询 snapshot/runtime/status，
不要自动重复 POST apply、自动 rollback 或自动 restart。

### 4.7 历史与回滚

```http
GET /api/v1/modules/camera/config/history
```

```json
{
  "ok": true,
  "data": [
    {"revision": 5, "schema_version": 1, "current": true},
    {"revision": 4, "schema_version": 1, "current": false},
    {"revision": 3, "schema_version": 1, "current": false}
  ]
}
```

`current` 指当前候选，不是已应用标志；已应用行通过 snapshot.applied_revision 判断。
目前不返回时间戳、操作者、完整历史配置或历史 diff，也没有查询单版完整内容的 HTTP 路由。

```http
POST /api/v1/modules/camera/config/rollback
```

```json
{"base_revision": 5, "target_revision": 3}
```

目标须是存在的历史 revision。返回完整候选快照；如内容有变化，产生 revision 6，
可带 `restored_from_revision:3`，applied_revision 保持不变。内容相同时也可能不增加 revision。
**回滚不自动应用、不把 revision 编号退回 3。** 仍需 readiness、用户确认和 apply。

## 5. Camera 表单与视频预览

### 5.1 原生字段结构

Camera 的编辑根为 `config.quad_csi_quickview.ros__parameters`：

| 子树 | 用途 |
| --- | --- |
| `camera` | 四槽位 profile/source/flip_method 及采集覆盖参数 |
| `mosaic` | 拼图尺寸、主槽、同步策略及超时兜底参数 |
| `outputs` | ROS 图像编码、码率、发布条件等 |
| `webrtc` | 视频尺寸、码率、房间及本机信令连接 |
| `mjpeg` | MJPEG 输出设置 |
| `recorder` | Camera 独立录像默认目录与编码、分片参数 |
| `recovery`、`diagnostics` | 恢复与诊断参数；只读字段按 schema 禁止编辑 |

`camera_profiles` 和 `recovery.argus_restart_command` 由包管理，不回写。
不得继续提交旧的 `camera.slots.enabled/flip_180` 树。现在用 slot 的 `source:"none"` 关闭采集，
用 `flip_method:boolean` 表达旋转 180°；主槽必须对应启用来源，不能只关闭它而不调整主槽。

型号枚举从实时 schema 读取。当前 API 各槽位允许包内全部 profile：
`s56`、`sh5`、`sh3`、`d405`、`zedx_mini`、`zedx_one_s_fisheye`。
安装菜单的“头部三项、腕部四项”是安装交互规则，不是 REST 的硬限制。

**HTTP PATCH 只做参数合并。** 更换 profile 不会自动重置已有尺寸、fps、source 或翻转，
也不会调用安装菜单的端口默认化逻辑。前端不能显示“已自动匹配接线”而只提交一个 profile。

标准接线供现场核对：ZED 头左/右在 Thor、Orin 均为 1/0；CSI 腕左/右为 Thor 2/3、Orin 4/5。
该规则不替代实际接线与自定义来源。交换头部左右端口必须同一 PATCH 同时写两路，
避免单步产生重复来源：

```json
{
  "base_revision": 4,
  "schema_version": 1,
  "patch": {
    "quad_csi_quickview": {
      "ros__parameters": {
        "camera": {
          "head_left": {"source": "csi://1"},
          "head_right": {"source": "csi://0"}
        }
      }
    }
  }
}
```

常见额外校验：非 none 来源不重复；图像尺寸合法且为偶数；WebRTC 码率上下限有序；
录像目录为不含 `..` 的绝对非根目录。`mosaic.fps` 是主相机超时预览兜底值，
不是四路实际采集 fps；采集 fps 来自 profile 或 slot 覆盖。
这些业务约束仍以 validate 的结果为准。

### 5.2 Camera runtime

```http
GET /api/v1/modules/camera/config/runtime
```

```json
{
  "ok": true,
  "data": {
    "applied_revision": 4,
    "runtime_state": "running",
    "loaded_revision": 4,
    "signaling": {"scheme": "ws", "port": 8554, "path": ""},
    "streams": [
      {"id": "mosaic-10", "label": "Camera 10", "room_id": "10", "width": 1920, "height": 1200},
      {"id": "mosaic-11", "label": "Camera 11", "room_id": "11", "width": 1920, "height": 1200},
      {"id": "mosaic-12", "label": "Camera 12", "room_id": "12", "width": 1920, "height": 1200}
    ]
  }
}
```

| runtime_state | 含义 |
| --- | --- |
| `stopped` | 当前服务不 active |
| `starting` | 服务 active，但尚无首帧 ready 标记 |
| `running` | 服务 active，loaded_revision 与 applied_revision 一致 |
| `degraded` | 服务 active，但装载标记与 applied_revision 不一致 |

loaded_revision 可以是 null；停止时也可能保留旧 ready 标记，所以不能仅凭数字判断服务正在运行。
runtime 声明的 streams 也不代表当前浏览器已收到视频或房间一定已有发布者。

**信令返回不含 host。** 前端使用当前连接 Backend 的设备主机/IP，加 scheme、port、path 组成地址，
例如 `ws://6.6.7.130:8554`。不要把 Camera 内部的 `ws://127.0.0.1:8554` 用于远端浏览器。
room_id 按字符串处理，从 runtime 获取，不固定成 10/11/12，也不根据房间标签猜左右镜头。
Camera 应用或重启成功后重新读取 runtime、关闭旧连接再重连；弹出视频窗口也同步更新。

当前没有 Backend 自动代理该 WebSocket 的新接口。HTTPS 页面需要相应的安全信令部署，
不能把返回的 ws 任意改成 wss 就认定服务支持 TLS。

## 6. Tool 表单与已应用能力

### 6.1 Tool 配置结构及保存示例

Tool 的 config 根为 `tool_type`、`transport`、`profiles`。
当前 tool_type 包含 `none/dm/zy/wuji/wujihand/wuji2/xhand/zy_rs485`，transport 为 `bridge/direct`。
除 none、dm、zy 外当前要求 direct，具体允许值始终读取 schema。

DM bridge 示例：

```json
{
  "base_revision": 1,
  "schema_version": 1,
  "patch": {
    "tool_type": "dm",
    "transport": "bridge",
    "profiles": {
      "dm_bridge": {"kp": 8}
    }
  }
}
```

此请求用于 `POST /api/v1/modules/tool/config/validate` 和 `PATCH /api/v1/modules/tool/config`。
direct DM 应编辑 `profiles.dm_direct`，不能将 bridge 参数直接搬入 direct。
Tool 会按参数声明归一数值类型，例如 JSON 的 8 最终可以生成 ROS double 8.0；
但 validate.normalized_patch 仍原样返回 8，保存后重新读取快照才是持久化结果。

`profiles` 中所有型号参数保留，切换型号仅调整显示与选择，不删除隐藏 profile。
后端校验完整合并配置，包括隐藏 profile。

### 6.2 x-visible-when

Tool schema 在 profile 节点返回：

```json
{
  "x-visible-when": {
    "tool_type": ["dm"],
    "transport": ["bridge"]
  }
}
```

同一字段数组中的值为 OR，不同字段条件为 AND。
前端用“快照 + 当前编辑草稿”的值判断，用户切换 tool_type 后立即更新表单。
该字段是前端显示扩展，不是 JSON Schema 标准验证关键字；未知扩展保持正常可见，
不能因为不认识它而删除配置或让表单崩溃。

### 6.3 Tool runtime

```http
GET /api/v1/modules/tool/config/runtime
```

```json
{
  "ok": true,
  "data": {
    "applied_revision": 1,
    "loaded_revision": null,
    "runtime_state": "stopped",
    "tool_type": "dm",
    "transport": "bridge",
    "context_version": 1,
    "capabilities": {
      "teleop": {"requires_glove": false}
    },
    "feedback_verified": false
  }
}
```

- tool_type、transport、capabilities 取**已应用配置**，不是候选表单。
- runtime_state 当前为 running/degraded/stopped；活动 supervisor 装载版本不一致时 degraded。
- loaded_revision 来自 supervisor 选择记录，停止时为 null。
- context_version 是 Tool 公共能力协议版本，不是 Tool schema_version 或软件包版本。
- requires_glove 用于已应用 Tool 对 Teleop 的能力声明，不在前端按名字判断。
  false 也不禁止用户显式选择 Core 的 dexhand 等手套模式。
- 当前 feedback_verified 恒为 false；模块 running 不代表硬件反馈已经通过验收。
- none 是已安装 Tool 的停用选择，不是未安装。none 的待机 supervisor 可以 running，
  前端应显示“已停用/待机”，不能显示为夹爪正在工作。

现有 `POST /api/v1/backend_connect` 的 `data.robot.tool_type` 也从 Tool 已应用公共上下文读取，
保存候选不会立刻改变握手值；它是摘要，不能代替 Tool runtime 的能力与配置状态。

## 7. 现有模块接口继续使用

解耦没有另建 Camera/Tool 专用启停 REST。继续使用：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/modules` | 模块列表及进程状态 |
| GET | `/api/v1/modules/{module}/status` | 单模块状态 |
| POST | `/api/v1/modules/{module}/start` | 启动 |
| POST | `/api/v1/modules/{module}/stop` | 停止 |
| POST | `/api/v1/modules/{module}/restart` | 重启 |
| GET | `/api/v1/modules/{module}/health` | 运行包提供的健康检查 |
| GET | `/api/v1/modules/{module}/logs?lines=200` | 最近日志，lines 范围 1–2000 |

start/stop/restart 无新增配置请求体。成功的 data 结构是：

```json
{
  "action": "start",
  "module": "camera",
  "service": "apex-camera.service",
  "status": {"id": "camera", "state": "starting"}
}
```

这里的 status 仅节选，实际有更多运行信息。
配置 apply 的 data 与上述动作 data 不同，前端不要用同一类型强行解析。
systemd/Compose 由后端处理，前端以 module ID 调用，不拼服务名或 Docker 命令。

模块状态当前包括 not_installed/disabled/stopped/starting/running/stopping/degraded/failed/unknown。
启动返回 starting 时继续查询 status/health；running 也不等于画面/夹爪反馈通过。
health 的 healthy 可能为 null，表示未知或无检查，不能当成 true。
停止模块的健康失败应显示“停止”，不要显示为正在运行的硬件故障。

Camera 的配置 apply、受控启停会受录像锁约束；Tool 的 apply/start/restart 会受 Teleop 状态约束。
生命周期错误目前可能只返回 `lifecycle_operation_blocked` 和 message，
不会完整保留配置 Provider 的业务 code/context，详见第 9 节。

此外，某些旧 Compose 状态将“尚未创建容器”也显示为 not_installed。
不能仅凭该字符串得出 Debian 包不存在，应结合 Provider/模块信息提示诊断。

现有状态/日志 WebSocket 同样继续使用：

| 地址 | 消息结构 |
| --- | --- |
| `/ws/v1/modules` | `{"type":"module_status","data":[...]}`；每轮查询后等待约 1 秒 |
| `/ws/v1/logs/{module}` | `{"type":"log","module":"camera","service":"apex-camera.service","line":"日志文本"}` |

WebSocket 消息不使用 REST 的 ok/data 包络。日志连接还可能收到
`{"type":"error","message":"错误文本"}` 后关闭，前端需显示错误并按连接状态处理。
这些事件没有新增 Camera/Tool 配置 revision 推送，配置保存/应用后仍需读取 snapshot/runtime。

## 8. 前端建议流程及兼容方式

### 8.1 标准操作顺序

1. 首次连接读取 Core schema、运行模块列表、配置 Provider 列表。
2. 进入 Camera/Tool 页，读取本模块 schema 和 snapshot；以当前配置填表。
3. 编辑草稿，仅提交变更字段；同一模块写操作在前端串行，禁用重复点击。
4. validate 通过后以同一基线 PATCH；如果返回 409，保留草稿并重新读取，不静默覆盖。
5. 保存成功显示“已保存、待应用”，使用响应中的新 revision 替换旧基线。
6. 查询 readiness，展示实际 blockers；ready 后由用户确认 apply。
7. apply 后重新读取 snapshot/runtime/status；运行中的 Camera 重新建立视频连接。
8. rollback 后回到“待应用”流程，不显示“运行已恢复到历史版本”。

schema、snapshot、runtime 建议各自缓存，缓存键至少包含设备地址和模块 ID。
不要将一台设备的 revision/schema/token 带到另一台设备，也不要在普通轮询时覆盖未保存草稿。
schema 重新加载或版本冲突时重新验证草稿，不能自动强制套用旧表单字段。

### 8.2 Core 公共配置变化

Core 仍负责 ROS Domain、DDS、namespace、网卡；用户已要求当前部署继续使用 CycloneDDS。
Camera/Tool 通过注册声明对 `deployment.ros.*` 的依赖。
前端只提交一次 Core 配置变更，由 Core 执行受影响模块处理，不再分别手工改三个模块的 ROS 字段。

Core apply 可能在响应后重建 Backend。若 result.scheduled_after_response 包含 backend，
前端进入重连状态，恢复连接后重新读取 Core 和模块状态。
Core revision 已保存或收到 HTTP 200 不一定表示新 Backend 已完成 ROS 初始化；
以实际 applied_revision 和 pending_restart 收敛为准。
这属于 Core 自身的应用协议，不能把模块 apply 的简单返回结构套给 Core。

Core 回滚不会同时回滚独立 Camera/Tool 参数。当前没有跨三套配置的一键原子事务。

### 8.3 旧 Backend 和缺失模块

- Core schema 1：历史版本可能仍将 Camera/Tool 放在统一配置中。
- Core schema 2：Camera 已独立，Tool 可能仍在 Core。
- Core schema 3：Camera/Tool 都应使用独立 Provider。

这些是迁移阶段说明；实际以设备 schema、发现接口和响应为准，不按 Deb 版本字符串猜测。
若前端需要兼容旧版本，明确保留旧页面/逻辑分支。
新版 schema 已移除字段但 Provider 缺失时，应提示安装配套包，**不能回退往 Core 写旧字段**。
单个 Provider 503 不应使整个系统配置页不可用。

## 9. 错误处理和超时

### 9.1 主要配置错误

| HTTP | detail.code | 前端处理 |
| --- | --- | --- |
| 400 | confirmation_required | apply 需要 confirm=true；不能自动替用户确认 |
| 400 | invalid_revision / invalid_request / invalid_operation | 检查请求结构及操作，不无限重试 |
| 401 | unauthorized | 提示 token 缺失或无效 |
| 404 | config_provider_unavailable | 独立配置 Provider 未安装；不是所有 404 都是这个原因 |
| 404 | revision_not_found | 刷新历史，不自动换其他目标 |
| 409 | revision_conflict | 重读快照；模块当前版本在 detail.context.current_revision |
| 409 | schema_version_conflict | 重读本模块 schema 和 snapshot |
| 409 | config_operation_in_progress | 配置写操作竞争，等待后先查状态 |
| 409 | lifecycle_operation_in_progress | Tool/Core 生命周期锁竞争 |
| 409 | executor_invalid | Camera 执行器注册问题，交部署排查 |
| 413 | payload_too_large | 减小请求；不要上传整个历史或生成文件 |
| 422 | config_owner_moved | Core 旧字段迁移，读取 detail.context.config_url |
| 422 | validation_failed | 展示 message/errors；可能是跨字段约束 |
| 423 | recording_active / capture_in_use | Camera 录制或其他启动器占用，先解除条件 |
| 423 | teleop_active / teleop_state_unknown | Tool 要求 Teleop 停止且状态可确认 |
| 503 | provider_unavailable | host-control/Provider 调用不可用或返回异常 |
| 503 | provider_protocol_unsupported | 模块包协议不兼容，升级配套组件 |
| 503 | provider_response_too_large | Provider 输出超过限制，交后端排查 |
| 503 | security_not_configured | token 模式凭据未正确配置，禁用写入 |
| 503 | apply_failed | 展示恢复结果，重新读取配置与运行状态 |
| 503 | deployment_not_initialized | 模块数据账户/部署初始化异常 |

上表 revision/schema 的附加字段按接口区分：独立 Provider 的 schema 冲突为
`schema_version_conflict`；Core 当前对请求 schema 不匹配仍使用 `revision_conflict`，
可在 `detail.context.current_schema_version` 读取当前版本。不要对两类接口硬套完全相同的冲突结构。

模块配置 revision 冲突示例：

```json
{
  "detail": {
    "code": "revision_conflict",
    "message": "Camera revision changed",
    "context": {"current_revision": 8}
  }
}
```

校验失败示例结构：

```json
{
  "detail": {
    "code": "validation_failed",
    "message": "patch must be a non-empty object",
    "errors": [
      {"path": "", "message": "patch must be a non-empty object", "code": "invalid"}
    ]
  }
}
```

errors.path 可能为空。能定位的标记表单字段，不能定位的显示全局错误，不能把错误吞掉。
语义错误额外信息通常在 detail.context；不是所有接口都用同一种字段位置。

### 9.2 必须兼容的错误形态

HTTP detail 可能是对象、数组或字符串：

- 配置 Provider 业务错误：通常对象，含 code/message/context 或 errors。
- 独立模块请求体不符合 FastAPI dict 要求：可能是默认 422 detail 数组。
- 未知配置 operation、部分生命周期异常：可能是 detail 字符串。
- 生命周期 409/423：目前通常是 `lifecycle_operation_blocked`，原 Provider context 不完整透传。
- Teleop 启动还可能有 `tool_capability_unavailable` 或带 reason 的门禁对象。

前端错误归一化应依次处理这些形态，最后回退为 `HTTP <status>`，保留原响应供诊断。
不要只检查响应 JSON 的 `body.ok`；先判断 HTTP 状态，再解析 detail。
也不要只显示网络异常而丢失后端 message。

### 9.3 时间和大小限制

当前模块网关普通调用 host-control 超时 40 秒，apply 为 195 秒；Provider 子进程通常为
30 秒，apply/lifecycle 为 180 秒。前端普通配置请求可留 45–60 秒，模块 apply 可留约 210 秒，
这是前端建议值，不是后台任务完成承诺；反向代理也要支持相应等待。
模块启停使用自身生命周期超时，不能全部沿用几秒的普通 GET 超时。

当前源码配置 HTTP body 默认上限为 **2 MiB**，由 `APEX_CONFIG_MAX_BODY_BYTES` 可调整，
覆盖 Core 和独立模块配置写路由；Provider 请求及输出另有 2 MiB 限制。
旧文档中的 256 KiB 不是当前源码默认值，现场也可能由部署配置覆盖。

schema 进入页面时读取，runtime/status 仅在过渡状态适量轮询；health 会实际执行检查，
不建议每秒反复运行。没有应用进度百分比/任务取消接口，不能用断开 HTTP 来表示取消应用。

## 10. 前端验收清单和部署证据

- 三个配置页分别保存、应用；Camera/Tool 不再混写 Core。
- 缺 Provider、协议不兼容、控制服务不可用分别有可读提示。
- 冲突时保留草稿、刷新基线；不自动覆盖其他客户端修改。
- Camera/Tool 停止时应用保持停止；运行时应用提示重启及实际影响。
- 录制中 Camera 应用受阻；Teleop 活动时 Tool 应用受阻。
- Camera 失败恢复与 Tool 停止恢复分别展示，超时后先读状态。
- 历史恢复生成候选，确认应用后才显示运行生效。
- 视频读取 runtime；地址使用 Backend 主机；主窗口和弹窗都能重连。
- Tool 隐藏 profile 不丢失；已应用能力不随未应用草稿变化；none 与未安装区分。
- 修改 Core 公共 ROS 配置后，前端能处理 Backend 重连和模块实际状态。

2026-11-02 Thor 实测已覆盖 Camera/Tool 的发现、读取、schema、history、runtime、readiness、
非空 patch 的 validate，以及 Camera 采集和显式 CycloneDDS 只读 RPC。
**没有把实际 PATCH/Apply/rollback、机械手动作或真实联合录像写成已通过现场验收。**
此前混用 DDS 探针造成的 RPC 超时判断已纠正；当前继续使用 CycloneDDS。
现场某些软件包仍不是最新源码产物，前端应做能力发现，不能只按版本号假定所有改造均已部署。

当前源码的 record/replay/storage HTTP 路由仅在 Pro 条件下注册；Gento 不应假定一定有
`/api/v1/record/status`、`/api/v1/storage/status`。配置解耦没有新增一套 Camera HTTP 录像控制接口，
原有 Gento 录像协作与保存路径流程保持原状。

## 11. 后端和模块源码导航

| 仓库 / 文件 | 合同内容 |
| --- | --- |
| [module_config_routes.py](../apex_backend/module_config_routes.py) | 通用 HTTP 路由、鉴权、Provider 响应转发 |
| [module_config_provider.py](../apex_backend/module_config_provider.py) | Provider 发现、协议、操作与进程限制 |
| [config_routes.py](../apex_backend/config_routes.py) | Core 配置接口、鉴权和延迟应用 |
| [config_manager.py](../apex_backend/config_manager.py) | Core 旧字段拒绝、revision 与配置归属 |
| [backend.py](../apex_backend/backend.py) | 模块控制、握手、错误和 body limit |
| [module_lifecycle.py](../apex_backend/module_lifecycle.py) | 配置生命周期协作与进程/健康状态 |
| [tool_context.py](../apex_backend/tool_context.py) | Tool 已应用公共能力读取 |
| `gmsl_quadcam/module_config/provider.py`、`contract.py` | Camera 配置行为、schema 和校验 |
| `Apex_Tools/debian/tool_config_provider.py`、`tool_config_contract.py` | Tool 配置、schema、可见性与能力 |

本次核对的本地源码 HEAD：Backend `f9a9782`、Camera `9e245a3`、Tool `2b58cbe`。
这些是文档取证基线，不是要求前端使用的版本号，也不代表远端已全部安装。

历史迁移说明见
[Camera 增量合同](api_updates/API_UPDATE_20261030_independent_camera_configuration.md)、
[Tool 增量合同](api_updates/API_UPDATE_20261031_independent_tool_configuration.md)。
旧统一配置文档中 Camera/Tool 的 v1 字段示例以本说明和设备实时 schema 为准。
