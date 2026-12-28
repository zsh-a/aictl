---
name: aictl
description: 管理本机 GPU、Audio.cpp、Seppia / Qwen、ComfyUI、模型文件、Hub 缓存和 Agent 规则。用于推理调度、排队、显存检查、租约恢复、模型盘点和清理。
---

# 本机 AI 管理

先用 `aictl status` 看概况，`aictl doctor --json` 定位问题。查询可加 `--json`。

## GPU 调度与恢复

只给直接占卡的进程申请一次 GPU。不要把访问托管服务的客户端包进调度命令。

- **本地进程**：用 `aictl gpu run -- python inference.py`，原样保留参数，前台运行到结束。默认申请整卡；已知显存需求时可用 `aictl gpu run --vram 6G -- python inference.py`。预算不是硬上限。
- **托管服务**：直接使用 127.0.0.1 的 Audio.cpp（8089）、Seppia（8003）和 ComfyUI（8188）。不要绕过网关推理或另起模型服务。
- **ComfyUI**：Shotflow 和网页沿用原入口。API 工作流用 `aictl gpu submit workflow.json --json`，保存任务 ID。提交后失联，执行 `aictl gpu recover <prompt_id>`，不要重投。原生提交查 8188 的 /queue 和 /history/<prompt_id>。
- **排障**：`aictl gpu status` 看占用，`aictl gpu queue` 看等待原因，`aictl gpu doctor` 查调度器。状态不明时保留租约，不为腾显存终止任务或强制释放。

## 服务、模型和 Agent

- `aictl service list` 查服务状态，`aictl service models` 查在线模型。休眠中的 Seppia 可能显示 offline。不要请求 8003 的 /v1/models 探活。启停先加 `--dry-run` 预览，确认授权和空闲状态再执行。
- `aictl model doctor` 查缺失和未登记资产，`aictl model why ID` 查依赖及硬链接，`aictl model disk` 查实际占用。只在 XDG 的 aictl/models.json 声明资产。拉取前检查来源与固定 revision，先执行 `aictl model pull ID --dry-run`，拉取后用 `aictl model verify ID`。
- `aictl model cleanup` 和 `aictl model remove ID` 默认预览。用户明确确认对应对象后才可加 `--yes`。未知引用、未登记、共享或缺片不是删除依据，不直接删除 Hub blobs。
- 使用 `aictl agent status --json` 检查规则，更新前先执行 `aictl agent install --dry-run`。
