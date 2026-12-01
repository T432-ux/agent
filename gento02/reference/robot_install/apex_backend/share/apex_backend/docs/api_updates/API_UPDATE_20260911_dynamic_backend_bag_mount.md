# API 更新：Docker Backend 动态存储挂载

文档版本：1.0
发布日期：2026-09-11
API：`v1`
适用版本：`v1.0.8.53pro-1` 后续构建

> 归档说明：本文记录 `pro-1` 单 Backend 容器 hotfix。统一六模块 Compose 架构已由
> [API_UPDATE_20260911_docker_module_runtime.md](API_UPDATE_20260911_docker_module_runtime.md)
> 替代其启动器/systemd 运维描述；HTTP 接口与动态 BAG 语义继续保持。

## 1. 更新摘要

修复 Docker Backend 的 bind mount 在 deb 安装时静态写入 systemd unit，导致
安装后修改 `BAG_STORAGE_ROOT`、仅重启 Backend 仍访问旧目录的问题。

本次不修改 HTTP 路径、请求体或响应体，只修正重启后的运行时目录语义。

## 2. 原问题

旧 unit 包含安装时展开的参数：

```text
--mount type=bind,source=<安装时 BAG_STORAGE_ROOT>,target=<安装时 BAG_STORAGE_ROOT>
```

之后即使 `/etc/apex/apex.env` 改为：

```bash
BAG_STORAGE_ROOT=/home/nvidia/BAG_STORAGE
```

Docker restart 仍会使用旧 mount。容器内看不到宿主新目录，最终造成：

```http
GET /api/v1/replay/bags
```

```json
{"ok":true,"data":[]}
```

## 3. 修复后的行为

`apex-backend.service` 只调用固定的受控启动器。启动器每次 start/restart 都会：

1. 读取 root 持有的 `/etc/apex/backend-container.env`，取得镜像、ROS 发行版和运行用户元数据；
2. 重新读取 `/etc/apex/apex.env`，并在存在时读取 tj_config 当前已应用 revision 的 `generated/current/runtime.env`；
3. 以 current revision 为最高优先级解析 `BAG_STORAGE_ROOT`，同时解析 `APEX_CONFIG_DIR`；
4. 校验路径并创建不存在的宿主目录；
5. 使用当前路径构造 `docker run --mount` 参数。

因此修改存储根目录后的标准操作为：

```bash
sudo sed -i 's|^BAG_STORAGE_ROOT=.*|BAG_STORAGE_ROOT=/home/nvidia/BAG_STORAGE|' /etc/apex/apex.env
sudo systemctl restart apex-backend.service
```

不需要重新安装 deb，也不需要重新生成 systemd unit。

## 4. API 影响

| 方法 | 路径 | 变化 |
|---|---|---|
| `GET` | `/api/v1/replay/bags` | Backend 重启后从当前 `BAG_STORAGE_ROOT` 枚举 bag |
| `GET` | `/api/v1/replay/bags/info` | Backend 重启后从当前 `BAG_STORAGE_ROOT` 读取 bag 信息 |

接口状态码和响应 JSON 结构不变。

## 5. 安全与兼容性

- Docker 仍为 `--read-only`、非特权、无 Docker socket 挂载；
- 镜像名称、UID/GID 和 ROS 发行版保存在 root 所有的安装元数据中，不接受普通配置覆盖；
- 动态挂载路径必须是非根绝对路径，且不能包含冒号、逗号或换行；
- `/media/...` 仍通过 `/media` 的 `rslave` bind propagation 支持 U 盘热插拔；
- deb 升级会保留 `apex.env` 中已有的 `BAG_STORAGE_ROOT`，除非安装时显式传入 `APEX_BAG_STORAGE_ROOT`；
- 安装失败时同时恢复上一版 unit 和容器元数据；
- token、423 安全门禁、409 写锁、413 上限、revision、apply 顺序和失败恢复不变。
- `runtime.env` 不再包含 `/config`、宿主配置根目录或生成 YAML 的绝对路径；Host 与 Container 入口分别派生各自路径，避免 Host ROS 服务误用容器路径。

## 6. 验收方法

```bash
sudo systemctl restart apex-backend.service
docker inspect apex-backend --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
curl -s http://127.0.0.1:8080/api/v1/replay/bags
```

验收要求：

- `docker inspect` 显示当前 `BAG_STORAGE_ROOT` 的 source 与 destination；
- 宿主 `${BAG_STORAGE_ROOT}/recorded_bags` 中的合法 bag 能由接口返回；
- 再次修改 `BAG_STORAGE_ROOT` 并只重启 Backend 后，旧路径不再出现在容器 mount 中。
