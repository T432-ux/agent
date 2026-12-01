# Apex CAN Bridge 功能说明与使用说明

## 1. 功能定位

`apex_can_bridge` 是一个独立的 C++ ROS 2 双通道原始 CAN 桥接节点，面向需要直接接入机器人末端板、夹爪或其他末端执行器的客户。

它只负责完成以下数据转发：

```text
ROS 2 Topic -> SocketCAN 接口 -> 末端板/末端执行器
末端板/末端执行器 -> SocketCAN 接口 -> ROS 2 Topic
```

本节点不依赖 MarvinSDK、ApexTool、遥操头显、机械臂控制节点或任何特定夹爪协议。它不会解析位置、速度、力矩、温度、使能状态和错误码，也不会自动生成 MIT 控制帧。

客户可以在自己的 ROS 2 节点、C++ 程序或 Python 程序中完成协议封装和数据解析，然后通过本节点直接收发原始 CAN 帧。

## 2. 适用场景

本节点适用于客户只购买机械臂、末端板和末端执行器，不使用 KernelMind 主控、MarvinSDK 或 ApexTool 的场景。客户可以自行决定：

- CAN ID 的含义；
- 数据字节的排列方式；
- 位置、速度、力矩和状态的编码方式；
- 使能、下使能、复位和控制命令协议；
- 反馈帧的解析方式；
- 发送周期和控制时序。

本节点只负责将客户发布的帧原样发送到指定 CAN 接口，并将总线上收到的帧原样发布出来。

默认双通道配置如下：

| 逻辑通道 | 默认 SocketCAN 接口 | 发送 Topic | 接收 Topic |
| --- | --- | --- | --- |
| 左末端 | `vcan0` | `/apex_can/send_leftend` | `/apex_can/get_leftend` |
| 右末端 | `vcan1` | `/apex_can/send_rightend` | `/apex_can/get_rightend` |

接口名称可以通过 YAML 改为 `can0`、`can1` 或系统中实际存在的其他 CAN 接口。

## 3. 四个 ROS 2 API

四个接口均使用标准消息 `can_msgs/msg/Frame`：

| Topic | 方向 | 作用 |
| --- | --- | --- |
| `/apex_can/send_leftend` | ROS 2 -> 左 CAN | 发送左末端原始 CAN 帧 |
| `/apex_can/get_leftend` | 左 CAN -> ROS 2 | 发布左 CAN 总线收到的原始帧 |
| `/apex_can/send_rightend` | ROS 2 -> 右 CAN | 发送右末端原始 CAN 帧 |
| `/apex_can/get_rightend` | 右 CAN -> ROS 2 | 发布右 CAN 总线收到的原始帧 |

这里的 `send_*` 和 `get_*` 是 ROS 2 Topic API，不是夹爪协议中的固定函数。客户可以使用 C++、Python 或其他 ROS 2 节点调用这些接口。

### 3.1 消息字段

```text
std_msgs/Header header
uint32 id
bool is_rtr
bool is_extended
bool is_error
uint8 dlc
uint8[8] data
```

| 字段 | 含义 |
| --- | --- |
| `id` | CAN 帧 ID，不包含 Linux SocketCAN 标志位 |
| `is_rtr` | 是否为远程帧，普通数据帧填 `false` |
| `is_extended` | `false` 为标准帧 11 bit，`true` 为扩展帧 29 bit |
| `is_error` | 是否为错误帧，普通数据帧填 `false` |
| `dlc` | 有效数据长度，当前支持 `0~8` |
| `data` | 8 字节数组，只有前 `dlc` 个字节有效 |
| `header.stamp` | 接收帧由桥接节点写入接收时间 |

示例：ID 为 `0x123`、长度为 3、数据为 `11 22 33` 的标准帧：

```yaml
id: 291
is_rtr: false
is_extended: false
is_error: false
dlc: 3
data: [17, 34, 51, 0, 0, 0, 0, 0]
```

`id: 291` 等于十六进制的 `0x123`。命令行中建议使用十进制 ID。

## 4. 软件和硬件前提

当前发布的 Debian 包面向 Ubuntu 22.04、ROS 2 Humble、ARM64 的天准或 Orin 控制器。

依赖消息包检查：

```bash
ros2 interface show can_msgs/msg/Frame
```

如果找不到该消息类型：

```bash
sudo apt install ros-humble-can-msgs
```

