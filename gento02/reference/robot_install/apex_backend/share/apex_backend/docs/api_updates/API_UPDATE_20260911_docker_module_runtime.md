# API 更新：六模块 Docker Compose 运行时

文档版本：1.0
发布日期：2026-09-11
API 版本：`v1`
适用版本：下一版 `gento-apex` Docker Runtime 构建

## 1. 更新摘要

Apex 的生产运行方式由“Docker Backend + 宿主 systemd ROS 模块”替换为统一
Docker Compose project。`backend`、`robot`、`teleop`、`camera`、`tool`、
`dnsmasq` 均为独立容器，共用 dependency-only Runtime Image，并只读挂载当前
版本化 ROS `install/`。

HTTP 路径、请求方法、模块 ID、ROS topic/service/action 均不变。前端无需改启停
调用，但模块状态的底层来源由 systemd 改为 Docker inspect。

## 2. 受影响接口

| 方法 | 路径 | 变化 |
|---|---|---|
| `GET` | `/api/v1/modules` | 状态来自 Compose 容器，新增 runtime/container 字段 |
| `GET` | `/api/v1/modules/{module_id}` | 同上 |
| `POST` | `/api/v1/modules/{module_id}/start` | 创建或启动固定 Compose service |
| `POST` | `/api/v1/modules/{module_id}/stop` | 以 Compose stop 停止；Robot 保留 60 秒窗口 |
| `POST` | `/api/v1/modules/{module_id}/restart` | 以 `up --force-recreate` 重建，重新加载 tj_config 与挂载 |
| `GET` | `/api/v1/modules/{module_id}/logs` | 读取该 Compose service 的容器日志 |
| `WS` | `/ws/logs/{module_id}` | follow 该 Compose service 的容器日志 |
| `GET` | `/api/v1/system/permissions` | 报告受限 Compose 控制 socket 状态 |

合法 `{module_id}` 保持为 `camera`、`dnsmasq`、`robot`、`teleop`、`tool`。
`backend` 属于同一 Compose project，但继续通过既有 Backend restart 流程管理，
不新增前端模块 ID。

## 3. ModuleStatus 响应

成功信封不变：

```json
{
  "ok": true,
  "data": {
    "id": "robot",
    "name": "Robot Control",
    "service": "apex-robot.service",
    "load_state": "loaded",
    "unit_file_state": "compose",
    "active_state": "active",
    "sub_state": "healthy",
    "result": "success",
    "exec_main_pid": 1234,
    "exec_main_status": 0,
    "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
    "healthy": true,
    "error": false,
    "runtime": "docker-compose",
    "runtime_service": "robot",
    "container_name": "apex-robot",
    "container_health": "healthy"
  }
}
```

字段说明：

| 字段 | 类型 | 必有 | 说明 |
|---|---|---|---|
| `service` | string | 是 | 旧前端兼容值；仍返回 `apex-<module>.service`，不代表同名宿主 unit 存在 |
| `runtime` | string | 是 | 当前固定为 `docker-compose` |
| `runtime_service` | string | 是 | Compose service 名，与模块 ID 相同 |
| `container_name` | string | 是 | 当前容器名，如 `apex-robot` |
| `container_health` | string/null | 是 | `healthy`、`starting`、`unhealthy` 或 `null` |
| `unit_file_state` | string | 是 | 当前固定为 `compose` |
| `fragment_path` | string | 是 | Docker Compose 配置路径/标签值 |

状态映射：

| Docker 状态 | `active_state` | `sub_state` | `healthy` | `error` |
|---|---|---|---|---|
| running + healthy | `active` | `healthy` | `true` | `false` |
| running + starting | `active` | `starting` | `false` | `false` |
| running + unhealthy | `active` | `unhealthy` | `false` | `true` |
| restarting | `active` | `restarting` | `false` | `false` |
| exited(0) | `inactive` | `exited` | `false` | `false` |
| exited(non-zero)/dead | `inactive` | `exited`/`dead` | `false` | `true` |
| 未创建 | `inactive` | `not-created` | `false` | `false` |

## 4. tj_config 应用闭环

版本化 release 和 Runtime Image 均不可由配置修改。可变数据仍存放于客户目录：

```text
/home/<实际客户用户名>/.tj_config/apex/config.yaml
/home/<实际客户用户名>/.tj_config/apex/generated/current/*
```

