# DM 夹爪一键反向设置

## 适用范围

用于已经能运行原 Tool 包的配套 Common Runtime / 增强 Core 环境。
只更新 Tool 包并运行此脚本，不需要修改 Core、前端或遥操程序。
如果原环境尚不兼容该 Tool 包，不应直接套用此说明。

**只换 DEB 不会自动反向。新包装好后，再运行脚本才能保存并应用方向设置。**

脚本自动识别当前 DM 的直连或末端板配置，默认将左右两侧都设为反向。
它只修改当前配置中的方向开关，不改限位、电机 ID、控制频率、标定或其他末端类型。
重复运行保持反向，不会交替翻转。

## 客服操作

1. 将本目录的 DEB 与 `dm_gripper_reverse.py` 放在天准的同一个工作文件夹。
2. 由现场操作人员从原前端安全停止遥操和 Tool，确认夹爪无夹持物、周边安全。
3. 在该工作文件夹打开终端，先校验交付文件：

```bash
sha256sum -c SHA256SUMS_support
```

4. 若尚未安装 1.1.7.96，在安全停止后只安装 Tool：

```bash
sudo apt install --allow-downgrades ./gento-apex-tool_1.1.7.96_humble_arm64.deb
```

原包内部版本是 2.0.1，新包内部版本是 1.1.7.96，Debian 会将它识别为降级，
因此上面显式允许该版本替换。先备份客户配置，不要删除配置或强制重置 conffile。
若安装器提出升级/替换 Core、遥操等其他软件，先取消并交由研发核对，不要直接确认。

5. 运行脚本，默认左右两侧均反向：

```bash
sudo python3 ./dm_gripper_reverse.py
```

6. 看到 `status: applied_while_stopped` 或 `status: already_set`，且 `driver_started: false`，
即配置完成或此前已完成。Tool 仍保持停止，脚本不会启动它。
之后由已获现场授权的操作人员确认安全，从原前端启动 Tool 并小幅验证方向。

## 只改单侧或恢复正向

仅左侧反向：

```bash
sudo python3 ./dm_gripper_reverse.py --side left
```

仅右侧反向：

```bash
sudo python3 ./dm_gripper_reverse.py --side right
```

左右恢复正向：

```bash
sudo python3 ./dm_gripper_reverse.py --normal
```

只恢复一侧时，将 `--normal` 与 `--side left` 或 `--side right` 一起使用。
“恢复正向”表示将选定方向开关设为 false，不是恢复其他参数或覆盖整份历史配置。

## 保护与失败处理

- 未安装支持方向开关的新包、当前不是 DM 或通信方式未知：退出，不切换末端类型。
- 遥操或 Tool 仍运行、Docker 残留 Tool 容器仍运行、状态不可确认：退出，不替客服停服务。
- 有其他未应用的 ID、频率、限位、选型等修改：退出，要求先在配置界面审查处理。
- 旧包升级补齐两个默认方向字段产生的待应用 revision 可以兼容；仅涉及本次选定方向的待应用修改可以继续。
- 修改前完整备份客户配置，并在终端打印备份路径，默认位于部署用户的
  `~/.tj_config/apex-tool-support-backups/`。备份中可能包含设备标识，按客户资料保管。
- 使用原有配置锁、生命周期锁、校验与 Apply 流程；绝不执行服务 start/stop/restart。
- 不发送 ROS 控制值、不读写 CAN/USB、不使能设备、不修改机器人负载。
- 如果运行中断或返回 ERROR，先保留输出及备份，审查 pending 后再重试，不要手改
  `generated/current`、state.json 或直接覆盖整份配置。

本脚本依赖安装包已有的 Tool 配置代码，不能只把脚本复制到旧包机器上运行。
当前 DEB 本体没有因为新增外置客服脚本而重新打包或改变摘要。
