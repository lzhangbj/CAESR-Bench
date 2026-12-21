"""Small private observation-source records for annotation regression tests."""
import numpy as np
from caesrbench.domains.animation_capture import asset_digest


def fixture(task='D2.5'):
    scene={'version':'mesh-capture-v1-dev','meshes':[{'vertices':[[-.5,-.5,0],[.5,-.5,0],[0,.5,0]],'triangles':[[0,1,2]],'normals':[[[0,0,1]]*3],'materials':[0]}], 'materials':[{'color':[.5,.5,.5],'roughness':.5,'metallic':0}], 'lights':[],'environment':{'color':[1,1,1],'strength':1},'cameras':[]}
    asset={'scene':scene};asset['sha256']=asset_digest(asset)
    roles={'D2.3':['left_hand','right_hand','object'],'D2.4':['person','person'],'D2.5':['vehicle']*3}[task]
    targets=[{'target_id':'t%d'%i,'asset_id':'a','role':r} for i,r in enumerate(roles)]
    refs={}
    for i,role in enumerate(roles):
        ref={'times':[.25,.75],'translations':[[i*2,0,4]]*2,'quaternions':[[1,0,0,0]]*2,'support':[True,True]}
        if role in ('left_hand','right_hand','person'):
            ref.update(joints=[[[i*2-.5,-.5,4]]]*2,joint_support=[[True]]*2,joint_regressor=[[1,0,0]])
        if role=='object':ref['hinge']={'joint':'hinge','values':[0,0]}
        refs['t%d'%i]=ref
    camera={'fx':20,'fy':20,'cx':16,'cy':16,'skew':0,'distortion':[0]*5,'width':32,'height':32,'world_from_camera':np.eye(4).tolist()}
    data={'version':'d2-real-case-v1','task_id':task,'assets':{'a':asset},'contract':{'interval':[0,1],'targets':targets},'cameras':{'c0':camera},'observations':[{'path':'first.png','camera_id':'c0','time':0},{'path':'last.png','camera_id':'c0','time':1}],
          'references':{'targets':refs,'views':[],'withheld_times':[.25,.75]},'provenance':{'dataset':{'D2.3':'ARCTIC','D2.4':'Harmony4D','D2.5':'Waymo Perception'}[task],'release':'fixture','access':'synthetic fixture','source_hashes':{'first.png':'placeholder','last.png':'placeholder'},'conversion':'identity fixture','split_group':'fixture','fixture':True,'asset_evidence_ids':['asset_a'],'scoring_evidence_ids':['frame_b']}}
    def state(t):
        out={}
        for i,target in enumerate(targets):
            p=[i*2,0,4]
            out[target['target_id']]={'translation':p,'quaternion':[1,0,0,0],'joints':{'hinge':0},'vertices':(np.array(scene['meshes'][0]['vertices'])+p).tolist()}
        return {'targets':out}
    return data,state
