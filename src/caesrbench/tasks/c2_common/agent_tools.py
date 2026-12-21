"""C2 operation names translated to existing guest-only controller operations."""
from caesrbench.agents.common_tools import TOOLS as BASE_TOOLS, compile_action as base_compile, tool

from copy import deepcopy

TOOLS = deepcopy(BASE_TOOLS)
_image_tool = next(t for t in TOOLS if t['name']=='inspect_image')
_image_tool['parameters']['properties']['mode']['enum'] = ['native']
_image_tool['description'] += ' C2 uses native provider vision; no shared perception helper is configured.' 
next(t for t in TOOLS if t['name']=='write_file')['parameters']['properties']['encoding'] = {'type':'string','enum':['utf-8','base64']}
TOOLS += [
    tool('finish','Compatibility alias for explicit submit; validation can reject it.',
         {'summary':{'type':'string'}},['summary']),
    tool('inspect_task','Read the common public task contract.',{},[]),
    tool('check_submission','Check package or interface; does not submit. The result states exactly what was checked.',
         {'level':{'type':'string','enum':['package','interface']}},['level']),
    tool('run_demo','Execute the declared public demo in the task runner.',
         {'demo_id':{'type':'string'}},['demo_id']),
    tool('check_output','Check your own output against the public format; no hidden accuracy feedback.',
         {'path':{'type':'string'},'input':{'type':'string'}},['path']),
]

for _tool in TOOLS:
    if _tool['name'] in ('terminal', 'run_demo'):
        _tool['parameters']['properties']['timeout_seconds'] = {'type':'number','exclusiveMinimum':0}
        _tool['description'] += ' Optional timeout_seconds requests a duration within the remaining development time; omitted means the remaining time.'


def compile_action(name, args):
    if name == 'finish':
        return base_compile('submit', args)
    if name in ('terminal','run_demo') and isinstance(args,dict) and 'timeout_seconds' in args:
        import math
        timeout=args['timeout_seconds']
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or timeout<=0:
            raise ValueError('timeout_seconds must be finite and positive')
        action=compile_action(name,{k:v for k,v in args.items() if k!='timeout_seconds'})
        return dict(action,timeout_seconds=timeout)
    if name == 'inspect_image' and isinstance(args, dict) and args.get('mode') != 'native':
        raise ValueError('C2 supports inspect_image mode=native; no shared perception helper is configured')
    if name == 'write_file' and isinstance(args,dict) and 'encoding' in args:
        import base64, json
        encoding=args['encoding']
        if encoding=='utf-8':
            return base_compile(name,{k:v for k,v in args.items() if k!='encoding'})
        if encoding!='base64' or set(args)-{'path','content','encoding','append'}:
            raise ValueError('Invalid file encoding or arguments')
        if not isinstance(args.get('path'),str) or not isinstance(args.get('content'),str) or type(args.get('append',False)) is not bool:
            raise ValueError('Invalid binary file arguments')
        if len(args['content'])>32768:raise ValueError('Use bounded base64 append chunks')
        base64.b64decode(args['content'],validate=True)
        code="import base64,pathlib,sys;p=pathlib.Path(sys.argv[1]);p=p if p.is_absolute() else pathlib.Path('/work')/p;p=p.resolve();assert p.is_relative_to('/work') or p.is_relative_to('/tmp');p.parent.mkdir(parents=True,exist_ok=True);p.open(sys.argv[3]).write(base64.b64decode(sys.argv[2],validate=True))"
        return base_compile('terminal',dict(argv=['python3','-c',code,args['path'],args['content'],'ab' if args.get('append',False) else 'wb']))
    if name not in {'inspect_task','check_submission','run_demo','check_output'}:
        return base_compile(name,args)
    if type(args) is not dict:raise ValueError('Tool arguments must be an object')
    definitions={t['name']:t['parameters'] for t in TOOLS}
    spec=definitions[name]
    if not set(spec['required'])<=args.keys() or set(args)-set(spec['properties']):
        raise ValueError('Missing or unknown tool argument')
    if any(not isinstance(v,str) or not v or '\0' in v for v in args.values()):
        raise ValueError('Nonempty string arguments required')
    if name=='inspect_task':
        return base_compile('read_file',dict(path='/public/contract.json'))
    if name=='check_submission':
        if args['level'] not in ('package','interface'):raise ValueError('Unknown check level')
        return dict(type='checkpoint',check_level=args['level'])
    if name=='run_demo':
        return base_compile('terminal',dict(argv=['c2-public-test',args['demo_id']]))
    argv=['python3','/public/c2_tools.py','output-check',args['path']]
    if 'input' in args:argv+=['--input',args['input']]
    return base_compile('terminal',dict(argv=argv))
