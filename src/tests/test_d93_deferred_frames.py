"""Exercise actual D9.3 physics and gateway with a counting image renderer."""
import unittest
import numpy as np
from caesrbench.tasks.d9_3_docking.interface import World
from caesrbench.tasks.c3_common.subgoal_gateway import Gateway

class Renderer:
    def __init__(self): self.calls=[]
    def sync(self,data): self.pose=data.xpos.copy()
    def render(self,names):
        self.calls.append((tuple(names),self.pose.copy()))
        return {n:(np.zeros((480,640,3),dtype=np.uint8),None) for n in names}
    def close(self): pass

class BatchRendering(unittest.TestCase):
    def test_only_returned_sample_renders_with_original_pose(self):
        w=World();r=Renderer();w._renderer=r
        g=Gateway(w,'D9.3',mode='policy',horizon=2400)
        g.observation();r.calls.clear()
        def execute(n):
            out=g.handle(dict(session_id=g.session_id,request_id=str(g.tick),op='execute',episode_id=g.episode_id,expected_tick=g.tick,actions=[{'pulse_s':[.02]+[0.]*11,'lock':[0]}]*n))
            self.assertTrue(out['ok'],out)
            return out
        execute(20)
        self.assertEqual(len(r.calls),1)
        self.assertEqual(set(r.calls[0][0]),{'left','right'})
        self.assertEqual(w.render_log[-1][0],20)
        execute(3);self.assertEqual(len(r.calls),1)
        # Independently advance to the next sensor time for the expected pose.
        ref=World(renderer=None)
        for _ in range(25): ref.step([.02]+[0.]*12)
        execute(4)
        self.assertEqual(len(r.calls),2)
        self.assertEqual(w.render_log[-1][0],25)
        np.testing.assert_allclose(r.calls[-1][1],ref.data.xpos,atol=1e-12)
        self.assertFalse(np.array_equal(r.calls[-1][1],w.data.xpos))
        obs=g.observation();self.assertEqual(len(r.calls),2)
        self.assertEqual(obs['cameras']['left']['tick'],25)
        self.assertFalse(obs['cameras']['left']['fresh'])
        w.reset();w.observe();self.assertEqual(len(r.calls),3)
        self.assertEqual(w.render_log[-1][0],0)
        w.close();ref.close()

if __name__=='__main__':unittest.main()
