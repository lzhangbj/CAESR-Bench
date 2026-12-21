"""Native two-camera worker; same asset and lighting as review renderer."""
import json,sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from blender_scene import NaturalScene
world=NaturalScene(('forward','downward'))
file_format=os.environ.get('D83_RGB_FORMAT','BMP')
assert file_format in ('BMP','PNG')
world.scene.render.image_settings.file_format=file_format
world.scene.render.image_settings.color_mode='RGB'
output=Path(sys.argv[sys.argv.index('--')+1]);output.mkdir(parents=True,exist_ok=True)
print('D83_READY',flush=True)
for line in sys.stdin:
    try:
        request=json.loads(line)
        if request.get('close'):break
        world.pose(request['state'])
        for name in request['cameras']:world.render(name,output/(name+'.'+file_format.lower()))
        print('D83_DONE'+(' '+request['request_id'] if 'request_id' in request else ''),flush=True)
    except Exception as exc:print('D83_ERROR '+repr(exc),flush=True)
