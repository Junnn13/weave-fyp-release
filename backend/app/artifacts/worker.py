"""Isolated renderer: bounded CPU/memory/files; no provider environment or network."""
from pathlib import Path
import json
import resource
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from app.artifacts.content import ArtifactError
from app.artifacts.rendering import render

if __name__=='__main__':
    resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(10,10))
    resource.setrlimit(resource.RLIMIT_FSIZE,(5_000_000,5_000_000))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    try:
        raw=sys.stdin.buffer.read(160_001)
        if len(raw)>160_000:raise ArtifactError('content_limit')
        payload=json.loads(raw)
        output=render(payload['model'],payload['format'],payload.get('to'))
        sys.stdout.buffer.write(output)
    except ArtifactError as exc:
        sys.stdout.write(json.dumps({'error':exc.code}));sys.exit(2)
    except Exception:
        sys.stdout.write('{"error":"render_failed"}');sys.exit(2)
