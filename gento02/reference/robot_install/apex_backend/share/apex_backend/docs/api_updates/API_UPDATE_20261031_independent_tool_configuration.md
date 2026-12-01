# 独立 Tool 配置（2026-10-31）

Core schema v3 删除 `deployment.tool_type` 和 `tools.dm`；旧写入返回 422 `config_owner_moved`。
工具配置走 `/api/v1/modules/tool/config` 及其 schema、validate、apply-readiness、apply、history、rollback、runtime。
请求格式与独立 Camera 配置一致，不携带 expected_robot_model；Tool schema/revision 独立于 Core。

配置页增加工具入口。相机和工具复用 ModuleConfigPanel，各自读取注册服务、schema、配置和历史；故障不阻断系统页。
Tool 展示当前选择的驱动及通信参数；类型候选变化后切换表单，未提交的其他字段仍保留。
保存只产生候选；应用前 readiness 检查遥操作已停止，并显式提醒运行中的 Tool 会重启、可能重新使能。
停止状态应用不启动驱动；应用后遥操作由用户核对设备后手动启动。

缺少服务时显示安装提示；Core/Tool 不匹配显示接口错误。409 重新读取，网络超时后查询状态而不自动重复重启。
后端沿用当前配置鉴权策略；接口返回 writes-disabled 时禁止写操作。
机器人握手中的 tool_type 由后端从 Tool 的 applied context 获取；未安装 Tool 时为 none。

Core v1/v2 的升级归档位于 migrations/core-config-v1|v2，保留 applied 和 pending 数据，Tool 一次性导入已应用部分。
通用网关不包含工具类型枚举或驱动参数。Tool 注册声明公共 ROS 配置依赖。
遥操作读取 /etc/apex/tool/generated/current/runtime.env 的公开类型，不从 Core 配置恢复旧类型。


## 已应用能力协议 v1

Tool 公共 runtime.env 新增 APEX_TOOL_CONTEXT_VERSION=1 和 APEX_TOOL_REQUIRES_GLOVE=0|1。
Core 的输入选择按这些字段消费，不再判断 Wuji 等类型。未知协议、缺少能力和非法值在 Teleop start/restart 返回 409 tool_capability_unavailable。
旧 identity 字段保留以兼容机器人握手；公共上下文协议版本与 Core schema、Tool schema 独立。
Tool runtime 响应新增 context_version 与 capabilities.teleop.requires_glove，只表示已应用配置。
默认 tj 与自定义 namespace 的迁移及全局 /hand_* 兼容约束见仓库交付文档。
