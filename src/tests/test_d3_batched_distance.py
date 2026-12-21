"""Exact batched nearest-surface parity, including pruning and chunk boundaries."""
import unittest
import numpy as np
from caesrbench.tasks.d3_common.bvh import Surface
from caesrbench.domains.d3_geometry import box,grid,surface_distance

class BatchedDistanceTests(unittest.TestCase):
 def check_mesh(self,mesh,points):
  tree=Surface(mesh,check_solid=False);scalar=np.array([tree.distance(p) for p in points])
  for size in (1,7,256):np.testing.assert_allclose(tree.distances(points,chunk_points=size),scalar,rtol=1e-12,atol=1e-12)
 def test_displaced_edges_and_faces(self):
  m=box([1,2,3]);p=np.r_[np.array(m['vertices']),[[0,0,1.5],[.5,0,0],[10,20,30],[0,0,0]],np.random.default_rng(91).normal(size=(25,3))]
  self.check_mesh(m,p)
 def test_dense_surface_and_bruteforce(self):
  x=np.linspace(-2,2,25);y=np.linspace(-1,1,21);m=grid(np.sin(x)[None,:]+np.cos(y)[:,None],[-2,2,-1,1]);p=np.random.default_rng(43).uniform([-2,-1,-2],[2,1,3],(31,3));self.check_mesh(m,p)
  np.testing.assert_allclose(Surface(m,check_solid=False).distances(p),surface_distance([m],p),rtol=1e-12,atol=1e-12)
 def test_degenerate_legacy_and_empty(self):
  m={'vertices':np.array([[0.,0,0],[1,0,0],[2,0,0]]),'triangles':np.array([[0,1,2]])};tree=Surface(m,check_solid=False)
  with np.errstate(divide='ignore',invalid='ignore'):self.check_mesh(m,np.array([[0.,0,1],[3,0,0]]))
  self.assertEqual(tree.distances(np.empty((0,3))).shape,(0,))
 def test_validation(self):
  tree=Surface(box([1,1,1]),check_solid=False)
  for p in ([[np.nan,0,0]],[1,2,3],[[0,0]]):
   with self.assertRaises(ValueError):tree.distances(p)
  with self.assertRaises(ValueError):tree.distances([[0,0,0]],chunk_points=0)
class GeometryCacheTests(unittest.TestCase):
 def test_changed_vertices_topology_and_bands_not_reused(self):
  from unittest.mock import patch
  from caesrbench.tasks.d3_construction import evaluation as e
  mesh={'vertices':np.array([[0.,0,0],[1,0,0],[1,1,0],[0,1,0]]),'triangles':np.array([[0,1,2],[0,2,3]])}
  changed={**mesh,'vertices':mesh['vertices']+[0,0,.1]}
  retopo={**mesh,'triangles':np.array([[0,1,3],[1,2,3]])}
  queries=[dict(query=dict(id=q,time=0.,controls={}),renders=[]) for q in ['a','b','c','d']]
  record=dict(task_id='D3.3',contract_sha256='same',blender='4.5.3',render_policy={},queries=queries)
  actual={q:{'main':m,'other':mesh} for q,m in zip(['a','b','c','d'],[mesh,{k:v.copy() for k,v in mesh.items()},changed,retopo])}
  reference={q:{'main':mesh,'other':mesh} for q in ['a','b','c','d']}
  with patch.object(e,'load_capture',side_effect=lambda p:(record,actual if p=='actual' else reference)),patch.object(e,'geometry_metrics',wraps=e.geometry_metrics) as measure:
   result=e.evaluate('actual','reference',samples=32,geometry_policy={'main':(.001,.01),'other':(.002,.02)})
  self.assertEqual(measure.call_count,4)
  main={r['query']:r['soft_fscore'] for r in result['geometry'] if r['region']=='main'}
  self.assertEqual(main['a'],main['b']);self.assertEqual(main['a'],1.);self.assertLess(main['c'],.001);self.assertEqual(main['d'],1.)

if __name__=='__main__':unittest.main()
