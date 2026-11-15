"""Two real Core processes + existing OPA/Capability, disposable Runtime schema.

No model/Tool is executed. Execution callbacks explicitly say NOT_EXECUTED.
Only this script's random schema/processes are removed in finally.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

CORE = Path(__file__).resolve().parents[1] / 'core'
REPO = CORE.parents[1]
sys.path.insert(0, str(CORE))
from runtime_api.postgres_db import RuntimeDB, DBSettings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--capability-url', default='http://127.0.0.1:18000')
    parser.add_argument('--opa-url', default='http://127.0.0.1:8181')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    ports = (8241, 8242)
    for port in ports:
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                raise SystemExit('Test port already in use; no process was changed')
    db = RuntimeDB(DBSettings.from_environment({'ARSF_DB_ENV_FILE': args.env_file}),
                   schema='ctrlai_runtime_test_' + uuid.uuid4().hex)
    token = secrets.token_urlsafe(32)
    result_token = secrets.token_urlsafe(32)
    processes = []
    logs = []
    evidence = {'schema': db.schema, 'tests': []}
    def passed(name, **details):
        evidence['tests'].append({'test': name, 'passed': True, **details})
        print(name + ': PASS', flush=True)
    def http(port, path, data=None, auth=None):
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bearer ' + auth
        request = urllib.request.Request(f'http://127.0.0.1:{port}{path}', headers=headers,
            data=json.dumps(data).encode() if data is not None else None)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)
    def start(port):
        env = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1',
            'ARSF_STATE_BACKEND': 'postgres', 'ARSF_DB_ENV_FILE': args.env_file,
            'ARSF_DB_SCHEMA': db.schema, 'ARSF_REQUIRE_IDENTITY': 'true',
            'ARSF_PROFILE_SUPPLY_MODE': 'catalogue-1.1', 'ARSF_DECISION_SOURCE': 'pd-inprocess-enforce',
            'ARSF_PD_ROOT': str(REPO / 'policy-decision'), 'DECISION_OPA_URL': args.opa_url,
            'ARSF_CONTROL_AUTH_TOKEN': token, 'ARSF_RESULT_AUTH_TOKEN': result_token,
            'ARSF_PEI_AUTH_TOKEN': secrets.token_urlsafe(32), 'ARSF_CONTENT_EVIDENCE': 'off'}
        # Do not inherit alternative policy files/old local continuity registry.
        env.pop('DECISION_ENTERPRISE_PATH', None)
        env.pop('ARSF_SESSION_REGISTRY_PATH', None)
        handle = tempfile.TemporaryFile(mode='w+b')
        logs.append(handle)
        process = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-m', 'runtime_api',
            '--port', str(port), '--profile-server-url', args.capability_url], cwd=CORE,
            env=env, stdout=handle, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        processes.append(process)
        for _ in range(100):
            if process.poll() is not None:
                handle.seek(0)
                raise RuntimeError('Test Core startup failed: ' + handle.read().decode('utf-8', errors='replace')[-4500:])
            try:
                code, ready = http(port, '/readyz')
                if code == 200:
                    assert ready['state_backend'] == 'postgres'
                    assert ready['runtime_schema_version'] == 2
                    assert ready['dependencies']['decision_source'] == 'READY', ready
                    return process
            except OSError:
                pass
            time.sleep(.2)
        raise RuntimeError('Test Core readiness timeout')
    def ready(port, evaluation):
        for _ in range(100):
            code, response = http(port, f'/v1/runtime/evaluations/{evaluation}')
            assert code == 200, response
            if response['status'] in ('PEI_READY', 'FAILED', 'RESULT_RECORDED'):
                assert response['status'] != 'FAILED', response
                return response
            time.sleep(.2)
        raise RuntimeError('Evaluation recovery timeout')
    try:
        db.migrate()
        a, b = start(ports[0]), start(ports[1])
        passed('two_independent_processes_ready')
        session = 'runtime-db-verification-' + uuid.uuid4().hex
        body = dict(request_id='test-pre-1', session_id=session, call_id='test-call-1',
            tool=dict(origin='mcp', mcp_server_id='notion', tool_name='notion-get-self'), arguments={},
            context=dict(data_source='SYNTHETIC', continuity={'session_start': True},
                         identity=dict(company_id='company-01', user_id='emp-001', device_id='hermes-install-001')))
        endpoint = '/v1/runtime/evaluations'
        code, receipt = http(ports[0], endpoint, body)
        assert code == 202, receipt
        first = receipt['evaluation_id']
        # Abruptly stop only the process started by this script.
        a.kill()
        a.wait(timeout=10)
        ready(ports[1], first)
        passed('accepted_pre_recovers_after_process_kill')
        code, control = http(ports[1], endpoint + '/' + first + '/control', auth=token)
        assert code == 200 and control['control_status'] == 'READY', control
        passed('real_pd_opa_en_on_other_process', decision=control['result']['decision'])
        callback = dict(request_id='test-result-1', session_id=session, call_id='test-call-1',
                        execution='NOT_EXECUTED', result=None)
        code, ack = http(ports[1], endpoint + '/' + first + '/result', callback, result_token)
        assert code == 200 and ack['next_state_index'] == 1, ack
        a = start(ports[0])
        code, replay = http(ports[0], endpoint + '/' + first + '/result', callback, result_token)
        assert code == 200 and replay == ack
        passed('same_ack_after_restart')
        code, again = http(ports[0], endpoint + '/' + first + '/control', auth=token)
        assert again == control
        passed('same_control_after_restart')
        body['request_id'], body['call_id'] = 'test-pre-2', 'test-call-2'
        body['context']['continuity'] = {'state_epoch': receipt['state_epoch']}
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda port: http(port, endpoint, body), ports))
        assert all(code == 202 for code, value in replies), replies
        assert replies[0][1]['evaluation_id'] == replies[1][1]['evaluation_id']
        assert all(r[1]['state_epoch'] == receipt['state_epoch'] for r in replies)
        second = replies[0][1]['evaluation_id']
        ready(ports[0], second)
        passed('same_request_on_two_processes_one_evaluation_stable_epoch')
        code, d1 = http(ports[1], endpoint + '/' + second + '/control', auth=token)
        assert code == 200 and d1['control_status'] == 'READY', d1
        callback['request_id'], callback['call_id'] = 'test-result-2', 'test-call-2'
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda port: http(port, endpoint + '/' + second + '/result',
                                                       callback, result_token), ports))
        assert all(code == 200 for code, value in replies), replies
        assert replies[0][1] == replies[1][1] and replies[0][1]['next_state_index'] == 2
        passed('concurrent_result_on_two_processes_advances_once')
        with db.connection() as conn:
            count = conn.execute(f'SELECT count(*) FROM {db.table("runtime_call_history")}').fetchone()[0]
            decisions = conn.execute(f'SELECT count(*) FROM {db.table("runtime_decisions")} '
                                     'WHERE pd_outcome IS NOT NULL AND control_payload IS NOT NULL').fetchone()[0]
        assert count == 2 and decisions == 2
        passed('durable_history_and_pd_en_checkpoints', calls=count, decisions=decisions)
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        for handle in logs:
            handle.close()
        with db.connection() as conn:
            conn.execute(f'DROP SCHEMA {db.schema} CASCADE')
        evidence['temporary_schema_removed'] = True
        evidence['test_processes_stopped'] = True
        Path(args.output).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