灵境 Thor 使用 Ubuntu 24.04 和 ROS 2 Jazzy，不能直接安装 Humble ARM64 包，需要用 Jazzy 工作空间重新构建，并安装：

```bash
sudo apt install ros-jazzy-can-msgs
```

启动节点前，YAML 中的接口必须已经存在：

```bash
ip -details link show vcan0
ip -details link show vcan1
ip -details link show can0
ip -details link show can1
```

如果只是虚拟总线测试且接口不存在，可以按需创建：

```bash
sudo modprobe vcan
sudo ip link add dev vcan0 type vcan
sudo ip link add dev vcan1 type vcan
sudo ip link set vcan0 up
sudo ip link set vcan1 up
```

接口已经存在时不要重复执行 `ip link add`。连接真实末端板时，应使用硬件接线约定的接口。

## 5. 安装后文件位置

默认安装目录为 `/opt/kernelmind/apex_tool`：

```text
/opt/kernelmind/apex_tool/install/lib/apex_can_bridge/apex_can_bridge_node
/opt/kernelmind/apex_tool/install/share/apex_can_bridge/launch/can_bridge.launch.py
/opt/kernelmind/apex_tool/install/share/apex_can_bridge/config/can_bridge.yaml
/opt/kernelmind/apex_tool/install/share/apex_can_bridge/README.md
```

本节点是独立 ROS 2 节点，当前不会自动加入已有遥操启动流程，也不会因为 `apex-tool.service` 启动而自动启动。需要客户手动执行 launch，或由客户自己的 systemd 服务、启动脚本拉起。

## 6. 启动和停止

### 6.1 默认配置启动

```bash
source /opt/ros/humble/setup.bash
source /opt/kernelmind/apex_tool/install/setup.bash
ros2 launch apex_can_bridge can_bridge.launch.py
```

启动终端会打印左右接口、Classic/FD 模式、波特率和帧类型。

### 6.2 自定义 YAML 启动

```bash
source /opt/ros/humble/setup.bash
source /opt/kernelmind/apex_tool/install/setup.bash
ros2 run apex_can_bridge apex_can_bridge_node \
  --ros-args --params-file /home/user/can_bridge.yaml
```

自定义 YAML 必须包含节点参数层级：

```yaml
apex_can_bridge_node:
  ros__parameters:
    left.interface: vcan0
    right.interface: vcan1
```

在运行 launch 的终端按 `Ctrl+C` 停止。停止后可以检查：

```bash
ros2 node list | grep apex_can_bridge
```

没有输出表示节点已经退出。

## 7. YAML 配置

默认配置示例：

```yaml
apex_can_bridge_node:
  ros__parameters:
    left.interface: vcan0
    right.interface: vcan1
    left.mode: classic
    right.mode: classic
    left.frame_type: standard
    right.frame_type: standard
    left.nominal_bitrate: 1000000
    right.nominal_bitrate: 1000000
    left.data_bitrate: 1000000
    right.data_bitrate: 1000000
```

左右通道参数名称相同，只需将 `left` 改为 `right` 即可配置另一侧。

### 7.1 `interface`

指定 Linux SocketCAN 接口。接口不存在、拼写错误或未启动时，节点会打开失败并退出。

```yaml
left.interface: vcan0
right.interface: vcan1
```

### 7.2 `mode`

可选值为 `classic` 或 `fd`：

| 值 | 含义 |
| --- | --- |
| `classic` | 经典 CAN |
| `fd` | 开启 SocketCAN CAN FD 接收能力，发送时设置 BRS 标志 |

当前 ROS API 使用 `can_msgs/msg/Frame`，有效数据长度仍限制为 8 字节以内。因此本版本不支持 9~64 字节 CAN FD 帧。

### 7.3 `frame_type`

可选值为 `standard`、`extended` 或 `both`：

| 值 | 允许的帧 |
| --- | --- |
| `standard` | 标准帧，11 bit ID |
| `extended` | 扩展帧，29 bit ID |
| `both` | 标准帧和扩展帧 |

发送帧的 `is_extended` 必须与该配置匹配，接收帧类型不匹配时也不会发布。

### 7.4 `nominal_bitrate` 和 `data_bitrate`

两个参数单位都是 bit/s：

```yaml
left.nominal_bitrate: 1000000
left.data_bitrate: 5000000
```

