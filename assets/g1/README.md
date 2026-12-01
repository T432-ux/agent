# 机器人描述和标定

文件从现有智元 G1 工程直接复制，原内容和 SHA-256 见 `../../vendor/manifest.json`。

- `model.urdf`：机器人结构、关节限位、基础碰撞几何和视觉 mesh 引用。
- `model.srdf`：原语义/碰撞配置；禁检对的适用性需结合当前硬件核对。
- `head_intrinsic.json` / `head_extrinsic.json`：原工程一组头部相机内外参。
- `head_intrinsic_ours.json` / `head_extrinsic_ours.json`：原工程另一组头部相机内外参。

两组标定都保留，`config/robot.json` 中带 `_candidate` 的字段只标识后续核对候选，不意味着已经选定并验证。当前只读程序不使用这些数值推算动作。

URDF 的 `arm_left_link7` / `arm_right_link7` 是连杆坐标系，不自动等同于当前工具 TCP。当前实机反馈末端型号为 OmniPicker，需要核对其与模型中手部连杆的差异。
