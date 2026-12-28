"""No test process inherits a production model root, user bus, or token."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

DIST = Path(__file__).resolve().parents[1] / 'dist'
REV = 'ab' * 20
DATA = b'isolated fixture'
DIGEST = hashlib.sha256(DATA).hexdigest()


class Unified(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / 'models'
        self.root.mkdir()
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        self.log = self.home / 'log'
        self.config = self.home / 'cfg'
        self.env = dict(HOME=str(self.home), XDG_CONFIG_HOME=str(self.config),
                        HF_HOME=str(self.home / 'hf-home'), HF_HUB_OFFLINE='1',
                        PATH=f'{self.bin}:/usr/bin:/bin', GPUQ_API='127.0.0.1:1',
                        AICTL_COMFY_PORT='1', DBUS_SESSION_BUS_ADDRESS='unix:path=/nonexistent')
        self.tool('systemctl', '''[ "$2" = is-active ] && echo active || echo "$@" >> "$HOME/log"''')

    def tool(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
        path.chmod(0o700)

    def file(self, name, data=DATA):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def manifest(self, *rows):
        p = self.config / 'aictl/models.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(dict(schema_version=1, models=rows)))
        return p

    def spec(self, **kw):
        return dict(dict(id='fixture', path='gguf/local.gguf', keep=False, required_by=[],
                         repo_id='owner/test', revision=REV, filename='weights/file.gguf',
                         sha256=DIGEST), **kw)

    def invoke(self, *args, code=0):
        p = subprocess.run([DIST / 'aictl', *args], cwd=self.home, env=self.env, timeout=12,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, code, (args, p.stdout, p.stderr))
        return p.stdout

    def call(self, *args, code=0):
        return json.loads(self.invoke(*args, '--json', code=code))

    def model(self, *args, code=0):
        return self.call('model', *args, code=code)

    def test_single_binary_and_routes(self):
        self.assertFalse((DIST / 'gpuctl').is_symlink())
        self.assertIn('aictl', self.invoke('--help'))
        for op in ('agents','queue','submit','free','services','models','run','recover'):
            self.assertIn('error', self.call(op,code=1))
        self.assertIn('error', self.call('gpu','status',code=1))
        self.assertIn('error', self.call('gpu','run','--profile','bad',code=1))
        self.assertIn('error', self.call('service','start','other',code=1))
        self.assertIn('services', self.call('doctor',code=1))
        self.assertIn('models', self.call('status',code=1))

    def test_service_plan(self):
        rows = self.call('service','list')
        self.assertEqual([r['name'] for r in rows], ['gpuq','audio-cpp','seppia','comfyui'])
        self.call('service','stop','gpuq','--dry-run')
        self.call('service','start','comfyui','--dry-run')
        self.assertFalse(self.log.exists())
        self.call('service','start','audio-cpp')
        self.assertEqual(self.log.read_text(), '--user start audio-cpp.service\n')
        self.call('service','stop','audio-cpp',code=1)

    def test_agent_paths(self):
        repo = self.home / 'repo'
        self.env['AICTL_ROOT'] = str(repo)
        for name in ['skills/aictl/SKILL.md', 'config/instruction.md']:
            p = repo / name
            p.parent.mkdir(parents=True)
            p.write_text('GPU rule\n')
        self.call('agent','install','--only','codex','--dry-run')
        self.assertFalse((self.home / '.codex').exists())
        self.call('agent','install','--only','codex')
        status = self.invoke('agent','status','--only','codex','--json')
        self.assertEqual(json.loads(status)[0]['state'], 'ready')
        self.call('agent','uninstall','--only','codex')
        self.assertFalse((self.home / '.codex/AGENTS.md').exists())

    def test_manifest_and_shards(self):
        p = self.file('gguf/demo-00001-of-00003.gguf')
        other = self.file('gguf/demo-00003-of-00003.gguf')
        link = self.root / 'audio/copy.gguf'
        link.parent.mkdir()
        os.link(p,link)
        self.manifest(dict(id='missing', path='audio/gone.bin', keep=True))
        self.file('registry.json', b'not a model declaration')
        disk = self.model('disk')
        self.assertEqual((disk['declared'],disk['missing'],disk['discovered']), (1,1,2))
        self.assertEqual(disk['inodes'],2)
        self.assertEqual(disk['logical_bytes'],3*len(DATA))
        self.assertEqual(disk['allocated_bytes'],(p.stat().st_blocks + other.stat().st_blocks)*512)
        row = self.model('info','gguf/'+p.name)
        self.assertEqual(row['exclusive_bytes'],other.stat().st_blocks*512)
        self.assertEqual(len(row['missing_shards']),1)
        self.assertEqual(self.model('doctor',code=1)['missing'],['missing'])
        self.assertEqual(self.model('cleanup','--yes')['operations'],[])

    def test_unknown_and_service_references(self):
        p = self.file('gguf/local.gguf')
        self.manifest(dict(id='fixture',path='gguf/local.gguf',keep=False,sha256=DIGEST))
        self.assertFalse(self.model('why','fixture')['references_known'])
        self.model('remove','fixture','--yes',code=1)
        self.manifest(self.spec())
        alias = self.home / 'workspace/ComfyUI/models/checkpoints/alias'
        alias.parent.mkdir(parents=True)
        alias.symlink_to(p)
        audio = self.config / 'yige-youshu/audio-cpp/server.json'
        audio.parent.mkdir(parents=True)
        audio.write_text(json.dumps(dict(models=[dict(id='test',path=str(p))])))
        unit = self.config / 'systemd/user/seppia.service'
        unit.parent.mkdir(parents=True)
        unit.write_text('ExecStart=%h/.local/bin/test-backend\n')
        script = self.home / '.local/bin/test-backend'
        script.parent.mkdir(parents=True)
        script.write_text('model="$HOME/models/gguf/local.gguf"')
        refs = str(self.model('why','fixture')['required_by'])
        for name in ('ComfyUI','audio-cpp','Seppia'):
            self.assertIn(name,refs)
        self.assertEqual(self.model('cleanup','--yes')['operations'],[])
        self.assertTrue(p.exists())

    def test_local_lifecycle(self):
        self.tool('hf', '''if [ "$1" = version ]; then echo '{"version":"2.8.0"}'; exit; fi
echo "$@" >> "$HOME/log"
while [ "$1" != --local-dir ]; do shift; done
mkdir -p "$2/weights"
printf "isolated fixture" > "$2/weights/file.gguf"''')
        self.manifest(self.spec())
        p = self.root / 'gguf/local.gguf'
        plan = self.model('pull','fixture','--dry-run')
        self.assertIn(REV,plan['operations'][0]['argv'])
        self.assertFalse(self.log.exists())
        self.assertFalse(p.parent.exists())
        self.model('pull','fixture')
        self.assertEqual(p.read_bytes(),DATA)
        self.assertIn('owner/test',self.log.read_text())
        self.model('pull','fixture',code=1)
        self.model('verify','fixture')
        self.assertTrue(self.model('remove','fixture')['dry_run'])
        self.assertTrue(self.model('cleanup')['dry_run'])
        self.assertTrue(self.model('cleanup','--dry-run','--yes')['dry_run'])
        self.assertEqual(self.model('disk')['reclaimable_bytes'],p.stat().st_blocks*512)
        p.write_bytes(b'changed')
        self.model('verify','fixture',code=1)
        self.model('remove','fixture','--yes',code=1)
        self.assertTrue(p.exists())
        p.write_bytes(DATA)
        self.model('cleanup','--yes')
        self.assertFalse(p.exists())

    def test_untrusted_targets(self):
        for kw in [dict(revision='main'),dict(filename='../x'),dict(repo_id='-x/y'),
                   dict(path='gguf/../../outside.gguf'),dict(path='/tmp/outside.gguf')]:
            self.manifest(self.spec(**kw))
            self.model('pull','fixture','--dry-run',code=1)
        self.manifest(self.spec())
        (self.root / 'gguf').symlink_to(self.home)
        self.model('pull','fixture',code=1)
        self.assertFalse((self.home / 'local.gguf').exists())

    def test_conflicting_manifest_paths_fail_closed(self):
        self.manifest(self.spec(),self.spec(id='duplicate'))
        self.model('list',code=1)
        self.manifest(self.spec(),self.spec(path='audio/other.gguf'))
        self.model('list',code=1)

    def test_hub_pool_and_exact_service_reference(self):
        repo = 'huggingface/hub/models--owner--assistant'
        pool = self.file('huggingface/hub/blobs/aa/hash')
        snap = self.root / repo / 'snapshots' / REV
        snap.mkdir(parents=True)
        (snap / 'weights.bin').symlink_to(pool)
        self.manifest(dict(id='hub', path=repo, repo_id='owner/assistant', revision=REV,
                           keep=False, required_by=[]))
        unit = self.config / 'systemd/user/seppia.service'
        unit.parent.mkdir(parents=True)
        unit.write_text('ExecStart=%h/.local/bin/test-backend\n')
        script = self.home / '.local/bin/test-backend'
        script.parent.mkdir(parents=True)
        script.write_text('repo="$HOME/models/' + repo + '-other"')
        row = self.model('info','hub')
        self.assertEqual(row['pool_bytes'],pool.stat().st_blocks*512)
        self.assertEqual(row['required_by'],[])
        self.assertEqual(row['reclaimable_bytes'],0)
        self.model('remove','hub','--yes',code=1)
        self.assertTrue(pool.exists())

    def test_corrupt_pull_is_not_published(self):
        self.tool('hf', """if [ "$1" = version ]; then echo '{"version":"2.8.0"}'; exit; fi
