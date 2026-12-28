---
name: gpuctl
description: 在本机运行 CUDA 推理或训练、调用 Audio.cpp、Qwen、ComfyUI / MiniMax H3，或排查显存不足、GPU 排队及任务中断时使用。区分直接占卡的进程和已托管的服务，避免重复申请 GPU。
---

# 本机 GPU 调度

先判断谁实际使用显卡。**只给直接占卡的进程申请一次 GPU**，不要把调用托管服务的客户端也包进 `gpuctl run`，否则服务会等客户端释放显卡。

- **本地进程**：用 `gpuctl run -- python inference.py`，保留原命令和参数，让进程在前台运行到结束。默认申请整卡；已知显存需求时可用 `gpuctl run --vram 6G -- python inference.py`。预算不是硬上限。
- **托管服务**：直接使用 `127.0.0.1` 上的 Audio.cpp（8089）、Qwen / Seppia（8003）和 ComfyUI / H3（8188）。不要绕过网关直连后端或另起模型服务。混合脚本只调度其中直接占卡的步骤。
- **ComfyUI**：Shotflow 和网页沿用原入口。已有 API 格式工作流可用 `gpuctl submit workflow-api.json --json`，保存返回的任务 ID；不要再对同一任务调用 `/prompt`。

## 等待与恢复

- `gpuctl status` 看占用，`gpuctl queue` 看排队原因，`gpuctl doctor` 检查调度器和整卡阈值。不要为腾显存终止其他任务或强制释放租约。
- `gpuctl services` 和 `gpuctl models` 不唤醒模型。Seppia 空闲时可显示 `offline`；不要用 8003 的 `/v1/models` 探活，它会启动模型。
- 提交后失联，先查原 ID，勿重投。`gpuctl submit` 或 `gpuctl run --profile h3` 的任务用 `gpuctl recover <prompt_id>`；Shotflow、网页等原生任务查 8188 的 `/queue` 和 `/history/<prompt_id>`。状态不明时保留租约，参阅 `~/workspace/gpuctl/docs/production.md`。
