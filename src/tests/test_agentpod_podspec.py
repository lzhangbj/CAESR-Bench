import copy
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import podspec


def build(**kw):
    args = dict(name='wb-ap-test-x', order_id='test')
    args.update(kw)
    return podspec.build_agent_pod(**args)


class BuildTests(unittest.TestCase):
    def test_default_is_clean(self):
        self.assertEqual(podspec.check_agent_pod(build()), [])

    def test_structure(self):
        pod = build(egress=[('192.0.2.5', 3128)], workspace_size='3Gi', cpu='2', memory='4Gi',
                    extra_volumes=[{'name': 'mat', 'emptyDir': {'sizeLimit': '1Gi'}}],
                    extra_mounts=[('mat', 'public', '/public'), ('mat', 'bin', '/opt/caesrbench/bin')])
        self.assertEqual(podspec.check_agent_pod(pod), [])
        s = pod['spec']
        self.assertEqual(pod['metadata']['labels'][podspec.LABEL_KEY], 'test')
        self.assertEqual(pod['metadata']['labels']['kueue.x-k8s.io/queue-name'], 'training')
        self.assertTrue(s['priorityClassName'])        # the queue's priority class (site configuration)
        self.assertEqual(s['preemptionPolicy'], 'Never')
        self.assertFalse(s['automountServiceAccountToken'])
        self.assertFalse(s['enableServiceLinks'])
        main, = s['containers']
        self.assertEqual(main['securityContext']['runAsUser'], 1000)
        self.assertEqual(main['securityContext']['runAsGroup'], 1000)
        self.assertEqual(main['securityContext']['capabilities'], {'drop': ['ALL']})
        self.assertEqual(main['resources']['limits']['cpu'], '2')
        mounts = {m['mountPath']: m for m in main['volumeMounts']}
        # /work and /logs are sibling subPaths of the workspace volume; /tmp is /work/tmp.
        self.assertEqual(mounts['/tmp'], {'name': 'work', 'mountPath': '/tmp', 'subPath': 'work/tmp'})
        self.assertEqual(mounts['/work'], {'name': 'work', 'mountPath': '/work', 'subPath': 'work'})
        self.assertEqual(mounts['/logs'], {'name': 'work', 'mountPath': '/logs', 'subPath': 'logs'})
        self.assertTrue(mounts['/public']['readOnly'])
        self.assertEqual(mounts['/public']['subPath'], 'public')
        work = s['volumes'][0]['ephemeral']['volumeClaimTemplate']['spec']
        self.assertEqual(work['resources']['requests']['storage'], '3Gi')
        self.assertEqual(work['storageClassName'], 'csi-driver-lvm-striped')
        init, prep = s['initContainers']           # default firewall method: preloaded
        self.assertEqual(init['securityContext']['capabilities'], {'drop': ['ALL'], 'add': ['NET_ADMIN']})
        self.assertEqual(init['image'], podspec.FW_IMAGE)
        self.assertEqual(init['imagePullPolicy'], 'IfNotPresent')
        self.assertNotIn('volumeMounts', init)
        self.assertEqual(init['env'], [{'name': 'WB_EGRESS', 'value': '192.0.2.5,3128'}])
        self.assertIn('REJECT', init['command'][-1])
        self.assertNotIn('apt-get', init['command'][-1])
        self.assertEqual(prep['securityContext']['capabilities'], {'drop': ['ALL'], 'add': ['CHOWN']})
        self.assertEqual(prep['image'], podspec.DEFAULT_IMAGE)
        self.assertEqual(prep['volumeMounts'], [{'name': 'work', 'mountPath': '/work', 'subPath': 'work'},
                                                {'name': 'work', 'mountPath': '/logs', 'subPath': 'logs'}])

    def test_apt_mode_is_the_previous_layout(self):
        for pod in (build(egress=[('192.0.2.5', 3128)], fw_mode='apt'),):
            self.assertEqual(podspec.check_agent_pod(pod), [])
            init, = pod['spec']['initContainers']
            self.assertEqual(init['securityContext']['capabilities'], {'add': ['NET_ADMIN']})
            self.assertEqual(init['image'], podspec.DEFAULT_IMAGE)
            self.assertEqual(init['command'], ['/bin/sh', '-c', podspec.FIREWALL_SCRIPT])
            self.assertIn('apt-get', podspec.FIREWALL_SCRIPT)
            self.assertEqual(init['env'], [{'name': 'WB_EGRESS', 'value': '192.0.2.5,3128'}])
            self.assertEqual(init['volumeMounts'], [{'name': 'work', 'mountPath': '/work', 'subPath': 'work'},
                                                    {'name': 'work', 'mountPath': '/logs', 'subPath': 'logs'}])

    def test_mode_setting(self):
        with mock.patch.dict(os.environ, {podspec.FW_MODE_ENV: 'apt'}):
            self.assertEqual([c['name'] for c in build()['spec']['initContainers']], ['egress-fw'])
            self.assertEqual(podspec.resolve_fw_mode('preloaded'), 'preloaded')   # explicit wins
        with mock.patch.dict(os.environ, {podspec.FW_MODE_ENV: 'nope'}):
            with self.assertRaises(ValueError):
                build()
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(podspec.resolve_fw_mode(), podspec.DEFAULT_FW_MODE)
            self.assertEqual([c['name'] for c in build()['spec']['initContainers']], ['egress-fw', 'prep'])

    def test_rules_script_is_the_rule_part_of_the_apt_script(self):
        self.assertTrue(podspec.FIREWALL_SCRIPT.endswith(podspec.FIREWALL_RULES_SCRIPT[len('set -eu\n'):]))
        for word in ('apt-get', 'mkdir', 'chown'):
            self.assertNotIn(word, podspec.FIREWALL_RULES_SCRIPT)

    def test_egress_validation(self):
        self.assertEqual(build()['spec']['initContainers'][0]['env'][0]['value'], '')
        with self.assertRaises(ValueError):
            build(egress=[('api.example.com', 443)])
        with self.assertRaises(ValueError):
            build(egress=[('192.0.2.1', 70000)])
        v6 = build(egress=[('fd00::1', 443), ('192.0.2.123', 443)])
        self.assertEqual(v6['spec']['initContainers'][0]['env'][0]['value'], 'fd00::1,443 192.0.2.123,443')

    def test_name_prefix_required(self):
        with self.assertRaises(ValueError):
            build(name='agent-x')


