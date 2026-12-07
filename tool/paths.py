"""Path resolution for this project.

Order: environment variable -> `<project>/paths.local.json` -> error with
instructions. Nothing outside this module may hard-code a drive letter.
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ENV = {
    'game_dir': 'HOSHIMEMO_EH_GAME_DIR',
    'r18_patch': 'HOSHIMEMO_EH_R18',
    'exp_pack': 'HOSHIMEMO_EH_EXP',
    'sister_project': 'HOSHIMEMO_CN_HD_PORT',
    'steam_manifest': 'HOSHIMEMO_EH_DEPOT_MANIFEST',
    'i686_gcc': 'HOSHIMEMO_I686_GCC',
}

LOCAL = os.path.join(ROOT, 'paths.local.json')


def _local():
    if not os.path.exists(LOCAL):
        return {}
    with open(LOCAL, encoding='utf-8') as f:
        return json.load(f)


_CFG = _local()


def get(key, required=True):
    if key in ENV and os.environ.get(ENV[key]):
        return os.environ[ENV[key]]
    val = _CFG.get(key)
    if val:
        return val
    if required:
        raise SystemExit(
            'paths: 缺少 `%s`。\n'
            '  在 %s 里写 %r，或设置环境变量 %s。\n'
            % (key, LOCAL, key, ENV.get(key, '<none>')))
    return None


def game_dir():
    return get('game_dir')


def sub(*parts):
    p = os.path.join(game_dir(), *parts)
    for a in parts[:-1]:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        break
    return p


def tmp_dir():
    return os.path.join(ROOT, 'tmp')


def ensure_tmp(name=''):
    p = os.path.join(tmp_dir(), name) if name else tmp_dir()
    os.makedirs(p, exist_ok=True)
    return p
