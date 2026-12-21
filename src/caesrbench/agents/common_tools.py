"""Common tool schemas and translation into guest-only controller actions."""
import json
from caesrbench.perception.png import MAX_IMAGE_BYTES


FILE_TOOL=r'''
import base64,io,json,pathlib,stat,sys
request=json.loads(sys.argv[1]); kind=request['kind']; value=request['path']
if not isinstance(value,str) or '\x00' in value:raise ValueError('invalid path')
path=pathlib.Path(value)
if not path.is_absolute():path=pathlib.Path('/work')/path
path=path.resolve()
if kind in ('write_file','edit_file') and not any(path.is_relative_to(root) for root in (pathlib.Path('/work'),pathlib.Path('/tmp'))):
    raise ValueError('writes require workspace or temporary path')
if kind=='write_file':
    data=request['content'].encode()
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists() and not path.is_file():raise ValueError('regular file required')
    with path.open('ab' if request.get('append',False) else 'wb') as f:f.write(data)
    result={'written_bytes':len(data),'total_bytes':path.stat().st_size}
elif kind=='edit_file':
    if not path.is_file():raise ValueError('regular file required')
    text=path.read_text();old=request['old'];count=text.count(old)
    if count!=1:raise ValueError('edit requires exactly one match; found '+str(count))
    path.write_text(text.replace(old,request['new'],1))
    result={'replacements':1,'total_bytes':path.stat().st_size}
elif kind=='list_files':
    names=sorted(child.name for child in path.iterdir());offset=request.get('offset',0);limit=request.get('limit',128)
    result={'entries':names[offset:offset+limit],'total_entries':len(names),
            'next_offset':offset+limit if offset+limit<len(names) else None}
else:
    if not path.is_file():raise ValueError('regular file required')
    if kind=='read_file':
        offset=request.get('offset',0);limit=request.get('limit',32768)
        with path.open('rb') as f:f.seek(offset);data=f.read(limit)
        size=path.stat().st_size
        result={'text':data.decode('utf-8',errors='replace'),'offset':offset,'read_bytes':len(data),
                'total_bytes':size,'next_offset':offset+len(data) if offset+len(data)<size else None,
                'encoding':'UTF-8, byte offsets; partial boundary characters use replacement'}
    elif kind=='inspect_image':
        from PIL import Image,ImageOps
        Image.MAX_IMAGE_PIXELS=None  # Work is contained by the guest memory/time budget.
        with Image.open(path) as source:
            source.seek(request.get('frame',0))
            im=ImageOps.exif_transpose(source).convert('RGB')
        original=list(im.size);crop=request.get('crop')
        if crop is not None:
            x,y,width,height=crop
            if x+width>im.width or y+height>im.height:raise ValueError('crop outside image')
            im=im.crop((x,y,x+width,y+height))
        side=request.get('max_side',2048);im.thumbnail((side,side))
        while True:
            out=io.BytesIO();im.save(out,format='PNG');data=out.getvalue()
            if len(data)<=IMAGE_BYTE_LIMIT:break
            im=im.resize((max(1,im.width*3//4),max(1,im.height*3//4)))
        result={'mime_type':'image/png','data':base64.b64encode(data).decode(),
                'inspection':{'path':str(path),'source_size':original,'crop':crop,
                  'frame':request.get('frame',0),'delivered_size':list(im.size),
                  'source_preserved':True,'orientation':'EXIF transpose then RGB; crop coordinates follow transpose',
                  'adaptation':'fit requested side and provider transport byte limit'}}
    else:raise ValueError('unsupported operation')
print(json.dumps(result))
'''
FILE_TOOL = FILE_TOOL.replace('IMAGE_BYTE_LIMIT', str(MAX_IMAGE_BYTES))


def tool(name,description,properties,required):
    return {'name':name,'description':description,'parameters':{
        'type':'object','properties':properties,'required':required,'additionalProperties':False}}


