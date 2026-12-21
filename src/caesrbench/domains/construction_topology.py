"""Public, reference-free checks for a two-opening manifold garment."""
from collections import defaultdict
import numpy as np


def boundary_loops(mesh):
    f=np.asarray(mesh['triangles']);v=np.asarray(mesh['vertices'])
    if f.ndim!=2 or f.shape[1]!=3 or not len(f) or f.min()<0 or f.max()>=len(v):
        raise ValueError('Invalid garment triangles')
    if np.any(np.diff(np.sort(f,axis=1),axis=1)==0):
        raise ValueError('Repeated vertex in garment face')
    edges=np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]])
    unique,inverse,counts=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
    if np.any(counts>2) or len(np.unique(f))!=len(v):
        raise ValueError('Nonmanifold or unused garment points')
    orientations=np.bincount(inverse,weights=np.where(edges[:,0]<edges[:,1],1,-1))
    if np.any(orientations[counts==2]!=0):raise ValueError('Inconsistent surface orientation')
    graph=defaultdict(set);boundary=defaultdict(set);links=defaultdict(lambda:defaultdict(set))
    for a,b in unique:graph[int(a)].add(int(b));graph[int(b)].add(int(a))
    for a,b in unique[counts==1]:boundary[int(a)].add(int(b));boundary[int(b)].add(int(a))

    def reached(adjacency,start):
        seen={start};stack=[start]
        while stack:
            for nxt in adjacency[stack.pop()]:
                if nxt not in seen:seen.add(nxt);stack.append(nxt)
        return seen

    if len(reached(graph,0))!=len(v):raise ValueError('Disconnected dress')
    if not boundary or any(len(x)!=2 for x in boundary.values()):
        raise ValueError('Dress boundary must be simple loops')
    for a,b,c in f.tolist():
        for center,x,y in ((a,b,c),(b,c,a),(c,a,b)):
            links[center][x].add(y);links[center][y].add(x)
    for center,link in links.items():
        degrees=[len(x) for x in link.values()]
        connected=len(reached(link,next(iter(link))))==len(link)
        valid=(degrees.count(1)==2 and all(d in (1,2) for d in degrees)) if center in boundary else all(d==2 for d in degrees)
        if not connected or not valid:raise ValueError('Nonmanifold garment vertex: '+str(center))
    seen=set();loops=[]
    for start in boundary:
        if start in seen:continue
        loop=[];previous=None;node=start
        while node not in seen:
            seen.add(node);loop.append(node)
            nxt=next(n for n in sorted(boundary[node]) if n!=previous)
            previous,node=node,nxt
        if node!=start:raise ValueError('Non-simple boundary')
        loops.append(np.array(loop,dtype=int))
    if len(loops)!=2:raise ValueError('Exactly neck and hem openings required')
    return sorted(loops,key=lambda ids:v[ids,2].mean())
