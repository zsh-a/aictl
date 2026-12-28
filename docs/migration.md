# 迁移到单一 aictl 入口

本机已迁移。仓库路径不变；运行时只解析 aictl 命令，不再依赖调用名、旧链接或双份清单。

| 旧脚本 | 替换为 |
|---|---|
| `gpuctl status`、`queue`、`doctor` | `aictl gpu status`、`aictl gpu queue`、`aictl gpu doctor` |
| `gpuctl run -- CMD ...` | `aictl gpu run -- CMD ...` |
| `gpuctl submit`、`recover`、`free` | `aictl gpu submit`、`aictl gpu recover`、`aictl gpu free` |
| `gpuctl agents` | `aictl agent` |
| `gpuctl services` | `aictl service list`，含用户级 unit 和后端状态 |
| `gpuctl models` | `aictl service models`；磁盘资产用 `aictl model list` |

顶层 `aictl status` 和 `aictl doctor` 汇总四个领域。服务名使用 `gpuq`、`audio-cpp`、`comfyui` 和 `seppia`。自有脚本把 `GPUCTL_` 环境变量前缀改为 `AICTL_`，包括 ROOT、CONFIG、COMFY_PORT 及 H3 子进程中的 COMFY_URL、PROMPT_ID。调度器的 `GPUQ_API` 不变。

## 配置切换

- 模型只从 XDG 下的 `aictl/models.json` 读取声明。旧 `~/models/registry.json` 仅存档，不再读取或合并。迁移保留旧 ID、相对模型根的路径、大小、已知依赖和保护策略。Hub URL 提取为 repo_id，仅在旧记录含完整提交号时填 revision。缺少可信数据时不推断来源或解除保护。用 `aictl model doctor --json` 对照缺失项，详见[模型管理](models.md)。
- Agent 使用 `aictl:start/end` 标记、`~/.agents/skills/aictl` 和 Claude 的 `rules/aictl.md`、`skills/aictl`。规则只管理自己的标记块。用 `aictl agent status` 和 `aictl agent install --dry-run` 确认无需再写入。
- 已部署的 ComfyUI worker 以 `gpuctl:h3:<端口>:<ID>` 识别已获批任务，清理进程锁定同一个状态目录。它们是现行调度协议，不是命令别名。不要改写在途任务的 owner、重投或切换状态目录。使用 `aictl gpu recover <ID>` 核对原任务。

迁移前的命令和配置保存在本机 `~/.local/state/aictl/migration-*/`。如需回退，暂停新提交，先核对有无迁移后的手动编辑，再成套恢复命令、仓库资源和 Agent 配置。仅切换 CLI 无需重启服务或移动任何模型。
