# Apex 统一配置——前后端对接文档

> 2026-11-03：本文的 schema v1 Camera/Tool 统一字段是历史合同。
> Core schema v3 与独立模块的新接口、迁移和状态处理见
> [配置解耦前端 API](APEX_MODULE_CONFIG_FRONTEND_API.md)。新旧合同冲突时以该说明和设备实时 schema 为准。

文档版本：1.8
更新时间：2026-09-15
Backend 基线分支：`devel_unibackend`
API version：`1.0`
Schema version：`1`

变更记录：

| 文档版本 | 日期 | 内容 |
|---|---|---|
| 1.8 | 2026-09-15 | Beta runtime/revision/DDS 闭环；新增 Pro 数据录制话题白名单；BAG bind mount 增加受限根目录和 realpath 防护 |
| 1.7 | 2026-09-11 | 六模块迁移到统一 Docker Compose；模块 restart 强制重建并重新加载 tj_config；新增容器状态语义 |
| 1.6 | 2026-09-11 | 分离 Host/Container 运行路径；配置写入默认改为 unsecured；相机槽位新增启用和旋转 180° 配置 |
| 1.5 | 2026-09-11 | 新增 `storage.bag_storage_root`，统一驱动录制目录、回放扫描和 Docker 动态 bind mount |
| 1.4 | 2026-09-11 | Docker Backend 每次重启动态解析 `BAG_STORAGE_ROOT` 和配置目录挂载，修复修改路径后容器仍使用旧 bind mount |
| 1.3 | 2026-09-11 | CORS 默认改为 `*`；Pro Robot IP 默认改为 `6.6.7.190`，用户显式值仍优先 |
| 1.2 | 2026-09-10 | 增加 `unsecured` 写入开关和实际前端 CORS 白名单；安全 apply 门禁保持不变 |
| 1.1 | 2026-09-10 | 增加写入 fail-closed token、apply-readiness、安全运动门禁、请求限流、写操作串行化和统一错误对象；详见 [安全 MVP 增量文档](api_updates/API_UPDATE_20260910_config_safety_mvp.md) |
| 1.0 | 2026-09-10 | 首次给出 7 个配置接口、完整动态 Schema、真实 curl、并发和安全契约 |

本文只描述当前 Backend 已执行过或源码能确定的行为。每项以 `[已实现]`、`[未实现]` 或 `[已废弃]` 标识。

> 当前默认鉴权状态为 `security_mode=unsecured`。文中标为 2026-09-10
> 实测证据且显示 `security_mode=token` 的大段 JSON，是显式 token 模式测试快照，
> 不是当前安装默认值；前端始终以设备实时 Schema 响应为准。

## 0. 版本与环境

- `[已实现]` 生产 Backend 监听 `0.0.0.0:8080`，Base URL 为 `http://<设备 IPv4>:8080`；Backend 与 Robot/Teleop/Camera/Tool/DNSMasq 均属于固定 `apex` Compose project。
- `[已实现]` 配置目录挂载为容器 `/config`。模块 start/restart 时，受限 controller 重新解析 `/etc/apex/apex.env` 和 current `runtime.env`，并以 `up --force-recreate` 重建服务。Backend 不挂 Docker socket；host-control 不可用时 apply 返回 503。
- `[已实现]` `storage.bag_storage_root` 是统一配置中的宿主机 Bag 根目录。apply 时生成 `BAG_STORAGE_ROOT` 到 current `runtime.env`，依次重建 Teleop、Camera、Backend，使录制目录、回放扫描与 bind mount 使用同一路径；影响模块固定为 `teleop`、`camera`、`backend`。
- `[已实现]` `recording.pro.allowed_topics` 与 `recording.pro.global_topics` 配置 Pro 数据 MCAP 白名单；apply 生成 revision 专属 `recording_playback.yaml` 并重建 Teleop。完整合同见 [Pro 录制话题白名单 API 更新](api_updates/API_UPDATE_20260915_pro_recording_topic_whitelist.md)。
- `[已实现]` `storage.bag_storage_root` 的 API 只接受 `/media/<用户>/<目录>`、`/mnt/<目录>` 或 `/home/<用户>/<目录>` 的规范化专用子目录；root controller 进一步以 `realpath` 校验运行用户边界，拒绝 symlink 越界后才创建或 bind mount。
- `[已实现]` `deployment.compute_platform` 由 Humble/Orin 或 Jazzy/Thor DEB 决定，Schema 返回 `readOnly:true`；Backend 拒绝跨平台 PATCH，容器入口再次拒绝与 Runtime Image 平台不一致的 tj_config。
- `[未实现]` Backend 自带 HTTPS。临时方案：可信局域网直接使用 HTTP；跨不可信网络时由 Nginx 或 VPN 提供 TLS。计划时间：截至 2026-09-10 无获批日历日期。
- `[未实现]` 可供前端团队持续访问的共享测试设备。临时方案：在装有当前 Backend 的设备访问 `http://<设备 IPv4>:8080`；测试 token 由部署负责人单独下发。计划时间：截至 2026-09-10 无获批日历日期。

本文证据环境使用真实 Router、ConfigManager 和 Schema，通过临时 Unix socket 隔离运行；apply 回调只记录模块成功，不操作真实容器或机器人。HTTP 合同已验证；Robot、Camera、Tool 硬件与完整 Compose 升级回滚仍需目标设备验收。本文内大段 JSON 是示例快照，动态 Schema 的精确默认值和型号上下文必须以设备实时 `GET /api/v1/config/schema` 为准。

## 1. 功能总览与数据流

```text
前端打开页面
  → GET /config/schema：取得动态表单、schema_version、security_mode
  → GET /config：取得当前值、revision、applied_revision、active、pending_restart
  → 用户编辑：前端只保留变化字段，数值必须发送 JSON number
  → POST /config/validate：发送 base_revision、schema_version、expected_robot_model、patch
  ← Backend 返回 normalized_patch、changed_paths、affected_modules、restart_required、warnings
  → 前端展示差异和将重启的模块
  → PATCH /config：发送同一基线和 patch
  ← Backend 原子保存，生成新 revision，返回 pending_restart；此时不重启
  → GET /config/apply-readiness：确认控制源 idle、反馈新鲜且机械臂持续静止
  → ready=true 后由用户确认应用；ready=false 时展示 blockers
  → POST /config/apply：发送新 revision 和 confirm=true
  ← Backend 串行应用模块；成功后返回 applied_revision 与 pending_modules
  → 若 scheduled_after_response 含 backend，前端进入断线重连；否则立即重新 GET /config
```

revision 状态机：

```text
初始：revision == applied_revision 且 pending_restart=[]
PATCH 有变化：revision + 1，applied_revision 不变，pending_restart 非空
候选保存阶段：generated/current 仍指向 applied_revision，意外重启不会提前加载候选
apply 全成功：revision == applied_revision，pending_restart=[]
apply 失败：HTTP 503，运行时恢复上一 applied revision，候选 revision 仍保留
rollback：历史配置被迁移并保存为全新 revision，pending_restart 非空，必须再次 apply
```

前端判定“配置待生效”的唯一规则：`revision !== applied_revision || pending_restart.length > 0`。

Backend 自重启预告规则：validate 的 `affected_modules`、PATCH 的 `pending_restart` 或 Schema 的 `x-restart-modules` 出现 `backend`。当前可写字段中会触发 Backend 的字段为 `deployment.wrist_camera`、`deployment.ros.*` 和 `storage.bag_storage_root`；`deployment.compute_platform` 为安装目标只读字段。apply 成功响应的 `result.scheduled_after_response=["backend"]` 是进入重连界面的最终信号。

## 2. 接口清单总表

| 方法 | 路径 | 用途 | 需 token | 会重启模块 | 建议超时 |
|---|---|---|---|---|---|
| GET | /api/v1/config | 读取配置和状态 | 否 | 否 | 30 s |
| GET | /api/v1/config/schema | 读取动态 Schema | 否 | 否 | 30 s |
| POST | /api/v1/config/validate | 校验和预览 | 否 | 否 | 30 s |
| PATCH | /api/v1/config | 原子保存新 revision | 仅 token 模式 | 否 | 30 s |
| GET | /api/v1/config/apply-readiness | 查询待应用模块与实时安全门禁 | 否 | 否 | 30 s |
| POST | /api/v1/config/apply | 应用待生效模块 | 仅 token 模式 | 是；按白名单顺序 | 360 s |
| GET | /api/v1/config/history | 列 revision | 否 | 否 | 30 s |
| POST | /api/v1/config/rollback | 恢复历史为新 revision | 仅 token 模式 | 否；仍需 apply | 30 s |

## 3. 接口逐个详述

### 接口名：读取当前统一配置

- 状态：`[已实现]`
- 方法与路径：`GET /api/v1/config`
- 用途：读取完整持久化配置、当前 profile 视图和生效状态。
- 是否需要 token：否
- 建议超时：30 秒
- 幂等性：只读；重复调用不改变 revision。
- 副作用：无重启、无写盘。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Accept | 否 | application/json | 省略时也返回 JSON |

#### 请求参数

无 Path、Query、Body 参数。

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data.schema_version | integer | 是 | 配置 Schema 版本 | 1 |
| data.revision | integer | 是 | 最新已保存 revision | 3 |
| data.applied_revision | integer | 是 | 已完全应用 revision | 2 |
| data.active | object | 是 | 平台、完整型号、profile key | {   "robot_platform": "pro",   "robot_model": "pro_m6s_696_new",   "arm_model": "m6s_696" } |
| data.config | object | 是 | 完整配置树；所有 profile 都保留 | 见完整 JSON |
| data.derived_geometry | object | 是 | 基于当前 persisted config 计算的只读派生几何；Pro 为 `{\"stand\": {...}}`，Gento 为 `{\"stand\": null}` | 见增量 API 文档 |
| data.active_profile | object | 是 | 当前 profile 便捷视图 | 见完整 JSON |
| data.pending_restart | string[] | 是 | 待应用模块 id | [<br>  "teleop"<br>] |
| data.migration_notes | string[] | 是 | 启动迁移记录 | [] |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": {
    "schema_version": 1,
    "revision": 3,
    "applied_revision": 2,
    "active": {
      "robot_platform": "pro",
      "robot_model": "pro_m6s_696_new",
      "arm_model": "m6s_696"
    },
    "config": {
      "schema_version": 1,
      "revision": 3,
      "deployment": {
        "robot_platform": "pro",
        "compute_platform": "orin",
        "robot_model": "pro_m6s_696_new",
        "wrist_camera": "shw5g",
        "tool_type": "dm",
        "teleop_mode": "controller",
        "ros": {
          "namespace": "tj",
          "domain_id": 55,
          "localhost_only": false,
          "dds": "fastdds",
          "cyclonedds_interface": "eth0"
        },
        "stand": {
          "shoulder_width_m": 0.401,
          "height_m": 1.121
        }
      },
      "profiles": {
        "pro": {
          "m3s_615": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    2.0,
                    2.0,
                    2.0,
                    1.6,
                    0.5,
                    1.0,
                    1.0
                  ],
                  "d": [
                    0.6,
                    0.6,
                    0.6,
                    0.4,
                    0.2,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    2.0,
                    2.0,
                    2.0,
                    1.6,
                    0.5,
                    1.0,
                    1.0
                  ],
                  "d": [
                    0.6,
                    0.6,
                    0.6,
                    0.4,
                    0.2,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_696": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_809": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_615": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_680": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_750": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          }
        },
        "gento": {
          "Gento_luna_v2": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "pd_cmd_cycle_time_ms": 2,
              "publish_cmd_pos_debug": false,
              "check_cmd_timestamp": true,
              "impedance": {
                "left": {
                  "k": [
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.5,
                    1.5,
                    1.5
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "right": {
                  "k": [
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.5,
                    1.5,
                    1.5
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "body": {
                  "k": [
                    50.0,
                    50.0,
                    50.0,
                    30.0,
                    30.0,
                    20.0
                  ],
                  "d": [
                    5.0,
                    5.0,
                    5.0,
                    5.0,
                    5.0,
                    5.0
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ],
                "right": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ]
              },
              "speed_ratio": 100,
              "accel_ratio": 100
            }
          },
          "Gento_skye_v1": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "pd_cmd_cycle_time_ms": 2,
              "publish_cmd_pos_debug": false,
              "check_cmd_timestamp": true,
              "impedance": {
                "left": {
                  "k": [
                    3.0,
                    3.0,
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.8
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "right": {
                  "k": [
                    3.0,
                    3.0,
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.8
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "body": {
                  "k": [
                    28.0,
                    26.0,
                    28.0,
                    14.0,
                    6.0,
                    4.0
                  ],
                  "d": [
                    5.5,
                    3.7,
                    2.0,
                    2.2,
                    2.0,
                    0.6
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ],
                "right": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ]
              },
              "speed_ratio": 100,
              "accel_ratio": 100
            }
          }
        }
      },
      "camera": {
        "outputs": {
          "codec": "h264",
          "publish_only_with_subscribers": true,
          "h264_bitrate": 8000000,
          "h264_gop": 30,
          "mjpeg_quality": 55
        },
        "diagnostics": {
          "capture_fps_log_interval_s": 0.0
        },
        "mosaic": {
          "fps": 30,
          "show_timestamp": false
        },
        "webrtc": {
          "enabled": true,
          "bitrate": 8242880,
          "min_bitrate": 2000000,
          "max_bitrate": 12000000,
          "gop": 60
        },
        "recorder": {
          "bitrate": 20000000,
          "max_bagfile_size": 2147483648,
          "max_bagfile_duration": 600
        }
      },
      "tools": {
        "dm": {
          "left_can_interface": "vcan0",
          "right_can_interface": "vcan1",
          "left_motor_id": 1,
          "right_motor_id": 2,
          "control_rate_hz": 1000.0,
          "feedback_rate_hz": 200.0,
          "rx_frames_per_cycle": 32,
          "vel_cmd": 0.0,
          "kp": 3.0,
          "kd": 0.12,
          "current_limit": 0.0,
          "motor1_min_position": 0.0,
          "motor1_max_position": 1.6,
          "motor2_min_position": 0.0,
          "motor2_max_position": 1.6,
          "auto_calibrate": false,
          "disable_on_shutdown": false
        }
      },
      "extensions": {}
    },
    "active_profile": {
      "robot_control": {
        "robot_ip": "6.6.7.190",
        "impedance": {
          "left": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          },
          "right": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          }
        },
        "tool_parameters": {
          "left": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ],
          "right": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ]
        }
      },
      "teleop": {
        "use_incremental_control": true,
        "arm_length_scale": 1.1,
        "home_joints": [
          1.7,
          -1.1,
          -1.1,
          -2.0,
          -0.37,
          0.13,
          0.55,
          -1.7,
          -1.1,
          1.1,
          -2.0,
          0.37,
          0.13,
          -0.55
        ],
        "home_velocity_limits": [
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2
        ],
        "home_acceleration_limits": [
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5
        ]
      },
      "qp_control": {
        "joint_damping_weights": {
          "Joint1_L": 1.0,
          "Joint2_L": 1.0,
          "Joint3_L": 1.0,
          "Joint4_L": 1.0,
          "Joint5_L": 0.3,
          "Joint6_L": 0.5,
          "Joint7_L": 0.5,
          "Joint1_R": 1.0,
          "Joint2_R": 1.0,
          "Joint3_R": 1.0,
          "Joint4_R": 1.0,
          "Joint5_R": 0.3,
          "Joint6_R": 0.5,
          "Joint7_R": 0.5
        },
        "tasks": {
          "left_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "right_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "left_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          },
          "right_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          }
        }
      }
    },
    "pending_restart": [
      "teleop"
    ],
    "migration_notes": []
  }
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 500 | config_error | 配置读取、迁移、渲染或文件操作失败 | 禁止继续读取，显示 detail.message 并提供 Backend 日志入口 |

完整 JSON 示例：