`nominal_bitrate` 是 CAN 仲裁域波特率，`data_bitrate` 是 CAN FD 数据域波特率。Classic CAN 没有独立的数据域，因此 Classic 模式下 `data_bitrate` 不参与实际收发，通常与仲裁域保持一致即可。

重要限制：本节点不会通过 YAML 自动执行 `ip link`，也不会修改物理 CAN 网卡的真实波特率。对物理 `canX` 接口，客户必须在系统层设置真实波特率，并确保与末端板、控制器、终端电阻和总线其他设备一致。

物理 Classic CAN 示例：

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000
sudo ip link set can0 up
```

物理 CAN FD 示例：

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000 dbitrate 5000000 fd on
sudo ip link set can0 up
```

`vcan0/vcan1` 是虚拟接口，没有真实物理波特率；配置中的波特率只是目标总线参数记录。

### 7.5 收发白名单

默认配置不写白名单，表示接收和发送所有通过其他校验的帧。限制 ID 的示例：

```yaml
left.tx_whitelist: [1, 2]
left.rx_whitelist: [1, 2]
right.tx_whitelist: [1, 2]
right.rx_whitelist: [1, 2]
```

- `tx_whitelist` 限制 ROS 发往 CAN 的帧。
- `rx_whitelist` 限制 CAN 发布到 ROS 的帧。
- 空白名单表示不按 ID 限制。
- 白名单只按 ID 过滤，帧类型仍受 `frame_type` 控制。

## 8. Topic 检查与收发测试

### 8.1 查看四个 Topic

```bash
ros2 topic list | grep apex_can
```

预期输出：

```text
/apex_can/send_leftend
/apex_can/get_leftend
/apex_can/send_rightend
/apex_can/get_rightend
```

检查类型和连接关系：

```bash
ros2 topic info /apex_can/send_leftend -v
ros2 topic info /apex_can/get_leftend -v
```

### 8.2 发送左通道测试帧

下面命令发送 ID 为 `0x001`、8 字节数据 `FF FF 7F F0 08 05 17 FF` 的标准 Classic CAN 帧：

```bash
ros2 topic pub --once /apex_can/send_leftend can_msgs/msg/Frame \
  "{id: 1, is_rtr: false, is_extended: false, is_error: false, dlc: 8, data: [255, 255, 127, 240, 8, 5, 23, 255]}"
```

右通道只需改 Topic：

```bash
ros2 topic pub --once /apex_can/send_rightend can_msgs/msg/Frame \
  "{id: 1, is_rtr: false, is_extended: false, is_error: false, dlc: 8, data: [255, 255, 127, 240, 8, 5, 23, 255]}"
```

### 8.3 监听接收帧

```bash
ros2 topic echo /apex_can/get_leftend
ros2 topic echo /apex_can/get_rightend
```

接收 Topic 只代表 CAN 接口实际读到了帧，不代表刚才发布的发送帧一定会自动出现在接收 Topic。是否有回帧取决于设备是否返回、SocketCAN 回环、总线接线、波特率、帧格式和白名单。

### 8.4 使用 `can-utils` 观察物理总线

```bash
sudo apt install can-utils
candump can0
candump can1
```

发送物理测试帧的示例：

```bash
cansend can0 001#FFFF7FF0080517FF
```

真实机器人或末端设备在线时，不要随意发送未知协议帧。应先确认 CAN ID、数据含义、使能状态和安全条件。

## 9. 客户程序接入

客户的 ROS 2 程序只需要：

1. 创建 `can_msgs/msg/Frame` 发布者。
2. 设置 `id`、`is_extended`、`is_rtr`、`dlc` 和 `data`。
3. 发布到对应的 `send_leftend` 或 `send_rightend`。
4. 订阅对应的 `get_leftend` 或 `get_rightend`。
5. 按客户自己的协议解析 `id` 和 `data`。

C++ 节点依赖示例：

```cmake
find_package(can_msgs REQUIRED)
ament_target_dependencies(your_node rclcpp can_msgs)
```

本节点不设置固定发送频率，也不主动产生周期性帧。客户需要多少 Hz，应由客户自己的 ROS 节点以对应周期发布 Topic。波特率参数不是 Topic 频率参数。

## 10. 数据流和功能边界

