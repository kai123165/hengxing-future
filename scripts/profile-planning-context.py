"""Compare stored-run model input sizes without making model or tool calls."""
import argparse
import ast
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import supervisor
from backend.app.budget import prepare_budget
from backend.app.contracts import Requirements, Evidence


class Captured(Exception):
    pass


class CaptureModel:
    async def json(self, instruction, data, **kwargs):
        self.measurement = {'input_characters': len(instruction)+len(json.dumps(data, ensure_ascii=False)),
                            'evidence_characters': len(json.dumps(data['evidence'], ensure_ascii=False)),
                            'instruction_characters': len(instruction),
                            'sections': {key: len(json.dumps(value, ensure_ascii=False)) for key, value in data.items()},
                            'requested_max_tokens': kwargs['max_tokens']}
        raise Captured()


async def measure(req, evidence, sources):
    original = supervisor.model_sources
    supervisor.model_sources = sources
    model = CaptureModel()
    try:
        await supervisor.Supervisor(model).plan(req, evidence, 1,
            diagnostic={'budget_preflight': prepare_budget(req, [Evidence.model_validate(e) for e in evidence])})
    except Captured:
        return model.measurement
    finally:
        supervisor.model_sources = original


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('run_id')
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/implementation-1-7/context-performance.json')
    args = parser.parse_args()
    with sqlite3.connect((ROOT/'backend/data/travel.sqlite3').as_uri()+'?mode=ro', uri=True) as db:
        run = json.loads(db.execute("SELECT data FROM records WHERE kind='runs' AND id=?", (args.run_id,)).fetchone()[0])
        evidence = [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind='evidence' AND json_extract(data,'$.run_id')=?", (args.run_id,))]
    evidence = [e for e in evidence if not e['values'].get('tool', '').startswith('maps_direction_')]
    req = Requirements.model_validate(run['requirements'])
    with ZipFile(ROOT/'artifacts/implementation-1-7/baseline-source.zip') as archive:
        tree = ast.parse(archive.read('backend/app/supervisor.py').decode('utf-8-sig'))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'model_sources')
    namespace = {'__name__': 'backend.app.supervisor', '__package__': 'backend.app'}
    exec(compile(ast.Module(body=[function], type_ignores=[]), 'baseline', 'exec'), namespace)
    result = {'scope': 'stored_input_size_comparison', 'external_calls': 0, 'evidence_count': len(evidence),
              'before': await measure(req, evidence, namespace['model_sources']),
              'after': await measure(req, evidence, supervisor.model_sources)}
    result['input_reduction_percent'] = round(100*(1-result['after']['input_characters']/result['before']['input_characters']), 2)
    output = args.output
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
