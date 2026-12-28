## GPU
本机直接占用 GPU 的命令必须用 `aictl gpu run --` 调度；调用 Audio.cpp、Seppia / Qwen、ComfyUI 等托管服务时直接请求原入口，勿重复申请 GPU。详见 `aictl` Skill。
