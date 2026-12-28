# 本机 GPU 服务

先用 `gpuctl status` 看谁在占卡，用 `gpuctl queue` 看等待原因。客户端仍用原地址；向下表的端口发请求时，不要再用 `gpuctl run` 包住客户端，否则它可能占着显卡等待自己。

| 入口（127.0.0.1） | 调度与回收 |
|---|---|
| Audio.cpp · 8089 | 代理到 18089。推理时申请整卡，空闲 15 秒后卸载模型，进程常驻。 |
| Qwen4 35B · 8003 | 首次访问 `/v1/` 时启动 Seppia，后端 18003。空闲 60 秒后停止。 |
| ComfyUI / MiniMax H3 · 8188 | 网页和 Shotflow 正常提交，排队期间保留原任务 ID。每个任务完成后清理模型和显存。 |

本机 Qwen 首次请求实测约 63 秒，排队时间另计。查看状态请用 `gpuctl services`，其中 Seppia 的 `offline` 可能只是休眠。访问 8003 的 `/v1/models` 会唤醒模型。两项交互服务的优先级高于待执行的视频任务，已开始的生成会先完成。

## 检查与恢复

```sh
ops="$HOME/.local/state/gpuctl/deploy-20261219-1944"
"$ops/health.sh"                         # 无需唤醒 Qwen
gpuctl doctor
journalctl --user -u gpuq -u audio-cpp -u seppia -u comfyui -n 60
```

- `gpuctl:h3:8188:<ID>` 来自 `gpuctl submit`。提交端失联后运行 `gpuctl recover <ID>`。此租约生效期间，并发的原生提交可能收到 HTTP 409，等当前任务结束后再提交。
- `comfyui:8188:<ID>` 来自原生队列。取消等待中的任务用 ComfyUI 队列面板。服务意外退出时，先检查 `/queue`、`/history/<ID>`、产物及显存。只有确认原工作进程已退出且没有未完成任务，才可执行 `gpuq release --owner 'comfyui:8188:<ID>'`。历史缺失不代表任务没有执行。

生效配置是 `~/.config/gpuq/config.toml`，整卡空闲阈值为 4864 MiB。常驻服务是用户级 `gpuq.service`、`audio-cpp.service` 和 `comfyui.service`；`seppia.service` 由 gpuq 启停。ComfyUI 0.46.0 通过虚拟环境运行 `~/.local/opt/gpuctl/comfy_worker.py`（[源码](../src/comfy_worker.py)）。适配器依赖原生队列的出队和清理顺序。升级 ComfyUI 后，用 `"$ops/check-queue.sh"` 在空闲时验证排队、取消、H3 空潜变量和租约释放。

## 回滚到原有服务

先暂停新提交，关闭连接 8188 的页面，等待队列和租约清空。回滚会移走 `gpuctl` 命令，因此先预检，再移除指向本机调度器的 Agent 规则和 Skill 链接：

```sh
ops="$HOME/.local/state/gpuctl/deploy-20261219-1944"
"$ops/rollback.sh" --check && gpuctl agents uninstall && "$ops/rollback.sh"
```

脚本检查在途任务和部署文件，停用新增服务，将部署文件移到 `$ops/retired/`，恢复 Audio.cpp 直听 8089 并核对模型列表。Qwen 和 ComfyUI 恢复为原先的手动启动方式。若取消回滚且仍在使用调度器，运行 `gpuctl agents install` 恢复规则。