```text
客户 ROS 节点
  -> /apex_can/send_leftend 或 /apex_can/send_rightend
  -> apex_can_bridge_node
  -> vcan0/vcan1 或 can0/can1
  -> 末端板和末端执行器
  -> /apex_can/get_leftend 或 /apex_can/get_rightend
  -> 客户 ROS 节点自行解析
```

节点负责：

- 打开和绑定两个 SocketCAN 接口；
- ROS 原始帧发送到对应 CAN 通道；
- CAN 原始帧发布到对应 ROS Topic；
- 校验帧 ID、帧类型、DLC 和收发白名单。

节点不负责：

- 夹爪使能、下使能和复位；
- MIT 控制参数和位置映射；
- 夹爪反馈字段解析；
- 末端板协议封装；
- CAN 总线自动测速和自动配置；
- ROS 2 Topic 频率控制；
- 机器人安全状态和机械臂使能。

## 11. 常见问题排查

### 11.1 `SIOCGIFINDEX failed`

配置的接口不存在或名称错误。执行：

```bash
ip link show
```

然后修改 YAML 的 `left.interface` 或 `right.interface`。

### 11.2 `get_*` 没有数据

按顺序检查：

1. CAN 接口存在且处于 `UP` 状态。
2. 末端板已经上电。
3. CANH、CANL、GND 和终端电阻接线正确。
4. 物理接口波特率和末端板一致。
5. `mode` 和 `frame_type` 一致。
6. `rx_whitelist` 没有过滤目标 ID。
7. `candump can0` 或 `candump can1` 能看到原始帧。
8. 末端执行器确实会返回反馈帧。

### 11.3 `send_*` 有订阅者但设备不动作

Topic 有订阅者只说明桥接节点收到 ROS 消息，不代表末端执行器接受了协议。继续确认 CAN ID、帧类型、DLC、数据字节顺序、使能流程、发送周期和末端板状态。

### 11.4 发送后 `get_*` 没有回显

`get_*` 是物理 CAN 接收 Topic，不是发送 Topic 的软件回显。应使用 `candump` 同时观察总线，并确认设备是否返回反馈帧。

### 11.5 `can_msgs/msg/Frame` 不存在

重新加载 ROS 环境并检查依赖：

```bash
source /opt/ros/humble/setup.bash
ros2 interface show can_msgs/msg/Frame
```

如果仍不存在，安装当前 ROS 发行版对应的 `can_msgs`，并确认 ROS 发行版与 Debian 包一致。

### 11.6 帧被拒绝

常见原因：`dlc > 8`、标准帧 ID 大于 `0x7FF`、扩展帧 ID 大于 `0x1FFFFFFF`、`is_extended` 与 `frame_type` 不一致，或 ID 不在白名单中。终端会分别打印 `TX frame rejected` 或 `RX frame rejected`。

## 12. 安全注意事项

1. 本节点可以直接向末端板发送原始 CAN 帧，错误帧可能使执行器动作或进入异常状态。
2. 第一次测试应断开机械负载，或确保末端执行器处于安全位置。
3. 未确认协议前，不要向真实设备使用 `cansend` 或高频 Topic 发布。
4. 不要把 `vcan0/vcan1` 测试配置直接当作物理 `can0/can1` 配置。
5. 修改物理 CAN 波特率前，应停止相关 CAN 用户程序，并确认总线上所有设备配置一致。
6. 当前公共 API 只支持最多 8 字节数据；需要 9~64 字节 CAN FD 帧时，必须另行设计支持 FD 数据长度的 ROS 消息接口。

## 13. 版本兼容性

当前 `gento-apex-tool_1.0.7.80_humble_arm64.deb` 包含本节点，适用于 ROS 2 Humble ARM64 环境。

| 环境 | 说明 |
| --- | --- |
| Ubuntu 22.04 + ROS 2 Humble + ARM64 | 可使用当前 ARM64 Debian 包 |
| Ubuntu 24.04 + ROS 2 Jazzy | 需要使用 Jazzy 依赖重新构建 |
| x86_64 Ubuntu | 可从源码构建，不能直接安装 ARM64 Debian 包 |
| `vcan0/vcan1` | 可用于虚拟总线测试，没有真实物理波特率 |
| `can0/can1` | 可用于物理 CAN，需要系统层配置真实波特率 |

当前版本是原始帧桥，不对 DM、ZY、Wuji 或其他末端协议做解析和兼容性承诺。协议兼容性由客户自己的上层节点负责。
