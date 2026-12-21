"""Guest-side wrapper for the in-Pod Claude Code harness (kind claude-pod-v1).

Runs inside the gVisor task guest as one ordinary `exec` command. Standard
library only. The trusted host delivers, over exec stdin and never argv:
  /work/.agent-harness/key           route API key (0600; read then unlinked here)
  /work/.agent-harness/prompt-<n>    the user message for this round
The wrapper starts the CLI in print mode with stream-json in/out, native tools
and permission prompts off, injects the 20/40/50-minute time notices from the
host-supplied deadline, and stops when the CLI finishes its turns, when the
agent runs `caesrbench-submit`, or 5 s before the deadline. The host keeps the
deadline, submission and acceptance; this wrapper only reports what happened.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time

STATE = '/work/.agent-harness'
TRANSCRIPT_BYTES = 256 * 1024 ** 2
REMINDER_INTERVAL_SECONDS = 1200
FINALIZATION_SECONDS = 600
DISALLOWED_TOOLS = ('WebSearch', 'WebFetch')


def reminder_offsets(seconds):
    offsets = list(range(REMINDER_INTERVAL_SECONDS, int(-(-seconds // 1)), REMINDER_INTERVAL_SECONDS))
    if seconds > FINALIZATION_SECONDS:
        offsets.append(seconds - FINALIZATION_SECONDS)
    return sorted(set(offsets))


def reminder_message(remaining):
    if remaining <= 0:
        return 'The development deadline has expired. No development, repairs or new submissions are permitted; no additional time is granted.'
    message = f'Development time remaining: {remaining:.1f} seconds. Deadline unchanged.'
    if remaining <= FINALIZATION_SECONDS:
        message += ' Prioritize packaging, short validation and running caesrbench-submit; leave time for repairs.'
    return message


def cli_command(cli, model, session_id=None):
    argv = [cli, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
            '--model', model, '--dangerously-skip-permissions',
            '--disallowedTools', *DISALLOWED_TOOLS,
            '--setting-sources', '', '--settings', '{"disableAllHooks":true}',
            '--disable-slash-commands', '--no-chrome']
    if session_id:
        argv += ['--resume', session_id]
    return argv


def cli_environment(base, key, *, home, bin_dir):
    env = {k: v for k, v in base.items() if not k.startswith(('ANTHROPIC_', 'CLAUDE_'))}
    env.update(HOME=home, PATH=bin_dir + ':' + base.get('PATH', '/usr/bin:/bin'), ANTHROPIC_API_KEY=key, SHELL='/usr/bin/bash',
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', DISABLE_AUTOUPDATER='1', DISABLE_TELEMETRY='1',
               DISABLE_ERROR_REPORTING='1', DISABLE_BUG_COMMAND='1', BASH_MAX_TIMEOUT_MS='1800000',
               NODE_EXTRA_CA_CERTS='/etc/ssl/certs/ca-certificates.crt')
    return env


def _read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, value):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(value, f)
    os.replace(tmp, path)


class Run:
    def __init__(self, config, *, clock=time.time, popen=subprocess.Popen, state=STATE):
        self.config = config
        self.clock = clock
        self.popen = popen
        self.state = state
        self.round = int(config['round'])
        self.deadline = float(config['deadline_epoch'])
        self.total = float(config['total_seconds'])
        self.sent_messages = 0
        self.results = 0
        self.session_id = config.get('session_id')
        self.result_events = []
        self.transcript_bytes = 0
        self.lock = threading.Lock()
        self.cli_init = None

    def path(self, name):
        return os.path.join(self.state, name)

    def due_notices(self):
        sent = set(_read_json(self.path('notices.json'), []))
        remaining = max(0., self.deadline - self.clock())
        elapsed = self.total - remaining
        due = [o for o in reminder_offsets(self.total) if o <= elapsed and o not in sent]
        if not due:
            return None
        _write_json(self.path('notices.json'), sorted(sent | set(due)))
        return reminder_message(remaining)

    def send(self, process, text):
        event = {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': text}]}}
        process.stdin.write((json.dumps(event) + '\n').encode())
        process.stdin.flush()
        self.sent_messages += 1

    def reader(self, process, transcript):
        for line in process.stdout:
            with self.lock:
                self.transcript_bytes += len(line)
                if self.transcript_bytes <= TRANSCRIPT_BYTES:
                    transcript.write(line)
                    transcript.flush()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get('type') == 'system' and event.get('subtype') == 'init':
                self.session_id = event.get('session_id') or self.session_id
                self.cli_init = dict(model=event.get('model'), tools=event.get('tools'))
            elif event.get('type') == 'result':
                with self.lock:
                    self.results += 1
                    self.result_events.append({k: event.get(k) for k in (
                        'subtype', 'is_error', 'num_turns', 'total_cost_usd', 'usage', 'duration_ms',
                        'api_error_status', 'terminal_reason')})

    def stop(self, process):
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()

    def run(self):
        key_path = self.path('key')
        try:
            with open(key_path) as f:
                key = f.read().strip()
        finally:
            try:
                os.unlink(key_path)
            except FileNotFoundError:
                pass
        if not key:
            raise RuntimeError('route key was not delivered')
        with open(self.path('prompt-%d' % self.round)) as f:
            prompt = f.read()
        submit_marker = self.path('submit-request')
        if os.path.exists(submit_marker):
            os.unlink(submit_marker)
        _write_json(self.path('clock.json'), {'deadline_epoch': self.deadline, 'total_seconds': self.total})
        home = self.path('home')
        os.makedirs(home, exist_ok=True)
        env = cli_environment(os.environ, key, home=home, bin_dir=self.config['bin_dir'])
        del key
        argv = cli_command(self.config['cli'], self.config['model'], self.session_id)
        started = self.clock()
        status = 'cli_finished'
        with open(self.path('transcript-%d.jsonl' % self.round), 'ab') as transcript, \
                open(self.path('cli-stderr-%d.log' % self.round), 'ab') as stderr:
            process = self.popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                 cwd=self.config.get('cwd', '/work'), env=env, start_new_session=True)
            del env
            reader = threading.Thread(target=self.reader, args=(process, transcript), daemon=True)
            reader.start()
            self.send(process, prompt)
            stdin_open = True
            try:
                while process.poll() is None:
                    if os.path.exists(submit_marker):
                        status = 'submit_requested'
                        break
                    if self.deadline - self.clock() <= 5:
                        status = 'deadline'
                        break
                    if self.transcript_bytes > TRANSCRIPT_BYTES:
                        status = 'transcript_limit'
                        break
                    note = self.due_notices()
                    if note and stdin_open:
                        self.send(process, note)
                    with self.lock:
                        finished = self.results >= self.sent_messages
                    if finished and stdin_open:
                        process.stdin.close()
                        stdin_open = False
                    time.sleep(0.5)
            finally:
                self.stop(process)
                reader.join(timeout=10)
        if status == 'cli_finished' and os.path.exists(submit_marker):
            status = 'submit_requested'
        result = dict(schema='caesrbench-pod-agent-round-v1', round=self.round, status=status,
                      submit_requested=os.path.exists(submit_marker), exit_code=process.returncode,
                      session_id=self.session_id, messages_sent=self.sent_messages, results=self.results,
                      result_events=self.result_events[-16:], transcript_bytes=self.transcript_bytes,
                      transcript_truncated=self.transcript_bytes > TRANSCRIPT_BYTES, cli_init=self.cli_init,
                      elapsed_seconds=self.clock() - started)
        _write_json(self.path('status-%d.json' % self.round), result)
        return result


def time_command(state=STATE, clock=time.time):
    value = _read_json(os.path.join(state, 'clock.json'), None)
    if not value:
        print('Deadline unknown.')
        return 1
    remaining = max(0., value['deadline_epoch'] - clock())
    print(json.dumps(dict(total_seconds=value['total_seconds'], remaining_seconds=round(remaining, 1),
                          elapsed_seconds=round(value['total_seconds'] - remaining, 1))))
    return 0


def submit_command(state=STATE):
    with open(os.path.join(state, 'submit-request'), 'w') as f:
        f.write(str(time.time()))
    print('Submission requested. This session will now stop; the harness stops all writers, freezes and '
          'validates the submission. If it is rejected with time left, you will be resumed with the reason.')
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == '--time':
        return time_command()
    if len(argv) >= 2 and argv[1] == '--submit':
        return submit_command()
    config = json.loads(argv[1])
    result = Run(config).run()
    print('CAESRBENCH_POD_AGENT=' + json.dumps({k: result[k] for k in ('round', 'status', 'submit_requested', 'exit_code', 'results')}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
