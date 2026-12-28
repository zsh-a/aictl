# 本地模型与 Hub 缓存

在仓库目录用 `dist/aictl`，或使用已安装的 `aictl`。先查实际路径和引用，不要把离线服务、未登记项或失效清单当作垃圾。

```sh
dist/aictl model list
dist/aictl model info audio/Qwen3-TTS-12Hz-1.7B-Base --json
dist/aictl model why audio/MOSS-Audio-Tokenizer
dist/aictl model disk --json
dist/aictl model doctor --json
dist/aictl model cleanup
```

查询读取本地元数据，不下载文件或加载模型。`info` 和 `why` 共享同一份记录，包含路径、来源、快照、分片、依赖、共享路径和保护原因。以 list 返回的完整 ID 操作。doctor 返回缺失、不完整、未登记三组 ID；前两种或扫描警告使退出码为 1。未登记和不完整可以重叠。盘点发现的文件不等于已通过校验。

## 哪些数据是声明，哪些是现场发现

- 根目录默认 `~/models`，可用规范绝对路径 `AICTL_MODELS_ROOT` 指定隔离目录。只扫描其中的 `audio`、`comfyui`、`gguf`、`huggingface`。不会遍历链接指向的外部目录。
- 唯一声明文件是 `${XDG_CONFIG_HOME:-$HOME/.config}/aictl/models.json`。配置不存在时只做现场发现。重复 ID、重复路径和嵌套路径会报错。缺失文件保留声明的 ID。
- 自动发现普通权重、下载残片及 Hub 仓库，不反写配置。目录记录覆盖目录内文件。`-00001-of-00002.gguf` 等以第一片命名，跨目录不合并；即使第一片缺失，也会列出应有的分片路径。Hub 在仓库级别报告快照和分片，只有 refs 没有快照的目录标为不完整。
- 依赖证据包括清单、ComfyUI 的 `~/workspace/ComfyUI/models` 链接、模型树中的链接、XDG 下的 `yige-youshu/audio-cpp/server.json`、用户级服务文件及 Seppia / Qwen 的 ExecStart 指向的用户目录内小型启动脚本中的路径或仓库名。只读文本，不执行脚本。动态变量、任意外部程序和打开的文件句柄不可能靠这些线索穷尽。未明确审计的引用保持未知。

## 声明与拉取

下面是格式示例，仓库名和摘要为示意值。使用前用可信来源的完整小写提交号和文件摘要替换。独立文件的 `filename` 为远端相对路径，`path` 为本地模型根下的目标；Hub 的 `path` 必须与 `repo_id` 的缓存目录一致。

```json
{
  "schema_version": 1,
  "models": [
    {
      "id": "demo/weights",
      "path": "gguf/demo/weights.gguf",
      "repo_id": "example/demo",
      "revision": "0123456789abcdef0123456789abcdef01234567",
      "filename": "quant/weights.gguf",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "required_by": ["seppia.service"],
      "keep": true
    },
    {
      "id": "demo/cache",
      "path": "huggingface/hub/models--example--encoder",
      "repo_id": "example/encoder",
      "revision": "0123456789abcdef0123456789abcdef01234567",
      "keep": true
    }
  ]
}
```

```sh
dist/aictl model pull demo/weights --dry-run --json
dist/aictl model pull demo/weights
dist/aictl model verify demo/weights
dist/aictl model verify demo/cache --dry-run
```

- 下载使用 PATH 中的 `hf 2.8.0`，只接受 huggingface.co 的 `组织/仓库` 与 40 位提交号，不接受浮动分支。认证由 hf 管理。预览不调用下载器，也不请求远端。没有固定来源的旧文件不能据名称猜测下载。
- 独立文件在目标目录内暂存，以 `sha256sum` 查验摘要，可选 `size_bytes` 也必须相符。成功后以独占硬链接发布，已有目标不会被覆盖。独立文件 verify 使用本地摘要；无可信摘要、目录或分片组不能报校验成功。
- Hub 以 `hf download --cache-dir` 拉取完整固定版本，`hf cache verify --fail-on-missing-files` 需要访问远端。已有目标不会自动合并或修复。Hub 模型没有固定 revision 时，先检查快照、核实来源再声明。不要将 Hub blobs 当作独立文件删除。
- 修改和校验使用模型根目录上的互斥锁。失败后先查看 `model doctor` 和 `info`；远端下载可能留下不完整缓存。不要与其他下载器并行维护同一目录。

## 空间和删除边界

`logical_bytes` 是普通文件路径长度之和；`allocated_bytes` 以设备号和 inode 去重，累计文件系统分配的 512 字节块，不含目录与符号链接自身。总盘点中的 `exclusive_bytes` 是单链接块，`shared_bytes` 是多链接块。单模型的独占量仅计入全部硬链接均属于该模型的 inode。Hub 全局池通过链接引用的块另列为 `pool_bytes`，不能把各模型数字直接相加。实际释放还可能受打开的文件、压缩、快照或写时复制影响。

`reclaimable_bytes` 是通过本地策略的估算，不是删除授权。只有声明中显式设置 `keep: false` 且 `required_by: []`（已人工核实无其他依赖），现场也未发现引用，才可能进入候选。自动发现、缺片、共享硬链接、外部引用、Hub 共享池和引用扫描不完整均受保护。普通文件删除前再次核验 SHA-256；不递归删除本地目录。Hub 仅允许唯一固定快照，拒绝同一提交号出现于其他仓库，移除交由 `hf cache rm` 处理。

```sh
dist/aictl model remove ID                # 只看单项计划
dist/aictl model cleanup --json           # 只看全部合格候选
dist/aictl model remove ID --yes          # 已核实且明确确认后，才执行
```

`cleanup --yes` 对当次盘点的全部候选生效。优先逐项 remove；批量执行不是跨文件事务。每项执行前重新检查，失败即停止，已完成项不会自动回滚。`--dry-run` 优先于 `--yes`。
