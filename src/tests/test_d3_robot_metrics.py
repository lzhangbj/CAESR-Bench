"""Topology-independent reference validity for D3.3."""
import unittest
import numpy as np
from caesrbench.tasks.d3_construction.robot_metrics import surface_moments


class RobotMetricsTests(unittest.TestCase):
    def square(self):
        return {'vertices':np.array([[0.,0,0],[1,0,0],[1,1,0],[0,1,0]]),'triangles':np.array([[0,1,2],[0,2,3]])}

    def test_moments_accept_equivalent_tessellation(self):
        a=self.square();b={**a,'triangles':np.array([[0,1,3],[1,2,3]])}
        ma=surface_moments(a);mb=surface_moments(b)
        for key in ma:np.testing.assert_allclose(ma[key],mb[key],atol=1e-14)
        np.testing.assert_allclose(ma['centroid'],[.5,.5,0]);np.testing.assert_allclose(np.diag(ma['covariance']),[1/12,1/12,0])


if __name__=='__main__':unittest.main()