while [ "$1" != --local-dir ]; do shift; done
mkdir -p "$2/weights"
echo corrupt > "$2/weights/file.gguf" """)
        self.manifest(self.spec())
        self.model('pull','fixture',code=1)
        self.assertEqual(list((self.root / 'gguf').iterdir()),[])

    def test_hub_pull_and_verify_use_the_same_pin(self):
        self.tool('hf', """if [ "$1" = version ]; then echo '{"version":"2.8.0"}'; exit; fi
echo "$@" >> "$HOME/log"
if [ "$1" = download ]; then
  test "$2" = owner/test
  test "$3" = --revision
  test "$6" = --cache-dir
  mkdir -p "$7/models--owner--test/snapshots/$4"
  echo weights > "$7/models--owner--test/snapshots/$4/model.bin"
else
  test "$1 $2 $3 $4" = 'cache verify owner/test --revision'
  echo '{"checked":1}'
fi""")
        self.manifest(dict(id='hub',path='huggingface/hub/models--owner--test',
                           repo_id='owner/test', revision=REV))
        self.model('pull','hub')
        self.model('verify','hub')
        calls = self.log.read_text().splitlines()
        self.assertEqual(len(calls),2)
        for command in calls:
            self.assertIn('owner/test --revision '+REV,command)
            self.assertIn('--cache-dir '+str(self.root/'huggingface/hub'),command)
        self.assertIn('--fail-on-missing-files',calls[1])
        self.model('remove','hub','--yes',code=1)

    def test_reference_added_during_verification(self):
        p = self.file('gguf/local.gguf')
        self.manifest(self.spec())
        self.tool('sha256sum', """mkdir -p "$HOME/workspace/ComfyUI/models"
