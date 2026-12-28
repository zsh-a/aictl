"""Run the compiled CLI against isolated loopback services, never a real GPU."""
import json
import select
import signal
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'dist/aictl'
GRAPH = '{"1":{"class_type":"Test"}}'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        s = self.server
        if self.path == '/status' and s.mode == 'extended':
            self.reply(dict(schema=1, extra='kept', holds=[], leases=[], cards=[], queue=[
                dict(name='demo', wait_s=2, why='busy', future_key=17, **{'class': 'batch'})]))
        elif self.path == '/status':
            owner = s.owner.read_text() if s.owner.exists() else ''
            granted = bool(owner) and s.mode != 'waiting'
            if granted and s.mismatches:
                s.mismatches -= 1
                granted = False
            self.reply(dict(schema=1, cards=[dict(name='test', vram=None if s.mode == 'bad-vram' else dict(used_mib=1, total_mib=10))],
                            holds=[dict(owner=owner, lease=None if s.mode == 'waiting' else 'L')] if owner else [],
                            leases=[dict(name=owner, id='L')] if granted else [], queue=[]))
        elif self.path == '/v1/models':
            # The two requests must overlap; no timing threshold on a successful run.
            s.started = True
            s.probes.wait(timeout=2)
            self.reply({'data': [{'id': 'one', 'loaded': False}, {'id': 'two'}]})
        elif self.path == '/queue':
            self.reply(dict(queue_running=[], queue_pending=[]))
        elif self.path.startswith('/history/'):
            key = self.path.split('/')[-1]
            if s.barrier:
                s.barrier.wait(timeout=3)
            self.reply({key: dict(status=dict(completed=True, status_str='success'), outputs={'test': 1})}
                       if s.mode == 'success' else {})
        else:
            self.reply({}, 404)

    def do_POST(self):
        s = self.server
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        s.calls.append(self.path)
        if self.path == '/prompt':
            if s.mode == 'reject':
                return self.reply({'error': {'message': 'bad graph'}}, 400)
            s.submitted = data
            self.reply({'prompt_id': 'wrong' if s.mode == 'lost' else data['prompt_id']})
        elif self.path == '/free':
            self.reply({})
        else:
            self.reply({}, 404)


class TestCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        shim = root / 'gpuq'
        shim.write_text('''#!/bin/sh
case "$1" in
  hold) printf %s "$4" > "$HOME/owner";;
  release) test "$3" = "$(cat "$HOME/owner")" && rm "$HOME/owner";;
  run) printf '%s\\n' "$@"; exit 42;;
  *) exit 2;;
esac
''')
        shim.chmod(0o700)
        s = self.s = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        s.barrier = None
        s.mismatches = 0
        s.owner, s.mode, s.calls = root / 'owner', 'success', []
        threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        port = str(s.server_port)
        self.env = dict(PATH=f'{root}:/usr/bin:/bin', HOME=str(root), GPUQ_API=f'127.0.0.1:{port}',
                        AICTL_COMFY_PORT=port, AICTL_CONFIG=str(ROOT / 'config/standalone.toml'))

    def cli(self, *args, code=0):
        p = subprocess.run([BIN, 'gpu', *args], input=GRAPH, text=True, capture_output=True,
                           env=self.env, timeout=8)
        self.assertEqual(p.returncode, code, (p.stdout, p.stderr))
        return json.loads(p.stdout) if '--json' in args else p.stdout

    def test_service_stop_rechecks_queue_and_uses_user_unit(self):
        root = self.s.owner.parent
        control = root / 'systemctl'
        control.write_text('#!/bin/sh\nprintf "%s " "$@" > "$HOME/called"\n')
        control.chmod(0o700)
        def stop(code):
            p = subprocess.run([ROOT / 'dist/aictl','service','stop','comfyui','--json'],
                               env=self.env, capture_output=True, text=True, timeout=5)
            self.assertEqual(p.returncode, code, p.stdout)
        self.s.owner.write_text('busy')
        stop(1)
        self.assertFalse((root / 'called').exists())
        self.s.owner.unlink()
        stop(0)
        self.assertEqual((root / 'called').read_text().strip(),'--user stop comfyui.service')

    def test_seppia_start_uses_only_the_configured_gate(self):
        cfg = self.s.owner.parent / 'gpuq.toml'
        cfg.write_text('[[service]]\nname="seppia"\n[service.gate]\nbackend="http://127.0.0.1:1"\n'
                       f'listen="127.0.0.1:{self.s.server_port}"\n')
        self.env['AICTL_CONFIG'] = str(cfg)
        self.s.probes = threading.Barrier(1)
        self.s.started = False
        args = [ROOT / 'dist/aictl','service','start','seppia','--json']
        dry = subprocess.run([*args,'--dry-run'],env=self.env,capture_output=True,text=True,timeout=4)
        self.assertEqual(dry.returncode,0,dry.stdout)
        self.assertFalse(self.s.started)
        actual = subprocess.run(args,env=self.env,capture_output=True,text=True,timeout=4)
        self.assertEqual(actual.returncode,0,actual.stdout)
        self.assertTrue(self.s.started)

    def test_foreground(self):
        self.assertEqual(self.cli('run', '--profile', 'qwen', '--', 'echo', 'a b', '', code=42),
                         'run\n--class\ninteractive\n--vram\nall\n--\necho\na b\n\n')

    def test_passthrough_options(self):
        result = self.cli('run', '--profile=audio', '--class=custom', '--', 'cmd',
                          '--timeout', '--help', '--', code=42)
        self.assertEqual(result.splitlines(), ['run', '--class', 'custom', '--vram',
                                                'all', '--', 'cmd', '--timeout', '--help', '--'])
        self.assertIn('不支持', self.cli('status', '--vram=4G', '--json', code=1)['error'])

    def test_snapshot_preserves_extra_fields(self):
        self.s.mode = 'extended'
        status = self.cli('status', '--json')
        self.assertEqual(status['extra'], 'kept')
        self.assertEqual(status['queue'][0]['future_key'], 17)
        self.assertEqual(self.cli('--json', 'queue'), status['queue'])
        self.assertIn('batch · demo · 2s  busy', self.cli('queue'))

    def test_concurrent_model_probes(self):
        self.s.probes = threading.Barrier(2)
        cfg = self.s.owner.parent / 'gpuq.toml'
        names = ('audio-cpp', 'seppia')
        cfg.write_text(''.join(f'[[service]]\nname = "{name}"\n[service.gate]\n'
                               f'backend = "http://127.0.0.1:{self.s.server_port}"\n'
                               for name in names))
        self.env['AICTL_CONFIG'] = str(cfg)
        proc = subprocess.run([BIN, 'service', 'models', '--json'], env=self.env, text=True,
                              capture_output=True, timeout=8, check=True)
        self.assertEqual(json.loads(proc.stdout), [
            dict(service=name, **model) for name in names
            for model in [{'id': 'one', 'loaded': False}, {'id': 'two'}]])

    def test_invalid_baseline_never_submits(self):
        cfg = self.s.owner.parent / 'bad.toml'
        self.env['AICTL_CONFIG'] = str(cfg)
        for invalid in ['0', '-1', '"512"', 'true', '1.5']:
            cfg.write_text(f'[gpu]\nwhole_card_baseline_mib = {invalid}\n')
            self.assertIn('正整数', self.cli('submit', '-', '--json', code=1)['error'])
        self.assertFalse(self.s.owner.exists())
        self.assertEqual(self.s.calls, [])

    def test_submit(self):
        job = self.cli('submit', '-', '--json')
        self.assertEqual(self.s.submitted, {'prompt': json.loads(GRAPH), 'prompt_id': job['id']})
        self.assertEqual(job['outputs'], {'test': 1})
        self.assertEqual(self.s.calls, ['/prompt', '/free'])
        self.assertFalse(self.s.owner.exists())

    def test_handoff_rechecks_before_submitting_once(self):
        self.s.mismatches = 1
        self.cli('submit', '-', '--json')
        self.assertEqual(self.s.calls, ['/prompt', '/free'])
        self.assertFalse(self.s.owner.exists())

    def test_persistent_mismatch_does_not_submit(self):
        self.s.mismatches = 2
        error = self.cli('submit', '-', '--json', code=1)['error']
        self.assertIn('租约状态不一致', error)
        self.assertEqual(self.s.calls, [])
        self.assertFalse(self.s.owner.exists())

    def test_reject(self):
        self.s.mode = 'reject'
        self.assertEqual(self.cli('submit', '-', '--json', code=1), {'error': 'bad graph'})
        self.assertFalse(self.s.owner.exists())

    def test_lost(self):
        self.s.mode = 'lost'
        self.assertIn('recover', self.cli('submit', '-', '--json', code=1)['error'])
        key = self.s.owner.read_text().split(':')[-1]
        self.assertFalse(self.cli('recover', key, '--json', code=1)[0]['released'])
        self.assertTrue(self.s.owner.exists())
        self.s.mode = 'success'
        self.assertTrue(self.cli('recover', key, '--json')[0]['released'])
        self.assertEqual(self.s.calls, ['/prompt', '/free'])
        self.assertFalse(self.s.owner.exists())

    def test_recovery_scope(self):
        key = str(uuid.uuid4())
        port = self.s.server_port
        for owner in (f'gpuctl:h3:{port + 1}:{key}', f'gpuctl:h3:{port}:{key}/other'):
            self.s.owner.write_text(owner)
            self.assertEqual(self.cli('recover', '--json'), [])
            self.assertEqual(self.s.owner.read_text(), owner)
        for invalid in ('0', '65536', '8188/path', 'localhost'):
            self.env['AICTL_COMFY_PORT'] = invalid
            self.assertIn('端口无效', self.cli('recover', '--json', code=1)['error'])

    def test_workflow_envelope(self):
        data = dict(prompt=json.loads(GRAPH), client_id='client')
        p = subprocess.run([BIN, 'gpu', 'submit', '-', '--json'], input=json.dumps(data), text=True,
                           capture_output=True, env=self.env, timeout=8)
        self.assertEqual(p.returncode, 0, (p.stdout, p.stderr))
        self.assertEqual(self.s.submitted, dict(data, prompt_id=json.loads(p.stdout)['id']))

    def test_racing_recovery(self):
        key = str(uuid.uuid4())
        self.s.owner.write_text(f'gpuctl:h3:{self.s.server_port}:{key}')
        self.s.barrier = threading.Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.cli('recover', key, '--json'), range(2)))
        self.assertTrue(all(r[0]['released'] for r in results))
        self.assertEqual(self.s.calls, ['/free'])

    def test_busy_or_unreadable_card(self):
        self.s.owner.write_text('other:owner')
        self.cli('free', '--json', code=1)
        self.assertEqual(self.cli('recover', '--json'), [])
        self.s.owner.unlink()
        self.s.mode = 'bad-vram'
        self.cli('free', '--json', code=1)
        self.assertEqual(self.s.calls, [])

    def test_cancel_wait(self):
        self.s.mode = 'waiting'
        with subprocess.Popen([BIN, 'gpu', 'submit', '-', '--json'], stdin=-1, stdout=-1,
                              stderr=-1, env=self.env, text=True) as p:
            p.stdin.write(GRAPH)
            p.stdin.close()
            self.assertIn('等待 GPU', p.stderr.readline())
            self.assertIn('排队中', p.stderr.readline())
            p.terminate()
            self.assertEqual(p.wait(4), 1)
            self.assertIn('已停止等待', p.stdout.read())
        self.assertFalse(self.s.owner.exists())
        self.assertEqual(self.s.calls, [])

    def test_interrupt_submitter_even_if_child_returns_zero(self):
        script = 'trap "exit 0" INT; echo ready; read input'
        with subprocess.Popen([BIN, 'gpu', 'run', '--profile', 'h3', '--', '/bin/sh', '-c', script],
                              env=self.env, stdin=-1, stdout=-1, stderr=-1, text=True) as p:
            self.assertTrue(select.select([p.stdout], [], [], 4)[0])
            self.assertEqual(p.stdout.readline().strip(), 'ready')
            p.send_signal(signal.SIGINT)
            self.assertEqual(p.wait(4), 1)
            self.assertIn('recover', p.stderr.read())
        self.assertTrue(self.s.owner.exists())
        self.assertEqual(self.s.calls, [])

    def test_submitter_timeout_forces_exit_without_release(self):
        self.cli('run', '--profile=h3', '--timeout=1', '--', '/bin/sh', '-c',
                 'trap "" TERM; exec sleep 10', code=137)
        self.assertTrue(self.s.owner.exists())
        self.assertEqual(self.s.calls, [])

    def test_child_failure_retains_hold(self):
        self.cli('run', '--profile', 'h3', '--', '/bin/sh', '-c', 'exit 17', code=17)
        self.assertTrue(self.s.owner.exists())
        self.assertEqual(self.s.calls, [])

    def test_bad_inputs(self):
        for data in ['null', '{"nodes":[]}', '{"prompt_id":"old","prompt":' + GRAPH + '}']:
            p = subprocess.run([BIN, 'gpu', 'submit', '-', '--json'], input=data, text=True,
                               capture_output=True, env=self.env, timeout=5)
            self.assertEqual(p.returncode, 1)
            self.assertIn('error', json.loads(p.stdout))
        self.assertFalse(self.s.owner.exists())
        self.assertEqual(self.s.calls, [])

    def test_h3(self):
        self.cli('run', '--profile', 'h3', '--', '/bin/sh', '-c',
                 'test -n "$AICTL_PROMPT_ID" && test -n "$AICTL_COMFY_URL"')
        self.assertFalse(self.s.owner.exists())


if __name__ == '__main__':
    unittest.main()