TOOLS=[
    tool('get_time','Query actual remaining development wall time without advancing physics or extending the deadline.',{},[]),
    tool('terminal','Execute an argv command inside the isolated guest.',
         {'argv':{'type':'array','items':{'type':'string'},'minItems':1}},['argv']),
    tool('read_file','Read a UTF-8 file slice. Byte offsets and next_offset support files of any workspace-sized length.',
         {'path':{'type':'string'},'offset':{'type':'integer','minimum':0},
          'limit':{'type':'integer','minimum':1,'maximum':32768}},['path']),
    tool('write_file','Write a UTF-8 file chunk. append=true extends large files; use terminal for bulk data. A chunk is at most 32768 UTF-8 bytes, not a whole-file limit.',
         {'path':{'type':'string'},'content':{'type':'string'},'append':{'type':'boolean'}},['path','content']),
    tool('edit_file','Replace exactly one occurrence in a workspace text file; returns an error if ambiguous.',
         {'path':{'type':'string'},'old':{'type':'string'},'new':{'type':'string'}},['path','old','new']),
    tool('list_files','Paginate sorted directory entries; use next_offset to continue.',
         {'path':{'type':'string'},'offset':{'type':'integer','minimum':0},
          'limit':{'type':'integer','minimum':1,'maximum':1024}},['path']),
    tool('inspect_image','Inspect common Pillow-supported image formats; preserve the original, optionally crop/select a frame, and adapt to the provider image envelope. Returned metadata records delivered pixels.',
         {'path':{'type':'string'},'mode':{'type':'string','enum':['native','shared']},
          'max_side':{'type':'integer','minimum':1,'maximum':2048},'frame':{'type':'integer','minimum':0},
          'crop':{'type':'array','items':{'type':'integer'},'minItems':4,'maxItems':4}},['path','mode']),
    tool('public_check','Validate packaging and checkpoint without correctness scores.',{},[]),
    tool('compact_context','Save a self-written memory summary to /work/memory/context-summary.md and '
         'replace completed conversation history with that summary. Include decisions, paths, tests, '
         'failures and next steps. Task instructions and current budgets are retained. '
         'Other memory files remain available through read_file. Call alone in a turn, after other '
         'tool results. Maximum 16384 UTF-8 bytes.',
         {'summary':{'type':'string'}},['summary']),
    tool('submit','Request final submission acceptance. Save the required submission files first. Validation rejection allows repair and resubmission before the deadline; checkpoints are not final.',
         {'summary':{'type':'string'}},['summary']),
]


def compile_action(name,args):
    if type(args) is not dict:raise ValueError('tool arguments must be an object')
    definitions={t['name']:t for t in TOOLS}
    if name not in definitions:raise ValueError('unknown tool')
    schema=definitions[name]['parameters']
    if not set(schema['required'])<=set(args) or set(args)-set(schema['properties']):
        raise ValueError('missing or unexpected tool arguments')
    for key,value in args.items():
        if key=='argv':
            if type(value) is not list or not value or any(type(a) is not str or '\0' in a for a in value):
                raise ValueError('invalid argv')
        elif key=='crop':
            if (type(value) is not list or len(value)!=4 or any(type(v) is not int or v<0 for v in value)
                    or value[2]==0 or value[3]==0):raise ValueError('crop requires nonnegative x/y and positive width/height')
        elif schema['properties'][key]['type']=='integer':
            if type(value) is not int or not schema['properties'][key].get('minimum',0)<=value<=schema['properties'][key].get('maximum',2**63-1):
                raise ValueError('integer argument out of range')
        elif schema['properties'][key]['type']=='boolean':
            if type(value) is not bool:raise ValueError('boolean argument required')
        elif type(value) is not str:raise ValueError('string argument required')
    if len(json.dumps(args).encode())>65536:
        raise ValueError('tool call exceeds transport window; split content into append chunks or use a terminal-created file')
    if name=='get_time':return {'type':'get_time'}
    if name=='terminal':return {'type':'exec','argv':args['argv']}
    if name=='public_check':return {'type':'checkpoint'}
    if name=='submit':return {'type':'finish','summary':args['summary'],'explicit':True}
    if name=='compact_context':
        if not args['summary'].strip() or len(args['summary'].encode())>16384:
            raise ValueError('compaction summary must contain 1–16384 UTF-8 bytes')
        return compile_action('write_file',{'path':'/work/memory/context-summary.md','content':args['summary']})
    if name=='inspect_image' and args['mode'] not in ('native','shared'):raise ValueError('invalid inspection mode')
    if name=='write_file' and len(args['content'].encode())>32768:raise ValueError('write exceeds tool bound')
    if name=='edit_file' and not args['old']:raise ValueError('old text cannot be empty')
    return {'type':'exec','argv':['python3','-c',FILE_TOOL,json.dumps({'kind':name,**args})]}
