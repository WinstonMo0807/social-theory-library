"""Prepare an offline native-tool proposal; never start Hermes or edit its profile."""
import argparse
import asyncio
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from candidate_endpoint import configuration
from candidate_run_state import write_receipt
from hermes_candidate import DIRECTORY, TOOLS, dependency_python, parent_lineage


ASSEMBLY = r'''
import json, sys
from types import SimpleNamespace
from tools.registry import registry
from tools.mcp_tool_schema import _convert_mcp_schema
from tools.tool_search import ToolSearchConfig, assemble_tool_defs
def refuse(*args, **kwargs):
    raise RuntimeError('Offline schema verification cannot invoke a tool')
schemas = [_convert_mcp_schema('stl-candidate', SimpleNamespace(**r)) for r in json.load(sys.stdin)]
for schema in schemas:
    registry.register(schema['name'], 'mcp-stl-candidate', schema, refuse)
defs = [{'type': 'function', 'function': schema} for schema in schemas]
default = assemble_tool_defs(defs, context_length=65536, config=ToolSearchConfig.from_raw({'enabled': 'auto'}))
direct = assemble_tool_defs(defs, context_length=65536, config=ToolSearchConfig.from_raw({'enabled': 'off'}))
assert default.activated and default.deferred_count == len(defs)
assert not direct.activated and direct.tool_defs == defs and len(direct.tool_defs) == len(defs)
print(json.dumps({'default_names': [r['function']['name'] for r in default.tool_defs],
 'direct_names': [r['function']['name'] for r in direct.tool_defs],
 'native_definitions_unchanged': direct.tool_defs == defs,
 'tool_defs': defs, 'model_called': False, 'tool_handlers_called': False}))
'''


def prepare(config_path, parent_report):
    config = configuration(config_path)
    parent = parent_lineage(parent_report, None,
        '全58版本验收使用九原生工具；旧会话冻结tool_search配置，保留原失败会话及全部plan。')
    source = Path(config['hermes_source']).resolve()
    revision = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=source,
        capture_output=True, text=True, check=True).stdout.strip()
    if revision != config['hermes_revision']:
        raise ValueError('Installed Hermes revision changed')
    python = dependency_python(source, Path(config['hermes_python']))
    original = DIRECTORY / 'profile/config.yaml'
    raw = original.read_bytes()
    proposed = deepcopy(json.loads(raw))
    original_tools = proposed['mcp_servers']['stl-candidate']['tools'].get('include', [])
    if not set(original_tools).issubset(set(TOOLS)):
        raise ValueError('Original isolated profile exposes an unknown candidate tool')
    proposed.setdefault('tools', {}).setdefault('tool_search', {})['enabled'] = 'off'
    from server import mcp
    schemas = [r.model_dump() for r in asyncio.run(mcp.list_tools())]
    if {r['name'] for r in schemas} != set(TOOLS) or len(schemas) != len(TOOLS):
        raise ValueError('Candidate MCP schema set changed')
    with TemporaryDirectory(prefix='stl-hermes-offline-') as temporary:
        environment = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG') if key in os.environ}
        environment.update(HERMES_HOME=temporary, PYTHONPATH=str(source),
            PYTHONDONTWRITEBYTECODE='1', HERMES_DISABLE_LAZY_INSTALLS='1')
        result = subprocess.run([str(python), '-c', ASSEMBLY], input=json.dumps(schemas),
            cwd=temporary, env=environment, capture_output=True, text=True, check=True, timeout=30)
    proof = json.loads(result.stdout)
    if original.read_bytes() != raw:
        raise ValueError('Active candidate profile changed while preparing the proposal')
    paths = ['hermes_cli/config_defaults.py', 'tools/tool_search.py', 'tools/mcp_tool_schema.py',
             'tools/registry.py', 'gateway/session_policy.py', 'gateway/session_policy_refresh.py']
    lab = Path.home() / '.local/share/stl/mac-intelligence-20261117/lab'
    return write_receipt(lab, 'hermes-direct-tools-proposal', {
        'kind': 'offline_direct_tools_profile_proposal', 'hermes_revision': revision,
        'parent': parent, 'original_profile': {'path': str(original), 'sha256': hashlib.sha256(raw).hexdigest()},
        'proposed_profile': proposed, 'assembly_proof': proof,
        'source_sha256': {p: hashlib.sha256((source / p).read_bytes()).hexdigest() for p in paths},
        'candidate_schema_sha256': hashlib.sha256(json.dumps(schemas, sort_keys=True).encode()).hexdigest(),
        'profile_applied': False, 'session_started': False, 'model_called': False,
        'old_session_can_adopt_tools_config_on_resume': False,
        'limitation': 'Offline installed assembly verification only; native call syntax and ten-tool completion require a new linked session.'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--parent-report', required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.config, args.parent_report), ensure_ascii=False))