```json
{
  "detail": {
    "code": "config_error",
    "message": "Configuration root must be an object",
    "errors": []
  }
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X GET 'http://127.0.0.1:8080/api/v1/config'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": {
    "schema_version": 1,
    "revision": 3,
    "applied_revision": 2,
    "active": {
      "robot_platform": "pro",
      "robot_model": "pro_m6s_696_new",
      "arm_model": "m6s_696"
    },
    "config": {
      "schema_version": 1,
      "revision": 3,
      "deployment": {
        "robot_platform": "pro",
        "compute_platform": "orin",
        "robot_model": "pro_m6s_696_new",
        "wrist_camera": "shw5g",
        "tool_type": "dm",
        "teleop_mode": "controller",
        "ros": {
          "namespace": "tj",
          "domain_id": 55,
          "localhost_only": false,
          "dds": "fastdds",
          "cyclonedds_interface": "eth0"
        },
        "stand": {
          "shoulder_width_m": 0.401,
          "height_m": 1.121
        }
      },
      "profiles": {
        "pro": {
          "m3s_615": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    2.0,
                    2.0,
                    2.0,
                    1.6,
                    0.5,
                    1.0,
                    1.0
                  ],
                  "d": [
                    0.6,
                    0.6,
                    0.6,
                    0.4,
                    0.2,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    2.0,
                    2.0,
                    2.0,
                    1.6,
                    0.5,
                    1.0,
                    1.0
                  ],
                  "d": [
                    0.6,
                    0.6,
                    0.6,
                    0.4,
                    0.2,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_696": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_809": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_615": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_680": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_750": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          }
        },
        "gento": {
          "Gento_luna_v2": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "pd_cmd_cycle_time_ms": 2,
              "publish_cmd_pos_debug": false,
              "check_cmd_timestamp": true,
              "impedance": {
                "left": {
                  "k": [
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.5,
                    1.5,
                    1.5
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "right": {
                  "k": [
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.5,
                    1.5,
                    1.5
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "body": {
                  "k": [
                    50.0,
                    50.0,
                    50.0,
                    30.0,
                    30.0,
                    20.0
                  ],
                  "d": [
                    5.0,
                    5.0,
                    5.0,
                    5.0,
                    5.0,
                    5.0
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ],
                "right": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ]
              },
              "speed_ratio": 100,
              "accel_ratio": 100
            }
          },
          "Gento_skye_v1": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "pd_cmd_cycle_time_ms": 2,
              "publish_cmd_pos_debug": false,
              "check_cmd_timestamp": true,
              "impedance": {
                "left": {
                  "k": [
                    3.0,
                    3.0,
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.8
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "right": {
                  "k": [
                    3.0,
                    3.0,
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.8
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "body": {
                  "k": [
                    28.0,
                    26.0,
                    28.0,
                    14.0,
                    6.0,
                    4.0
                  ],
                  "d": [
                    5.5,
                    3.7,
                    2.0,
                    2.2,
                    2.0,
                    0.6
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ],
                "right": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ]
              },
              "speed_ratio": 100,
              "accel_ratio": 100
            }
          }
        }
      },
      "camera": {
        "outputs": {
          "codec": "h264",
          "publish_only_with_subscribers": true,
          "h264_bitrate": 8000000,
          "h264_gop": 30,
          "mjpeg_quality": 55
        },
        "diagnostics": {
          "capture_fps_log_interval_s": 0.0
        },
        "mosaic": {
          "fps": 30,
          "show_timestamp": false
        },
        "webrtc": {
          "enabled": true,
          "bitrate": 8242880,
          "min_bitrate": 2000000,
          "max_bitrate": 12000000,
          "gop": 60
        },
        "recorder": {
          "bitrate": 20000000,
          "max_bagfile_size": 2147483648,
          "max_bagfile_duration": 600
        }
      },
      "tools": {
        "dm": {
          "left_can_interface": "vcan0",
          "right_can_interface": "vcan1",
          "left_motor_id": 1,
          "right_motor_id": 2,
          "control_rate_hz": 1000.0,
          "feedback_rate_hz": 200.0,
          "rx_frames_per_cycle": 32,
          "vel_cmd": 0.0,
          "kp": 3.0,
          "kd": 0.12,
          "current_limit": 0.0,
          "motor1_min_position": 0.0,
          "motor1_max_position": 1.6,
          "motor2_min_position": 0.0,
          "motor2_max_position": 1.6,
          "auto_calibrate": false,
          "disable_on_shutdown": false
        }
      },
      "extensions": {}
    },
    "active_profile": {
      "robot_control": {
        "robot_ip": "6.6.7.190",
        "impedance": {
          "left": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          },
          "right": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          }
        },
        "tool_parameters": {
          "left": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ],
          "right": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ]
        }
      },
      "teleop": {
        "use_incremental_control": true,
        "arm_length_scale": 1.1,
        "home_joints": [
          1.7,
          -1.1,
          -1.1,
          -2.0,
          -0.37,
          0.13,
          0.55,
          -1.7,
          -1.1,
          1.1,
          -2.0,
          0.37,
          0.13,
          -0.55
        ],
        "home_velocity_limits": [
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2
        ],
        "home_acceleration_limits": [
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5
        ]
      },
      "qp_control": {
        "joint_damping_weights": {
          "Joint1_L": 1.0,
          "Joint2_L": 1.0,
          "Joint3_L": 1.0,
          "Joint4_L": 1.0,
          "Joint5_L": 0.3,
          "Joint6_L": 0.5,
          "Joint7_L": 0.5,
          "Joint1_R": 1.0,
          "Joint2_R": 1.0,
          "Joint3_R": 1.0,
          "Joint4_R": 1.0,
          "Joint5_R": 0.3,
          "Joint6_R": 0.5,
          "Joint7_R": 0.5
        },
        "tasks": {
          "left_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "right_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "left_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          },
          "right_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          }
        }
      }
    },
    "pending_restart": [
      "teleop"
    ],
    "migration_notes": []
  }
}
```

### 接口名：读取动态配置 Schema

- 状态：`[已实现]`
- 方法与路径：`GET /api/v1/config/schema`
- 用途：取得当前平台和型号可渲染的 Draft-07 JSON Schema。
- 是否需要 token：否
- 建议超时：30 秒
- 幂等性：只读；平台和型号不变时重复调用返回同一契约。
- 副作用：无重启、无写盘。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Accept | 否 | application/json | 省略时也返回 JSON |

#### 请求参数

