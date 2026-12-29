# 本机 GPU 服务

先用 `aictl gpu status` 看谁在占卡，用 `aictl gpu queue` 看等待原因。客户端仍用原地址；向下表的端口发请求时，不要再用 `aictl gpu run` 包住客户端，否则它可能占着显卡等待自己。

| 入口（127.0.0.1） | 调度与回收 |
|---|---|
| Audio.cpp · 8089 | 代理到 18089。推理时申请整卡，空闲 15 秒后卸载模型，进程常驻。 |
| Seppia · 8003 | 首次访问 `/v1/` 时启动 Seppia，后端 18003。空闲 60 秒后停止。 |
| ComfyUI / MiniMax H3 · 8188 | 网页和 Shotflow 正常提交，排队期间保留原任务 ID。每个任务完成后清理模型和显存。 |

Seppia 使用的实际权重以启动脚本为准。查看状态请用 `aictl service list`，其中 Seppia 的 `offline` 可能只是休眠。访问 8003 的 `/v1/models` 会唤醒模型。两项交互服务的优先级高于待执行的视频任务，已开始的生成会先完成。

## 服务管理

```sh
aictl service list --json
aictl service start seppia --dry-run
aictl service stop comfyui --dry-run
```

`list` 分别报告 systemd 状态和后端探测结果。支持 `gpuq`、`audio-cpp`、`seppia`、`comfyui`。操作对象为固定的用户级 unit，不能传任意 unit 名。

只有明确执行 `start seppia` 时才请求 gpuq 配置里的本机网关 `/v1/models`，由 gpuq 调度唤醒，不直接绕过网关启动后端。其他启动及停止走 `systemctl --user`。停止前先确认没有在途请求；程序还会检查调度器，有租约、申请或排队任务时拒绝停止，停止 ComfyUI 时额外检查其队列。预览只展示计划，不发送控制请求。

## 检查与恢复

```sh
ops="$HOME/.local/state/gpuctl/deploy-20261219-1944"
"$ops/health.sh"                         # 无需唤醒 Qwen
aictl gpu doctor
journalctl --user -u gpuq -u audio-cpp -u seppia -u comfyui -n 60
```

- `gpuctl:h3:8188:<ID>` 来自 `aictl gpu submit`。提交端失联后运行 `aictl gpu recover <ID>`。此租约生效期间，并发的原生提交可能收到 HTTP 409，等当前任务结束后再提交。
- `comfyui:8188:<ID>` 来自原生队列。取消等待中的任务用 ComfyUI 队列面板。服务意外退出时，先检查 `/queue`、`/history/<ID>`、产物及显存。只有确认原工作进程已退出且没有未完成任务，才可执行 `gpuq release --owner 'comfyui:8188:<ID>'`。历史缺失不代表任务没有执行。

生效配置是 `~/.config/gpuq/config.toml`，整卡空闲阈值为 4864 MiB。常驻服务是用户级 `gpuq.service`、`audio-cpp.service` 和 `comfyui.service`；`seppia.service` 由 gpuq 启停，入口是 `~/.local/opt/aictl/services/seppia-backend`。ComfyUI 0.46.0 通过虚拟环境运行 `~/.local/opt/aictl/services/comfy_worker.py`（[源码](../src/comfy_worker.py)）。适配器依赖原生队列的出队和清理顺序。升级 ComfyUI 后，用 `"$ops/check-queue.sh"` 在空闲时验证排队、取消、H3 空潜变量和租约释放。

## 回滚到原有服务

这是服务部署回滚，与 CLI 更新分开。先暂停新提交、关闭 8188 页面，等待队列和租约清空。先运行 `"$ops/rollback.sh" --check`。若部署文件已变化，先核对当前 unit 和原始配置，不要跳过检查。只有明确要撤销调度服务时才执行 `"$ops/rollback.sh"`；它将停止 gpuq 和 ComfyUI，恢复 Audio.cpp 的原始监听方式。

CLI 和模型声明单独保留。若不再使用该调度器，先预览 `aictl agent uninstall --dry-run`，再按需移除托管规则。
