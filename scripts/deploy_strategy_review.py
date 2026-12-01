#!/usr/bin/env python3
"""Deploy only the separate strategy v2 dashboard and its content-addressed JS module.

Requires HA_TOKEN, HA_SSH_HOST and optional HA_URL/HA_SSH_USER/HA_SSH_PORT/
HA_CONFIG_DIR environment variables. Does not restart or configure AppDaemon/HA.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from urllib.request import urlopen

import websocket
import yaml

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = 'zendure-strategie'
TARGET = 'zendure-strategie-v2'
PREFIX = '/local/zendure-strategy-review-card-'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class HA:
    def __init__(self, url):
        self.socket = websocket.create_connection(url.replace('http', 'ws', 1) + '/api/websocket', timeout=30)
        self.socket.recv()
        self.socket.send(json.dumps({'type': 'auth', 'access_token': os.environ['HA_TOKEN']}))
        if json.loads(self.socket.recv())['type'] != 'auth_ok':
            raise RuntimeError('Home Assistant authentication failed')
        self.counter = 0

    def call(self, command, **fields):
        self.counter += 1
        self.socket.send(json.dumps({'id': self.counter, 'type': command, **fields}))
        while True:
            result = json.loads(self.socket.recv())
            if result.get('id') == self.counter:
                if not result.get('success'):
                    raise RuntimeError(f"{command}: {result.get('error')}")
                return result.get('result')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update', action='store_true', help='Allow updating the existing v2 dashboard after backing it up')
    parser.add_argument('--backup-dir', type=Path, help='Backup directory (default: a new private temporary directory)')
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / 'Dutch (NL) Integration/dashboard_strategie_v2.yaml').read_text())
    content = (ROOT / 'www/zendure-strategy-review-card.mjs').read_bytes()
    sha = hashlib.sha256(content).hexdigest()
    resource_url = PREFIX + sha[:12] + '.mjs'
    url = os.environ.get('HA_URL', f"http://{os.environ['HA_SSH_HOST']}:8123").rstrip('/')
    ha = HA(url)
    original = ha.call('lovelace/config', url_path=ORIGINAL)
    dashboards = ha.call('lovelace/dashboards/list')
    resources = ha.call('lovelace/resources')
    target_exists = any(d['url_path'] == TARGET for d in dashboards)
    if target_exists and not args.update:
        raise RuntimeError('The v2 dashboard already exists; use --update to back up and replace only v2')
    before = ha.call('lovelace/config', url_path=TARGET) if target_exists else None
    backup = args.backup_dir or Path(tempfile.mkdtemp(prefix='zendure-strategy-v2-'))
    backup.mkdir(parents=True, exist_ok=True)
    # Never overwrite an earlier snapshot.
    for name, data in [('original', original), ('v2', before), ('resources', resources), ('dashboards', dashboards)]:
        with (backup / f'{name}.json').open('x') as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
    print(f'Backup: {backup}')
    if not any('apexcharts-card' in r['url'] for r in resources):
        raise RuntimeError('The existing apexcharts-card resource is required')
    remote = os.environ.get('HA_CONFIG_DIR', '/config').rstrip('/') + '/www/' + resource_url.rsplit('/', 1)[1]
    ssh = ['ssh', '-o', 'BatchMode=yes', '-p', os.environ.get('HA_SSH_PORT', '22'),
           os.environ.get('HA_SSH_USER', 'root') + '@' + os.environ['HA_SSH_HOST']]
    # A version is immutable. Repeated deployment verifies an existing file instead of overwriting it.
    quoted = shlex.quote(remote)
    command = f'if test -f {quoted}; then sha256sum {quoted}; else (set -C; cat > {quoted}) && sha256sum {quoted}; fi'
    result = subprocess.run([*ssh, command], input=content, capture_output=True, check=True)
    if result.stdout.decode().split()[0] != sha:
        raise RuntimeError('Remote module hash mismatch')
    with urlopen(url + resource_url, timeout=15) as response:
        if hashlib.sha256(response.read()).hexdigest() != sha:
            raise RuntimeError('HTTP module hash mismatch')
        if 'javascript' not in response.headers.get('Content-Type', ''):
            raise RuntimeError('Module is not served with a JavaScript content type')
    if digest(ha.call('lovelace/config', url_path=ORIGINAL)) != digest(original):
        raise RuntimeError('Original dashboard changed concurrently; stop before saving v2')
    if target_exists and digest(ha.call('lovelace/config', url_path=TARGET)) != digest(before):
        raise RuntimeError('v2 dashboard changed concurrently; stop before saving')
    owned_resources = [r for r in resources if r['url'].startswith(PREFIX)]
    if len(owned_resources) > 1:
        raise RuntimeError('Multiple v2 resources exist; inspect before changing the registration')
    if owned_resources:
        resource = owned_resources[0]
        if resource['url'] != resource_url:
            ha.call('lovelace/resources/update', resource_id=resource['id'], url=resource_url, res_type='module')
    else:
        ha.call('lovelace/resources/create', url=resource_url, res_type='module')
    if not target_exists:
        ha.call('lovelace/dashboards/create', url_path=TARGET, title='Zendure strategie v2', icon='mdi:chart-timeline-variant', show_in_sidebar=True, require_admin=False)
    ha.call('lovelace/config/save', url_path=TARGET, config=config)
    assert digest(ha.call('lovelace/config', url_path=TARGET)) == digest(config), 'v2 read-back mismatch'
    assert digest(ha.call('lovelace/config', url_path=ORIGINAL)) == digest(original), 'Original dashboard changed during deployment'
    registered = ha.call('lovelace/resources')
    assert any(r['url'] == resource_url for r in registered), 'Resource registration read-back mismatch'
    report = {'url': url+'/'+TARGET+'/overzicht', 'original_sha256': digest(original), 'v2_sha256': digest(config), 'module_sha256': sha, 'resource_url': resource_url, 'original_unchanged': True}
    (backup / 'verification.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    ha.socket.close()


if __name__ == '__main__':
    main()