无 Path、Query、Body 参数。

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data.api_version | string | 是 | 配置 API 主契约版本 | 1.0 |
| data.schema_version | integer | 是 | 持久化结构版本 | 1 |
| data.security_mode | string enum | 是 | token、writes-disabled 或 unsecured | token |
| data.schema | object | 是 | 完整 Draft-07 Schema | 见完整 JSON |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": {
    "api_version": "1.0",
    "schema_version": 1,
    "security_mode": "token",
    "schema": {
      "$schema": "http://json-schema.org/draft-07/schema#",
      "$id": "urn:gento:apex:config-patch:v1",
      "title": "Apex 统一配置修改",
      "description": "Schema 描述 patch 字段；未提交字段保持不变，null 表示恢复 Backend 默认值。",
      "type": "object",
      "properties": {
        "deployment": {
          "title": "部署配置",
          "type": "object",
          "properties": {
            "robot_platform": {
              "title": "机器人平台",
              "type": "string",
              "enum": [
                "pro",
                "gento"
              ],
              "enumNames": [
                "Pro",
                "Gento"
              ],
              "x-field-version": 1
            },
            "compute_platform": {
              "title": "计算平台",
              "type": "string",
              "enum": [
                "orin",
                "thor"
              ],
              "enumNames": [
                "Orin",
                "Thor"
              ],
              "x-field-version": 1
            },
            "robot_model": {
              "title": "机器人型号",
              "type": "string",
              "enum": [
                "pro_m3s_615_legacy",
                "pro_m3s_615_new",
                "pro_m3s_615_m6stand",
                "pro_m3s_615_m6litestand",
                "pro_m3s_615_user",
                "pro_m6s_696_legacy",
                "pro_m6s_696_new",
                "pro_m6s_696_m6stand",
                "pro_m6s_696_m6litestand",
                "pro_m6s_696_user",
                "pro_m6s_809_legacy",
                "pro_m6s_809_new",
                "pro_m6s_809_m6stand",
                "pro_m6s_809_m6litestand",
                "pro_m6s_809_user",
                "pro_m6s_lite_615_legacy",
                "pro_m6s_lite_615_new",
                "pro_m6s_lite_615_m6stand",
                "pro_m6s_lite_615_m6litestand",
                "pro_m6s_lite_615_user",
                "pro_m6s_lite_680_legacy",
                "pro_m6s_lite_680_new",
                "pro_m6s_lite_680_m6stand",
                "pro_m6s_lite_680_m6litestand",
                "pro_m6s_lite_680_user",
                "pro_m6s_lite_750_legacy",
                "pro_m6s_lite_750_new",
                "pro_m6s_lite_750_m6stand",
                "pro_m6s_lite_750_m6litestand",
                "pro_m6s_lite_750_user",
                "Gento_luna_v2",
                "Gento_luna_v3_615",
                "Gento_luna_v3_680",
                "Gento_luna_v3_750",
                "Gento_skye_v1",
                "Gento_skye_v2_920"
              ],
              "enumNames": [
                "pro_m3s_615_legacy",
                "pro_m3s_615_new",
                "pro_m3s_615_m6stand",
                "pro_m3s_615_m6litestand",
                "pro_m3s_615_user",
                "pro_m6s_696_legacy",
                "pro_m6s_696_new",
                "pro_m6s_696_m6stand",
                "pro_m6s_696_m6litestand",
                "pro_m6s_696_user",
                "pro_m6s_809_legacy",
                "pro_m6s_809_new",
                "pro_m6s_809_m6stand",
                "pro_m6s_809_m6litestand",
                "pro_m6s_809_user",
                "pro_m6s_lite_615_legacy",
                "pro_m6s_lite_615_new",
                "pro_m6s_lite_615_m6stand",
                "pro_m6s_lite_615_m6litestand",
                "pro_m6s_lite_615_user",
                "pro_m6s_lite_680_legacy",
                "pro_m6s_lite_680_new",
                "pro_m6s_lite_680_m6stand",
                "pro_m6s_lite_680_m6litestand",
                "pro_m6s_lite_680_user",
                "pro_m6s_lite_750_legacy",
                "pro_m6s_lite_750_new",
                "pro_m6s_lite_750_m6stand",
                "pro_m6s_lite_750_m6litestand",
                "pro_m6s_lite_750_user",
                "Gento_luna_v2",
                "Gento_luna_v3_615",
                "Gento_luna_v3_680",
                "Gento_luna_v3_750",
                "Gento_skye_v1",
                "Gento_skye_v2_920"
              ],
              "x-models-by-platform": {
                "pro": [
                  "pro_m3s_615_legacy",
                  "pro_m3s_615_new",
                  "pro_m3s_615_m6stand",
                  "pro_m3s_615_m6litestand",
                  "pro_m3s_615_user",
                  "pro_m6s_696_legacy",
                  "pro_m6s_696_new",
                  "pro_m6s_696_m6stand",
                  "pro_m6s_696_m6litestand",
                  "pro_m6s_696_user",
                  "pro_m6s_809_legacy",
                  "pro_m6s_809_new",
                  "pro_m6s_809_m6stand",
                  "pro_m6s_809_m6litestand",
                  "pro_m6s_809_user",
                  "pro_m6s_lite_615_legacy",
                  "pro_m6s_lite_615_new",
                  "pro_m6s_lite_615_m6stand",
                  "pro_m6s_lite_615_m6litestand",
                  "pro_m6s_lite_615_user",
                  "pro_m6s_lite_680_legacy",
                  "pro_m6s_lite_680_new",
                  "pro_m6s_lite_680_m6stand",
                  "pro_m6s_lite_680_m6litestand",
                  "pro_m6s_lite_680_user",
                  "pro_m6s_lite_750_legacy",
                  "pro_m6s_lite_750_new",
                  "pro_m6s_lite_750_m6stand",
                  "pro_m6s_lite_750_m6litestand",
                  "pro_m6s_lite_750_user"
                ],
                "gento": [
                  "Gento_luna_v2",
                  "Gento_luna_v3_615",
                  "Gento_luna_v3_680",
                  "Gento_luna_v3_750",
                  "Gento_skye_v1",
                  "Gento_skye_v2_920"
                ]
              },
              "x-field-version": 1
            },
            "wrist_camera": {
              "title": "腕部相机",
              "type": "string",
              "x-field-version": 1
            },
            "tool_type": {
              "title": "工具类型",
              "type": "string",
              "x-field-version": 1
            },
            "teleop_mode": {
              "title": "遥操输入",
              "type": "string",
              "x-field-version": 1
            },
            "ros": {
              "title": "ROS 与 DDS",
              "type": "object",
              "properties": {
                "namespace": {
                  "title": "ROS Namespace",
                  "type": "string",
                  "pattern": "^[A-Za-z][A-Za-z0-9_]*$",
                  "x-field-version": 1
                },
                "domain_id": {
                  "title": "ROS Domain ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 232,
                  "x-field-version": 1
                },
                "localhost_only": {
                  "title": "仅本机",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "dds": {
                  "title": "DDS",
                  "type": "string",
                  "enum": [
                    "fastdds",
                    "cyclone"
                  ],
                  "enumNames": [
                    "Fast DDS",
                    "Cyclone DDS"
                  ],
                  "x-field-version": 1
                },
                "cyclonedds_interface": {
                  "title": "Cyclone DDS 网卡",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                }
              },
              "required": [
                "namespace",
                "domain_id",
                "localhost_only",
                "dds",
                "cyclonedds_interface"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "stand": {
              "title": "支架尺寸",
              "type": "object",
              "properties": {
                "shoulder_width_m": {
                  "title": "左右一轴中心距离",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "m",
                  "minimum": 0.1,
                  "maximum": 2.0
                },
                "height_m": {
                  "title": "地面到一轴中心高度",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "m",
                  "minimum": 0.1,
                  "maximum": 3.0
                }
              },
              "required": [
                "shoulder_width_m",
                "height_m"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-read-only": true
            }
          },
          "required": [
            "robot_platform",
            "compute_platform",
            "robot_model",
            "wrist_camera",
            "tool_type",
            "teleop_mode",
            "ros",
            "stand"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "active_profile": {
          "title": "当前 Pro 臂型配置",
          "type": "object",
          "properties": {
            "robot_control": {
              "title": "机器人控制",
              "type": "object",
              "properties": {
                "robot_ip": {
                  "title": "Robot IP",
                  "type": "string",
                  "format": "ipv4",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "impedance": {
                  "title": "阻抗 K/D",
                  "type": "object",
                  "properties": {
                    "left": {
                      "title": "单臂阻抗参数",
                      "type": "object",
                      "properties": {
                        "k": {
                          "title": "刚度 K",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nm/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        },
                        "d": {
                          "title": "阻尼 D",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nms/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        }
                      },
                      "required": [
                        "k",
                        "d"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right": {
                      "title": "单臂阻抗参数",
                      "type": "object",
                      "properties": {
                        "k": {
                          "title": "刚度 K",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nm/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        },
                        "d": {
                          "title": "阻尼 D",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nms/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        }
                      },
                      "required": [
                        "k",
                        "d"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left",
                    "right"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                },
                "tool_parameters": {
                  "title": "末端工具动力学参数",
                  "type": "object",
                  "properties": {
                    "left": {
                      "title": "左工具参数",
                      "type": "array",
                      "minItems": 10,
                      "maxItems": 10,
                      "items": {
                        "title": "",
                        "type": "number",
                        "x-runtime-type": "float64",
                        "x-danger-level": "normal",
                        "x-field-version": 1,
                        "x-unit": "mixed"
                      },
                      "x-field-version": 1
                    },
                    "right": {
                      "title": "右工具参数",
                      "type": "array",
                      "minItems": 10,
                      "maxItems": 10,
                      "items": {
                        "title": "",
                        "type": "number",
                        "x-runtime-type": "float64",
                        "x-danger-level": "normal",
                        "x-field-version": 1,
                        "x-unit": "mixed"
                      },
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left",
                    "right"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                }
              },
              "required": [
                "robot_ip",
                "impedance",
                "tool_parameters"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "robot"
              ],
              "x-active-model-scoped": true
            },
            "teleop": {
              "title": "遥操作",
              "type": "object",
              "properties": {
                "use_incremental_control": {
                  "title": "增量控制",
                  "type": "boolean",
                  "default": true,
                  "x-field-version": 1
                },
                "arm_length_scale": {
                  "title": "臂长比例",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "ratio",
                  "minimum": 0.1,
                  "maximum": 3.0
                },
                "home_joints": {
                  "title": "Home 关节位置",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad"
                  },
                  "x-field-version": 1
                },
                "home_velocity_limits": {
                  "title": "Home 速度限制",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad/s",
                    "minimum": 0.001
                  },
                  "x-field-version": 1
                },
                "home_acceleration_limits": {
                  "title": "Home 加速度限制",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad/s²",
                    "minimum": 0.001
                  },
                  "x-field-version": 1
                }
              },
              "required": [
                "use_incremental_control",
                "arm_length_scale",
                "home_joints",
                "home_velocity_limits",
                "home_acceleration_limits"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "teleop"
              ],
              "x-active-model-scoped": true
            },
            "qp_control": {
              "title": "QP Controller",
              "type": "object",
              "properties": {
                "joint_damping_weights": {
                  "title": "关节阻尼权重",
                  "type": "object",
                  "properties": {
                    "Joint1_L": {
                      "title": "Joint1_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint2_L": {
                      "title": "Joint2_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint3_L": {
                      "title": "Joint3_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint4_L": {
                      "title": "Joint4_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint5_L": {
                      "title": "Joint5_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint6_L": {
                      "title": "Joint6_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint7_L": {
                      "title": "Joint7_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint1_R": {
                      "title": "Joint1_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint2_R": {
                      "title": "Joint2_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint3_R": {
                      "title": "Joint3_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint4_R": {
                      "title": "Joint4_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint5_R": {
                      "title": "Joint5_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint6_R": {
                      "title": "Joint6_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint7_R": {
                      "title": "Joint7_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    }
                  },
                  "required": [
                    "Joint1_L",
                    "Joint2_L",
                    "Joint3_L",
                    "Joint4_L",
                    "Joint5_L",
                    "Joint6_L",
                    "Joint7_L",
                    "Joint1_R",
                    "Joint2_R",
                    "Joint3_R",
                    "Joint4_R",
                    "Joint5_R",
                    "Joint6_R",
                    "Joint7_R"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                },
                "tasks": {
                  "title": "IK Tasks",
                  "type": "object",
                  "properties": {
                    "left_hand": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right_hand": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "left_elbow": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right_elbow": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left_hand",
                    "right_hand",
                    "left_elbow",
                    "right_elbow"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                }
              },
              "required": [
                "joint_damping_weights",
                "tasks"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "teleop"
              ],
              "x-active-model-scoped": true
            }
          },
          "required": [
            "robot_control",
            "teleop",
            "qp_control"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "camera": {
          "title": "相机",
          "type": "object",
          "properties": {
            "outputs": {
              "title": "图像输出",
              "type": "object",
              "properties": {
                "codec": {
                  "title": "四路编码",
                  "type": "string",
                  "enum": [
                    "disabled",
                    "h264",
                    "mjpeg"
                  ],
                  "enumNames": [
                    "关闭",
                    "H.264",
                    "MJPEG"
                  ],
                  "x-field-version": 1
                },
                "publish_only_with_subscribers": {
                  "title": "仅有订阅时编码",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "h264_bitrate": {
                  "title": "H.264 码率",
                  "type": "integer",
                  "minimum": 100000,
                  "maximum": 100000000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "h264_gop": {
                  "title": "H.264 GOP",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 600,
                  "x-field-version": 1
                },
                "mjpeg_quality": {
                  "title": "MJPEG 质量",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 100,
                  "x-field-version": 1
                }
              },
              "required": [
                "codec",
                "publish_only_with_subscribers",
                "h264_bitrate",
                "h264_gop",
                "mjpeg_quality"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "diagnostics": {
              "title": "诊断",
              "type": "object",
              "properties": {
                "capture_fps_log_interval_s": {
                  "title": "采集 FPS 日志周期",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "s",
                  "minimum": 0.0,
                  "maximum": 3600.0
                }
              },
              "required": [
                "capture_fps_log_interval_s"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "mosaic": {
              "title": "四宫格",
              "type": "object",
              "properties": {
                "fps": {
                  "title": "输出 FPS",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 120,
                  "x-field-version": 1
                },
                "show_timestamp": {
                  "title": "显示时间戳",
                  "type": "boolean",
                  "x-field-version": 1
                }
              },
              "required": [
                "fps",
                "show_timestamp"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "webrtc": {
              "title": "WebRTC",
              "type": "object",
              "properties": {
                "enabled": {
                  "title": "启用",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "bitrate": {
                  "title": "目标码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "min_bitrate": {
                  "title": "最小码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "max_bitrate": {
                  "title": "最大码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "gop": {
                  "title": "GOP",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 600,
                  "x-field-version": 1
                }
              },
              "required": [
                "enabled",
                "bitrate",
                "min_bitrate",
                "max_bitrate",
                "gop"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "recorder": {
              "title": "录像",
              "type": "object",
              "properties": {
                "bitrate": {
                  "title": "录像码率",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "max_bagfile_size": {
                  "title": "单包最大大小",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "byte",
                  "x-field-version": 1
                },
                "max_bagfile_duration": {
                  "title": "单包最大时长",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "s",
                  "x-field-version": 1
                }
              },
              "required": [
                "bitrate",
                "max_bagfile_size",
                "max_bagfile_duration"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            }
          },
          "required": [
            "outputs",
            "diagnostics",
            "mosaic",
            "webrtc",
            "recorder"
          ],
          "additionalProperties": false,
          "x-field-version": 1,
          "x-restart-modules": [
            "camera"
          ]
        },
        "tools": {
          "title": "工具配置",
          "type": "object",
          "properties": {
            "dm": {
              "title": "DM 电机",
              "type": "object",
              "properties": {
                "left_can_interface": {
                  "title": "左 CAN 接口",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                },
                "right_can_interface": {
                  "title": "右 CAN 接口",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                },
                "left_motor_id": {
                  "title": "左电机 ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 255,
                  "x-field-version": 1
                },
                "right_motor_id": {
                  "title": "右电机 ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 255,
                  "x-field-version": 1
                },
                "control_rate_hz": {
                  "title": "控制频率",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "Hz",
                  "minimum": 0.0
                },
                "feedback_rate_hz": {
                  "title": "反馈频率",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "Hz",
                  "minimum": 0.0
                },
                "rx_frames_per_cycle": {
                  "title": "每周期最大接收帧数",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 4096,
                  "x-field-version": 1
                },
                "vel_cmd": {
                  "title": "速度指令",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1
                },
                "kp": {
                  "title": "位置 Kp",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "minimum": 0.0
                },
                "kd": {
                  "title": "速度 Kd",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "minimum": 0.0
                },
                "current_limit": {
                  "title": "电流限制",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor1_min_position": {
                  "title": "电机 1 最小位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor1_max_position": {
                  "title": "电机 1 最大位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor2_min_position": {
                  "title": "电机 2 最小位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor2_max_position": {
                  "title": "电机 2 最大位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "auto_calibrate": {
                  "title": "自动标定",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "disable_on_shutdown": {
                  "title": "退出时失能",
                  "type": "boolean",
                  "x-field-version": 1
                }
              },
              "required": [
                "left_can_interface",
                "right_can_interface",
                "left_motor_id",
                "right_motor_id",
                "control_rate_hz",
                "feedback_rate_hz",
                "rx_frames_per_cycle",
                "vel_cmd",
                "kp",
                "kd",
                "current_limit",
                "motor1_min_position",
                "motor1_max_position",
                "motor2_min_position",
                "motor2_max_position",
                "auto_calibrate",
                "disable_on_shutdown"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "tool"
              ]
            }
          },
          "required": [
            "dm"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "extensions": {
          "title": "厂商扩展",
          "type": "object",
          "x-field-version": 1
        }
      },
      "additionalProperties": false,
      "x-api-version": "1.0",
      "x-schema-version": 1,
      "x-active-context": {
        "robot_platform": "pro",
        "robot_model": "pro_m6s_696_new"
      },
      "x-supported-pro-arm-models": [
        "m3s_615",
        "m6s_696",
        "m6s_809",
        "m6s_lite_615",
        "m6s_lite_680",
        "m6s_lite_750"
      ],
      "x-compatibility": {
        "missingField": "use_backend_default",
        "nullPatchValue": "reset_to_backend_default",
        "unknownPatchField": "reject",
        "unknownStoredExtension": "preserve",
        "concurrency": "base_revision_required"
      }
    }
  }
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 500 | config_error | 配置读取、迁移、渲染或文件操作失败 | 禁止继续读取，显示 detail.message 并提供 Backend 日志入口 |

完整 JSON 示例：

```json
{
  "detail": {
    "code": "config_error",
    "message": "Configuration file not found: /config/config.yaml",
    "errors": []
  }
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X GET 'http://127.0.0.1:8080/api/v1/config/schema'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": {
    "api_version": "1.0",
    "schema_version": 1,
    "security_mode": "token",
    "schema": {
      "$schema": "http://json-schema.org/draft-07/schema#",
      "$id": "urn:gento:apex:config-patch:v1",
      "title": "Apex 统一配置修改",
      "description": "Schema 描述 patch 字段；未提交字段保持不变，null 表示恢复 Backend 默认值。",
      "type": "object",
      "properties": {
        "deployment": {
          "title": "部署配置",
          "type": "object",
          "properties": {
            "robot_platform": {
              "title": "机器人平台",
              "type": "string",
              "enum": [
                "pro",
                "gento"
              ],
              "enumNames": [
                "Pro",
                "Gento"
              ],
              "x-field-version": 1
            },
            "compute_platform": {
              "title": "计算平台",
              "type": "string",
              "enum": [
                "orin",
                "thor"
              ],
              "enumNames": [
                "Orin",
                "Thor"
              ],
              "x-field-version": 1
            },
            "robot_model": {
              "title": "机器人型号",
              "type": "string",
              "enum": [
                "pro_m3s_615_legacy",
                "pro_m3s_615_new",
                "pro_m3s_615_m6stand",
                "pro_m3s_615_m6litestand",
                "pro_m3s_615_user",
                "pro_m6s_696_legacy",
                "pro_m6s_696_new",
                "pro_m6s_696_m6stand",
                "pro_m6s_696_m6litestand",
                "pro_m6s_696_user",
                "pro_m6s_809_legacy",
                "pro_m6s_809_new",
                "pro_m6s_809_m6stand",
                "pro_m6s_809_m6litestand",
                "pro_m6s_809_user",
                "pro_m6s_lite_615_legacy",
                "pro_m6s_lite_615_new",
                "pro_m6s_lite_615_m6stand",
                "pro_m6s_lite_615_m6litestand",
                "pro_m6s_lite_615_user",
                "pro_m6s_lite_680_legacy",
                "pro_m6s_lite_680_new",
                "pro_m6s_lite_680_m6stand",
                "pro_m6s_lite_680_m6litestand",
                "pro_m6s_lite_680_user",
                "pro_m6s_lite_750_legacy",
                "pro_m6s_lite_750_new",
                "pro_m6s_lite_750_m6stand",
                "pro_m6s_lite_750_m6litestand",
                "pro_m6s_lite_750_user",
                "Gento_luna_v2",
                "Gento_luna_v3_615",
                "Gento_luna_v3_680",
                "Gento_luna_v3_750",
                "Gento_skye_v1",
                "Gento_skye_v2_920"
              ],
              "enumNames": [
                "pro_m3s_615_legacy",
                "pro_m3s_615_new",
                "pro_m3s_615_m6stand",
                "pro_m3s_615_m6litestand",
                "pro_m3s_615_user",
                "pro_m6s_696_legacy",
                "pro_m6s_696_new",
                "pro_m6s_696_m6stand",
                "pro_m6s_696_m6litestand",
                "pro_m6s_696_user",
                "pro_m6s_809_legacy",
                "pro_m6s_809_new",
                "pro_m6s_809_m6stand",
                "pro_m6s_809_m6litestand",
                "pro_m6s_809_user",
                "pro_m6s_lite_615_legacy",
                "pro_m6s_lite_615_new",
                "pro_m6s_lite_615_m6stand",
                "pro_m6s_lite_615_m6litestand",
                "pro_m6s_lite_615_user",
                "pro_m6s_lite_680_legacy",
                "pro_m6s_lite_680_new",
                "pro_m6s_lite_680_m6stand",
                "pro_m6s_lite_680_m6litestand",
                "pro_m6s_lite_680_user",
                "pro_m6s_lite_750_legacy",
                "pro_m6s_lite_750_new",
                "pro_m6s_lite_750_m6stand",
                "pro_m6s_lite_750_m6litestand",
                "pro_m6s_lite_750_user",
                "Gento_luna_v2",
                "Gento_luna_v3_615",
                "Gento_luna_v3_680",
                "Gento_luna_v3_750",
                "Gento_skye_v1",
                "Gento_skye_v2_920"
              ],
              "x-models-by-platform": {
                "pro": [
                  "pro_m3s_615_legacy",
                  "pro_m3s_615_new",
                  "pro_m3s_615_m6stand",
                  "pro_m3s_615_m6litestand",
                  "pro_m3s_615_user",
                  "pro_m6s_696_legacy",
                  "pro_m6s_696_new",
                  "pro_m6s_696_m6stand",
                  "pro_m6s_696_m6litestand",
                  "pro_m6s_696_user",
                  "pro_m6s_809_legacy",
                  "pro_m6s_809_new",
                  "pro_m6s_809_m6stand",
                  "pro_m6s_809_m6litestand",
                  "pro_m6s_809_user",
                  "pro_m6s_lite_615_legacy",
                  "pro_m6s_lite_615_new",
                  "pro_m6s_lite_615_m6stand",
                  "pro_m6s_lite_615_m6litestand",
                  "pro_m6s_lite_615_user",
                  "pro_m6s_lite_680_legacy",
                  "pro_m6s_lite_680_new",
                  "pro_m6s_lite_680_m6stand",
                  "pro_m6s_lite_680_m6litestand",
                  "pro_m6s_lite_680_user",
                  "pro_m6s_lite_750_legacy",
                  "pro_m6s_lite_750_new",
                  "pro_m6s_lite_750_m6stand",
                  "pro_m6s_lite_750_m6litestand",
                  "pro_m6s_lite_750_user"
                ],
                "gento": [
                  "Gento_luna_v2",
                  "Gento_luna_v3_615",
                  "Gento_luna_v3_680",
                  "Gento_luna_v3_750",
                  "Gento_skye_v1",
                  "Gento_skye_v2_920"
                ]
              },
              "x-field-version": 1
            },
            "wrist_camera": {
              "title": "腕部相机",
              "type": "string",
              "x-field-version": 1
            },
            "tool_type": {
              "title": "工具类型",
              "type": "string",
              "x-field-version": 1
            },
            "teleop_mode": {
              "title": "遥操输入",
              "type": "string",
              "x-field-version": 1
            },
            "ros": {
              "title": "ROS 与 DDS",
              "type": "object",
              "properties": {
                "namespace": {
                  "title": "ROS Namespace",
                  "type": "string",
                  "pattern": "^[A-Za-z][A-Za-z0-9_]*$",
                  "x-field-version": 1
                },
                "domain_id": {
                  "title": "ROS Domain ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 232,
                  "x-field-version": 1
                },
                "localhost_only": {
                  "title": "仅本机",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "dds": {
                  "title": "DDS",
                  "type": "string",
                  "enum": [
                    "fastdds",
                    "cyclone"
                  ],
                  "enumNames": [
                    "Fast DDS",
                    "Cyclone DDS"
                  ],
                  "x-field-version": 1
                },
                "cyclonedds_interface": {
                  "title": "Cyclone DDS 网卡",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                }
              },
              "required": [
                "namespace",
                "domain_id",
                "localhost_only",
                "dds",
                "cyclonedds_interface"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "stand": {
              "title": "支架尺寸",
              "type": "object",
              "properties": {
                "shoulder_width_m": {
                  "title": "左右一轴中心距离",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "m",
                  "minimum": 0.1,
                  "maximum": 2.0
                },
                "height_m": {
                  "title": "地面到一轴中心高度",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "m",
                  "minimum": 0.1,
                  "maximum": 3.0
                }
              },
              "required": [
                "shoulder_width_m",
                "height_m"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-read-only": true
            }
          },
          "required": [
            "robot_platform",
            "compute_platform",
            "robot_model",
            "wrist_camera",
            "tool_type",
            "teleop_mode",
            "ros",
            "stand"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "active_profile": {
          "title": "当前 Pro 臂型配置",
          "type": "object",
          "properties": {
            "robot_control": {
              "title": "机器人控制",
              "type": "object",
              "properties": {
                "robot_ip": {
                  "title": "Robot IP",
                  "type": "string",
                  "format": "ipv4",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "impedance": {
                  "title": "阻抗 K/D",
                  "type": "object",
                  "properties": {
                    "left": {
                      "title": "单臂阻抗参数",
                      "type": "object",
                      "properties": {
                        "k": {
                          "title": "刚度 K",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nm/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        },
                        "d": {
                          "title": "阻尼 D",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nms/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        }
                      },
                      "required": [
                        "k",
                        "d"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right": {
                      "title": "单臂阻抗参数",
                      "type": "object",
                      "properties": {
                        "k": {
                          "title": "刚度 K",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nm/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        },
                        "d": {
                          "title": "阻尼 D",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nms/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        }
                      },
                      "required": [
                        "k",
                        "d"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left",
                    "right"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                },
                "tool_parameters": {
                  "title": "末端工具动力学参数",
                  "type": "object",
                  "properties": {
                    "left": {
                      "title": "左工具参数",
                      "type": "array",
                      "minItems": 10,
                      "maxItems": 10,
                      "items": {
                        "title": "",
                        "type": "number",
                        "x-runtime-type": "float64",
                        "x-danger-level": "normal",
                        "x-field-version": 1,
                        "x-unit": "mixed"
                      },
                      "x-field-version": 1
                    },
                    "right": {
                      "title": "右工具参数",
                      "type": "array",
                      "minItems": 10,
                      "maxItems": 10,
                      "items": {
                        "title": "",
                        "type": "number",
                        "x-runtime-type": "float64",
                        "x-danger-level": "normal",
                        "x-field-version": 1,
                        "x-unit": "mixed"
                      },
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left",
                    "right"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                }
              },
              "required": [
                "robot_ip",
                "impedance",
                "tool_parameters"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "robot"
              ],
              "x-active-model-scoped": true
            },
            "teleop": {
              "title": "遥操作",
              "type": "object",
              "properties": {
                "use_incremental_control": {
                  "title": "增量控制",
                  "type": "boolean",
                  "default": true,
                  "x-field-version": 1
                },
                "arm_length_scale": {
                  "title": "臂长比例",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "ratio",
                  "minimum": 0.1,
                  "maximum": 3.0
                },
                "home_joints": {
                  "title": "Home 关节位置",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad"
                  },
                  "x-field-version": 1
                },
                "home_velocity_limits": {
                  "title": "Home 速度限制",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad/s",
                    "minimum": 0.001
                  },
                  "x-field-version": 1
                },
                "home_acceleration_limits": {
                  "title": "Home 加速度限制",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad/s²",
                    "minimum": 0.001
                  },
                  "x-field-version": 1
                }
              },
              "required": [
                "use_incremental_control",
                "arm_length_scale",
                "home_joints",
                "home_velocity_limits",
                "home_acceleration_limits"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "teleop"
              ],
              "x-active-model-scoped": true
            },
            "qp_control": {
              "title": "QP Controller",
              "type": "object",
              "properties": {
                "joint_damping_weights": {
                  "title": "关节阻尼权重",
                  "type": "object",
                  "properties": {
                    "Joint1_L": {
                      "title": "Joint1_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint2_L": {
                      "title": "Joint2_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint3_L": {
                      "title": "Joint3_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint4_L": {
                      "title": "Joint4_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint5_L": {
                      "title": "Joint5_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint6_L": {
                      "title": "Joint6_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint7_L": {
                      "title": "Joint7_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint1_R": {
                      "title": "Joint1_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint2_R": {
                      "title": "Joint2_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint3_R": {
                      "title": "Joint3_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint4_R": {
                      "title": "Joint4_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint5_R": {
                      "title": "Joint5_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint6_R": {
                      "title": "Joint6_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint7_R": {
                      "title": "Joint7_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    }
                  },
                  "required": [
                    "Joint1_L",
                    "Joint2_L",
                    "Joint3_L",
                    "Joint4_L",
                    "Joint5_L",
                    "Joint6_L",
                    "Joint7_L",
                    "Joint1_R",
                    "Joint2_R",
                    "Joint3_R",
                    "Joint4_R",
                    "Joint5_R",
                    "Joint6_R",
                    "Joint7_R"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                },
                "tasks": {
                  "title": "IK Tasks",
                  "type": "object",
                  "properties": {
                    "left_hand": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right_hand": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "left_elbow": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right_elbow": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left_hand",
                    "right_hand",
                    "left_elbow",
                    "right_elbow"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                }
              },
              "required": [
                "joint_damping_weights",
                "tasks"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "teleop"
              ],
              "x-active-model-scoped": true
            }
          },
          "required": [
            "robot_control",
            "teleop",
            "qp_control"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "camera": {
          "title": "相机",
          "type": "object",
          "properties": {
            "outputs": {
              "title": "图像输出",
              "type": "object",
              "properties": {
                "codec": {
                  "title": "四路编码",
                  "type": "string",
                  "enum": [
                    "disabled",
                    "h264",
                    "mjpeg"
                  ],
                  "enumNames": [
                    "关闭",
                    "H.264",
                    "MJPEG"
                  ],
                  "x-field-version": 1
                },
                "publish_only_with_subscribers": {
                  "title": "仅有订阅时编码",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "h264_bitrate": {
                  "title": "H.264 码率",
                  "type": "integer",
                  "minimum": 100000,
                  "maximum": 100000000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "h264_gop": {
                  "title": "H.264 GOP",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 600,
                  "x-field-version": 1
                },
                "mjpeg_quality": {
                  "title": "MJPEG 质量",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 100,
                  "x-field-version": 1
                }
              },
              "required": [
                "codec",
                "publish_only_with_subscribers",
                "h264_bitrate",
                "h264_gop",
                "mjpeg_quality"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "diagnostics": {
              "title": "诊断",
              "type": "object",
              "properties": {
                "capture_fps_log_interval_s": {
                  "title": "采集 FPS 日志周期",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "s",
                  "minimum": 0.0,
                  "maximum": 3600.0
                }
              },
              "required": [
                "capture_fps_log_interval_s"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "mosaic": {
              "title": "四宫格",
              "type": "object",
              "properties": {
                "fps": {
                  "title": "输出 FPS",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 120,
                  "x-field-version": 1
                },
                "show_timestamp": {
                  "title": "显示时间戳",
                  "type": "boolean",
                  "x-field-version": 1
                }
              },
              "required": [
                "fps",
                "show_timestamp"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "webrtc": {
              "title": "WebRTC",
              "type": "object",
              "properties": {
                "enabled": {
                  "title": "启用",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "bitrate": {
                  "title": "目标码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "min_bitrate": {
                  "title": "最小码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "max_bitrate": {
                  "title": "最大码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "gop": {
                  "title": "GOP",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 600,
                  "x-field-version": 1
                }
              },
              "required": [
                "enabled",
                "bitrate",
                "min_bitrate",
                "max_bitrate",
                "gop"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "recorder": {
              "title": "录像",
              "type": "object",
              "properties": {
                "bitrate": {
                  "title": "录像码率",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "max_bagfile_size": {
                  "title": "单包最大大小",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "byte",
                  "x-field-version": 1
                },
                "max_bagfile_duration": {
                  "title": "单包最大时长",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "s",
                  "x-field-version": 1
                }
              },
              "required": [
                "bitrate",
                "max_bagfile_size",
                "max_bagfile_duration"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            }
          },
          "required": [
            "outputs",
            "diagnostics",
            "mosaic",
            "webrtc",
            "recorder"
          ],
          "additionalProperties": false,
          "x-field-version": 1,
          "x-restart-modules": [
            "camera"
          ]
        },
        "tools": {
          "title": "工具配置",
          "type": "object",
          "properties": {
            "dm": {
              "title": "DM 电机",
              "type": "object",
              "properties": {
                "left_can_interface": {
                  "title": "左 CAN 接口",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                },
                "right_can_interface": {
                  "title": "右 CAN 接口",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                },
                "left_motor_id": {
                  "title": "左电机 ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 255,
                  "x-field-version": 1
                },
                "right_motor_id": {
                  "title": "右电机 ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 255,
                  "x-field-version": 1
                },
                "control_rate_hz": {
                  "title": "控制频率",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "Hz",
                  "minimum": 0.0
                },
                "feedback_rate_hz": {
                  "title": "反馈频率",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "Hz",
                  "minimum": 0.0
                },
                "rx_frames_per_cycle": {
                  "title": "每周期最大接收帧数",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 4096,
                  "x-field-version": 1
                },
                "vel_cmd": {
                  "title": "速度指令",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1
                },
                "kp": {
                  "title": "位置 Kp",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "minimum": 0.0
                },
                "kd": {
                  "title": "速度 Kd",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "minimum": 0.0
                },
                "current_limit": {
                  "title": "电流限制",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor1_min_position": {
                  "title": "电机 1 最小位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor1_max_position": {
                  "title": "电机 1 最大位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor2_min_position": {
                  "title": "电机 2 最小位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor2_max_position": {
                  "title": "电机 2 最大位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "auto_calibrate": {
                  "title": "自动标定",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "disable_on_shutdown": {
                  "title": "退出时失能",
                  "type": "boolean",
                  "x-field-version": 1
                }
              },
              "required": [
                "left_can_interface",
                "right_can_interface",
                "left_motor_id",
                "right_motor_id",
                "control_rate_hz",
                "feedback_rate_hz",
                "rx_frames_per_cycle",
                "vel_cmd",
                "kp",
                "kd",
                "current_limit",
                "motor1_min_position",
                "motor1_max_position",
                "motor2_min_position",
                "motor2_max_position",
                "auto_calibrate",
                "disable_on_shutdown"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "tool"
              ]
            }
          },
          "required": [
            "dm"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "extensions": {
          "title": "厂商扩展",
          "type": "object",
          "x-field-version": 1
        }
      },
      "additionalProperties": false,
      "x-api-version": "1.0",
      "x-schema-version": 1,
      "x-active-context": {
        "robot_platform": "pro",
        "robot_model": "pro_m6s_696_new"
      },
      "x-supported-pro-arm-models": [
        "m3s_615",
        "m6s_696",
        "m6s_809",
        "m6s_lite_615",
        "m6s_lite_680",
        "m6s_lite_750"
      ],
      "x-compatibility": {
        "missingField": "use_backend_default",
        "nullPatchValue": "reset_to_backend_default",
        "unknownPatchField": "reject",
        "unknownStoredExtension": "preserve",
        "concurrency": "base_revision_required"
      }
    }
  }
}
```

### 接口名：校验配置修改

- 状态：`[已实现]`
- 方法与路径：`POST /api/v1/config/validate`
- 用途：校验 patch，并预览归一化结果、变化路径和影响模块。
- 是否需要 token：否
- 建议超时：30 秒
- 幂等性：只读；同一配置基线上的重复请求返回相同结果。
- 副作用：无重启、无保存。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Content-Type | 是 | application/json | Body 为 JSON |

#### 请求参数

| 字段名 | 类型 | 必填 | 取值/约束 | 单位 | 含义 | 示例值 |
|---|---|---|---|---|---|---|
| base_revision | integer | 是 | >=0；必须等于 GET 返回的 revision | 无 | 乐观锁基线 | 1 |
| schema_version | integer 或 null | 否 | 省略或等于 1；不匹配返回 409 | 无 | 前端使用的 Schema 版本 | 1 |
| expected_robot_model | string | 是 | 必须等于 GET data.active.robot_model | 无 | 防止参数写入错误型号 | pro_m6s_696_new |
| patch | object | 是 | 非空；顶层仅 deployment/active_profile/storage/recording/camera/tools/extensions | 无 | 变化字段树；叶子 null 表示恢复 Backend 默认 | {   "active_profile": {     "teleop": {       "arm_length_scale": 1.05     }   } } |

完整请求：

```json
{
  "base_revision": 1,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "active_profile": {
      "teleop": {
        "arm_length_scale": 1.05
      }
    }
  }
}
```

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data.valid | boolean | 是 | 通过时固定 true；失败走 HTTP 错误 | true |
| data.normalized_patch | object | 是 | Backend 接受的 patch | {   "active_profile": {     "teleop": {       "arm_length_scale": 1.05     }   } } |
| data.derived_geometry | object | 是 | 基于 patch 合并后 candidate config 计算的只读派生几何 | `{\"stand\":{\"joint1_axis_distance_m\":1.4,\"arm_mount_center_distance_m\":1.0828001,...}}` |
| data.active_profile | object | 是 | 应用 patch 后的完整当前 profile | 见完整 JSON |
| data.changed_paths | string[] | 是 | 完整配置树变化路径 | ["profiles.pro.m6s_696.teleop.arm_length_scale"] |
| data.affected_modules | string[] | 是 | 模块 id | ["teleop"] |
| data.restart_required | string[] | 是 | 展示用 systemd unit | ["apex-teleop.service"] |
| data.warnings | object[] | 是 | 当前实现返回空数组 | [] |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": {
    "valid": true,
    "normalized_patch": {
      "active_profile": {
        "teleop": {
          "arm_length_scale": 1.05
        }
      }
    },
    "active_profile": {
      "robot_control": {
        "robot_ip": "6.6.7.190",
        "impedance": {
          "left": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          },
          "right": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          }
        },
        "tool_parameters": {
          "left": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ],
          "right": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ]
        }
      },
      "teleop": {
        "use_incremental_control": true,
        "arm_length_scale": 1.05,
        "home_joints": [
          1.7,
          -1.1,
          -1.1,
          -2.0,
          -0.37,
          0.13,
          0.55,
          -1.7,
          -1.1,
          1.1,
          -2.0,
          0.37,
          0.13,
          -0.55
        ],
        "home_velocity_limits": [
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2
        ],
        "home_acceleration_limits": [
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5
        ]
      },
      "qp_control": {
        "joint_damping_weights": {
          "Joint1_L": 1.0,
          "Joint2_L": 1.0,
          "Joint3_L": 1.0,
          "Joint4_L": 1.0,
          "Joint5_L": 0.3,
          "Joint6_L": 0.5,
          "Joint7_L": 0.5,
          "Joint1_R": 1.0,
          "Joint2_R": 1.0,
          "Joint3_R": 1.0,
          "Joint4_R": 1.0,
          "Joint5_R": 0.3,
          "Joint6_R": 0.5,
          "Joint7_R": 0.5
        },
        "tasks": {
          "left_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "right_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "left_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          },
          "right_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          }
        }
      }
    },
    "changed_paths": [
      "profiles.pro.m6s_696.teleop.arm_length_scale"
    ],
    "affected_modules": [
      "teleop"
    ],
    "restart_required": [
      "apex-teleop.service"
    ],
    "warnings": []
  }
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 400 | invalid_request | 字段、类型、范围、交叉约束或 patch 结构错误 | 逐项绑定 detail.errors；无 errors 时显示 detail.message |
| 409 | revision_conflict | revision、型号或 schema version 已变化 | 丢弃本地基线，重新 GET Schema 和 Config，再让用户确认 |
| 500 | config_error | 配置读取、迁移、渲染或文件操作失败 | 禁止继续保存，显示 message 并提供模块日志入口 |
| 500 | config_error | 历史配置读取失败 | 显示 detail.message 并提供 Backend 日志入口 |

完整 JSON 示例：

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "Configuration validation failed",
    "errors": [
      {
        "path": "profiles.pro.m6s_696.teleop.arm_length_scale",
        "message": "必须是数值，不能使用字符串或布尔值",
        "code": "type"
      }
    ]
  }
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X POST 'http://127.0.0.1:8080/api/v1/config/validate' \
+  -H 'Content-Type: application/json' \
+  --data-binary '{"base_revision":1,"schema_version":1,"expected_robot_model":"pro_m6s_696_new","patch":{"active_profile":{"teleop":{"arm_length_scale":1.05}}}}'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": {
    "valid": true,
    "normalized_patch": {
      "active_profile": {
        "teleop": {
          "arm_length_scale": 1.05
        }
      }
    },
    "active_profile": {
      "robot_control": {
        "robot_ip": "6.6.7.190",
        "impedance": {
          "left": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          },
          "right": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          }
        },
        "tool_parameters": {
          "left": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ],
          "right": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ]
        }
      },
      "teleop": {
        "use_incremental_control": true,
        "arm_length_scale": 1.05,
        "home_joints": [
          1.7,
          -1.1,
          -1.1,
          -2.0,
          -0.37,
          0.13,
          0.55,
          -1.7,
          -1.1,
          1.1,
          -2.0,
          0.37,
          0.13,
          -0.55
        ],
        "home_velocity_limits": [
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2
        ],
        "home_acceleration_limits": [
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5
        ]
      },
      "qp_control": {
        "joint_damping_weights": {
          "Joint1_L": 1.0,
          "Joint2_L": 1.0,
          "Joint3_L": 1.0,
          "Joint4_L": 1.0,
          "Joint5_L": 0.3,
          "Joint6_L": 0.5,
          "Joint7_L": 0.5,
          "Joint1_R": 1.0,
          "Joint2_R": 1.0,
          "Joint3_R": 1.0,
          "Joint4_R": 1.0,
          "Joint5_R": 0.3,
          "Joint6_R": 0.5,
          "Joint7_R": 0.5
        },
        "tasks": {
          "left_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "right_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "left_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          },
          "right_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          }
        }
      }
    },
    "changed_paths": [
      "profiles.pro.m6s_696.teleop.arm_length_scale"
    ],
    "affected_modules": [
      "teleop"
    ],
    "restart_required": [
      "apex-teleop.service"
    ],
    "warnings": []
  }
}
```

### 接口名：保存配置修改

- 状态：`[已实现]`
- 方法与路径：`PATCH /api/v1/config`
- 用途：原子保存 patch、生成运行时文件和新 revision，但不重启模块。
- 是否需要 token：仅 `security_mode=token`
- 建议超时：30 秒
- 幂等性：有变化时每次成功调用都产生新 revision；无变化时不增加 revision。
- 副作用：写 config/history/generated/state；不重启。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Content-Type | 是 | application/json | Body 为 JSON |
| X-Apex-Config-Token | 仅 token 模式 | aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa | unsecured 模式不读取该 Header |

#### 请求参数

| 字段名 | 类型 | 必填 | 取值/约束 | 单位 | 含义 | 示例值 |
|---|---|---|---|---|---|---|
| base_revision | integer | 是 | >=0；必须等于 GET 返回的 revision | 无 | 乐观锁基线 | 1 |
| schema_version | integer 或 null | 否 | 省略或等于 1；不匹配返回 409 | 无 | 前端使用的 Schema 版本 | 1 |
| expected_robot_model | string | 是 | 必须等于 GET data.active.robot_model | 无 | 防止参数写入错误型号 | pro_m6s_696_new |
| patch | object | 是 | 非空；顶层仅 deployment/active_profile/storage/recording/camera/tools/extensions | 无 | 变化字段树；叶子 null 表示恢复 Backend 默认 | {   "active_profile": {     "teleop": {       "arm_length_scale": 1.05     }   } } |

完整请求：

```json
{
  "base_revision": 1,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "active_profile": {
      "teleop": {
        "arm_length_scale": 1.05
      }
    }
  }
}
```

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data.revision | integer | 是 | 保存后的 revision | 2 |
| data.changed_paths | string[] | 是 | 完整配置路径 | ["profiles.pro.m6s_696.teleop.arm_length_scale"] |
| data.affected_modules | string[] | 有变化时是 | 本次变化影响模块；无变化响应当前省略 | ["teleop"] |
| data.pending_restart | string[] | 是 | 累计待应用模块 | ["teleop"] |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": {
    "revision": 2,
    "changed_paths": [
      "profiles.pro.m6s_696.teleop.arm_length_scale"
    ],
    "affected_modules": [
      "teleop"
    ],
    "pending_restart": [
      "teleop"
    ]
  }
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 401 | `unauthorized` | 仅 token 模式：token 缺失或错误 | 进入凭据设置，禁止自动重试 |
| 400 | invalid_request | 字段、类型、范围、交叉约束或 patch 结构错误 | 逐项绑定 detail.errors；无 errors 时显示 detail.message |
| 409 | revision_conflict | revision、型号或 schema version 已变化 | 丢弃本地基线，重新 GET Schema 和 Config，再让用户确认 |
| 500 | config_error | 配置读取、迁移、渲染或文件操作失败 | 禁止继续保存，显示 message 并提供模块日志入口 |
| 422 | `invalid_request` | HTTP Body 不能按请求模型解析 | 按 detail.errors[].path 显示请求格式错误 |

完整 JSON 示例：

```json
{
  "detail": "Missing or invalid X-Apex-Config-Token"
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X PATCH 'http://127.0.0.1:8080/api/v1/config' \
+  -H 'Content-Type: application/json' \
+  -H 'X-Apex-Config-Token: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' \
+  --data-binary '{"base_revision":1,"schema_version":1,"expected_robot_model":"pro_m6s_696_new","patch":{"active_profile":{"teleop":{"arm_length_scale":1.05}}}}'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": {
    "revision": 2,
    "changed_paths": [
      "profiles.pro.m6s_696.teleop.arm_length_scale"
    ],
    "affected_modules": [
      "teleop"
    ],
    "pending_restart": [
      "teleop"
    ]
  }
}
```

### 接口名：应用已保存配置

- 状态：`[已实现]`
- 方法与路径：`POST /api/v1/config/apply`
- 用途：将当前 revision 的生成文件应用到待生效模块。
- 是否需要 token：仅 `security_mode=token`
- 建议超时：360 秒
- 幂等性：已无 pending 模块时重复 apply 返回成功且不重启；执行中断线后先 GET Config 再决定。
- 副作用：同步应用 robot/teleop/camera/tool；Backend 在 HTTP 响应发送后重启。Robot 变化时先停 Teleop，再重启 Robot，再恢复 Teleop。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Content-Type | 是 | application/json | Body 为 JSON |
| X-Apex-Config-Token | 仅 token 模式 | aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa | unsecured 模式不读取该 Header |

#### 请求参数

| 字段名 | 类型 | 必填 | 取值/约束 | 单位 | 含义 | 示例值 |
|---|---|---|---|---|---|---|
| revision | integer | 是 | >=1；必须等于当前 revision | 无 | 待应用 revision | 2 |
| confirm | boolean | 是（业务） | 必须为 true；省略时模型默认 false 并返回 400 | 无 | 明确确认重启 | true |

完整请求：

```json
{
  "revision": 2,
  "confirm": true
}
```

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data.revision | integer | 是 | 已处理 revision | 2 |
| data.modules | string[] | 是 | 调用前 pending 模块 | ["teleop"] |
| data.result.applied | string[] | 是 | 同步成功模块 | ["teleop"] |
| data.result.failed | object[] | 是 | 失败明细；成功为空 | [] |
| data.result.deferred | string[] | 是 | 响应后处理模块 | [] |
| data.result.skipped | string[] | 是 | 无需操作模块 | [] |
| data.result.scheduled_after_response | string[] | 仅 Backend 待重启时 | 收到 backend 后进入重连 | ["backend"] |
| data.state.applied_revision | integer | 是 | 已应用 revision | 2 |
| data.state.pending_modules | string[] | 是 | 剩余待应用模块 | [] |
| data.state.migration_notes | string[] | 是 | 迁移记录 | 见完整 JSON |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": {
    "revision": 2,
    "modules": [
      "teleop"
    ],
    "result": {
      "applied": [
        "teleop"
      ],
      "failed": [],
      "deferred": [],
      "skipped": []
    },
    "state": {
      "applied_revision": 2,
      "pending_modules": [],
      "migration_notes": [
        "imported legacy configuration from /tmp/apex-config-contract.F8gwnl/apex.env"
      ]
    }
  }
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 400 | 无 | confirm 不是 true | 保持确认对话框，不发送 apply |
| 401 | `unauthorized` | 仅 token 模式：token 缺失或错误 | 进入凭据设置 |
| 409 | revision_conflict | 请求 revision 不是当前 revision | 重新 GET Config |
| 500 | config_error | 候选运行时或状态文件失败 | 停止重试并展示日志入口 |
| 503 | apply_failed | 模块操作失败；Backend 已尝试恢复上一运行时 | 展示 failed 和 recovery，禁止自动再次 apply |
| 422 | 无 | 请求模型错误 | 显示请求格式错误 |

完整 JSON 示例：

```json
{
  "detail": {
    "code": "apply_failed",
    "message": "Module restart failed; previous runtime configuration restored",
    "failed": [
      {
        "module": "teleop",
        "stage": "restart",
        "error": "apex-teleop.service restart failed"
      }
    ],
    "restored_revision": 1,
    "recovery": {
      "applied": [
        "teleop"
      ],
      "failed": [],
      "deferred": [],
      "skipped": []
    }
  }
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X POST 'http://127.0.0.1:8080/api/v1/config/apply' \
+  -H 'Content-Type: application/json' \
+  -H 'X-Apex-Config-Token: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' \
+  --data-binary '{"revision":2,"confirm":true}'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": {
    "revision": 2,
    "modules": [
      "teleop"
    ],
    "result": {
      "applied": [
        "teleop"
      ],
      "failed": [],
      "deferred": [],
      "skipped": []
    },
    "state": {
      "applied_revision": 2,
      "pending_modules": [],
      "migration_notes": [
        "imported legacy configuration from /tmp/apex-config-contract.F8gwnl/apex.env"
      ]
    }
  }
}
```

### 接口名：读取配置历史

- 状态：`[已实现]`
- 方法与路径：`GET /api/v1/config/history`
- 用途：列出当前 revision 和历史快照元数据。
- 是否需要 token：否
- 建议超时：30 秒
- 幂等性：只读；重复调用不改变历史。
- 副作用：无重启、无写盘。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Accept | 否 | application/json | 省略时也返回 JSON |

#### 请求参数

无 Path、Query、Body 参数。

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data | object[] | 是 | revision 列表；当前项在首位 | 见完整 JSON |
| data[].revision | integer | 是 | revision 编号 | 2 |
| data[].schema_version | integer | 是 | 快照 Schema 版本 | 1 |
| data[].robot_model | string | 是 | 快照型号 | pro_m6s_696_new |
| data[].current | boolean | 仅当前项 | true 表示当前 config.yaml | true |
| data[].file | string | 仅历史项 | Backend 内部历史文件名；前端不可拼路径 | config-000001.yaml |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": [
    {
      "revision": 2,
      "schema_version": 1,
      "robot_model": "pro_m6s_696_new",
      "current": true
    },
    {
      "revision": 1,
      "schema_version": 1,
      "robot_model": "pro_m6s_696_new",
      "file": "config-000001.yaml"
    }
  ]
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 500 | config_error | 历史配置读取失败 | 显示 detail.message 并提供 Backend 日志入口 |

完整 JSON 示例：

```json
{
  "detail": {
    "code": "config_error",
    "message": "Cannot read configuration history/config-000001.yaml",
    "errors": []
  }
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X GET 'http://127.0.0.1:8080/api/v1/config/history'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": [
    {
      "revision": 2,
      "schema_version": 1,
      "robot_model": "pro_m6s_696_new",
      "current": true
    },
    {
      "revision": 1,
      "schema_version": 1,
      "robot_model": "pro_m6s_696_new",
      "file": "config-000001.yaml"
    }
  ]
}
```

### 接口名：回滚到历史配置

- 状态：`[已实现]`
- 方法与路径：`POST /api/v1/config/rollback`
- 用途：把历史逻辑配置迁移后保存为一个新 revision。
- 是否需要 token：仅 `security_mode=token`
- 建议超时：30 秒
- 幂等性：每次成功都会创建新 revision，不能用重复提交代替读取最新状态。
- 副作用：写配置和运行时文件；不重启，必须再 apply。

#### 请求头

| 头 | 必填 | 值 | 说明 |
|---|---|---|---|
| Content-Type | 是 | application/json | Body 为 JSON |
| X-Apex-Config-Token | 仅 token 模式 | aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa | unsecured 模式不读取该 Header |

#### 请求参数

| 字段名 | 类型 | 必填 | 取值/约束 | 单位 | 含义 | 示例值 |
|---|---|---|---|---|---|---|
| target_revision | integer | 是 | >=1；必须存在于 history | 无 | 源历史 revision | 1 |
| base_revision | integer | 是 | >=1；必须等于当前 revision | 无 | 乐观锁基线 | 2 |

完整请求：

```json
{
  "target_revision": 1,
  "base_revision": 2
}
```

#### 成功响应体

| 字段名 | 类型 | 一定返回 | 含义 | 示例值 |
|---|---|---|---|---|
| ok | boolean | 是 | 成功标志 | true |
| data.revision | integer | 是 | 新 revision，不等于 target_revision | 3 |
| data.restored_from_revision | integer | 是 | 历史来源 | 1 |
| data.changed_paths | string[] | 是 | 恢复产生的变化路径 | ["profiles.pro.m6s_696.teleop.arm_length_scale","revision"] |
| data.pending_restart | string[] | 是 | 仍需 apply 的模块 | ["teleop"] |

完整 JSON 示例：

```json
{
  "ok": true,
  "data": {
    "revision": 3,
    "restored_from_revision": 1,
    "changed_paths": [
      "profiles.pro.m6s_696.teleop.arm_length_scale",
      "revision"
    ],
    "pending_restart": [
      "teleop"
    ]
  }
}
```

#### 失败响应

| HTTP | detail.code | 触发条件 | 前端处理 |
|---|---|---|---|
| 401 | `unauthorized` | 仅 token 模式：token 缺失或错误 | 进入凭据设置 |
| 400 | invalid_request | 字段、类型、范围、交叉约束或 patch 结构错误 | 逐项绑定 detail.errors；无 errors 时显示 detail.message |
| 409 | revision_conflict | revision、型号或 schema version 已变化 | 丢弃本地基线，重新 GET Schema 和 Config，再让用户确认 |
| 500 | config_error | 配置读取、迁移、渲染或文件操作失败 | 禁止继续保存，显示 message 并提供模块日志入口 |
| 422 | `invalid_request` | HTTP Body 不能按请求模型解析 | 按 detail.errors[].path 显示请求格式错误 |

完整 JSON 示例：

```json
{
  "detail": {
    "code": "revision_conflict",
    "message": "Revision changed from 2 to 3; reload configuration",
    "errors": {
      "current_revision": 3
    }
  }
}
```

#### 可直接执行的 curl

```bash
curl --fail-with-body -X POST 'http://127.0.0.1:8080/api/v1/config/rollback' \
+  -H 'Content-Type: application/json' \
+  -H 'X-Apex-Config-Token: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' \
+  --data-binary '{"target_revision":1,"base_revision":2}'
```

实际返回：下列响应于 2026-09-10 使用当前路由和 ConfigManager 在隔离目录中执行获得。

```json
{
  "ok": true,
  "data": {
    "revision": 3,
    "restored_from_revision": 1,
    "changed_paths": [
      "profiles.pro.m6s_696.teleop.arm_length_scale",
      "revision"
    ],
    "pending_restart": [
      "teleop"
    ]
  }
}
```

## 4. `GET /config/schema` 完整契约

### 4.1 完整真实响应

以下是 2026-09-10 对当前 `pro_m6s_696_new` 环境执行 GET 得到的完整 JSON；没有删除字段。

```json
{
  "ok": true,
  "data": {
    "api_version": "1.0",
    "schema_version": 1,
    "security_mode": "token",
    "schema": {
      "$schema": "http://json-schema.org/draft-07/schema#",
      "$id": "urn:gento:apex:config-patch:v1",
      "title": "Apex 统一配置修改",
      "description": "Schema 描述 patch 字段；未提交字段保持不变，null 表示恢复 Backend 默认值。",
      "type": "object",
      "properties": {
        "deployment": {
          "title": "部署配置",
          "type": "object",
          "properties": {
            "robot_platform": {
              "title": "机器人平台",
              "type": "string",
              "enum": [
                "pro",
                "gento"
              ],
              "enumNames": [
                "Pro",
                "Gento"
              ],
              "x-field-version": 1
            },
            "compute_platform": {
              "title": "计算平台",
              "type": "string",
              "enum": [
                "orin",
                "thor"
              ],
              "enumNames": [
                "Orin",
                "Thor"
              ],
              "x-field-version": 1
            },
            "robot_model": {
              "title": "机器人型号",
              "type": "string",
              "enum": [
                "pro_m3s_615_legacy",
                "pro_m3s_615_new",
                "pro_m3s_615_m6stand",
                "pro_m3s_615_m6litestand",
                "pro_m3s_615_user",
                "pro_m6s_696_legacy",
                "pro_m6s_696_new",
                "pro_m6s_696_m6stand",
                "pro_m6s_696_m6litestand",
                "pro_m6s_696_user",
                "pro_m6s_809_legacy",
                "pro_m6s_809_new",
                "pro_m6s_809_m6stand",
                "pro_m6s_809_m6litestand",
                "pro_m6s_809_user",
                "pro_m6s_lite_615_legacy",
                "pro_m6s_lite_615_new",
                "pro_m6s_lite_615_m6stand",
                "pro_m6s_lite_615_m6litestand",
                "pro_m6s_lite_615_user",
                "pro_m6s_lite_680_legacy",
                "pro_m6s_lite_680_new",
                "pro_m6s_lite_680_m6stand",
                "pro_m6s_lite_680_m6litestand",
                "pro_m6s_lite_680_user",
                "pro_m6s_lite_750_legacy",
                "pro_m6s_lite_750_new",
                "pro_m6s_lite_750_m6stand",
                "pro_m6s_lite_750_m6litestand",
                "pro_m6s_lite_750_user",
                "Gento_luna_v2",
                "Gento_luna_v3_615",
                "Gento_luna_v3_680",
                "Gento_luna_v3_750",
                "Gento_skye_v1",
                "Gento_skye_v2_920"
              ],
              "enumNames": [
                "pro_m3s_615_legacy",
                "pro_m3s_615_new",
                "pro_m3s_615_m6stand",
                "pro_m3s_615_m6litestand",
                "pro_m3s_615_user",
                "pro_m6s_696_legacy",
                "pro_m6s_696_new",
                "pro_m6s_696_m6stand",
                "pro_m6s_696_m6litestand",
                "pro_m6s_696_user",
                "pro_m6s_809_legacy",
                "pro_m6s_809_new",
                "pro_m6s_809_m6stand",
                "pro_m6s_809_m6litestand",
                "pro_m6s_809_user",
                "pro_m6s_lite_615_legacy",
                "pro_m6s_lite_615_new",
                "pro_m6s_lite_615_m6stand",
                "pro_m6s_lite_615_m6litestand",
                "pro_m6s_lite_615_user",
                "pro_m6s_lite_680_legacy",
                "pro_m6s_lite_680_new",
                "pro_m6s_lite_680_m6stand",
                "pro_m6s_lite_680_m6litestand",
                "pro_m6s_lite_680_user",
                "pro_m6s_lite_750_legacy",
                "pro_m6s_lite_750_new",
                "pro_m6s_lite_750_m6stand",
                "pro_m6s_lite_750_m6litestand",
                "pro_m6s_lite_750_user",
                "Gento_luna_v2",
                "Gento_luna_v3_615",
                "Gento_luna_v3_680",
                "Gento_luna_v3_750",
                "Gento_skye_v1",
                "Gento_skye_v2_920"
              ],
              "x-models-by-platform": {
                "pro": [
                  "pro_m3s_615_legacy",
                  "pro_m3s_615_new",
                  "pro_m3s_615_m6stand",
                  "pro_m3s_615_m6litestand",
                  "pro_m3s_615_user",
                  "pro_m6s_696_legacy",
                  "pro_m6s_696_new",
                  "pro_m6s_696_m6stand",
                  "pro_m6s_696_m6litestand",
                  "pro_m6s_696_user",
                  "pro_m6s_809_legacy",
                  "pro_m6s_809_new",
                  "pro_m6s_809_m6stand",
                  "pro_m6s_809_m6litestand",
                  "pro_m6s_809_user",
                  "pro_m6s_lite_615_legacy",
                  "pro_m6s_lite_615_new",
                  "pro_m6s_lite_615_m6stand",
                  "pro_m6s_lite_615_m6litestand",
                  "pro_m6s_lite_615_user",
                  "pro_m6s_lite_680_legacy",
                  "pro_m6s_lite_680_new",
                  "pro_m6s_lite_680_m6stand",
                  "pro_m6s_lite_680_m6litestand",
                  "pro_m6s_lite_680_user",
                  "pro_m6s_lite_750_legacy",
                  "pro_m6s_lite_750_new",
                  "pro_m6s_lite_750_m6stand",
                  "pro_m6s_lite_750_m6litestand",
                  "pro_m6s_lite_750_user"
                ],
                "gento": [
                  "Gento_luna_v2",
                  "Gento_luna_v3_615",
                  "Gento_luna_v3_680",
                  "Gento_luna_v3_750",
                  "Gento_skye_v1",
                  "Gento_skye_v2_920"
                ]
              },
              "x-field-version": 1
            },
            "wrist_camera": {
              "title": "腕部相机",
              "type": "string",
              "x-field-version": 1
            },
            "tool_type": {
              "title": "工具类型",
              "type": "string",
              "x-field-version": 1
            },
            "teleop_mode": {
              "title": "遥操输入",
              "type": "string",
              "x-field-version": 1
            },
            "ros": {
              "title": "ROS 与 DDS",
              "type": "object",
              "properties": {
                "namespace": {
                  "title": "ROS Namespace",
                  "type": "string",
                  "pattern": "^[A-Za-z][A-Za-z0-9_]*$",
                  "x-field-version": 1
                },
                "domain_id": {
                  "title": "ROS Domain ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 232,
                  "x-field-version": 1
                },
                "localhost_only": {
                  "title": "仅本机",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "dds": {
                  "title": "DDS",
                  "type": "string",
                  "enum": [
                    "fastdds",
                    "cyclone"
                  ],
                  "enumNames": [
                    "Fast DDS",
                    "Cyclone DDS"
                  ],
                  "x-field-version": 1
                },
                "cyclonedds_interface": {
                  "title": "Cyclone DDS 网卡",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                }
              },
              "required": [
                "namespace",
                "domain_id",
                "localhost_only",
                "dds",
                "cyclonedds_interface"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "stand": {
              "title": "支架尺寸",
              "type": "object",
              "properties": {
                "shoulder_width_m": {
                  "title": "左右一轴中心距离",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "m",
                  "minimum": 0.1,
                  "maximum": 2.0
                },
                "height_m": {
                  "title": "地面到一轴中心高度",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "m",
                  "minimum": 0.1,
                  "maximum": 3.0
                }
              },
              "required": [
                "shoulder_width_m",
                "height_m"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-read-only": true
            }
          },
          "required": [
            "robot_platform",
            "compute_platform",
            "robot_model",
            "wrist_camera",
            "tool_type",
            "teleop_mode",
            "ros",
            "stand"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "active_profile": {
          "title": "当前 Pro 臂型配置",
          "type": "object",
          "properties": {
            "robot_control": {
              "title": "机器人控制",
              "type": "object",
              "properties": {
                "robot_ip": {
                  "title": "Robot IP",
                  "type": "string",
                  "format": "ipv4",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "impedance": {
                  "title": "阻抗 K/D",
                  "type": "object",
                  "properties": {
                    "left": {
                      "title": "单臂阻抗参数",
                      "type": "object",
                      "properties": {
                        "k": {
                          "title": "刚度 K",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nm/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        },
                        "d": {
                          "title": "阻尼 D",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nms/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        }
                      },
                      "required": [
                        "k",
                        "d"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right": {
                      "title": "单臂阻抗参数",
                      "type": "object",
                      "properties": {
                        "k": {
                          "title": "刚度 K",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nm/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        },
                        "d": {
                          "title": "阻尼 D",
                          "type": "array",
                          "minItems": 7,
                          "maxItems": 7,
                          "items": {
                            "title": "",
                            "type": "number",
                            "x-runtime-type": "float64",
                            "x-danger-level": "normal",
                            "x-field-version": 1,
                            "x-unit": "Nms/rad",
                            "minimum": 0.0
                          },
                          "x-field-version": 1
                        }
                      },
                      "required": [
                        "k",
                        "d"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left",
                    "right"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                },
                "tool_parameters": {
                  "title": "末端工具动力学参数",
                  "type": "object",
                  "properties": {
                    "left": {
                      "title": "左工具参数",
                      "type": "array",
                      "minItems": 10,
                      "maxItems": 10,
                      "items": {
                        "title": "",
                        "type": "number",
                        "x-runtime-type": "float64",
                        "x-danger-level": "normal",
                        "x-field-version": 1,
                        "x-unit": "mixed"
                      },
                      "x-field-version": 1
                    },
                    "right": {
                      "title": "右工具参数",
                      "type": "array",
                      "minItems": 10,
                      "maxItems": 10,
                      "items": {
                        "title": "",
                        "type": "number",
                        "x-runtime-type": "float64",
                        "x-danger-level": "normal",
                        "x-field-version": 1,
                        "x-unit": "mixed"
                      },
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left",
                    "right"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                }
              },
              "required": [
                "robot_ip",
                "impedance",
                "tool_parameters"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "robot"
              ],
              "x-active-model-scoped": true
            },
            "teleop": {
              "title": "遥操作",
              "type": "object",
              "properties": {
                "use_incremental_control": {
                  "title": "增量控制",
                  "type": "boolean",
                  "default": true,
                  "x-field-version": 1
                },
                "arm_length_scale": {
                  "title": "臂长比例",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "x-unit": "ratio",
                  "minimum": 0.1,
                  "maximum": 3.0
                },
                "home_joints": {
                  "title": "Home 关节位置",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad"
                  },
                  "x-field-version": 1
                },
                "home_velocity_limits": {
                  "title": "Home 速度限制",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad/s",
                    "minimum": 0.001
                  },
                  "x-field-version": 1
                },
                "home_acceleration_limits": {
                  "title": "Home 加速度限制",
                  "type": "array",
                  "minItems": 14,
                  "maxItems": 14,
                  "items": {
                    "title": "",
                    "type": "number",
                    "x-runtime-type": "float64",
                    "x-danger-level": "normal",
                    "x-field-version": 1,
                    "x-unit": "rad/s²",
                    "minimum": 0.001
                  },
                  "x-field-version": 1
                }
              },
              "required": [
                "use_incremental_control",
                "arm_length_scale",
                "home_joints",
                "home_velocity_limits",
                "home_acceleration_limits"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "teleop"
              ],
              "x-active-model-scoped": true
            },
            "qp_control": {
              "title": "QP Controller",
              "type": "object",
              "properties": {
                "joint_damping_weights": {
                  "title": "关节阻尼权重",
                  "type": "object",
                  "properties": {
                    "Joint1_L": {
                      "title": "Joint1_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint2_L": {
                      "title": "Joint2_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint3_L": {
                      "title": "Joint3_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint4_L": {
                      "title": "Joint4_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint5_L": {
                      "title": "Joint5_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint6_L": {
                      "title": "Joint6_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint7_L": {
                      "title": "Joint7_L",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint1_R": {
                      "title": "Joint1_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint2_R": {
                      "title": "Joint2_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint3_R": {
                      "title": "Joint3_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint4_R": {
                      "title": "Joint4_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint5_R": {
                      "title": "Joint5_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint6_R": {
                      "title": "Joint6_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    },
                    "Joint7_R": {
                      "title": "Joint7_R",
                      "type": "number",
                      "x-runtime-type": "float64",
                      "x-danger-level": "high",
                      "x-field-version": 1,
                      "minimum": 0.0
                    }
                  },
                  "required": [
                    "Joint1_L",
                    "Joint2_L",
                    "Joint3_L",
                    "Joint4_L",
                    "Joint5_L",
                    "Joint6_L",
                    "Joint7_L",
                    "Joint1_R",
                    "Joint2_R",
                    "Joint3_R",
                    "Joint4_R",
                    "Joint5_R",
                    "Joint6_R",
                    "Joint7_R"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                },
                "tasks": {
                  "title": "IK Tasks",
                  "type": "object",
                  "properties": {
                    "left_hand": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right_hand": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "left_elbow": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    },
                    "right_elbow": {
                      "title": "QP Task Cost",
                      "type": "object",
                      "properties": {
                        "position_cost": {
                          "title": "位置权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "orientation_cost": {
                          "title": "姿态权重",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        },
                        "lm_damping": {
                          "title": "LM 阻尼",
                          "type": "number",
                          "x-runtime-type": "float64",
                          "x-danger-level": "high",
                          "x-field-version": 1,
                          "minimum": 0.0
                        }
                      },
                      "required": [
                        "position_cost",
                        "orientation_cost",
                        "lm_damping"
                      ],
                      "additionalProperties": false,
                      "x-field-version": 1
                    }
                  },
                  "required": [
                    "left_hand",
                    "right_hand",
                    "left_elbow",
                    "right_elbow"
                  ],
                  "additionalProperties": false,
                  "x-field-version": 1
                }
              },
              "required": [
                "joint_damping_weights",
                "tasks"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "teleop"
              ],
              "x-active-model-scoped": true
            }
          },
          "required": [
            "robot_control",
            "teleop",
            "qp_control"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "camera": {
          "title": "相机",
          "type": "object",
          "properties": {
            "outputs": {
              "title": "图像输出",
              "type": "object",
              "properties": {
                "codec": {
                  "title": "四路编码",
                  "type": "string",
                  "enum": [
                    "disabled",
                    "h264",
                    "mjpeg"
                  ],
                  "enumNames": [
                    "关闭",
                    "H.264",
                    "MJPEG"
                  ],
                  "x-field-version": 1
                },
                "publish_only_with_subscribers": {
                  "title": "仅有订阅时编码",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "h264_bitrate": {
                  "title": "H.264 码率",
                  "type": "integer",
                  "minimum": 100000,
                  "maximum": 100000000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "h264_gop": {
                  "title": "H.264 GOP",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 600,
                  "x-field-version": 1
                },
                "mjpeg_quality": {
                  "title": "MJPEG 质量",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 100,
                  "x-field-version": 1
                }
              },
              "required": [
                "codec",
                "publish_only_with_subscribers",
                "h264_bitrate",
                "h264_gop",
                "mjpeg_quality"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "diagnostics": {
              "title": "诊断",
              "type": "object",
              "properties": {
                "capture_fps_log_interval_s": {
                  "title": "采集 FPS 日志周期",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "s",
                  "minimum": 0.0,
                  "maximum": 3600.0
                }
              },
              "required": [
                "capture_fps_log_interval_s"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "mosaic": {
              "title": "四宫格",
              "type": "object",
              "properties": {
                "fps": {
                  "title": "输出 FPS",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 120,
                  "x-field-version": 1
                },
                "show_timestamp": {
                  "title": "显示时间戳",
                  "type": "boolean",
                  "x-field-version": 1
                }
              },
              "required": [
                "fps",
                "show_timestamp"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "webrtc": {
              "title": "WebRTC",
              "type": "object",
              "properties": {
                "enabled": {
                  "title": "启用",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "bitrate": {
                  "title": "目标码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "min_bitrate": {
                  "title": "最小码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "max_bitrate": {
                  "title": "最大码率",
                  "type": "integer",
                  "minimum": 100000,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "gop": {
                  "title": "GOP",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 600,
                  "x-field-version": 1
                }
              },
              "required": [
                "enabled",
                "bitrate",
                "min_bitrate",
                "max_bitrate",
                "gop"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            },
            "recorder": {
              "title": "录像",
              "type": "object",
              "properties": {
                "bitrate": {
                  "title": "录像码率",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "bit/s",
                  "x-field-version": 1
                },
                "max_bagfile_size": {
                  "title": "单包最大大小",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "byte",
                  "x-field-version": 1
                },
                "max_bagfile_duration": {
                  "title": "单包最大时长",
                  "type": "integer",
                  "minimum": 1,
                  "x-unit": "s",
                  "x-field-version": 1
                }
              },
              "required": [
                "bitrate",
                "max_bagfile_size",
                "max_bagfile_duration"
              ],
              "additionalProperties": false,
              "x-field-version": 1
            }
          },
          "required": [
            "outputs",
            "diagnostics",
            "mosaic",
            "webrtc",
            "recorder"
          ],
          "additionalProperties": false,
          "x-field-version": 1,
          "x-restart-modules": [
            "camera"
          ]
        },
        "tools": {
          "title": "工具配置",
          "type": "object",
          "properties": {
            "dm": {
              "title": "DM 电机",
              "type": "object",
              "properties": {
                "left_can_interface": {
                  "title": "左 CAN 接口",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                },
                "right_can_interface": {
                  "title": "右 CAN 接口",
                  "type": "string",
                  "pattern": "^[A-Za-z0-9_.:-]+$",
                  "x-field-version": 1
                },
                "left_motor_id": {
                  "title": "左电机 ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 255,
                  "x-field-version": 1
                },
                "right_motor_id": {
                  "title": "右电机 ID",
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 255,
                  "x-field-version": 1
                },
                "control_rate_hz": {
                  "title": "控制频率",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "Hz",
                  "minimum": 0.0
                },
                "feedback_rate_hz": {
                  "title": "反馈频率",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1,
                  "x-unit": "Hz",
                  "minimum": 0.0
                },
                "rx_frames_per_cycle": {
                  "title": "每周期最大接收帧数",
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 4096,
                  "x-field-version": 1
                },
                "vel_cmd": {
                  "title": "速度指令",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "normal",
                  "x-field-version": 1
                },
                "kp": {
                  "title": "位置 Kp",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "minimum": 0.0
                },
                "kd": {
                  "title": "速度 Kd",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1,
                  "minimum": 0.0
                },
                "current_limit": {
                  "title": "电流限制",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor1_min_position": {
                  "title": "电机 1 最小位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor1_max_position": {
                  "title": "电机 1 最大位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor2_min_position": {
                  "title": "电机 2 最小位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "motor2_max_position": {
                  "title": "电机 2 最大位置",
                  "type": "number",
                  "x-runtime-type": "float64",
                  "x-danger-level": "high",
                  "x-field-version": 1
                },
                "auto_calibrate": {
                  "title": "自动标定",
                  "type": "boolean",
                  "x-field-version": 1
                },
                "disable_on_shutdown": {
                  "title": "退出时失能",
                  "type": "boolean",
                  "x-field-version": 1
                }
              },
              "required": [
                "left_can_interface",
                "right_can_interface",
                "left_motor_id",
                "right_motor_id",
                "control_rate_hz",
                "feedback_rate_hz",
                "rx_frames_per_cycle",
                "vel_cmd",
                "kp",
                "kd",
                "current_limit",
                "motor1_min_position",
                "motor1_max_position",
                "motor2_min_position",
                "motor2_max_position",
                "auto_calibrate",
                "disable_on_shutdown"
              ],
              "additionalProperties": false,
              "x-field-version": 1,
              "x-restart-modules": [
                "tool"
              ]
            }
          },
          "required": [
            "dm"
          ],
          "additionalProperties": false,
          "x-field-version": 1
        },
        "extensions": {
          "title": "厂商扩展",
          "type": "object",
          "x-field-version": 1
        }
      },
      "additionalProperties": false,
      "x-api-version": "1.0",
      "x-schema-version": 1,
      "x-active-context": {
        "robot_platform": "pro",
        "robot_model": "pro_m6s_696_new"
      },
      "x-supported-pro-arm-models": [
        "m3s_615",
        "m6s_696",
        "m6s_809",
        "m6s_lite_615",
        "m6s_lite_680",
        "m6s_lite_750"
      ],
      "x-compatibility": {
        "missingField": "use_backend_default",
        "nullPatchValue": "reset_to_backend_default",
        "unknownPatchField": "reject",
        "unknownStoredExtension": "preserve",
        "concurrency": "base_revision_required"
      }
    }
  }
}
```

### 4.2 顶层分组

| 分组 | 子组 | 用途 | 当前上下文 |
|---|---|---|---|
| `deployment` | `ros`、`stand` | 平台、型号、计算平台、腕相机、工具、遥操输入、DDS、支架 | Pro/Gento 均有 |
| `active_profile` | Pro：`robot_control/teleop/qp_control`；Gento：`robot_control` | 当前型号专属参数 | 由平台和型号动态变化 |
| `camera` | `outputs/diagnostics/mosaic/webrtc/recorder` | 四路相机、诊断、四宫格、WebRTC、录像 | 均有 |
| `tools` | `dm` | DM 电机 | 均有 |
| `extensions` | 厂商键 | 保存扩展信息 | object |

Schema 描述完整表单值，节点中的 `required` 用于完整对象。PATCH 仍是稀疏修改：`patch` 下只发送变化叶子；Backend 会与当前配置深度合并后再验证完整对象。

### 4.3 `x-*` 扩展字段

| 字段 | 类型/值 | 前端动作 |
|---|---|---|
| x-api-version | string；1.0 | 加入 Schema 缓存键 |
| x-schema-version | integer；1 | 加入缓存键，并在写请求发送 schema_version |
| x-active-context | object；robot_platform/robot_model | 加入缓存键；与 GET Config active 不一致时重拉两者 |
| x-supported-pro-arm-models | string[] | 信息展示；不能据此拼 robot_model |
| x-compatibility | object | 按 missingField/nullPatchValue/unknownPatchField/unknownStoredExtension/concurrency 的值执行兼容策略 |
| x-field-version | integer；当前均为 1 | 高于前端支持版本时仍可按标准 JSON Schema 渲染；未知 x 字段忽略 |
| x-runtime-type | string；float64 | 提交 JSON number，禁止转成字符串 |
| x-danger-level | string；normal/high | high 字段显示醒目确认；Backend 不因该元数据降低校验 |
| x-unit | string | 紧邻输入框显示单位，不能参与数值换算 |
| x-restart-modules | string[] | 编辑阶段预告模块；保存后以 pending_restart 为准 |
| x-active-model-scoped | boolean | true 表示字段写到当前 profile；前端仍提交 active_profile 路径 |
| x-models-by-platform | object<string,string[]> | robot_platform 改变时过滤 robot_model |
| x-read-only | boolean | true 时禁用输入且不得回写；缺失按 false |
| x-order | string[] | 按数组顺序展示对象子字段，不按字母排序 |
| x-item-labels | string[] | 按标签展示固定长度数组的各项 |

`[已实现]` 每个对象提供 `x-order`，位置敏感数组提供 `x-item-labels`。Gento body 使用稳定序号标签 `BodyJoint1..BodyJoint6`；该标签不声明具体物理关节名称。

`[已实现]` Schema v1 没有已废弃配置字段，因此当前响应不存在 `deprecated` 和 `x-replaced-by`。未来若返回标准 `deprecated:true`，前端灰显并禁止新写入；未知 `x-*` 必须忽略。

### 4.4 位置敏感数组

| Schema 路径 | 长度 | 下标 0..n-1 显示名 | 单位 |
|---|---:|---|---|
| `active_profile.robot_control.impedance.left.k/d` | 7 | `Joint1_L, Joint2_L, Joint3_L, Joint4_L, Joint5_L, Joint6_L, Joint7_L` | K：Nm/rad；D：Nms/rad |
| `active_profile.robot_control.impedance.right.k/d` | 7 | `Joint1_R, Joint2_R, Joint3_R, Joint4_R, Joint5_R, Joint6_R, Joint7_R` | K：Nm/rad；D：Nms/rad |
| `active_profile.teleop.home_joints` | 14 | `Joint1_L..Joint7_L, Joint1_R..Joint7_R` | rad |
| `active_profile.teleop.home_velocity_limits` | 14 | `Joint1_L..Joint7_L, Joint1_R..Joint7_R` | rad/s |
| `active_profile.teleop.home_acceleration_limits` | 14 | `Joint1_L..Joint7_L, Joint1_R..Joint7_R` | rad/s² |
| `active_profile.robot_control.tool_parameters.left/right` | 10 | `mass, mcp_x, mcp_y, mcp_z, inertia_xx, inertia_xy, inertia_xz, inertia_yy, inertia_yz, inertia_zz` | mixed |
| Gento `active_profile.robot_control.impedance.body.k/d` | 6 | `BodyJoint1..BodyJoint6`（稳定序号，不代表物理命名） | K/D 参数 |

所有数组整体替换，不支持仅提交单个下标。前端编辑任何一项时发送完整数组。

### 4.5 默认值、null 与只读

- `[已实现]` 页面当前值只来自 GET Config，禁止用 Schema default 覆盖。
- `[已实现]` PATCH 叶子值为 `null` 时恢复当前 Backend 版本内置默认，并在 PATCH 成功后通过 GET Config 读取恢复结果。
- `[已实现]` 所有当前可编辑叶子都有 `default`；页面当前值仍只来自 GET Config。`default` 只用于恢复默认预览，提交 null 后仍必须刷新确认实际结果。
- `[已实现]` 命名支架的 `deployment.stand.x-read-only=true`；`robot_model` 以 `_user` 结尾时为 false。切换到 `_user` 时，`robot_model`、`stand.shoulder_width_m`、`stand.height_m` 必须放在同一 deployment patch；宽 0.1–2.0 m，高 0.1–3.0 m。

### 4.6 完整枚举

`robot_platform`: `pro`, `gento`。`compute_platform`: `orin`, `thor`。`wrist_camera`: `d405ga`, `shw5g`。`tool_type`: `dm`, `zy`, `wuji`, `wujihand`, `none`。`teleop_mode`: `controller`, `dexhand`。`dds`: `fastdds`, `cyclone`。相机 codec: `disabled`, `h264`, `mjpeg`。

`robot_model` 的 32 个值：

```text
pro_m3s_615_legacy
pro_m3s_615_new
pro_m3s_615_m6stand
pro_m3s_615_m6litestand
pro_m3s_615_user
pro_m6s_696_legacy
pro_m6s_696_new
pro_m6s_696_m6stand
pro_m6s_696_m6litestand
pro_m6s_696_user
pro_m6s_809_legacy
pro_m6s_809_new
pro_m6s_809_m6stand
pro_m6s_809_m6litestand
pro_m6s_809_user
pro_m6s_lite_615_legacy
pro_m6s_lite_615_new
pro_m6s_lite_615_m6stand
pro_m6s_lite_615_m6litestand
pro_m6s_lite_615_user
pro_m6s_lite_680_legacy
pro_m6s_lite_680_new
pro_m6s_lite_680_m6stand
pro_m6s_lite_680_m6litestand
pro_m6s_lite_680_user
pro_m6s_lite_750_legacy
pro_m6s_lite_750_new
pro_m6s_lite_750_m6stand
pro_m6s_lite_750_m6litestand
pro_m6s_lite_750_user
Gento_luna_v2
Gento_luna_v3_615
Gento_luna_v3_680
Gento_luna_v3_750
Gento_skye_v1
Gento_skye_v2_920
```

当前 `robot_model.enumNames` 与 enum 一致。其余枚举的显示名取同一节点的 `enumNames`；缺少 enumNames 时显示 enum 原值。

### 4.7 缓存与重拉

缓存键为：`api_version + ':' + schema_version + ':' + x-active-context.robot_platform + ':' + x-active-context.robot_model`。只在当前页面进程内缓存。进入配置页、Backend 重连、PATCH 改变平台/型号、GET Config active 与缓存上下文不一致时必须重新 GET Schema 和 Config。当前无 ETag。

### 4.8 可编辑叶子约束与示例

Schema 中每个叶子的类型、required、minimum、maximum、pattern、数组长度、单位和真实示例均包含在 4.1 完整 JSON。额外的 Backend 交叉约束如下：

| 路径 | 类型 | PATCH 必填 | 约束 | 单位 | 含义 | 示例 |
|---|---|---|---|---|---|---|
| `deployment.wrist_camera` | string | 否 | `d405ga/shw5g` | 无 | 腕部相机型号 | `shw5g` |
| `deployment.tool_type` | string | 否 | `dm/zy/wuji/wujihand/none` | 无 | 工具类型 | `dm` |
| `deployment.teleop_mode` | string | 否 | `controller/dexhand` | 无 | 遥操输入 | `controller` |
| `active_profile.teleop.home_joints` | number[14] | 否 | 每项 -6.5..6.5 | rad | Home 关节角 | `[1.7,-1.1,-1.1,-2.0,-0.37,0.13,0.55,-1.7,-1.1,1.1,-2.0,0.37,0.13,-0.55]` |
| `active_profile.teleop.home_velocity_limits` | number[14] | 否 | 每项 0.001..5.0 | rad/s | Home 速度限值 | 14 个 `0.2` |
| `active_profile.teleop.home_acceleration_limits` | number[14] | 否 | 每项 0.001..20.0 | rad/s² | Home 加速度限值 | 14 个 `0.5` |
| `active_profile.qp_control.joint_damping_weights.*` | number | 否 | 0..1000 | 无 | 14 个关节阻尼权重 | `Joint5_L=0.3` |
| `active_profile.qp_control.tasks.*.*` | number | 否 | 0..10000 | 无 | 四个 task 的 position/orientation/LM 权重 | `left_hand.position_cost=20.0` |
| `camera.webrtc.min_bitrate/bitrate/max_bitrate` | integer | 否 | 各 >=100000 且 min<=bitrate<=max | bit/s | WebRTC 码率三元组 | `2000000/8242880/12000000` |
| `tools.dm.motor1_min_position/max_position` | number | 否 | 有限数且 min<max | 工具位置单位 | 电机 1 软限位 | `0.0/1.6` |
| `tools.dm.motor2_min_position/max_position` | number | 否 | 有限数且 min<max | 工具位置单位 | 电机 2 软限位 | `0.0/1.6` |

Gento 动态 Schema 在 robot_model 为 Gento_luna_v2/Gento_skye_v1 时返回：IPv4；`pd_cmd_cycle_time_ms` 1..1000 ms；`publish_cmd_pos_debug/check_cmd_timestamp` boolean；左右 K/D number[7] 非负；body K/D number[6] 非负；tool number[10]；`speed_ratio/accel_ratio` integer 1..100%。当前 Pro Schema 不包含这些 Gento 专属叶子，这是动态上下文设计。

## 5. 字段路径对照表

| 配置树路径 | Schema 路径 | 中文显示名 | 模块 | 位置敏感数组 |
|---|---|---|---|---|
| `deployment.robot_platform` | 同路径 | 机器人平台 | robot、teleop | 否 |
| `deployment.robot_model` | 同路径 | 机器人型号 | robot、teleop | 否 |
| `deployment.stand.*` | 同路径 | 支架宽/高 | robot、teleop | 否 |
| `deployment.ros.*` | 同路径 | ROS 与 DDS | robot、teleop、camera、tool、backend | 否 |
| `deployment.tool_type` | 同路径 | 工具类型 | tool、teleop | 否 |
| `deployment.teleop_mode` | 同路径 | 遥操输入 | tool、teleop | 否 |
| `profiles.pro.<arm>.robot_control.*` | `active_profile.robot_control.*` | Robot IP、阻抗、工具动力学 | robot | K/D 和 tool 是 |
| `profiles.pro.<arm>.teleop.*` | `active_profile.teleop.*` | 遥操、臂长、Home | teleop | Home 三数组是 |
| `profiles.pro.<arm>.qp_control.*` | `active_profile.qp_control.*` | QP 权重 | teleop | 否；权重是具名 object |
| `profiles.gento.<model>.robot_control.*` | `active_profile.robot_control.*` | Gento Robot/PD/工具参数 | robot | K/D 和 tool 是 |
| `camera.*` | 同路径 | 相机配置 | camera | 否 |
| `tools.dm.*` | 同路径 | DM 电机 | tool | 否 |
| `extensions.*` | 同路径 | 厂商扩展 | 无固定模块 | 由扩展契约定义 |

映射算法：先读取 GET Config 的 `active.robot_platform` 和 `active.arm_model`。错误 path 以前缀 `profiles.<platform>.<arm_model>.` 开头时，删除此前缀并加 `active_profile.`；其他 path 不改。末尾 `[n]` 定位到数组字段和零基下标 n。例：`profiles.pro.m6s_696.robot_control.tool_parameters.left[3]` 映射为 `active_profile.robot_control.tool_parameters.left` 的第 4 项 `mcp_z`。

## 6. 错误处理总表

| HTTP | detail.code | 错误形态 | 触发条件 | 前端处理 |
|---:|---|---|---|---|
| 400 | `invalid_request` | detail 对象 | patch、字段、类型、范围、数组、交叉约束错误 | 映射 errors 全量列表；无列表时显示 message |
| 400 | `confirmation_required` | detail 对象 | apply 的 confirm 不是 true | 保留确认界面 |
| 401 | `unauthorized` | detail 对象 | 仅 token 模式：写接口 token 缺失或错误 | 清除内存 token，进入凭据流程 |
| 409 | `revision_conflict` | detail 对象；apply 的对象字段少于 Manager 形态 | revision、型号或 schema 不匹配 | 重新 GET Schema/Config，禁止覆盖 |
| 409 | `config_operation_in_progress` | detail 对象 | 另一配置写操作正在进行 | 等待后由用户重试，不自动覆盖 |
| 413 | `payload_too_large` | detail 对象 | 配置请求超过部署上限 | 只发送变化字段 |
| 422 | `invalid_request` | detail 对象 | FastAPI/Pydantic 无法解析请求 | 按 errors.path 定位请求字段 |
| 423 | `robot_busy` | detail 对象 | 实时安全门禁不通过 | 展示 safety.blockers，完成安全准备后重试 |
| 500 | `config_error` | detail 对象 | 配置文件、迁移、渲染、状态操作失败 | 阻止写入并提供日志入口 |
| 503 | `security_not_configured` | detail 对象 | 仅 token 模式：设备 token 缺失或非法 | 禁用写操作并联系部署人员 |
| 503 | `apply_failed` | detail 对象 | 模块应用失败且已执行恢复尝试 | 展示 failed/recovery，要求人工检查 |

Manager 错误信封：`{"detail":{"code":"invalid_request","message":"Configuration validation failed","errors":[{"path":"...","message":"...","code":"type"}]}}`。`errors` 始终是 list；revision/model/schema 冲突的 `current_revision` 等机器可读信息放在 `detail.context`。

请求模型 422 信封：`{"detail":{"code":"invalid_request","message":"Request validation failed","errors":[{"path":"revision","message":"Field required","code":"missing"}]}}`。

apply 409：`{"detail":{"code":"revision_conflict","current_revision":3}}`。

`[已实现]` 配置 API 的新增鉴权、确认、大小、并发和请求模型错误均使用 `detail` 对象；Manager 校验错误继续使用相同对象骨架。

## 7. 鉴权

- `[已实现]` `APEX_CONFIG_ALLOW_UNSECURED_WRITES` 默认为 `1`。Schema 默认返回 `security_mode=unsecured`，PATCH/apply/rollback 不要求 token；423、409、413、revision 与失败恢复保持不变。显式设为 `0` 后进入 token/writes-disabled 模式。
- `[已实现]` token 模式下，安装脚本在无既有值时生成 32 个随机字节的 64 位 hex token，通过 `APEX_CONFIG_API_TOKEN` 写入 `/etc/apex/apex.env`；文件权限为 `root:<安装用户组> 0640`，且没有读取明文 token 的 API。
- 前端从设备配对、现场部署或操作员录入取得 token。Electron 使用系统凭据库；没有凭据库时只存进程内存。禁止 localStorage、URL、普通文件、日志、埋点和错误上报。
- token 模式写接口请求头：`X-Apex-Config-Token: <不透明 token>`。Backend 要求配置值是 43–128 位 base64url/hex 且完全匹配；不合规时 `security_mode=writes-disabled`，写接口返回 503。轮换需修改环境变量并重启 Backend。
- 401 确切响应（仅 token 模式）：`{"detail":{"code":"unauthorized","message":"Missing or invalid X-Apex-Config-Token"}}`。
- CORS Origin 由 `APEX_CORS_ALLOWED_ORIGINS` 配置，当前现场默认值为 `*`；也可设置逗号分隔白名单。methods/headers 为 `*`，`allow_credentials=false`。Fetch 使用 `credentials:"omit"`。非隔离网络必须改为准确 Origin 白名单。
- `[已实现]` 配置 POST/PATCH/PUT 请求体默认上限 256 KiB，可由 `APEX_CONFIG_MAX_BODY_BYTES` 调整；超限返回 413。

## 8. 状态与并发

- 两个客户端读取 revision=8 后，A 先 PATCH 成功得到 9；B 使用 base_revision=8 返回 409 `revision_conflict`。B 必须重新读取并让用户重新确认，禁止静默合并。
- 保存未 apply 时，新客户端 GET 会看到新 revision、旧 applied_revision 和 pending_restart。它可在确认安全后 apply 当前 revision。
- `[未实现]` 配置变更推送。`/ws/v1/events` 不发送 revision。临时方案：进入页面、窗口重新获得焦点、Backend 重连和本客户端操作结束后 GET Config；写入 409 时立即刷新。计划时间：截至 2026-09-10 无获批日历日期。
- 已应用 revision 且 pending_restart 为空时重复 apply：modules 为空，返回成功，不重启。
- apply 请求超时或连接中断：前端禁止盲目重发；先 GET Config。相等且 pending 空表示成功，不等或仍 pending 时显示人工确认。
- 文件锁与 revision 乐观锁保护配置文件；PATCH、apply、rollback 还共用单进程非阻塞操作锁，重叠请求返回 409 `config_operation_in_progress`。当前生产 Uvicorn 为单 worker；未来改成多 worker 前必须升级为跨进程操作锁。

## 9. 安全边界

- `[已实现]` `GET /api/v1/config/apply-readiness` 返回实时安全状态；apply 内部再次核验，避免检查与执行之间状态变化。
- `[已实现]` Robot/Teleop 应用要求 mode、joint input、IK input 均为 0，Go Home/回放未运行，关节速度反馈新鲜且所有关节连续至少 1 秒不超过默认 0.02 rad/s；状态不可用时默认拒绝并返回 423 `robot_busy`。
- `[已实现]` Tool 参数要求先停止 Tool service。仅 Camera/Backend 等非运动模块不受机器人运动门禁影响。
- `[边界]` 当前设备 token + HTTP 只面向可信隔离局域网，不能抵御网段内被动窃听。平台化或跨不可信网络必须增加 TLS、用户身份、角色授权、轮换与审计。
- 前端不能绕过 validate/PATCH/apply 流程，不能直接写 config.yaml、apex.env、ROS YAML 或 systemd unit 名。

## 10. 前端实现清单

### `[已实现]`，前端现在可以完成

- 动态获取 Schema 和 Config，按 properties 顺序渲染普通标量和枚举。
- 用 revision、schema_version、expected_robot_model 做乐观并发控制。
- validate 预览、PATCH 保存、二次确认、apply、Backend 重连。
- pending 状态、history revision 列表、rollback 后再次 apply。
- token/writes-disabled/unsecured 三模式、统一配置错误对象、字段路径映射。
- apply-readiness、423 blockers 和操作锁 409 的交互处理。
- 型号切换采用两阶段：先 PATCH deployment，重拉 Schema/Config，再改 active_profile。

### `[未实现]`，前端暂不作为正式客户能力

| 能力 | 原因 | 临时方案 | 计划时间 |
|---|---|---|---|
| history 时间、摘要、详情、分页、操作者 | 当前只返回列表元数据 | 只做 revision 列表和 rollback | 截至 2026-09-10 无获批日历日期 |
| 写请求 client_id 审计 | 请求模型没有 client_id | 不发送未知字段 | 截至 2026-09-10 无获批日历日期 |
| 配置变更 WebSocket | events 无 config revision | 生命周期节点 GET | 截至 2026-09-10 无获批日历日期 |
| 平台级身份与审计 | 当前只有设备级 token | 局域网隔离、设备配对；平台化时增加 TLS/RBAC/审计 | 截至 2026-09-10 无获批日历日期 |

### 前端不需要做

- 不拼 profile、ROS YAML 路径、支架文件名或 systemd service。
- 不把 JSON number 转为字符串，不用 `parseInt` 截断浮点数。
- 不直接重启服务，不在 apply 失败后自动循环重试。
- 不从 Backend 获取明文 token，不记录 token。
- 不删除未激活型号 profile，不解释 extensions 内厂商私有字段。

## 11. 完整 `GET /config` 证据

可执行命令：

```bash
curl --fail-with-body 'http://127.0.0.1:8080/api/v1/config'
```

2026-09-10 在隔离契约环境最后一次 rollback 后的完整实际响应：

```json
{
  "ok": true,
  "data": {
    "schema_version": 1,
    "revision": 3,
    "applied_revision": 2,
    "active": {
      "robot_platform": "pro",
      "robot_model": "pro_m6s_696_new",
      "arm_model": "m6s_696"
    },
    "config": {
      "schema_version": 1,
      "revision": 3,
      "deployment": {
        "robot_platform": "pro",
        "compute_platform": "orin",
        "robot_model": "pro_m6s_696_new",
        "wrist_camera": "shw5g",
        "tool_type": "dm",
        "teleop_mode": "controller",
        "ros": {
          "namespace": "tj",
          "domain_id": 55,
          "localhost_only": false,
          "dds": "fastdds",
          "cyclonedds_interface": "eth0"
        },
        "stand": {
          "shoulder_width_m": 0.401,
          "height_m": 1.121
        }
      },
      "profiles": {
        "pro": {
          "m3s_615": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    2.0,
                    2.0,
                    2.0,
                    1.6,
                    0.5,
                    1.0,
                    1.0
                  ],
                  "d": [
                    0.6,
                    0.6,
                    0.6,
                    0.4,
                    0.2,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    2.0,
                    2.0,
                    2.0,
                    1.6,
                    0.5,
                    1.0,
                    1.0
                  ],
                  "d": [
                    0.6,
                    0.6,
                    0.6,
                    0.4,
                    0.2,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_696": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_809": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_615": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_680": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          },
          "m6s_lite_750": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "impedance": {
                "left": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                },
                "right": {
                  "k": [
                    6.0,
                    6.0,
                    6.0,
                    5.0,
                    3.0,
                    2.0,
                    2.0
                  ],
                  "d": [
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.5,
                    0.2,
                    0.2
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ],
                "right": [
                  0.6,
                  0.0,
                  0.0,
                  50.0,
                  0.004,
                  0.0,
                  0.0,
                  0.004,
                  0.0,
                  0.03
                ]
              }
            },
            "teleop": {
              "use_incremental_control": true,
              "arm_length_scale": 1.1,
              "home_joints": [
                1.7,
                -1.1,
                -1.1,
                -2.0,
                -0.37,
                0.13,
                0.55,
                -1.7,
                -1.1,
                1.1,
                -2.0,
                0.37,
                0.13,
                -0.55
              ],
              "home_velocity_limits": [
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2,
                0.2
              ],
              "home_acceleration_limits": [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5
              ]
            },
            "qp_control": {
              "joint_damping_weights": {
                "Joint1_L": 1.0,
                "Joint2_L": 1.0,
                "Joint3_L": 1.0,
                "Joint4_L": 1.0,
                "Joint5_L": 0.3,
                "Joint6_L": 0.5,
                "Joint7_L": 0.5,
                "Joint1_R": 1.0,
                "Joint2_R": 1.0,
                "Joint3_R": 1.0,
                "Joint4_R": 1.0,
                "Joint5_R": 0.3,
                "Joint6_R": 0.5,
                "Joint7_R": 0.5
              },
              "tasks": {
                "left_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "right_hand": {
                  "position_cost": 20.0,
                  "orientation_cost": 3.0,
                  "lm_damping": 0.01
                },
                "left_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                },
                "right_elbow": {
                  "position_cost": 0.0,
                  "orientation_cost": 1.0,
                  "lm_damping": 0.01
                }
              }
            }
          }
        },
        "gento": {
          "Gento_luna_v2": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "pd_cmd_cycle_time_ms": 2,
              "publish_cmd_pos_debug": false,
              "check_cmd_timestamp": true,
              "impedance": {
                "left": {
                  "k": [
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.5,
                    1.5,
                    1.5
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "right": {
                  "k": [
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.5,
                    1.5,
                    1.5
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "body": {
                  "k": [
                    50.0,
                    50.0,
                    50.0,
                    30.0,
                    30.0,
                    20.0
                  ],
                  "d": [
                    5.0,
                    5.0,
                    5.0,
                    5.0,
                    5.0,
                    5.0
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ],
                "right": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ]
              },
              "speed_ratio": 100,
              "accel_ratio": 100
            }
          },
          "Gento_skye_v1": {
            "robot_control": {
              "robot_ip": "6.6.7.190",
              "pd_cmd_cycle_time_ms": 2,
              "publish_cmd_pos_debug": false,
              "check_cmd_timestamp": true,
              "impedance": {
                "left": {
                  "k": [
                    3.0,
                    3.0,
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.8
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "right": {
                  "k": [
                    3.0,
                    3.0,
                    2.4,
                    2.4,
                    1.8,
                    1.8,
                    1.8
                  ],
                  "d": [
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18,
                    0.18
                  ]
                },
                "body": {
                  "k": [
                    28.0,
                    26.0,
                    28.0,
                    14.0,
                    6.0,
                    4.0
                  ],
                  "d": [
                    5.5,
                    3.7,
                    2.0,
                    2.2,
                    2.0,
                    0.6
                  ]
                }
              },
              "tool_parameters": {
                "left": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ],
                "right": [
                  0.73403243,
                  0.00948,
                  0.43569,
                  50.65469,
                  0.00264171,
                  4.5e-06,
                  4.1e-07,
                  0.00295455,
                  1.032e-05,
                  0.00068539
                ]
              },
              "speed_ratio": 100,
              "accel_ratio": 100
            }
          }
        }
      },
      "camera": {
        "outputs": {
          "codec": "h264",
          "publish_only_with_subscribers": true,
          "h264_bitrate": 8000000,
          "h264_gop": 30,
          "mjpeg_quality": 55
        },
        "diagnostics": {
          "capture_fps_log_interval_s": 0.0
        },
        "mosaic": {
          "fps": 30,
          "show_timestamp": false
        },
        "webrtc": {
          "enabled": true,
          "bitrate": 8242880,
          "min_bitrate": 2000000,
          "max_bitrate": 12000000,
          "gop": 60
        },
        "recorder": {
          "bitrate": 20000000,
          "max_bagfile_size": 2147483648,
          "max_bagfile_duration": 600
        }
      },
      "tools": {
        "dm": {
          "left_can_interface": "vcan0",
          "right_can_interface": "vcan1",
          "left_motor_id": 1,
          "right_motor_id": 2,
          "control_rate_hz": 1000.0,
          "feedback_rate_hz": 200.0,
          "rx_frames_per_cycle": 32,
          "vel_cmd": 0.0,
          "kp": 3.0,
          "kd": 0.12,
          "current_limit": 0.0,
          "motor1_min_position": 0.0,
          "motor1_max_position": 1.6,
          "motor2_min_position": 0.0,
          "motor2_max_position": 1.6,
          "auto_calibrate": false,
          "disable_on_shutdown": false
        }
      },
      "extensions": {}
    },
    "active_profile": {
      "robot_control": {
        "robot_ip": "6.6.7.190",
        "impedance": {
          "left": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          },
          "right": {
            "k": [
              6.0,
              6.0,
              6.0,
              5.0,
              3.0,
              2.0,
              2.0
            ],
            "d": [
              0.5,
              0.5,
              0.5,
              0.5,
              0.5,
              0.2,
              0.2
            ]
          }
        },
        "tool_parameters": {
          "left": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ],
          "right": [
            0.6,
            0.0,
            0.0,
            50.0,
            0.004,
            0.0,
            0.0,
            0.004,
            0.0,
            0.03
          ]
        }
      },
      "teleop": {
        "use_incremental_control": true,
        "arm_length_scale": 1.1,
        "home_joints": [
          1.7,
          -1.1,
          -1.1,
          -2.0,
          -0.37,
          0.13,
          0.55,
          -1.7,
          -1.1,
          1.1,
          -2.0,
          0.37,
          0.13,
          -0.55
        ],
        "home_velocity_limits": [
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2,
          0.2
        ],
        "home_acceleration_limits": [
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5,
          0.5
        ]
      },
      "qp_control": {
        "joint_damping_weights": {
          "Joint1_L": 1.0,
          "Joint2_L": 1.0,
          "Joint3_L": 1.0,
          "Joint4_L": 1.0,
          "Joint5_L": 0.3,
          "Joint6_L": 0.5,
          "Joint7_L": 0.5,
          "Joint1_R": 1.0,
          "Joint2_R": 1.0,
          "Joint3_R": 1.0,
          "Joint4_R": 1.0,
          "Joint5_R": 0.3,
          "Joint6_R": 0.5,
          "Joint7_R": 0.5
        },
        "tasks": {
          "left_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "right_hand": {
            "position_cost": 20.0,
            "orientation_cost": 3.0,
            "lm_damping": 0.01
          },
          "left_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          },
          "right_elbow": {
            "position_cost": 0.0,
            "orientation_cost": 1.0,
            "lm_damping": 0.01
          }
        }
      }
    },
    "pending_restart": [
      "teleop"
    ],
    "migration_notes": []
  }
}
```

## 12. 自检

- [x] 8 个接口均有契约说明；v1.1 新增接口的标准格式详见安全 MVP 增量文档。
- [x] 请求字段给出类型、必填、约束、单位、含义和真实值。
- [x] Schema 返回完整 JSON，无字段删减。
- [x] `x-*` 字段、顺序、数组、默认值、只读、条件和缓存均有明确规则。
- [x] 配置错误对象、CORS、并发和安全边界均已列出。
- [x] 所有 `[未实现]` 项均给出临时方案和截至日期的排期事实。

---

维护要求：本文件是自包含对接文档。每次配置 API 契约改变时，更新文首变更记录；同时更新基础 `docs/API.md`，并新增独立 `docs/api_updates/API_UPDATE_YYYYMMDD_<topic>.md`，不能只修改本文件。
