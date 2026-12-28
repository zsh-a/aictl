# gpuctl

让配音、Qwen 和视频生成轮流使用同一张 GPU。[gpuq](https://github.com/spunwave/gpuq/releases/tag/v0.5.0) 管理队列和模型服务。ComfyUI 提交进程退出后，gpuctl 仍会为对应的 `prompt_id` 保留显卡，直到确认任务结束。

默认命令使用 [Blood 原生版](blood/)。本机生产服务已由用户级 systemd 启动。直接运行 `gpuctl status`，无需再启动 daemon。端口、空闲回收和回滚见[生产服务手册](docs/production.md)。Codex、Claude Code 和 Gemini CLI 共用 [gpuctl Skill](skills/gpuctl/SKILL.md)。

## 配置 Coding Agent

```sh
gpuctl agents install --dry-run        # 预览要改的文件
gpuctl agents install                  # 安装或同步已检测到的 Agent
gpuctl agents status                   # 查看规则和 Skill，可加 --json
gpuctl agents uninstall --only claude  # 只移除 Claude Code 的托管配置
```

支持 `codex,claude,gemini,opencode`。默认安装会查找 PATH 和常用用户安装目录中的可执行文件；`--only codex,claude` 可指定范围或提前配置。卸载也支持 `--dry-run`，省略 `--only` 会清理所有托管配置，包括已移除 CLI 的配置。

修改 [GPU 规则](config/instruction.md) 后再执行 `gpuctl agents install`。Codex 优先使用非空的 `AGENTS.override.md`，否则使用 `AGENTS.md`。Codex、Gemini CLI、OpenCode 只更新 `gpuctl:start` 和 `gpuctl:end` 之间的内容。Claude Code 的 `rules/gpu.md` 和共享 Skill 直接链接到仓库。首次安装会接管与模板完全一致的旧规则；遇到残缺标记或其他来源的同名链接会停止，先检查报错路径。

`status` 检查本地配置与链接；`pending` 表示需要同步，`conflict` 表示有冲突，两者均返回非零退出码。选择性卸载会保留其他 Agent 仍在用的共享 Skill。

## 先跑一个命令

需要 Linux / WSL2、`flock`、可用的 `nvidia-smi` 和 gpuq 0.5.0。将官方发布包中的 `gpuq` 放进 `PATH` 或本仓库的 `dist/`。以下命令从仓库目录执行。若尚未安装 gpuctl，先在每个终端执行：

```sh
sh blood/build.sh  # 只需构建一次
export PATH="$PWD/dist:$PATH"
```

终端一启动独立队列，只监听本机 9390，不接管已有服务。已有 gpuq 时直接使用它。

```sh
gpuq daemon -c config/standalone.toml
```

终端二查看状态，再申请 1 GiB 预算执行查询：

```sh
gpuctl status
gpuctl run --vram 1G -- nvidia-smi --query-gpu=name,memory.total --format=csv
gpuctl queue --json
```

`--vram` 是调度预算，不限制进程实际分配量。省略时申请整卡。`run` 透传命令参数、标准流和退出码；`--profile audio` 和 `--profile qwen` 适用于**直接使用 GPU 的本地进程**，默认优先级为 `interactive`，其他任务默认 `batch`。可用 `--class` 覆盖。

## 运行 H3 / ComfyUI

1. 启动本机 ComfyUI，默认端口 8188；其他端口设置 `GPUCTL_COMFY_PORT`。
2. 运行 `gpuctl doctor`。整卡任务要求显存占用低于 `[gpu]` 下的 `whole_card_baseline_mib`（默认 512 MiB）。在 WSL2 上先用 `nvidia-smi` 观察**没有模型驻留**时的稳定占用，把阈值设得略高于它。试用模式改 [standalone.toml](config/standalone.toml)，重启试用队列，并在调用端运行 `export GPUCTL_CONFIG="$PWD/config/standalone.toml"`。
3. 先用下面的文字节点检查链路，再提交已备好输入文件的 ComfyUI **API 格式**工作流：

```sh
gpuctl submit config/check.json --json
gpuctl submit workflow-api.json --timeout 7200
```

`submit` 也接受 `-` 从标准输入读取。可传节点图或 `{"prompt": ...}` 请求体，ID 由 gpuctl 分配。一次提交一个镜头，镜头之间可调度其他任务。`--json` 将 ID、终态和输出写入 stdout，进度写入 stderr。输出文件仍在 ComfyUI 目录。

自有提交脚本可用 `gpuctl run --profile h3 -- python submit.py`。脚本必须向 `$GPUCTL_COMFY_URL/prompt` 只提交一次，在 JSON 的 `prompt_id` 字段使用 `$GPUCTL_PROMPT_ID`，然后退出。

本机生产环境的 ComfyUI 已接入[队列适配器](src/comfy_worker.py)，网页和 Shotflow 可直接提交到 8188。普通 `python main.py` 启动的 ComfyUI 不会自动排队，需导出 API 图交给 `submit`。

### 中断后查原任务

```sh
gpuctl recover    # 核对当前端口的所有 gpuctl 租约，可在命令末尾指定任务 ID
gpuctl free       # 仅在空闲时清理 ComfyUI
```

排队期间取消会撤销本次申请。提交后失联或超时，先恢复原服务再执行 `recover`，不要重新提交。租约名 `gpuctl:h3:<端口>:<prompt_id>` 保存在 gpuq，重启需沿用相同用户和状态目录。

只有原任务成功或失败、队列已空且清理后显存低于阈值，才会自动释放。`unknown` 表示缺少终态证据。若历史已丢失，核实提交方已退出、原服务已停且没有未完成的工作后，才可用 `gpuq release --owner '完整租约名'` 手动释放。

## 接入 Audio.cpp 和 Qwen

[完整配置](config/gpuq.toml) 用两个 HTTP 代理保留原客户端地址。切换前等现有请求完成并保存原启动配置。gpuq 接管时会先执行一次卸载或停止操作。

| 服务 | 客户端入口 | 实际后端 | 空闲策略 |
|---|---|---|---|
| Audio.cpp | 8089 | 18089 | 30 秒后调用 `/v1/tasks/unload_all_models`，服务常驻 |
| Seppia / Qwen | 8003 | 18003 | 90 秒后停止用户级 `seppia.service` |

将 Audio.cpp 的监听端口调到 18089，保留懒加载。为 Seppia 配置用户级 systemd 服务，启动脚本的实际监听端口改为 18003，让 gpuq 按需启动它。只使用其中一个服务时，删除配置副本中另一个服务的整个 `[[service]]` 段。

停止试用队列，选择同一份已校准的配置。下列环境变量也要在调用 gpuctl 的终端设置：

```sh
export PATH="$PWD/dist:$PATH"
export GPUCTL_CONFIG="$PWD/config/gpuq.toml"
gpuq check-config --strict -c "$GPUCTL_CONFIG"
gpuq daemon -c "$GPUCTL_CONFIG"
```

`services` 和 `models` 并发直查配置中的后端和 ComfyUI，按配置顺序显示结果，不会通过代理唤醒 Qwen。**调用代理的客户端不要再包一层 `gpuctl run`**，否则内外两层可能互相等卡。回退时先等待队列清空，再退出 gpuq、恢复后端原端口和启动方式。

配置路径依次为 `GPUCTL_CONFIG`、`/etc/gpuq/config.toml`、`$XDG_CONFIG_HOME/gpuq/config.toml`（默认 `~/.config/gpuq/config.toml`）。使用 `gpuq daemon -c` 时，务必让 `GPUCTL_CONFIG` 指向同一文件。控制地址由 `GPUQ_API` 指定，默认 `127.0.0.1:9390`。

## 构建和更新

构建需要 Clang 16+ 和 [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25)。脚本从 PATH 或 `~/.blood/bin` 查找编译器，首次构建需下载锁定的依赖。运行时不需要编译器，请显式导出所需环境变量。

```sh
sh blood/build.sh         # 生成 dist/gpuctl
dist/gpuctl doctor
```

`dist/gpuctl-blood` 是指向 `dist/gpuctl` 的兼容链接。单独安装到 `~/.local/bin` 时，`agents` 需要将 `~/.local/share/gpuctl` 链接到仓库，或设置 `GPUCTL_ROOT` 为仓库绝对路径。本机已配置该链接，更新命令可执行：

```sh
install -m 700 dist/gpuctl ~/.local/bin/gpuctl.new &&
  mv -f ~/.local/bin/gpuctl.new ~/.local/bin/gpuctl
```

## 开发

[命令行解析](blood/cli.blood) 只处理 `--` 之前的参数。[配置](blood/config.blood) 直接读取 TOML，[gpuq 客户端](blood/gpuq.blood) 将调度字段解码为结构体。`status --json` 和 `queue --json` 保留上游扩展字段。

普通 `run` 通过 [execvp](blood/linux.c) 直接切换到 gpuq，保留前台进程和标准流。H3 需要在提交脚本退出后继续监控，因此使用 [Blood 子进程和信号接口](blood/process.blood)。[租约管理](blood/lease.blood) 在清理前锁定状态目录，再次确认租约归属。

```sh
sh blood/build.sh test
```

该命令执行静态检查、Blood 单元测试和发布构建，再用 Python 3 标准库测试生成的 `dist/gpuctl`。集成测试使用临时 Agent 目录和隔离的本地服务，无需 GPU。
