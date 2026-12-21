"""Public camera equations; no reference calibration or task-generator imports.

Image coordinates have their origin at the upper-left boundary. Pixel (i,j)
has center (i+0.5,j+0.5). Distortion order is k1,k2,k3,p1,p2.
Scalar routines need only the standard library; the renderer also uses the
same polynomial with NumPy arrays. All lengths are relative, never metres.
"""
import math


def distort(x, y, coefficients):
    k1,k2,k3,p1,p2=coefficients
    r2=x*x+y*y
    radial=1+r2*(k1+r2*(k2+r2*k3))
    slope=k1+r2*(2*k2+3*k3*r2)
    xd=x*radial+2*p1*x*y+p2*(r2+2*x*x)
    yd=y*radial+p1*(r2+2*y*y)+2*p2*x*y
    jxx=radial+2*x*x*slope+2*p1*y+6*p2*x
    jxy=2*x*y*slope+2*p1*x+2*p2*y
    jyy=radial+2*y*y*slope+6*p1*y+2*p2*x
    return xd,yd,jxx,jxy,jyy


def project(camera, x, y):
    xd,yd,*_=distort(x,y,camera['distortion'])
    return camera['fx']*xd+camera['skew']*yd+camera['cx'],camera['fy']*yd+camera['cy']


def distorted_ray(camera,u,v):
    yd=(v-camera['cy'])/camera['fy']
    return (u-camera['cx']-camera['skew']*yd)/camera['fx'],yd


def unproject(camera,u,v):
    """Invert one pixel on the orientation-preserving branch, or fail closed."""
    target_x,target_y=distorted_ray(camera,u,v)
    x,y=target_x,target_y
    for _ in range(80):
        xd,yd,a,b,c=distort(x,y,camera['distortion'])
        ex,ey=xd-target_x,yd-target_y
        if not all(math.isfinite(q) for q in (xd,yd,a,b,c)):
            raise ValueError('Camera distortion is nonfinite')
        determinant=a*c-b*b
        if a<=1e-10 or determinant<=1e-10:
            raise ValueError('Camera distortion folds or has a singular projection')
        if max(abs(ex),abs(ey))<1e-11:
            return x,y
        dx,dy=(c*ex-b*ey)/determinant,(a*ey-b*ex)/determinant
        scale=max(1,abs(dx),abs(dy))
        x-=dx/scale
        y-=dy/scale
    raise ValueError('Camera distortion inversion did not converge')


def _add(a,b):
    return a[0]+b[0],a[1]+b[1]


def _mul(a,b):
    values=[x*y for x in a for y in b]
    return min(values),max(values)


def _scale(a,b):
    return _mul(a,(b,b))


def _square(a):
    return (0 if a[0]<=0<=a[1] else min(a[0]**2,a[1]**2),max(a[0]**2,a[1]**2))


def certify_region(coefficients,bounds):
    """Conservatively certify a positive-definite Jacobian on a convex box.

    Interval subdivision rejects folded/ambiguous maps, including folds between
    sampled pixels. Uncertifiable/extreme maps fail, rather than selecting an
    arbitrary inverse branch. Include the optical axis in the certified box.
    """
    if coefficients==[0]*5:
        return
    k1,k2,k3,p1,p2=coefficients
    x0,x1,y0,y1=bounds
    pending=[(min(x0,0),max(x1,0),min(y0,0),max(y1,0),0)]
    visited=0
    while pending:
        x0,x1,y0,y1,depth=pending.pop()
        visited+=1
        if visited>8192:
            raise ValueError('Camera projection exceeds safe invertibility-check limits')
        x,y=(x0,x1),(y0,y1)
        xx,yy=_square(x),_square(y)
        r=_add(xx,yy)
        radial=_add((1,1),_mul(r,_add((k1,k1),_mul(r,_add((k2,k2),_scale(r,k3))))))
        slope=_add((k1,k1),_mul(r,_add((2*k2,2*k2),_scale(r,3*k3))))
        a=_add(radial,_add(_scale(_mul(xx,slope),2),_add(_scale(y,2*p1),_scale(x,6*p2))))
        c=_add(radial,_add(_scale(_mul(yy,slope),2),_add(_scale(y,6*p1),_scale(x,2*p2))))
        b=_add(_scale(_mul(_mul(x,y),slope),2),_add(_scale(x,2*p1),_scale(y,2*p2)))
        if a[0]>1e-8 and c[0]>1e-8 and a[0]*c[0]-max(abs(b[0]),abs(b[1]))**2>1e-8:
            continue
        if depth>=12:
            raise ValueError('Camera distortion cannot be certified as nonfolding')
        if x1-x0>=y1-y0:
            m=(x0+x1)/2
            pending.extend([(x0,m,y0,y1,depth+1),(m,x1,y0,y1,depth+1)])
        else:
            m=(y0+y1)/2
            pending.extend([(x0,x1,y0,m,depth+1),(x0,x1,m,y1,depth+1)])


def check_projection(camera,width=512,height=512):
    rays=[unproject(camera,width*i/8,height*j/8) for i in range(9) for j in range(9)]
    certify_region(camera['distortion'],(min(x for x,y in rays),max(x for x,y in rays),
                                       min(y for x,y in rays),max(y for x,y in rays)))


def inverse_grid(camera,width=512,height=512):
    """Return certified normalized rays at every output pixel center."""
    import numpy as np
    v,u=np.mgrid[:height,:width].astype(float)+.5
    tx,ty=distorted_ray(camera,u,v)
    x,y=tx.copy(),ty.copy()
    for _ in range(80):
        xd,yd,a,b,c=distort(x,y,camera['distortion'])
        determinant=a*c-b*b
        if not np.all(np.isfinite(determinant)) or np.any(a<=1e-10) or np.any(determinant<=1e-10):
            raise ValueError('Camera distortion folds or has a singular projection')
        ex,ey=xd-tx,yd-ty
        if max(float(np.max(np.abs(ex))),float(np.max(np.abs(ey))))<1e-11:
            certify_region(camera['distortion'],(float(x.min()),float(x.max()),float(y.min()),float(y.max())))
            return x,y
        dx,dy=(c*ex-b*ey)/determinant,(a*ey-b*ex)/determinant
        scale=np.maximum(1,np.maximum(np.abs(dx),np.abs(dy)))
        x-=dx/scale
        y-=dy/scale
    raise ValueError('Camera distortion inversion did not converge over output pixels')
