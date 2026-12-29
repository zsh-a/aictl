# aictl

一个本地命令查看 GPU、服务、模型和 Agent。唯一入口是 `aictl`。调度交给 [gpuq 0.5.0](https://github.com/spunwave/gpuq/releases/tag/v0.5.0)，进程生命周期交给用户级 systemd。aictl 不启动自己的常驻进程，也不建立数据库。

```sh
sh blood/build.sh
dist/aictl status
dist/aictl gpu queue --json
dist/aictl service list
dist/aictl model doctor --json
dist/aictl agent install --dry-run
```

`status` 查看各领域概况，`doctor` 进一步检查配置、显存阈值、工具版本和待处理问题。有缺失项时诊断仍会输出结果，退出码为 1。只看 GPU 诊断用 `aictl gpu doctor`。详情见 [迁移说明](docs/migration.md)、[模型管理](docs/models.md) 和 [生产服务](docs/production.md)。

| 领域 | 常用命令 |
|---|---|
| GPU | `aictl gpu status`、`queue`、`run -- …`、`submit`、`recover`、`free`、`doctor` |
| 系统服务 | `aictl service list`、`models`、`start NAME`、`stop NAME` |
| 本地模型 | `aictl model list`、`info ID`、`why ID`、`disk`、`doctor`、`pull ID`、`verify ID`、`remove ID`、`cleanup` |
| Agent | `aictl agent install`、`status`、`uninstall` |

查询可加 `--json`。服务启停、Agent 安装卸载和模型管理变更支持 `--dry-run`。模型移除和清理默认只预览；执行需要 `--yes`。本机已有队列时不要另起 daemon，也不要把访问托管服务的客户端再包进 `run`。

## 配置 Coding Agent

```sh
aictl agent install --dry-run        # 预览要改的文件
aictl agent install                  # 安装或同步已检测到的 Agent
aictl agent status                   # 查看规则和 Skill，可加 --json
aictl agent uninstall --only claude  # 只移除 Claude Code 的托管配置
```

支持 `codex,claude,gemini,opencode`。默认安装会查找 PATH 和常用用户安装目录中的可执行文件；`--only codex,claude` 可指定范围或提前配置。卸载也支持 `--dry-run`，省略 `--only` 会清理所有托管配置，包括已移除 CLI 的配置。

更新已安装版本的 [GPU 规则](config/instruction.md) 后再执行 `aictl agent install`。Codex 优先使用非空的 `AGENTS.override.md`，否则使用 `AGENTS.md`。Codex、Gemini CLI、OpenCode 只更新 `aictl:start` 和 `aictl:end` 之间的内容。Claude Code 的 `rules/aictl.md` 和共享 Skill 链接到当前版本的资源目录。不接管未标记的手写规则；遇到残缺标记或其他来源的同名链接会停止，先检查报错路径。

`status` 检查本地配置与链接；`pending` 表示需要同步，`conflict` 表示有冲突，两者均返回非零退出码。选择性卸载会保留其他 Agent 仍在用的共享 Skill。

## 先跑一个命令

需要 Linux / WSL2、`flock`、可用的 `nvidia-smi` 和 gpuq 0.5.0。将官方发布包中的 `gpuq` 放进 `PATH` 或本仓库的 `dist/`。以下命令从仓库目录执行。若尚未安装 aictl，先在每个终端执行：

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
aictl gpu status
aictl gpu run --vram 1G -- nvidia-smi --query-gpu=name,memory.total --format=csv
aictl gpu queue --json
```

`--vram` 是调度预算，不限制进程实际分配量。省略时申请整卡。`run` 透传命令参数、标准流和退出码；`--profile audio` 和 `--profile qwen` 适用于**直接使用 GPU 的本地进程**，默认优先级为 `interactive`，其他任务默认 `batch`。可用 `--class` 覆盖。

## 运行 H3 / ComfyUI

1. 启动本机 ComfyUI，默认端口 8188；其他端口设置 `AICTL_COMFY_PORT`。
2. 运行 `aictl gpu doctor`。整卡任务要求显存占用低于 `[gpu]` 下的 `whole_card_baseline_mib`（默认 512 MiB）。在 WSL2 上先用 `nvidia-smi` 观察**没有模型驻留**时的稳定占用，把阈值设得略高于它。试用模式改 [standalone.toml](config/standalone.toml)，重启试用队列，并在调用端运行 `export AICTL_CONFIG="$PWD/config/standalone.toml"`。
3. 先用下面的文字节点检查链路，再提交已备好输入文件的 ComfyUI **API 格式**工作流：

```sh
aictl gpu submit config/check.json --json
aictl gpu submit workflow-api.json --timeout 7200
```

`submit` 也接受 `-` 从标准输入读取。可传节点图或 `{"prompt": ...}` 请求体，ID 由 aictl 分配。一次提交一个镜头，镜头之间可调度其他任务。`--json` 将 ID、终态和输出写入 stdout，进度写入 stderr。输出文件仍在 ComfyUI 目录。

自有提交脚本可用 `aictl gpu run --profile h3 -- python submit.py`。脚本必须向 `$AICTL_COMFY_URL/prompt` 只提交一次，在 JSON 的 `prompt_id` 字段使用 `$AICTL_PROMPT_ID`，然后退出。

本机生产环境的 ComfyUI 已接入[队列适配器](src/comfy_worker.py)，网页和 Shotflow 可直接提交到 8188。普通 `python main.py` 启动的 ComfyUI 不会自动排队，需导出 API 图交给 `submit`。

### 中断后查原任务

```sh
aictl gpu recover    # 核对当前端口的所有 H3 租约，可在命令末尾指定任务 ID
aictl gpu free       # 仅在空闲时清理 ComfyUI
```

排队期间取消会撤销本次申请。提交后失联或超时，先恢复原服务再执行 `aictl gpu recover`，不要重新提交。租约名 `gpuctl:h3:<端口>:<prompt_id>` 保存在 gpuq，重启需沿用相同用户和状态目录。

只有原任务成功或失败、队列已空且清理后显存低于阈值，才会自动释放。`unknown` 表示缺少终态证据。若历史已丢失，核实提交方已退出、原服务已停且没有未完成的工作后，才可用 `gpuq release --owner '完整租约名'` 手动释放。

## 接入 Audio.cpp 和 Qwen

[完整配置](config/gpuq.toml) 用两个 HTTP 代理保留原客户端地址。切换前等现有请求完成并保存原启动配置。gpuq 接管时会先执行一次卸载或停止操作。

| 服务 | 客户端入口 | 实际后端 | 空闲策略 |
|---|---|---|---|
| Audio.cpp | 8089 | 18089 | 30 秒后调用 `/v1/tasks/unload_all_models`，服务常驻 |
| Seppia / Qwen | 8003 | 18003 | 90 秒后停止用户级 `seppia.service` |

将 Audio.cpp 的监听端口调到 18089，保留懒加载。为 Seppia 配置用户级 systemd 服务，启动脚本的实际监听端口改为 18003，让 gpuq 按需启动它。只使用其中一个服务时，删除配置副本中另一个服务的整个 `[[service]]` 段。

停止试用队列，选择同一份已校准的配置。下列环境变量也要在调用 aictl 的终端设置：

```sh
export PATH="$PWD/dist:$PATH"
export AICTL_CONFIG="$PWD/config/gpuq.toml"
gpuq check-config --strict -c "$AICTL_CONFIG"
gpuq daemon -c "$AICTL_CONFIG"
```

`aictl service list` 和 `aictl service models` 并发直查配置中的后端和 ComfyUI，按配置顺序显示结果，不会通过代理唤醒 Qwen。**调用代理的客户端不要再包一层 `aictl gpu run`**，否则内外两层可能互相等卡。回退时先等待队列清空，再退出 gpuq、恢复后端原端口和启动方式。

配置路径依次为 `AICTL_CONFIG`、`/etc/gpuq/config.toml`、`$XDG_CONFIG_HOME/gpuq/config.toml`（默认 `~/.config/gpuq/config.toml`）。使用 `gpuq daemon -c` 时，务必让 `AICTL_CONFIG` 指向同一文件。控制地址由 `GPUQ_API` 指定，默认 `127.0.0.1:9390`。

## 构建和更新

Linux / WSL2 需要 Clang 16+ 和 [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25)。构建脚本从 PATH 或 `~/.blood/bin` 查找编译器。首次构建需下载锁定的依赖。集成测试使用 Python 3、临时目录、隔离的服务和 hf 缓存，不需要 GPU。

```sh
sh blood/build.sh test    # check、lint、原生测试、构建、集成测试
dist/aictl gpu doctor
```

本地开发使用 `./dist/aictl`。正式安装将二进制、规则与 Skill 放在同一版本中，切换源码分支不会影响已安装版本。首次安装从构建完成的仓库根目录执行：

```sh
(
  set -eu
  base="$HOME/.local/opt/aictl"
  release="$base/versions/0.1.0-$(git rev-parse --short HEAD)"
  mkdir -p "$base/versions" "$HOME/.local/bin" "$HOME/.local/share"
  mkdir "$release"
  install -Dm700 dist/aictl "$release/dist/aictl"
  cp -R config skills "$release/"
  ln -sT "$release" "$base/current"
  ln -sT "$base/current" "$HOME/.local/share/aictl"
  ln -sT "$base/current/dist/aictl" "$HOME/.local/bin/aictl"
)
```

升级时为新构建选择独立版本目录。先用旧版预览 `aictl agent uninstall --dry-run`，确认范围后卸载托管规则，再切换 `current`，用新版 `aictl agent install` 恢复原客户端范围，运行 `aictl agent status` 核验。共享链接校验真实路径，只切换二进制会产生冲突。回退时按相同步骤切回旧目录。调试其他资源时可临时设置 `AICTL_ROOT` 为资源根目录的绝对路径。

[命令解析](blood/cli.blood) 一次读取领域、操作和目标，`--` 后原样透传。普通前台任务通过 [execvp](blood/linux.c) 交给 gpuq。H3 在提交脚本退出后继续[监控租约](blood/lease.blood)。[服务探测](blood/report.blood)、[Agent 配置计划](blood/agents.blood)和[模型盘点](blood/discovery.blood)同时供汇总和各领域查询使用。
