"""A buildinfo responder with process-owned version, using pipes instead of TCP."""
import json
from pathlib import Path
import sys


def query(root, request):
    with (root / 'request').open('w') as stream:
        stream.write(json.dumps(request) + '\n')
    with (root / 'response').open() as stream:
        return json.load(stream)


def serve(root, case):
    version = (root / 'running').read_text()
    requests = 0
    while True:
        with (root / 'request').open() as stream:
            request = json.load(stream)
        if request['operation'] == 'quit':
            return
        if request['operation'] == 'restart':
            version = request['version']
            result = {}
        elif request['operation'] == 'count':
            result = {'count': requests}
        elif request['operation'] == 'health':
            result = {'status': 200}
        else:
            assert request['operation'] == 'buildinfo', request
            requests += 1
            data = {'status': 'success', 'data': {'version': version}}
            if case == 'json_list':
                data = []
            elif case == 'missing_data':
                data = {'status': 'success'}
            elif case == 'invalid_version':
                data['data']['version'] = ['invalid']
            elif case == 'api_error':
                data['status'] = 'error'
            result = {'status': 200, 'json': data}
            if case in ['starting', 'default_wait'] or (case in ['starting_recovers', 'slow_recovers'] and requests <= 2):
                result = {'status': 503, 'content': 'fixture loading data', 'msg': 'Service Unavailable'}
            elif case == 'broken_json':
                result = {'status': 200, 'content': '{broken'}
            elif case == 'no_response' or (case == 'temporary' and requests == 1):
                result = {'status': -1, 'msg': 'fixture connection closed without a response'}
        with (root / 'response').open('w') as stream:
            json.dump(result, stream)


if __name__ == '__main__':
    serve(Path(sys.argv[1]), sys.argv[2])
