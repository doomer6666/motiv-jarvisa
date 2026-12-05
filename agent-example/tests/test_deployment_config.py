"""Статические проверки связки контейнеров; не заменяют docker build/run."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_agent_docker_copy_sources_exist_and_include_eval_data():
    agent = ROOT / 'agent-example'
    dockerfile = (agent / 'Dockerfile').read_text(encoding='utf-8')
    copy_sources = []
    for line in dockerfile.splitlines():
        parts = line.split()
        if parts and parts[0] == 'COPY':
            copy_sources.extend(parts[1:-1])
    assert {'requirements.txt', 'main.py', 'stand_auth.py', 'eval_classifier.py',
            'eval_cases.jsonl', 'src/'} <= set(copy_sources)
    for source in copy_sources:
        assert (agent / source).exists(), f'Отсутствует источник COPY: {source}'


def test_frontend_server_target_proxies_chat_and_oauth():
    dockerfile = (ROOT / 'app/Dockerfile').read_text(encoding='utf-8')
    nginx = (ROOT / 'app/nginx.server.conf').read_text(encoding='utf-8')
    assert 'FROM static AS server' in dockerfile
    assert 'COPY nginx.server.conf /etc/nginx/conf.d/default.conf' in dockerfile
    assert 'location ~ ^/chat(/proactive)?$' in nginx
    assert 'location = /oauth/token' in nginx
    assert nginx.count('proxy_pass http://agent:8000;') == 2
    assert 'proxy_buffering off;' in nginx


def test_local_compose_uses_proxy_not_frontend_build_secrets():
    compose = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
    app, agent = compose.split('  agent:', 1)
    assert 'target: server' in app
    assert 'REACT_APP_STAND_TOKEN_URL: /oauth/token' in app
    assert 'REACT_APP_CLIENT_SECRET' not in app and 'REACT_APP_CLIENT_ID' not in app
    assert 'CLIENT_ID: ${CLIENT_ID}' in agent and 'CLIENT_SECRET: ${CLIENT_SECRET}' in agent
