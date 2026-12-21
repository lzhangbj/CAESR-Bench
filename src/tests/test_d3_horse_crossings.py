"""Geometric controls for transverse crossing length, not implementation mirrors."""
import numpy as np
import pytest
from caesrbench.tasks.d3_construction.horse_crossings import measure


def box():
    return dict(vertices=np.array([[0.,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,1],[1,0,1],[1,1,1],[0,1,1]]),
        triangles=np.array([[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]]))


def combine(a,b):
    return dict(vertices=np.concatenate([a['vertices'],b['vertices']]),triangles=np.concatenate([a['triangles'],b['triangles']+len(a['vertices'])]))


def refine(m):
    v=m['vertices'];f=m['triangles'];ids=np.arange(len(v),len(v)+len(f))
    return dict(vertices=np.concatenate([v,v[f].mean(1)]),triangles=np.concatenate([np.c_[f[:,i],f[:,(i+1)%3],ids] for i in range(3)]))


def planes(aligned=False):
    a=dict(vertices=np.array([[-1.,-1,0],[1,-1,0],[1,1,0],[-1,1,0]]),triangles=np.array([[0,1,2],[0,2,3]]))
    b=dict(vertices=np.array([[0.,-1,-1],[0,1,-1],[0,1,1],[0,-1,1]]),triangles=a['triangles'].copy())
    if aligned:
        # Intersection lies on both tessellation diagonals, yet crosses sheets.
        a['vertices']=np.array([[-1.,-1,0],[0,-1,0],[1,-1,0],[-1,1,0],[0,1,0],[1,1,0]])
        a['triangles']=np.array([[0,1,4],[0,4,3],[1,2,5],[1,5,4]])
    return combine(a,b)


@pytest.mark.parametrize('aligned',[False,True])
def test_exact_crossing_length_survives_refinement_and_seams(aligned):
    m=planes(aligned)
    for _ in range(4):
        result=measure(m,2.)
        assert result['status'].startswith('measured')
        assert result['curve_length_m']==pytest.approx(2.,abs=1e-7)
        m=refine(m)
    seam=dict(vertices=m['vertices'][m['triangles']].reshape(-1,3),triangles=np.arange(len(m['triangles'])*3).reshape(-1,3))
    assert measure(seam,2.)['curve_length_m']==pytest.approx(2.,abs=1e-7)


def test_diagonal_flip_order_winding_rigid_transform_and_scale():
    m=planes();m['triangles']=np.array([[0,1,3],[1,2,3],[4,5,7],[5,6,7]])
    angle=.37;r=np.array([[np.cos(angle),-np.sin(angle),0],[np.sin(angle),np.cos(angle),0],[0,0,1]])
    for scale in [.01,1.,100.]:
        n=dict(vertices=(m['vertices']@r.T+[2.3,-1.7,.21])*scale,triangles=m['triangles'][::-1,::-1])
        assert measure(n,2*scale)['length_fraction']==pytest.approx(1.,abs=1e-7)


@pytest.mark.parametrize('offset,expected',[(1.,0.),(1.01,0.),(.25,4.5)])
def test_boxes_contact_separation_and_penetration(offset,expected):
    a=box();b=box();b['vertices']+=offset
    m=combine(a,b)
    for _ in range(3):
        assert measure(m,2.)['curve_length_m']==pytest.approx(expected,abs=1e-7)
        m=refine(m)


def test_face_contact_coplanar_and_containment_are_excluded():
    a=box();b=box();b['vertices']+=[1,0,0]
    assert measure(combine(a,b),2.)['curve_length_m']==0.
    b=box();b['vertices']=b['vertices']*.3+.3
    assert measure(combine(a,b),2.)['curve_length_m']==0.
    m=planes();m['vertices'][4:,0]=m['vertices'][4:,2];m['vertices'][4:,2]=0.
    assert measure(m,2.)['curve_length_m']==0.


def test_tangent_edge_does_not_count_as_crossing():
    m=planes(True);m['vertices'][4:,2]=np.abs(m['vertices'][4:,2])
    # A cleaner tangent: one sheet ends on the interior of the other.
    a=dict(vertices=np.array([[-1.,-1,0],[1,-1,0],[1,1,0],[-1,1,0]]),triangles=np.array([[0,1,2],[0,2,3]]))
    b=dict(vertices=np.array([[0.,-1,0],[0,1,0],[0,1,1],[0,-1,1]]),triangles=a['triangles'])
    assert measure(combine(a,b),2.)['curve_length_m']==0.


def test_budget_and_invalid_input_fail_closed():
    for kwargs in [dict(max_faces=1),dict(max_pairs=1)]:
        d=measure(planes(),2.,**kwargs)
        assert d['status'].startswith('unresolved') and d['length_fraction'] is None
    m=planes();m['vertices'][:]=0
    assert measure(m,2.)['status']=='unresolved_collapsed_surface'
    m=planes();m['vertices'][0]=np.nan
    with pytest.raises(ValueError):measure(m,2.)


def test_common_vertex_does_not_hide_crossing_elsewhere():
    m=dict(vertices=np.array([[0.,0,0],[1,0,0],[0,1,0],[.5,.5,-1],[.5,.5,1]]),triangles=np.array([[0,1,2],[0,3,4]]))
    for _ in range(3):
        assert measure(m,2.)['curve_length_m']==pytest.approx(2**-.5,abs=1e-8)
        m=refine(m)
