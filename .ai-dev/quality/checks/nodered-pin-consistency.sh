#!/bin/bash
# Cross-check the single locked payload and fixed installer wiring.
# Real compatibility/activation/rollback cases live in the vendor installer suite.
set -eu
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
python3 -B - <<'PY'
import ast,hashlib,json,re,runpy
from pathlib import Path
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
package=json.loads(Path('vendor-src/nodered/package.json').read_text())
lock=json.loads(Path('vendor-src/nodered/package-lock.json').read_text())
release=json.loads(Path('etc/vendor-payloads.json').read_text())['packages']['node-red']
version=package['dependencies']['node-red']
assert re.fullmatch(r'\d+\.\d+\.\d+',version)
assert version==lock['packages']['node_modules/node-red']['version']==release['version']
assert release['source_lock_sha256']==sha('vendor-src/nodered/package-lock.json')
assert release['source_manifest_sha256']==sha('vendor-src/nodered/package.json')
assert release['unit']['sha256']==sha('etc/systemd/system/nodered.service')
builder=ast.parse(Path('scripts/dev/build-nodered-payload.py').read_text())
inputs=runpy.run_path('scripts/dev/build-nodered-payload.py')
native=json.loads(Path('vendor-src/nodered/native-node-receipt.json').read_text())
npm=lock['packages']['node_modules/npm']['version']
root=f"node-v{inputs['NODE_VERSION']}-linux-armv7l"
assert release['node_version']==inputs['NODE_VERSION'], 'Node version disagrees with builder'
assert native['upstream_url']==inputs['NODE_URL']==f"https://nodejs.org/dist/v{inputs['NODE_VERSION']}/{root}.tar.xz", 'wrong official Node URL'
assert native['upstream_sha256']==inputs['NODE_SHA256'], 'official Node input digest disagrees with receipt'
assert native['bundled_npm']==npm, 'replacement npm disagrees with lock'
provenance={k:release[k] for k in ('source_lock_sha256','source_manifest_sha256','node_engines')}
payload_id=hashlib.sha256((json.dumps(provenance,sort_keys=True,indent=2)+'\n').encode()).hexdigest()[:12]
assert release['runtime']['filename']==f"node-red-{version}-{payload_id}.tar.gz", 'wrong runtime archive identity'
assert release['node']['root']==root and release['node']['filename']==f"{root}-npm-{npm}-{payload_id}.tar.xz", 'wrong derived archive identity'
assert sha('vendor-src/nodered/tar8-consumers.patch')==package['sa02mArchiveIntegration']['patch_sha256']
assert release['upgrade_from']==json.loads(Path('vendor-src/nodered/upgrade-from.json').read_text())
assert release['node']['sha256']==native['derived_sha256'], 'derived Node digest disagrees with receipt'
assert any(isinstance(n,ast.List) and [v.value for v in n.elts if isinstance(v,ast.Constant)]==['npm','ci','--ignore-scripts','--omit=optional','--no-audit','--no-fund'] for n in ast.walk(builder)), 'locked pure-JS npm ci missing'
assert release['node_engines']==package['engines']['node']==lock['packages']['']['engines']['node']
assert lock['packages']['node_modules/tar']['engines']['node']=='>=22'
helper_path='/usr/local/lib/sa02m-vendor-install.py'
delegates={
    'etc/sa02m-web-service-ctl.sh':f'/usr/bin/python3 -I {helper_path} install node-red --activate',
    'scripts/07-nodered.sh':'/usr/bin/python3 -I "$HELPER" "$ACTION" node-red "$MODE"',
}
for name, invocation in delegates.items():
    code='\n'.join(l for l in Path(name).read_text().splitlines() if not l.lstrip().startswith('#'))
    assert code.count(invocation)==1, f'isolated vendor invocation changed: {name}'
    assert '--node22' not in code and 'update-nodejs-and-nodered' not in code, name
helper=ast.parse(Path('etc/sa02m-vendor-install.py').read_text())
strings=[n.value for n in ast.walk(helper) if isinstance(n,ast.Constant) and isinstance(n.value,str)]
assert any('Started flows' in s and 'Запущены потоки' in s for s in strings), 'flow-level bilingual verdict missing'
unit='\n'.join(l for l in Path('etc/systemd/system/nodered.service').read_text().splitlines() if not l.lstrip().startswith('#'))
assert re.search(r'^Environment=LC_ALL=',unit,re.M)
assert re.search(r'^User=nodered$',unit,re.M)
assert re.search(r'^ExecStart=/[^\n]* /usr/lib/node_modules/node-red/red.js',unit,re.M)
assert '/usr/bin/env' not in unit and 'env node' not in unit
PY
python3 -B scripts/dev/test-nodered-installer-policy.py \
    InstallerPolicyTests.test_first_install_activates_once_through_helper \
    InstallerPolicyTests.test_refresh_checks_owned_dependencies_without_touching_stack_policy
echo 'nodered-pin-consistency: locked source, isolated vendor calls, install and refresh routing PASS'
