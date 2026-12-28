"""ComfyUI 0.46 worker adapter for gpuq 0.5; run from the ComfyUI directory."""
import json
import logging
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

sys.path.insert(0, str(Path.cwd()))
import comfy.options
comfy.options.enable_args_parsing()
import cuda_malloc  # must precede torch
import main
main.cuda_malloc = cuda_malloc  # main.py binds this only when run as __main__
from aiohttp import web
from main import execution

local = build_opener(ProxyHandler({}))
prefix = f"gpuctl:h3:{main.args.port}:"
config = Path.home() / ".config/gpuq/config.toml"


def status():
    with local.open("http://127.0.0.1:9390/status", timeout=2) as response:
        data = json.load(response)
    if data["schema"] != 1 or len(data["cards"]) != 1:
        raise ValueError("Expected gpuq schema 1 with one GPU")
    return data


def granted(data, owner):
    return any(hold["owner"] == owner and hold["lease"] and
               any(lease["id"] == hold["lease"] and lease["name"] == owner for lease in data["leases"])
               for hold in data["holds"])


def gpuq(*args):
    subprocess.run(["gpuq", *args], check=True, timeout=10, stdout=subprocess.DEVNULL)


class ScheduledQueue(execution.PromptQueue):
    native: str | None = None

    def put(self, item):
        # Keep native validation, IDs and acknowledgements. An aictl submission
        # requires an empty queue until it has verified /history and /free.
        try:
            data = status()
        except Exception:
            raise web.HTTPServiceUnavailable(text="gpuq offline")
        for hold in data["holds"]:
            owner = hold["owner"]
            if owner == f"comfyui:{main.args.port}:{item[1]}":
                raise web.HTTPConflict(text="This prompt already has a GPU reservation")
            if not owner.startswith(prefix) or not granted(data, owner):
                continue
            if owner != prefix + item[1]:
                raise web.HTTPConflict(text="aictl submission in progress; retry when it finishes")
            if self.get_tasks_remaining():
                raise web.HTTPBadRequest(content_type="application/json",
                    text=json.dumps({"error": {"message": "ComfyUI queue is busy"}}))
        super().put(item)

    def task_done(self, *args, **kwargs):
        super().task_done(*args, **kwargs)
        if self.native:
            self.set_flag("unload_models", True)
            self.set_flag("free_memory", True)

    def get(self, timeout=None):
        # main.prompt_worker consumes both cleanup flags before calling get again.
        if self.native:
            self.handoff()
        while True:
            # Keep waiting jobs in the real pending queue; deleting or moving
            # them to the front must still work while another tool owns the GPU.
            with self.not_empty:
                if not self.queue and not self.native:
                    self.not_empty.wait(timeout)
                    if not self.queue:
                        return None
                prompt_id = self.queue[0][1] if self.queue else None
            owner = f"comfyui:{main.args.port}:{prompt_id}"
            try:
                data = status()
                if self.native and self.native != owner:
                    self.release(data)
                    continue
                if granted(data, prefix + prompt_id) or (self.native and granted(data, self.native)):
                    with self.mutex:
                        if self.queue and self.queue[0][1] == prompt_id:
                            logging.info("gpuq: admitted %s", self.native or prefix + prompt_id)
                            return super().get(0)
                    continue
                self.native = owner
                if not any(h["owner"] == owner for h in data["holds"]):
                    gpuq("hold", "--until-release", "--name", owner, "--class", "batch", "--vram", "all")
                    logging.info("gpuq: requested %s", owner)
            except Exception as exc:
                logging.warning("gpuq unavailable; holding prompt: %s", exc)
                time.sleep(4)
            time.sleep(0.5)

    def release(self, data):
        if any(h["owner"] == self.native for h in data["holds"]):
            gpuq("release", "--owner", self.native)
        logging.info("gpuq: released %s", self.native)
        self.native = None

    def handoff(self):
        while True:
            try:
                baseline = tomllib.loads(config.read_text())["gpu"]["whole_card_baseline_mib"]
                data = status()
                if data["cards"][0]["vram"]["used_mib"] < baseline:
                    self.release(data)
                    return
            except Exception as exc:
                logging.warning("gpuq: cannot release %s: %s", self.native, exc)
                time.sleep(4)
            time.sleep(1)


execution.PromptQueue = ScheduledQueue
loop, server, start = main.start_comfyui()
if not isinstance(server.prompt_queue, ScheduledQueue):
    raise RuntimeError("Incompatible ComfyUI queue; not starting without GPU admission")
try:
    loop.run_until_complete(start())
finally:
    server.asset_manager.shutdown()