class CheckTests(unittest.TestCase):
    def assertViolation(self, mutate, needle):
        pod = build()
        mutate(pod)
        errs = podspec.check_agent_pod(pod)
        self.assertTrue(any(needle in e for e in errs), (needle, errs))

    def test_violations(self):
        s = lambda p: p['spec']
        main = lambda p: p['spec']['containers'][0]
        init = lambda p: p['spec']['initContainers'][0]
        cases = [
            (lambda p: s(p).__setitem__('automountServiceAccountToken', True), 'automountServiceAccountToken'),
            (lambda p: s(p).pop('automountServiceAccountToken'), 'automountServiceAccountToken'),
            (lambda p: s(p).__setitem__('enableServiceLinks', True), 'enableServiceLinks'),
            (lambda p: s(p).__setitem__('hostNetwork', True), 'hostNetwork'),
            (lambda p: s(p).__setitem__('hostPID', True), 'hostPID'),
            (lambda p: s(p)['volumes'].append({'name': 'h', 'hostPath': {'path': '/srv/shared'}}), 'hostPath'),
            (lambda p: s(p)['volumes'].append({'name': 'c', 'persistentVolumeClaim': {'claimName': 'x'}}),
             'persistentVolumeClaim'),
            (lambda p: s(p)['volumes'].append({'name': 's', 'secret': {'secretName': 'x'}}), 'secret'),
            (lambda p: main(p)['securityContext'].__setitem__('privileged', True), 'privileged'),
            (lambda p: main(p)['securityContext'].__setitem__('runAsUser', 0), 'uid/gid 1000'),
            (lambda p: main(p)['securityContext'].__setitem__('allowPrivilegeEscalation', True),
             'allowPrivilegeEscalation'),
            (lambda p: main(p)['securityContext']['capabilities'].__setitem__('add', ['NET_RAW']),
             'added capabilities'),
            (lambda p: main(p)['securityContext']['capabilities'].__setitem__('drop', []), 'drop ALL'),
            (lambda p: main(p)['volumeMounts'].append({'name': 'nope', 'mountPath': '/x'}), 'unknown volume'),
            (lambda p: main(p).__setitem__('envFrom', [{'secretRef': {'name': 'x'}}]), 'envFrom'),
            (lambda p: main(p)['env'].append({'name': 'K', 'valueFrom': {'secretKeyRef': {}}}), 'valueFrom'),
            (lambda p: main(p)['env'].append({'name': 'OPENAI_API_KEY', 'value': 'x'}), 'secret'),
            (lambda p: main(p).__setitem__('ports', [{'containerPort': 1, 'hostPort': 1}]), 'hostPort'),
            (lambda p: main(p)['resources'].__setitem__('limits', {}), 'limits'),
            (lambda p: s(p)['containers'].append(copy.deepcopy(main(p))), 'exactly one container'),
            (lambda p: init(p)['securityContext']['capabilities'].__setitem__('add', ['SYS_ADMIN']),
             'SYS_ADMIN'),
            (lambda p: init(p)['securityContext'].__setitem__('privileged', True), 'privileged'),
            (lambda p: init(p).__setitem__('restartPolicy', 'Always'), 'sidecar'),
            (lambda p: s(p).__setitem__('initContainers', []), 'egress-fw'),
            (lambda p: p['metadata']['labels'].__setitem__('kueue.x-k8s.io/queue-name', 'other'), 'scheduling'),
            (lambda p: s(p).__setitem__('preemptionPolicy', 'PreemptLowerPriority'), 'scheduling'),
            (lambda p: p['metadata']['labels'].pop(podspec.LABEL_KEY), 'label'),
            (lambda p: s(p).__setitem__('ephemeralContainers', [{}]), 'ephemeralContainers'),
            # layout rules
            (lambda p: s(p)['initContainers'][1]['securityContext']['capabilities']['add'].append('NET_ADMIN'),
             'NET_ADMIN only in egress-fw'),
            (lambda p: s(p)['initContainers'][1]['securityContext']['capabilities']['add'].append('FOWNER'),
             'FOWNER'),
            (lambda p: s(p)['initContainers'][1]['securityContext']['capabilities'].pop('drop'), 'prep: must drop'),
            (lambda p: s(p)['initContainers'][1].__setitem__('command', ['/bin/sh', '-c', 'true']), 'prep: unexpected'),
            (lambda p: s(p)['initContainers'].pop(1), 'egress-fw: unexpected command'),
            (lambda p: s(p)['initContainers'].reverse(), 'init containers must be'),
            (lambda p: init(p).__setitem__('image', podspec.DEFAULT_IMAGE), 'unexpected command or image'),
            (lambda p: init(p).__setitem__('command', ['/bin/sh', '-c', 'true']), 'unexpected command or image'),
            (lambda p: init(p)['securityContext']['capabilities'].pop('drop'), 'egress-fw: must drop ALL'),
            (lambda p: init(p).__setitem__('volumeMounts', [{'name': 'work', 'mountPath': '/work'}]),
             'no volumes in preloaded mode'),
            (lambda p: s(p)['initContainers'].append(
                copy.deepcopy(s(p)['initContainers'][1]) | {'name': 'extra'}), 'init containers must be'),
            (lambda p: main(p)['securityContext']['capabilities'].__setitem__('add', ['NET_ADMIN']),
             'added capabilities'),
        ]
        for mutate, needle in cases:
            with self.subTest(needle=needle):
                self.assertViolation(mutate, needle)

    def test_work_must_not_expose_the_logs(self):
        """refuse a Pod whose /work (or a mount at/under/above it) shows /logs."""
        def vm(p):
            return p['spec']['containers'][0]['volumeMounts']

        def at(p, path):
            return next(m for m in vm(p) if m['mountPath'] == path)
        cases = [
            (lambda p: at(p, '/work').pop('subPath'), 'exposes the logs'),           # the old layout
            (lambda p: at(p, '/work').__setitem__('subPath', ''), 'exposes the logs'),
            (lambda p: at(p, '/logs').__setitem__('subPath', 'work/logs'), 'exposes the logs'),
            (lambda p: at(p, '/logs').__setitem__('subPath', 'work/x/agent'), 'exposes the logs'),
            (lambda p: vm(p).append({'name': 'work', 'mountPath': '/work/l', 'subPath': 'logs'}),
             'exposes the logs'),
            (lambda p: vm(p).append({'name': 'work', 'mountPath': '/work/r'}), 'exposes the logs'),
            (lambda p: vm(p).append({'name': 'work', 'mountPath': '/', 'subPath': ''}), 'exposes the logs'),
            (lambda p: at(p, '/logs').__setitem__('subPath', ''), '/logs must be a subPath'),
            (lambda p: vm(p).remove(at(p, '/logs')), '/work and /logs must both'),
            (lambda p: at(p, '/logs').__setitem__('name', 'mem0'), '/work and /logs must both'),
            (lambda p: vm(p).remove(at(p, '/work')), '/work and /logs must both'),
            (lambda p: at(p, '/tmp').__setitem__('subPath', 'work/../logs'), 'bad subPath'),
        ]
        for mutate, needle in cases:
            with self.subTest(needle=needle):
                pod = build(memory_mounts={'/dev/shm': 64})
                mutate(pod)
                errs = podspec.check_agent_pod(pod)
                self.assertTrue(any(needle in e for e in errs), (needle, errs))
        # Unrelated workspace subPaths inside /work stay allowed (e.g. a second view of tmp).
        pod = build()
        vm(pod).append({'name': 'work', 'mountPath': '/work/scratch', 'subPath': 'work/tmp'})
        self.assertEqual(podspec.check_agent_pod(pod), [])

    def test_extra_mount_must_be_read_only(self):
        pod = build(extra_volumes=[{'name': 'mat', 'emptyDir': {}}], extra_mounts=[('mat', 'p', '/public')])
        pod['spec']['containers'][0]['volumeMounts'][-1]['readOnly'] = False
        self.assertTrue(any('read-only' in e for e in podspec.check_agent_pod(pod)))