Host path 与 Container path 分离：Host 使用上述绝对目录；容器固定使用 `/config`。
`runtime.env` 只保存逻辑值，不保存 `/config/...` 或 Host 绝对执行路径。

`deployment.compute_platform` 在 Schema 标记为 `readOnly:true`，由 DEB 平台
（Humble/Orin 或 Jazzy/Thor）决定。Backend 还会拒绝把该字段修改为其他平台；
容器入口再次核对 tj_config 与 Runtime Image，不匹配时以退出码 78 拒绝启动。
前端只展示该字段，不得提供修改入口。

配置 apply 后，Backend 按既有安全顺序调用模块 restart。控制器每次 restart 都执行
Compose `up --force-recreate`，重新生成 env 与 bind mount，因此以下字段无需重装
DEB 即可生效：

- `storage.bag_storage_root`；
- Robot IP、阻抗参数、Tool 参数；
- 增量/绝对控制、Home、QP 权重、臂长比例；
- DDS、ROS domain、腕部相机类型；计算平台由 DEB/Runtime Image 固定；
- Camera codec/码率、每路 `enabled` 与 `flip_180`。

Camera `enabled=false` 时，生成的 `camera.yaml` 把对应 source 写为 `none`；
`flip_180` 映射到 `flip_method`。CSI/V4L2 source 由 Backend 根据
`compute_platform + wrist_camera` 生成，前端不传设备编号。

## 5. 安全约束

- Backend 不挂载 `/var/run/docker.sock`；
- root-owned 控制代理只接受固定 project、固定 Compose 文件、六个 service 及
  `start/stop/restart/status/logs` 动作；
- Camera 的 Argus 恢复只额外允许固定的
  `systemctl restart nvargus-daemon.service`，不允许任意宿主服务或参数；
- 控制代理校验 Unix socket peer UID；
- root 侧不 `source` 客户可写的 `runtime.env`，仅解析白名单 `KEY=value`；
- 动态 bind mount 必须是非根绝对路径，且拒绝冒号、逗号和换行；
- 容器均非 privileged、默认只读根文件系统并 drop all capabilities；
- Camera 仅增加 NVIDIA runtime 与 video/USB 设备权限；DNSMasq 仅增加
  `NET_ADMIN`、`NET_RAW`；
- 配置 423 实时安全门禁、409 写锁、413 体积上限、revision 乐观锁、apply 顺序
  与失败恢复不变。

配置写接口当前仍按现场局域网默认 `security_mode=unsecured`；token 模式行为未因
Docker 改造变化。

## 6. 错误响应

现有统一错误信封与 HTTP 状态码不变。新增运行时故障通过现有模块错误返回，常见
原因包括：控制 socket 不可用、容器创建失败、release/image ABI 不匹配、设备 mount
失败。查询状态时控制面不可用，ModuleStatus 返回：

```json
{
  "runtime": "docker-compose",
  "active_state": "unknown",
  "sub_state": "control-error",
  "result": "compose-status-failed",
  "healthy": false,
  "error": true,
  "message": "Host control socket unavailable (...)"
}
```

## 7. 前端接入要求

1. 继续使用原模块 API 和模块 ID，不拼接 Docker 命令；
2. `service` 仅用于兼容展示，新代码优先展示 `runtime_service/container_name`；
3. start/restart 后若 `container_health=starting`，继续轮询，不立即判为失败；
4. `unhealthy` 或 `error=true` 时展示模块日志入口；
5. 配置 apply 仍完整处理 423、409、413、revision conflict 和恢复结果；
6. Camera UI 只编辑 Schema 中的 `enabled/flip_180`，不编辑 CSI source。

## 8. 兼容性与发布验证

升级流程会保留上一 release 和服务状态。候选版本依次通过 Runtime/release manifest、
目标机 L4T/CUDA 实值、ROS package、Python/GStreamer 依赖、Compose config、隔离配置副本和 18080 Backend health 后，才停止旧模块并
切换生产；生产 8080 失败会恢复旧 release/stack。配置、BAG 与日志不随容器重建或
卸载删除。

发布前至少验证：模块列表/状态/启停/日志、配置 validate/apply/rollback、Robot
安全停止、Teleop guard、Camera 四路取流/WebRTC/MCAP、Tool、DNSMasq、USB BAG
热插拔、开机恢复、候选失败自动回滚。
