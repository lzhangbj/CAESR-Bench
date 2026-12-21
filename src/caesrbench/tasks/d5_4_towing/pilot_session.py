"""Allowlisted agent tools for a future local-Claude pilot; no model calls here.

Do not give the agent repository/shell tools alongside this facade. The model
transport is host-side and must use these tools exclusively for task access.
"""
import base64,json
from pathlib import Path
from .pilot import run_and_score

class PilotSession:
    def __init__(self,root,out,model,atlas,config,references,max_runs):
        self.root=Path(root).resolve();self.public=self.root/'public'
        self.out=Path(out).resolve();self.out.mkdir(parents=True,exist_ok=False)
        self.submission=self.out/'submission';self.submission.mkdir();self.frozen=False
        self.model,self.atlas,self.config,self.references=model,atlas,config,references
        self.max_runs=max_runs;self.runs=0;self.tool_calls=0
    def dispatch(self,op,**args):
        if self.frozen and op in {'write_solution','write_file','run_demo','run_development'}:raise ValueError('Submission is frozen')
        self.tool_calls+=1
        # Do not log returned reference arrays or raw host objects.
        with (self.out/'tool_calls.jsonl').open('a') as log:log.write(json.dumps(dict(sequence=self.tool_calls,op=op))+'\n')
        if op=='compact_context':
            summary=args.get('summary')
            if set(args)!={'summary'} or not isinstance(summary,str) or not summary.strip() or len(summary.encode())>16384:raise ValueError('Compaction summary must contain 1–16384 UTF-8 bytes')
            memory=self.out/'memory';memory.mkdir(exist_ok=True);(memory/'context-summary.md').write_text(summary)
            return dict(memory_saved=True,path='/work/memory/context-summary.md')
        if op=='read_memory':
            root=(self.out/'memory').resolve();name=args['path'].removeprefix('/work/memory/');path=(root/name).resolve()
            if not path.is_relative_to(root) or not path.is_file():raise ValueError('Saved memory path required')
            return dict(text=path.read_text())
        if op=='list_public':
            return sorted(str(p.relative_to(self.public)) for p in self.public.rglob('*') if p.is_file())
        if op=='read_public':
            path=(self.public/args['path']).resolve()
            if not path.is_relative_to(self.public) or not path.is_file():raise ValueError('not a public file')
            data=path.read_bytes()
            if len(data)>32*1024**2:raise ValueError('public file too large')
            return dict(encoding='base64',data=base64.b64encode(data).decode())
        if op in {'write_solution','write_file'}:
            from caesrbench.tasks.d5_common.package_io import write_file
            if op=='write_solution':name='solution.py';data=args['source'].encode()
            else:
                name=args['path'];value=args['content']
                data=base64.b64decode(value,validate=True) if args.get('encoding','utf-8')=='base64' else value.encode()
            write_file(self.submission,name,data);return dict(saved=True,path=name)
        if op=='check_output':
            from .pilot import load_prediction
            path=(self.out/args['path']).resolve()
            if not path.is_relative_to(self.out) or not any(p.name.startswith('run_') for p in path.parents if p!=self.out):raise ValueError('Own run output required')
            load_prediction(path)
            return dict(valid=True,accepted=False,checked=['output schema','clock','finite values'],not_checked=['accuracy'])
        if op=='inspect_task':return json.loads((self.public/'contract.json').read_text())
        if op in {'check_submission','public_check'}:
            if args.get('level','package') not in ('package','interface'):raise ValueError('Unknown check level')
            from caesrbench.tasks.c2_common.submission import check,MAX_SUBMISSION_BYTES
            receipt=check(self.submission,kind='component_service',max_bytes=MAX_SUBMISSION_BYTES,require_summary=False)
            return dict(valid=True,accepted=False,checked=['package','required entrypoint','Python syntax'],not_checked=['execution','accuracy'],files=receipt['files'])
        if op=='run_demo':op='run_development';args={'case':args['demo_id']}
        if op=='run_development':
            case=args['case']
            if case not in self.references:raise ValueError('not a development case')
            if self.max_runs is not None and self.runs>=self.max_runs:raise ValueError('development runs exhausted')
            self.runs+=1;dest=self.out/f'run_{self.runs:03d}'
            result=run_and_score(self.root,self.model,self.submission,case,dest,
                                 self.references[case],self.atlas,self.config)
            # Learner logs contain only learner namespace paths, not host service tracebacks.
            log=(dest/'learner.log').read_text(errors='replace')[-16384:]
            return dict(status=result['execution']['status'],wall_s=result['execution']['wall_s'],score=result['score'],log=log)
        raise ValueError('unsupported agent tool')
