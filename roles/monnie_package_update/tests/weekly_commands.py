#!/usr/bin/python3
"""Dispatch weekly command boundaries to isolated per-product fixtures."""
import json
import os
from pathlib import Path
import sys

root = Path(os.environ['WEEKLY_FIXTURE'])
program = Path(sys.argv[0]).name
args = sys.argv[1:]
side = os.environ.get('MONNIE_FIXTURE_SIDE', 'controller')
with (root / 'commands.jsonl').open('a') as stream:
    stream.write(json.dumps({'side': side, 'program': program, 'args': args}) + '\n')

if program == 'sensor':
    if args == ['-s']:
        print('monnie' if side == 'monnie' else 'quory')
    elif args[0] in ['running', 'recent-failed']:
        pass
    elif args[0] == 'prom-version':
        print('prometheus, version 3.13.1 (fixture)')
    elif args[0] == 'promtool-version':
        print('promtool, version 3.13.1 (fixture)')
    elif args[0] == 'prom-boundary-fail':
        print('fixture stops before fixed privileged install paths', file=sys.stderr)
        sys.exit(1)
    elif args[0] == 'notify':
        with (root / 'notifications.jsonl').open('a') as stream:
            stream.write(sys.stdin.read().strip() + '\n')
    else:
        raise AssertionError(args)
else:
    product_root = Path(sys.argv[0]).parent.parent
    product = product_root.name
    unit = 'grafana-server' if product == 'grafana' else product
    if program == 'systemctl' and args[0] == 'is-active' and args[1] != unit:
        print('active')
    else:
        os.environ['MONNIE_FIXTURE_ROOT'] = str(product_root)
        stub = Path(__file__).resolve().parent / 'stub.py'
        exec(compile(stub.read_text(), str(stub), 'exec'), {'__name__': '__main__', '__file__': str(stub)})
