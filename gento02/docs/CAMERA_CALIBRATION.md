# 本机官方相机标定与接入方式

2026-11-12 从机器人 `user@10.252.54.98` 读取。统一入口为 [参数索引](../config/calibration/index.json)。**四路 GMSL 内参和 S56 双目内部外参已补齐；相机到机器人安装坐标系的外参仍缺。**

## 当前选用的数据

| 话题视角 | 设备序列号 | 选用的 EEPROM 内参 | 畸变模型 |
| --- | --- | --- | --- |
| head_left | I08291093 | 右目 | 等距鱼眼，4 系数 |
| head_right | I08291093 | 左目 | 等距鱼眼，4 系数 |
| wrist_left | H130M-I08205664 | 单目 left 区域 | 针孔有理模型，8 系数 |
| wrist_right | H130M-I08205515 | 单目 left 区域 | 针孔有理模型，8 系数 |

四路标定原始尺寸均为 2560×1984。完整矩阵、畸变系数、序列号、校验结果及 S56 R/T 在 [设备 EEPROM 标定](../config/calibration/gmsl_factory/calibration.json)；[原始读取记录](../config/calibration/gmsl_factory/raw.json) 和同目录的四个 `.bin` 保留原始字节。两路 S56 返回同一双目模组的完整 EEPROM，两只腕部各有独立数据。

此前只检查到官方 profile 的 `calibration.enabled=false`，这一配置不能证明设备内没有标定。进一步读取驱动的只读 `eeprom_data` 后已补齐。旧 SH5 通用值保留在索引的 `legacy_sh5`，不用于当前设备。

## 官方格式与校验

读取仅调用 `v4l2-ctl --get-ctrl=eeprom_data`，每个设备连续读取两次且结果一致，没有扫描 I²C、修改寄存器或重启相机。

字段依据为 [SENSING sgMIX 官方头文件](../sdk/sensing-sgMIX-2.0.0/include/SG_CameraTypes.h)，固定提交 `81dc1d6284a26f85fdda3a6664b02bfb296ed6ed`。来源与 SHA-256 见 [厂家参考文件清单](../manifests/sensing_official_files.json)。标定数值来自机器人 EEPROM，字段定义另从厂家公开仓库获取。

解析使用小端编码，逐块核对已存 CRC32。S56 的左右内参、R/T、序列号等有效块均通过；腕部没有写入的右目和双目区域为全 FF，正确记录为不存在。SDK 提供的针孔/鱼眼字段是不同区域，未把无效填充字节当作系数。厂家原生 SDK 库没有在机器人初始化或执行；本地解析器依照其公开字段定义实现，验证包括 CRC、矩阵合法性及实际图像核对。

S56 原厂基线为 **59.8789565 mm**。EEPROM 的旋转为行优先矩阵，平移原单位为毫米；JSON 同时保留 `translation_mm` 和换算后的 `translation_m`。它描述两个相机之间的变换，不描述相机相对机器人基座的位置。

## 话题、设备与图像变换

[Argus 只读枚举](../config/calibration/gmsl_factory/argus_devices.json) 与设备树位置对应关系确认：

| Argus source | V4L2 设备 | I²C 设备 | 话题 |
| --- | --- | --- | --- |
| csi://0 | /dev/video12 | 17-0020 | /camera/left_eye/image_h264 |
| csi://1 | /dev/video13 | 17-0030 | /camera/right_eye/image_h264 |
| csi://2 | /dev/video14 | 17-0022 | /camera/left_wrist/image_h264 |
| csi://3 | /dev/video15 | 17-0023 | /camera/right_wrist/image_h264 |

Argus 枚举只查询设备属性，没有创建 capture session；当前 Argus 版本不提供 EEPROM 扩展，因此原始字节通过 V4L2 读取。

当前四路输出为 1280×720，原始输入 2560×1984，按两个轴分别缩放内参。头部运行时 `flip_method=2`，腕部为 0。处理头部图像时先撤销 180° 翻转，使用缩放后的原生 K/D 校正，显示时可再旋转回来。索引的 `scaled_K_before_flip` 只适用于撤销翻转后的图像，不能直接套在已翻转的图像上。

当前头部话题名与 EEPROM 左右目标号相反。采用固定厂家参数对四种左右目/变换方向组合进行了图像核对，只有“head_left 用右目、head_right 用左目，并对存储 R/T 求逆”的组合通过。没有拟合或修改内外参数。

[图像验证报告](../observations/gmsl_calibration_check_20261112/report.json) 中，选中图像的源时间戳差为 **1.274 ms**，401 组特征的校正后纵向误差中位数为 **1.008 px**，90% 分位为 2.971 px，97.76% 对应点得到正深度。该结果验证本次图像上的对应关系，不等于曝光同步或绝对深度精度认证。