ln -s "$2" "$HOME/workspace/ComfyUI/models/active"
exec /usr/bin/sha256sum "$@" """)
        self.model('remove','fixture','--yes',code=1)
        self.assertEqual(p.read_bytes(), DATA)

    def test_hub_cache(self):
        if not shutil.which('hf',path=self.env['PATH']):
            self.skipTest('hf not installed')
        directory = 'huggingface/hub/models--owner--test'
        self.manifest(dict(id='hub',path=directory,repo_id='owner/test',revision=REV,
                           keep=False,required_by=[]))
        pull = self.model('pull','hub','--dry-run')['operations'][0]['argv']
        self.assertIn('--cache-dir', pull)
        self.assertNotIn('--local-dir',pull)
        blob = self.file(directory+'/blobs/abc')
        snapshot = self.root / directory / 'snapshots' / REV
        snapshot.mkdir(parents=True)
        (snapshot/'weights.bin').symlink_to('../../blobs/abc')
        verify = self.model('verify','hub','--dry-run')['operations'][0]['argv']
        self.assertEqual(verify[:4],['hf','cache','verify','owner/test'])
        self.assertEqual(verify[verify.index('--revision')+1],REV)
        other = self.root / directory / 'snapshots' / ('c'*40)
        other.mkdir()
        self.model('remove','hub','--yes',code=1)
        other.rmdir()
        preview = self.model('remove','hub','--dry-run')
        self.assertTrue(preview['dry_run'])
        self.assertNotIn('--yes',preview['operations'][0]['argv'])
        self.assertTrue(blob.exists())
        self.model('remove','hub','--yes')
        self.assertFalse(snapshot.exists())


if __name__ == '__main__':
    unittest.main()
