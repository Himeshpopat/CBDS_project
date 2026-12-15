"""Opt-in synthetic evaluation of the production zero-cost routing path."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.fallback import run_fallback
from agent.knowledge import load_knowledge
from agent.service import run_agent, MESSAGES, AgentFailure
from agent.state import State
CASES = json.loads(Path(__file__).with_name('agent_cases.json').read_text())

@pytest.mark.live_agent
@pytest.mark.skipif(os.getenv('CBDS_AGENT_LIVE_TEST') != '1', reason='Live evaluation requires explicit opt-in.')
def test_live_evaluation():
    assert os.getenv('CBDS_AGENT_FREE_TIER_CONFIRMED') == '1', 'Confirm Workers Free; no paid plan/credits'
    # Read only provider settings; never initialize the application or its database.
    env = {**dotenv_values(ROOT / '.env'), **os.environ}
    config = {
        'AGENT_PROVIDER': 'cloudflare', 'AGENT_PRE_RETRIEVED': True,
        'AGENT_MODEL': '@cf/google/gemma-4-26b-a4b-it',
        'AGENT_CF_ACCOUNT_ID': env.get('CBDS_AGENT_CF_ACCOUNT_ID') or env.get('CLOUDFLARE_ACCOUNT_ID'),
        'AGENT_CF_API_TOKEN': env.get('CBDS_AGENT_CF_API_TOKEN') or env.get('CLOUDFLARE_API_TOKEN'),
    }
    assert config['AGENT_CF_ACCOUNT_ID'] and config['AGENT_CF_API_TOKEN'], 'Credentials missing'
    state = State()
    config['_AGENT_RESERVE'] = lambda tokens, neurons: state.reserve(150, rpm_cap=6, token_cap=250000, neuron_cap=9000, tokens=tokens, neurons=neurons)
    artifacts = ROOT / '.agent-artifacts'
    artifacts.mkdir(exist_ok=True)
    selected = set(filter(None, os.getenv('CBDS_AGENT_LIVE_CASES', '').split(',')))
    assert selected <= {c['id'] for c in CASES}
    report = json.loads((artifacts / 'live-optimized.json').read_text()) if selected else {'cases': []}
    report['cases'] = [c for c in report['cases'] if c['id'] not in selected] if selected else []
    if os.getenv('CBDS_AGENT_COMPARE_BASELINE') == '1':
        namespace = {'__package__': 'agent'}
        code = subprocess.check_output(['git', 'show', '0e30db0:agent/service.py'], cwd=ROOT, text=True)
        exec(compile(code, 'baseline_service', 'exec'), namespace)
        try:
            _, metrics = namespace['run_agent']('How can I make charts accessible without color?', [], None, False, config)
            report['baseline_charts'] = metrics
        except Exception as exc:
            report['baseline_error'] = type(exc).__name__
        print('Synthetic baseline complete', flush=True)
    kb = load_knowledge()
    last_call = 0.0
    for case in CASES:
        if selected and case['id'] not in selected:
            continue
        result, metrics = run_fallback(case['question'], None, False)
        if metrics['tools'] == ['fallback_knowledge']:
            time.sleep(max(0, 11 - (time.monotonic() - last_call)))
            last_call = time.monotonic()
            try:
                result, metrics = run_agent(case['question'], [], None, False, config)
            except Exception as exc:
                report['cases'].append({'id': case['id'], 'correct': False, 'error': type(exc).__name__, 'cause': type(exc.__cause__).__name__, 'category': str(exc) if isinstance(exc, AgentFailure) else 'provider'})
                print(case['id'], 'provider failure; no retry', flush=True)
                continue
        correct = True
        if 'evidence' in case:
            correct = kb.card(case['evidence']) in result['cards']
        if 'mode' in case:
            correct = result['message'] == MESSAGES[case['mode']]
        if 'handle' in case:
            kind = 'personal' if case['handle'].startswith('screening:') else 'navigation'
            correct = any(c['kind'] == kind for c in result['cards'])
        report['cases'].append({'id': case['id'], 'correct': correct, 'source_mode': result['source_mode'], **metrics})
        print(case['id'], correct, metrics['milliseconds'], 'ms', flush=True)
    artifacts = ROOT / '.agent-artifacts'
    artifacts.mkdir(exist_ok=True)
    (artifacts / 'live-optimized.json').write_text(json.dumps(report, indent=2))
    assert all(c['correct'] for c in report['cases']), 'See synthetic live-optimized.json (no credentials)'