- [四路去畸变样张](../observations/gmsl_calibration_check_20261112/four_views_undistorted.jpg)
- [带水平参考线的双目校正样张](../observations/gmsl_calibration_check_20261112/stereo_rectified_preview.jpg)

双目 `*_rectified.png` 保持原生方向，预览图另旋转 180° 以便观看。报告保存校正矩阵 R1/R2/P1/P2/Q，不把这些虚拟校正坐标系当作机器人坐标系。

## RealSense 资料

本机还有 D435、D455，已从机器人安装的官方 librealsense 读取设备保存的内参、深度比例和内部变换：

| 型号 | SDK 设备序列号 | ASIC / USB 标识 |
| --- | --- | --- |
| D435 | 261922074849 | 343223024978 |
| D455 | 262622300609 | 261623062611 |

[完整 JSON](../config/calibration/realsense_factory.json) 与 [官方 CLI 原始输出](../config/calibration/realsense_enumerate_devices.txt) 已逐项核对，含 648 组视频模式内参和 32 组设备内部变换。两台设备的物理安装位置仍未确认，不能用它们替代 S56/SHW5G 的标定。SDK `serial_no` 应使用设备序列号，不使用 ASIC 标识。

JSON 保留官方畸变模型、系数顺序和数值精度。各有八个 Y16 模式未提供内参，错误保留在 `profiles_without_intrinsics`。未核实设备过去是否重标定。当前 RGB-D 采集和参数使用方式见下方工具说明。

## 仍缺的内容与实际状态

尚未找到相机光学坐标系到 `base_link`、头部或腕部 link 的安装外参。已检查配置、厂家驱动归档、实际机器人容器挂载的安装目录，以及实时 `/tf_static`；相机相关项只有模型中的 `Head_J2_Link → eyes_link` 零变换。不能据此构造光学外参。

早期标定资料采集时已收到 22 个关节和双侧夹爪反馈，当时控制器返回 `control_ready=false`、`Invalid control state: left=100, right=100`，见 [早期状态与 TF](../observations/gmsl_calibration_check_20261112/robot_state_and_tf.json)。之后用户确认电源正常，已通过官方接口恢复控制并验证有限动作；最新状态见 [扩展验收](../observations/extension_20261112/acceptance.json)。

相机宿主服务实际运行。旧 Apex API 的 `failed/stopped` 来自选中了失败的 Docker 执行器；原始 API 快照保留，不能再解读为全部相机停止。本次没有修改该执行器配置。四路仍未发布 `CameraInfo` 或已验证的深度输出；设备标定已供本地使用，并不意味着机器人上的发布程序已经接入这些参数。

## 重读与验证

```bash
cd /home/lzf/workspace/gento02
python3 scripts/export_gmsl_calibration.py --output config/calibration/new_gmsl_export
python3 scripts/capture_camera_readonly.py --output observations/new_camera_capture
python3 scripts/validate_gmsl_images.py --capture observations/new_camera_capture --output observations/new_image_check
python3 -m unittest discover -s tests -v
python3 scripts/verify_bundle.py
```

前两条命令需要 SSH 认证，也可加 `--control-path` 复用连接。图像核对使用本机 Python 的 OpenCV、NumPy、ffmpeg/ffprobe，离线运行。此处验证脚本针对本台机器人当前四路配置和序列号；更换设备或修改分辨率/翻转后需要重新核对绑定。

## 已接入的图像和 RGB-D 工具（2026-11-12）

新增 `localize_rgbd_pixel` 可根据最新 RGB-D 观察，用机器人安装的 librealsense 返回相机光学坐标系中的表面点。该接口检查深度有效性、profile、文件哈希和时效，尚不输出机器人坐标；具体边界与实机证据见 [几何接入说明](MANIPULATION.md)。

四路 GMSL `get_camera_frame` 已经通过真实 RPent 工具返回图像、源时间戳和文件记录。工具输入保留畸变；前面的去畸变/双目校正样张是独立的标定核对输出。GMSL 原节点仍没有有效的深度或 CameraInfo，不能将“本机有 RealSense 深度”解释为这些 GMSL 图像已有配对深度。

D435 `261922074849`、D455 `262622300609` 已通过机器人安装的官方 librealsense SDK 实读 RGB-D，并通过 `rs2::align` 配准到各自彩色图。每次保存实际流内参、设备内部变换、深度比例、源时间戳与原始数据，工作站输出米制 NPY，无效深度为 NaN。读取脚本和 RPent `get_rgbd_frame` 均按序列号选设备，尚未指定头部/腕部安装位置。

设备工厂数据索引 `index.json` 保留导出时的状态和示例 profile；最新采集状态见 [接入配置](../config/robot.json)，每次测量使用该次 RGB-D 元数据中的实际内参。官方深度比例和内部配准已使用，尚未用外部量尺认证精度，也未找到 camera optical frame 到机器人 link 的安装变换。实机记录位于 [RPent 视觉验收](../observations/extension_20261112/rpent_vision/report.json)。
