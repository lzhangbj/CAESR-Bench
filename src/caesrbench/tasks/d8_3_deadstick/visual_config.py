"""Pure data: detailed-v1 rigid camera mounts and static surveyed ground paint."""
VERSION='d83-detailed-v1-dirt-roads'
CAMERAS={'forward':((.72,0,.48),(1,0,-.18)), 'downward':((.55,0,-.56),(.25,0,-1))}
LANDMARKS=[{'id':f'{chr(65+i)}{j+1}','north_m':x,'east_m':y}
           for i,x in enumerate((-1400,-1000,-600,-200,200,600,1000))
           for j,y in enumerate((-1000,-600,-200,200,600,1000))]

