"""Controlled topology alternatives and localized structural defects; no native runs."""
import unittest
from unittest.mock import patch
import numpy as np
from caesrbench.tasks.d3_construction.structural_metrics import local_structure,self_crossings,structural_diagnostics


def box():
    return {'vertices':np.array([[0.,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,1],[1,0,1],[1,1,1],[0,1,1]]),
        'triangles':np.array([[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],
                              [1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]])}


def retessellate(mesh):
    v=mesh['vertices'];f=mesh['triangles'];centers=v[f].mean(1);ids=np.arange(len(v),len(v)+len(f))
    return {'vertices':np.concatenate([v,centers]),'triangles':np.concatenate([np.c_[f[:,i],f[:,(i+1)%3],ids] for i in range(3)])}


class StructuralMetricTests(unittest.TestCase):
    def test_cache_requires_exact_actual_and_reference_geometry(self):
        reference=box();changed=box();changed['vertices'][0,2]=.2
        states={'q0':{'body':reference},'q1':{'body':box()},'q2':{'body':changed}}
        targets={q:{'body':reference} for q in states}
        with patch('caesrbench.tasks.d3_construction.structural_metrics.local_structure',wraps=local_structure) as measured:
            result=structural_diagnostics(states,targets)
        self.assertEqual(measured.call_count,2)
        self.assertEqual(len(result['rows']),3)
        self.assertEqual(result['rows'][0]['errors'],result['rows'][1]['errors'])
        self.assertGreater(result['rows'][2]['errors']['profile_area_l1_fraction'],0.)
        targets['q1']={'body':changed}
        with patch('caesrbench.tasks.d3_construction.structural_metrics.local_structure',wraps=local_structure) as measured:
            structural_diagnostics(states,targets)
        self.assertEqual(measured.call_count,3)

    def test_exact_retessellation_and_vertex_seams_are_valid(self):
        reference=box();changed=retessellate(reference)
        for mesh in [changed,{'vertices':changed['vertices'][changed['triangles']].reshape(-1,3),
                             'triangles':np.arange(len(changed['triangles'])*3).reshape(-1,3)}]:
            result=local_structure(mesh,reference,policy={'connectivity':True,'oriented':True})
            for error in result['errors'].values():self.assertLess(error,1e-12)
            self.assertEqual(result['connectivity']['actual']['components'],1)
            self.assertTrue(result['outward_winding']['actual_closed'])

    def test_local_dent_visible_in_profiles_without_global_bounds_change(self):
        reference=retessellate(box());actual={**reference,'vertices':reference['vertices'].copy()}
        actual['vertices'][8,2]=.4
        np.testing.assert_equal(actual['vertices'].min(0),reference['vertices'].min(0))
        np.testing.assert_equal(actual['vertices'].max(0),reference['vertices'].max(0))
        result=local_structure(actual,reference)
        self.assertGreater(result['errors']['profile_area_l1_fraction'],.005)
        self.assertGreater(result['errors']['profile_normal_tensor_l1'],.005)

    def test_stretch_and_collapse_are_measured(self):
        reference=box()
        stretch=local_structure({**reference,'vertices':reference['vertices']*[1.2,1,1]},reference)
        collapsed=local_structure({**reference,'vertices':reference['vertices']*[1,1,0]},reference)
        self.assertGreater(stretch['errors']['profile_area_l1_fraction'],.05)
        self.assertGreater(collapsed['actual_degenerate_faces'],0)
        self.assertLess(collapsed['area_ratio'],.5)

    def test_detached_face_changes_component_mass_and_profiles(self):
        reference=box();v=reference['vertices'];f=reference['triangles'].copy();top=f[2:4].copy()
        f[2:4]=np.arange(len(v),len(v)+6).reshape(-1,3)
        actual={'vertices':np.concatenate([v,v[top].reshape(-1,3)+[0,0,.2]]),'triangles':f}
        result=local_structure(actual,reference,policy={'connectivity':True})
        self.assertEqual(result['connectivity']['actual']['components'],2)
        self.assertGreater(result['errors']['component_area_l1_fraction'],.3)
        self.assertGreater(result['errors']['profile_area_l1_fraction'],.1)

    def test_winding_only_enforced_when_explicit(self):
        reference=box();inverted={**reference,'triangles':reference['triangles'][:,[0,2,1]]}
        ordinary=local_structure(inverted,reference)
        self.assertLess(ordinary['errors']['profile_normal_tensor_l1'],1e-12)
        oriented=local_structure(inverted,reference,policy={'oriented':True})
        self.assertGreater(oriented['errors']['oriented_profile_l1'],.1)
        self.assertEqual(oriented['outward_winding']['actual_negative_components'],1)
        self.assertEqual(oriented['outward_winding']['reference_negative_components'],0)

    def test_strict_crossing_and_budget_not_misreported_as_clear(self):
        vertices=np.array([[-1.,-1,0],[1,-1,0],[0,1,0],[0,-.5,-1],[0,-.5,1],[.5,.5,.3]])
        mesh={'vertices':vertices,'triangles':np.arange(6).reshape(-1,3)}
        result=self_crossings(mesh)
        self.assertFalse(result['passed']);self.assertGreater(result['crossed_surface_area_fraction'],0)
        duplicated={'vertices':np.concatenate([vertices,vertices+[.01,0,0]]),
                    'triangles':np.arange(12).reshape(-1,3)}
        bounded=self_crossings(duplicated,policy={'max_crossing_pairs':1})
        self.assertEqual(bounded['status'],'unresolved_pair_budget');self.assertFalse(bounded['passed'])
        self.assertTrue(self_crossings(retessellate(box()))['passed'])

    def test_balanced_state_region_report_and_invalid_policy(self):
        reference={'q':{'small':box(),'large':box()}}
        report=structural_diagnostics(reference,reference)
        self.assertEqual(report['mean_errors']['profile_area_l1_fraction'],0.)
        with self.assertRaises(ValueError):local_structure(box(),box(),policy={'bins':1000})
        with self.assertRaises(ValueError):local_structure(box(),box(),policy={'unexpected':True})


if __name__=='__main__':unittest.main()