class FirewallScriptTests(unittest.TestCase):
    """Run the init script with stub iptables/chown and /work redirected to a temp dir."""

    def run_script(self, egress):
        with tempfile.TemporaryDirectory(dir=os.environ.get('WB_TEST_TMP')) as d:
            d = Path(d)
            bin_dir = d / 'bin'
            bin_dir.mkdir()
            log = d / 'rules.log'
            for tool in ('iptables', 'ip6tables', 'chown'):
                p = bin_dir / tool
                p.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{log}"\n')
                p.chmod(p.stat().st_mode | stat.S_IEXEC)
            work, logs = d / 'work', d / 'logs'
            work.mkdir()
            logs.mkdir()
            script = (podspec.FIREWALL_SCRIPT.replace('/work', '@W@').replace('/logs', '@L@')
                      .replace('@W@', str(work)).replace('@L@', str(logs)))
            pod = build(egress=egress)
            env = {'PATH': f'{bin_dir}:/usr/bin:/bin',
                   'WB_EGRESS': pod['spec']['initContainers'][0]['env'][0]['value']}
            r = subprocess.run(['sh', '-c', script], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('FIREWALL_DONE', r.stdout)
            self.assertTrue((work / '.caesrbench' / 'exec').is_dir())
            self.assertTrue((logs / 'agent').is_dir())
            self.assertFalse((work / 'logs').exists())
            self.assertEqual(stat.S_IMODE((work / 'tmp').stat().st_mode) & 0o1777, 0o1777)
            return [l for l in log.read_text().splitlines() if not l.startswith('chown')
                    and '--version' not in l and ' -S' not in l]

    def test_rules_with_targets(self):
        rules = self.run_script([('192.0.2.5', 3128), ('fd00::2', 443)])
        v4 = [r for r in rules if r.startswith('iptables ')]
        v6 = [r for r in rules if r.startswith('ip6tables ')]
        self.assertEqual(v4, [
            'iptables -P OUTPUT DROP', 'iptables -F OUTPUT', 'iptables -A OUTPUT -o lo -j ACCEPT',
            'iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT',
            'iptables -A OUTPUT -p tcp -d 192.0.2.5 --dport 3128 -j ACCEPT',
            'iptables -A OUTPUT -p tcp -j REJECT --reject-with tcp-reset',
            'iptables -A OUTPUT -j REJECT --reject-with icmp-admin-prohibited'])
        self.assertIn('ip6tables -A OUTPUT -p tcp -d fd00::2 --dport 443 -j ACCEPT', v6)
        self.assertEqual(v6[-1], 'ip6tables -A OUTPUT -j REJECT --reject-with icmp6-adm-prohibited')

    def test_preloaded_scripts_give_the_same_rules_and_dirs(self):
        egress = [('192.0.2.5', 3128), ('fd00::2', 443)]
        legacy = self.run_script(egress)
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            d = Path(d)
            (d / 'bin').mkdir()
            log = d / 'rules.log'
            for tool in ('iptables', 'ip6tables', 'chown'):
                p = d / 'bin' / tool
                p.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{log}"\n')
                p.chmod(0o755)
            work, m, logs = d / 'work', d / 'm', d / 'logs'
            work.mkdir()
            m.mkdir()
            logs.mkdir()
            pod = build(egress=egress, materials={'size': '1Gi', 'mounts': [('public', '/public')]})
            fw, prep, _loader = pod['spec']['initContainers']
            env = {e['name']: e['value'] for e in prep['env']}
            prep_script = (prep['command'][-1].replace('/work', '@W@').replace('/logs', '@L@')
                           .replace('/m', '@M@').replace('@W@', str(work)).replace('@L@', str(logs))
                           .replace('@M@', str(m)))
            r = subprocess.run(['sh', '-c', prep_script], env={'PATH': f'{d}/bin:/usr/bin:/bin', **env},
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('PREP_DONE', r.stdout)
            self.assertTrue((work / '.caesrbench' / 'exec').is_dir() and (m / 'public').is_dir())
            self.assertTrue((logs / 'agent').is_dir())
            self.assertFalse((work / 'logs').exists())
            self.assertIn(f'chown 1000:1000 {work} {work}/home', log.read_text())
            self.assertIn(f'{logs} {logs}/agent', log.read_text())
            self.assertEqual(stat.S_IMODE((work / 'tmp').stat().st_mode) & 0o1777, 0o1777)
            chowns = [l for l in log.read_text().splitlines() if l.startswith('chown')]
            self.assertIn(f'chown 1000:1000 {m}/public', chowns)
            log.write_text('')
            r = subprocess.run(['/bin/sh', '-c', fw['command'][-1]],
                               env={'PATH': f'{d}/bin', 'WB_EGRESS': fw['env'][0]['value']},
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('FIREWALL_DONE', r.stdout)
            rules = [l for l in log.read_text().splitlines() if '--version' not in l and ' -S' not in l]
            self.assertEqual(rules, legacy)
            self.assertFalse(any(l.startswith('chown') for l in rules))

    def test_rules_script_fails_closed(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            d = Path(d)
            (d / 'iptables').write_text('#!/bin/sh\nexit 0\n')
            (d / 'ip6tables').write_text('#!/bin/sh\nexit 1\n')   # e.g. no IPv6 table
            for f in ('iptables', 'ip6tables'):
                (d / f).chmod(0o755)
            r = subprocess.run(['/bin/sh', '-c', podspec.FIREWALL_RULES_SCRIPT], env={'PATH': str(d), 'WB_EGRESS': ''},
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn('FIREWALL_DONE', r.stdout)

    def test_no_egress_means_no_accept_beyond_lo_and_established(self):
        rules = self.run_script([])
        accepts = [r for r in rules if 'ACCEPT' in r]
        self.assertEqual(len(accepts), 4)
        self.assertTrue(all('-o lo' in r or 'ESTABLISHED' in r for r in accepts))


if __name__ == '__main__':
    unittest.main()
