"""Replacement design boundaries and honest release admission."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from caesrbench.tasks.d3_construction.contract import contract,validate_contract,validate_mapping,validate_queries,read_json,TASKS
from caesrbench.domains.construction_artifact import inspect_package,digest
from caesrbench.domains.construction_worker import validate_expression
from caesrbench.tasks.d3_construction.evaluation import geometry_metrics
from caesrbench.tasks.d3_construction.readiness import check


class ConstructionTests(unittest.TestCase):
    def test_five_designs_not_six_legacy_conditions(self):
        self.assertEqual(TASKS,('D3.1','D3.2','D3.3','D3.4','D3.5'))
        for task in TASKS:
            c=validate_contract(contract(task));self.assertFalse(c['benchmark_eligible'])
        with self.assertRaises(ValueError): contract('D3.5.2')

    def test_static_merged_mesh_regions_no_hierarchy(self):
        c=contract('D3.2');c['components']=['roof','walls']
        m=dict(version='d3-native-mapping-v2',task_id='D3.2',components={
            'roof':[dict(object='merged',polygons=[0,1])],'walls':[dict(object='merged',polygons=[2,3])]},controls={})
        validate_mapping(m,c)
        c['controls']={'edit':dict(min=0,max=1,default=0,unit='normalized')}
        with self.assertRaisesRegex(ValueError,'Static'): validate_contract(c)

    def test_no_control_aliases_or_executable_paths(self):
        c=contract('D3.5');c['controls']={k:dict(min=0,max=1,default=0,unit='normalized') for k in ['a','b']}
        target=dict(object='rig',data_path='["bend"]',index=None)
        m=dict(version='d3-native-mapping-v2',task_id='D3.5',components={},controls={'a':target,'b':target.copy()})
        with self.assertRaisesRegex(ValueError,'alias'):validate_mapping(m,c)
        m['controls']['b']['data_path']='__class__.__mro__'
        with self.assertRaisesRegex(ValueError,'data path'):validate_mapping(m,c)
        m['controls']['b']['data_path']='pose.bones["spine"].rotation_euler';m['controls']['b']['index']=1
        validate_mapping(m,c)

    def test_robot_queries_all_controls_fixed_time(self):
        c=contract('D3.3');c['controls']={'hip':dict(min=-1,max=1,default=0,unit='radians')}
        q=[dict(id='held-out',time=0,controls={'hip':.5})];validate_queries(q,c)
        q[0]['controls']={}
        with self.assertRaisesRegex(ValueError,'all controls'):validate_queries(q,c)
        q[0]['controls']={'hip':.5};q[0]['time']=1
        with self.assertRaises(ValueError):validate_queries(q,c)

    def test_finite_duplicate_json_and_driver_safety(self):
        for expr in ['sin(pi*x)*0.5','max(0,min(1,x))','x if x>0 else 0']:
            validate_expression(expr,['x'])
        for expr in ['__import__("os").system("true")','x.__class__','[x][0]','sum(x)','"a"']:
            with self.assertRaises(ValueError):validate_expression(expr,['x'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'v.json'
            for value in ['{"a":1,"a":2}','{"a":1e999}','{"a":NaN}']:
                p.write_text(value)
                with self.assertRaises(ValueError):read_json(p)

    def test_package_rejects_extra_files_links_and_tamper(self):
        from caesrbench.domains.construction_artifact import verify_receipt
        c=contract('D3.1')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'scene.blend').write_bytes(b'trusted fixture, not opened')
            (p/'summary.md').write_text('fixture')
            (p/'mapping.json').write_text(json.dumps(dict(version='d3-native-mapping-v2',task_id='D3.1',components={},controls={})))
            receipt,_=inspect_package(p,c);verify_receipt(p,c,receipt)
            (p/'summary.md').write_text('changed')
            with self.assertRaisesRegex(ValueError,'changed'):verify_receipt(p,c,receipt)
            (p/'injected.py').write_text('raise Exception()')
            with self.assertRaises(ValueError):inspect_package(p,c)

    def test_geometry_accepts_equivalent_tessellation_penalizes_translation(self):
        a=dict(vertices=np.array([[0,0,0],[1,0,0],[1,1,0],[0,1,0]],float),triangles=np.array([[0,1,2],[0,2,3]]))
        b=dict(vertices=a['vertices'],triangles=np.array([[0,1,3],[1,2,3]]))
        good=geometry_metrics(a,b,tolerance=1e-6,scale=.01,samples=32)
        self.assertAlmostEqual(good['soft_fscore'],1.)
        b=dict(b,vertices=b['vertices']+[0,0,.1])
        bad=geometry_metrics(a,b,tolerance=1e-6,scale=.01,samples=32)
        self.assertLess(bad['soft_fscore'],.001)

    def test_missing_release_evidence_never_admitted(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);case=root/'case';(case/'public').mkdir(parents=True);(case/'private').mkdir()
            (case/'public/scene_contract.json').write_text(json.dumps(contract('D3.4')))
            source=root/'source';source.mkdir();(source/'code.py').write_text('x=1')
            r=check(case,source)
            self.assertFalse(r['benchmark_eligible']);self.assertIn('agent_pilot:not_passed',r['blockers'])
            binding=r['binding'];(source/'code.py').write_text('x=2')
            self.assertNotEqual(check(case,source)['binding'],binding)


if __name__=='__main__':unittest.main()
