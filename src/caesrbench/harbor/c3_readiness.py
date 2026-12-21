"""Bounded trusted readiness reader with exact service lifetime checks."""

# Standalone guest code: no imports from controller packages or task science.
_PRELUDE = r'''import base64,hashlib,json,os,pathlib,stat,sys,time
p=pathlib.Path(sys.argv[1]);end=time.monotonic()+float(sys.argv[2]);limit=int(sys.argv[3])
identity=json.loads(sys.argv[4]) if len(sys.argv)>4 else None
def regular(path,maximum,tail=False):
 fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
 try:
  for part in path.parent.parts[1:]:
   child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
  item=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
  try:
   info=os.fstat(item)
   if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Service file is not regular/unlinked')
   if not tail and info.st_size>maximum:raise ValueError('Service metadata bound')
   offset=max(0,info.st_size-maximum) if tail else 0
   raw=os.pread(item,min(info.st_size,maximum),offset)
   return dict(bytes=info.st_size,offset=offset,sha256=hashlib.sha256(raw).hexdigest(),data=base64.b64encode(raw).decode())
  finally:os.close(item)
 finally:os.close(fd)
def lifetime():
 if identity is None:return None
 try:fields=pathlib.Path('/proc',str(identity['pid']),'stat').read_text().rpartition(')')[2].split()
 except FileNotFoundError:return 'gone'
 if int(fields[19])!=identity['start']:return 'reused'
 if fields[0]=='Z':return 'zombie'
 return None
if identity is not None:
 if (set(identity)!=set(('pid','start','label')) or type(identity['pid']) is not int or identity['pid']<=1
     or type(identity['start']) is not int or identity['start']<=0 or identity['label'] not in ('server','proxy')):
  raise ValueError('Exact service identity required')
'''

READ = _PRELUDE + r'''while True:
 reason=lifetime()
 if reason:
  evidence={}
  names=[identity['label']+'.log']
  if identity['label']=='server':names += ['renderer-startup/'+str(i)+suffix for i in range(4) for suffix in ('.json','.log')]
  for name in names:
   try:evidence[name]=regular(p.parent/name,65536 if name.endswith('.log') else 4096,True)
   except FileNotFoundError:continue
   except Exception as exc:evidence[name]={'refused':type(exc).__name__}
  print(json.dumps(dict(status='service_exited',reason=reason,identity=identity,evidence=evidence)));break
 try:raw=regular(p,limit)
 except FileNotFoundError:pass
 else:
  if lifetime():continue
  if identity is None:sys.stdout.buffer.write(base64.b64decode(raw['data'])+b'\n')
  else:print(json.dumps(dict(status='ready',value=raw)))
  break
 if time.monotonic()>=end:raise TimeoutError('Service readiness deadline')
 time.sleep(.1)
'''
