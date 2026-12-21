// Independently authored simplified baselines. No author response headers/code.
// MODE 0: shape-aware barrier and smoothed Coulomb friction.
// MODE 1: horizontal moving-plane approximation for cross-material contacts.
// MODE 2: one-way cross-material coupling (cloth held at previous geometry).
#include "plugin_abi.h"
#include <cuda_tool/cuda_tool.h>
#include <cmath>
#ifndef BASELINE_MODE
#define BASELINE_MODE 0
#endif
using namespace uipc;
using namespace uipc::backend::cuda;
namespace d52_simple {
template<int N> struct Local {double e; Vector3 g[N];Matrix3x3 h[N][N];};
template<int N> __device__ void clear(Local<N>& r){r.e=0;for(int a=0;a<N;a++){r.g[a].setZero();for(int b=0;b<N;b++)r.h[a][b].setZero();}}
__host__ __device__ double safe(double x){return fmax(x,1e-12);}
__host__ __device__ double unit(double x){return fmax(0.,fmin(1.,x));}
template<int N,int Kind> __host__ __device__ double radius(const double* t){
 if constexpr(N==2)return t[0]+t[1];
 if constexpr(N==3)return t[0]+(t[1]+t[2])/2;
 if constexpr(N==4 && Kind==0)return t[0]+(t[1]+t[2]+t[3])/3;
 if constexpr(N==4 && Kind==1)return (t[0]+t[1]+t[2]+t[3])/2;
}
// Positive gap barrier, zero value/slope at activation. Scale is explicitly
// based on disclosed stiffness and activation distance, not a fitted oracle.
__host__ __device__ void barrier(double gap,double dh,double k,double dt,double& e,double& g,double& h){
 e=g=h=0;if(gap>=dh)return;double q=safe(gap/dh),a=k*dh*dh*dh*dh*dt*dt;
 e=a*(-log(q)+q-1);g=a*(1-1/q)/dh;h=a/(q*q*dh*dh);
}
template<int N,int Kind> __host__ __device__ void weights(Vector3* p,double* w){
 if constexpr(N==2){w[0]=1;w[1]=-1;}
 if constexpr(N==3){Vector3 e=p[2]-p[1];double t=unit((p[0]-p[1]).dot(e)/fmax(e.squaredNorm(),1e-30));w[0]=1;w[1]=t-1;w[2]=-t;}
 if constexpr(N==4 && Kind==0){
  // Closest point on the finite triangle, including its edge/vertex regions.
  Vector3 ab=p[2]-p[1],ac=p[3]-p[1],ap=p[0]-p[1];double d1=ab.dot(ap),d2=ac.dot(ap),u=0,t=0;
  if(d1<=0 && d2<=0){}
  else {Vector3 bp=p[0]-p[2];double d3=ab.dot(bp),d4=ac.dot(bp);
   if(d3>=0 && d4<=d3)u=1;
   else {double vc=d1*d4-d3*d2;
    if(vc<=0 && d1>=0 && d3<=0)u=d1/fmax(d1-d3,1e-30);
    else {Vector3 cp=p[0]-p[3];double d5=ab.dot(cp),d6=ac.dot(cp);
     if(d6>=0 && d5<=d6)t=1;
     else {double vb=d5*d2-d1*d6;
      if(vb<=0 && d2>=0 && d6<=0)t=d2/fmax(d2-d6,1e-30);
      else {double va=d3*d6-d5*d4;
       if(va<=0 && d4-d3>=0 && d5-d6>=0){t=(d4-d3)/fmax((d4-d3)+(d5-d6),1e-30);u=1-t;}
       else {double inv=1/fmax(va+vb+vc,1e-30);u=vb*inv;t=vc*inv;}
      }
     }
    }
   }
  }
  w[0]=1;w[1]=u+t-1;w[2]=-u;w[3]=-t;
 }
 if constexpr(N==4 && Kind==1){
  Vector3 a=p[1]-p[0],b=p[3]-p[2],r=p[0]-p[2];double aa=a.dot(a),ab=a.dot(b),bb=b.dot(b),ar=a.dot(r),br=b.dot(r),det=aa*bb-ab*ab,u=0,t=0;
  if(aa<=1e-30)t=unit(br/fmax(bb,1e-30));
  else if(bb<=1e-30)u=unit(-ar/aa);
  else {if(det>1e-14*aa*bb)u=unit((ab*br-bb*ar)/det);t=(ab*u+br)/bb;if(t<0){t=0;u=unit(-ar/aa);}else if(t>1){t=1;u=unit((ab-ar)/aa);}}
  w[0]=1-u;w[1]=u;w[2]=t-1;w[3]=-t;
 }
}
template<int N,int K> double test_energy(Vector3* p,double thick=0){double w[N];weights<N,K>(p,w);Vector3 v=Vector3::Zero();for(int a=0;a<N;a++)v+=w[a]*p[a];double e,g,h;barrier(v.norm()-thick,.001,4e8,.00125,e,g,h);return e;}
template<int N,int K> bool check_gradient(Vector3* p,double thick=0){
 double w[N];weights<N,K>(p,w);Vector3 v=Vector3::Zero();for(int a=0;a<N;a++)v+=w[a]*p[a];double e,g,h;barrier(v.norm()-thick,.001,4e8,.00125,e,g,h);Vector3 n=v.normalized();
 for(int a=0;a<N;a++)for(int c=0;c<3;c++){double old=p[a](c),eps=1e-8;p[a](c)=old+eps;double plus=test_energy<N,K>(p,thick);p[a](c)=old-eps;double minus=test_energy<N,K>(p,thick);p[a](c)=old;double finite=(plus-minus)/(2*eps),analytic=w[a]*g*n(c);if(fabs(finite-analytic)>1e-10+fabs(analytic)*1e-5)return false;}return true;
}
template<int N,int Kind,bool Friction,class P,class X,class T,class IDs,class Table>
__device__ Local<N> response(int index,P pairs,X x,X prev,T thick,IDs ids,Table table,double dh,double dt,double eps){
 Local<N> out;clear(out);auto pair=pairs(index);Vector3 p[N],old[N];double w[N],wp[N],deriv[N];bool cross=false;
 int ca=ids(pair(0)),cb=ids(pair(N-1));
 for(int a=0;a<N;a++){p[a]=x(pair(a));old[a]=prev(pair(a));cross|=ids(pair(a))!=ca;}
 // Public scene explicitly assigns cloth=1, body=2, table=3.
 if constexpr(BASELINE_MODE==2)if(cross)for(int a=0;a<N;a++)if(ids(pair(a))==1)p[a]=old[a];
 weights<N,Kind>(old,wp);
 if constexpr(Friction || BASELINE_MODE==1)for(int a=0;a<N;a++)w[a]=wp[a];
 else weights<N,Kind>(p,w);
 Vector3 v=Vector3::Zero(),vold=Vector3::Zero();double thickness[N];
 for(int a=0;a<N;a++){v+=w[a]*p[a];vold+=wp[a]*old[a];thickness[a]=thick(pair(a));deriv[a]=w[a];}
 double radius=d52_simple::radius<N,Kind>(thickness);
 if constexpr(BASELINE_MODE==2)if(cross)for(int a=0;a<N;a++)if(ids(pair(a))==1)deriv[a]=0;
 Vector3 n;double gap;
 if constexpr(Friction){double d=sqrt(safe(vold.squaredNorm()));n=vold/d;gap=d-radius;}
 else {double d=sqrt(safe(v.squaredNorm()));n=v/d;gap=d-radius;}
 if constexpr(BASELINE_MODE==1)if(cross){n=Vector3(0,vold.y()>=0?1:-1,0);gap=(Friction?vold:v).dot(n)-radius;}
 double e,g,h;auto coeff=table(ca,cb);barrier(gap,dh,coeff.kappa,dt,e,g,h);
 Matrix3x3 block;Vector3 grad;
 if constexpr(Friction){
  Matrix3x3 tangent=Matrix3x3::Identity()-n*n.transpose();Vector3 displacement=Vector3::Zero();
  for(int a=0;a<N;a++)displacement+=w[a]*(p[a]-old[a]);
  Vector3 t=tangent*displacement;double smoothing=fmax(dt*eps,1e-9),s=sqrt(t.squaredNorm()+smoothing*smoothing),load=coeff.mu*fmax(-g,0.);
  out.e=load*(s-smoothing);grad=load*t/s;block=load*(tangent/s-t*t.transpose()/(s*s*s));
 }else {out.e=e;grad=g*n;block=h*n*n.transpose();}
 for(int a=0;a<N;a++){out.g[a]=deriv[a]*grad;for(int b=0;b<N;b++)out.h[a][b]=(deriv[a]*deriv[b])*block;}
 return out;
}
template<int N,int K,bool F,class P,class X,class T,class IDs,class Table,class E>
__global__ void energies(P p,X x,X old,T t,IDs ids,Table tab,double dh,double dt,double eps,E e){int i=blockIdx.x*blockDim.x+threadIdx.x;if(i<p.size())e(i)=response<N,K,F>(i,p,x,old,t,ids,tab,dh,dt,eps).e;}
template<int N,int K,bool F,class P,class X,class T,class IDs,class Table,class G,class H>
__global__ void derivatives(P p,X x,X old,T t,IDs ids,Table tab,double dh,double dt,double eps,G g,H h,bool only){
 int i=blockIdx.x*blockDim.x+threadIdx.x;if(i>=p.size())return;auto r=response<N,K,F>(i,p,x,old,t,ids,tab,dh,dt,eps);auto pair=p(i);
 for(int a=0;a<N;a++)g(i*N+a).write(pair(a),r.g[a]);
 if(!only){int k=i*N*(N+1)/2;for(int a=0;a<N;a++)for(int b=a;b<N;b++){int l=pair(a),v=pair(b);Matrix3x3 block=r.h[a][b];if(l>v){int q=l;l=v;v=q;block.transposeInPlace();}h(k++).write(l,v,block);}}
}
template<int N,int K,bool F,class I,class P,class E> void energy(I& i,P p,E e){if(p.size())energies<N,K,F><<<(p.size()+127)/128,128>>>(p,i.positions(),i.prev_positions(),i.thicknesses(),i.contact_element_ids(),i.contact_tabular(),i.d_hat(),i.dt(),i.eps_velocity(),e);}
template<int N,int K,bool F,class I,class P,class G,class H> void assemble(I& i,P p,G g,H h){if(p.size())derivatives<N,K,F><<<(p.size()+127)/128,128>>>(p,i.positions(),i.prev_positions(),i.thicknesses(),i.contact_element_ids(),i.contact_tabular(),i.d_hat(),i.dt(),i.eps_velocity(),g,h,i.gradient_only());}

template<bool F,class P,class X,class T,class IDs,class Table,class Normals>
__device__ Local<1> plane(int index,P pairs,X x,X old,T thick,IDs ids,Table table,Normals normals,Normals plane_positions,int offset,double dh,double dt,double eps){
 Local<1> out;clear(out);auto pair=pairs(index);int v=pair(0),hidx=pair(1);Vector3 n=normals(hidx),origin=plane_positions(hidx);auto coeff=table(ids(v),ids(offset+hidx));
 double gap=n.dot((F?old(v):x(v))-origin)-thick(v),e,g,h;barrier(gap,dh,coeff.kappa,dt,e,g,h);
 if constexpr(F){Matrix3x3 tangent=Matrix3x3::Identity()-n*n.transpose();Vector3 t=tangent*(x(v)-old(v));double smoothing=fmax(dt*eps,1e-9),s=sqrt(t.squaredNorm()+smoothing*smoothing),load=coeff.mu*fmax(-g,0.);out.e=load*(s-smoothing);out.g[0]=load*t/s;out.h[0][0]=load*(tangent/s-t*t.transpose()/(s*s*s));}
 else {out.e=e;out.g[0]=g*n;out.h[0][0]=h*n*n.transpose();}return out;
}
template<bool F,class P,class X,class T,class IDs,class Table,class Normals,class E>
__global__ void plane_energy(P p,X x,X old,T t,IDs ids,Table tab,Normals n,Normals pos,int off,double dh,double dt,double eps,E e){int j=blockIdx.x*blockDim.x+threadIdx.x;if(j<p.size())e(j)=plane<F>(j,p,x,old,t,ids,tab,n,pos,off,dh,dt,eps).e;}
template<bool F,class P,class X,class T,class IDs,class Table,class Normals,class G,class H>
__global__ void plane_assemble(P p,X x,X old,T t,IDs ids,Table tab,Normals n,Normals pos,int off,double dh,double dt,double eps,G g,H h,bool only){int j=blockIdx.x*blockDim.x+threadIdx.x;if(j>=p.size())return;auto r=plane<F>(j,p,x,old,t,ids,tab,n,pos,off,dh,dt,eps);int v=p(j)(0);g(j).write(v,r.g[0]);if(!only)h(j).write(v,v,r.h[0][0]);}
template<bool F,class I,class P> void pe(I& i,P p,HalfPlane* h){if(p.size())plane_energy<F><<<(p.size()+127)/128,128>>>(p,i.positions(),i.prev_positions(),i.thicknesses(),i.contact_element_ids(),i.contact_tabular(),h->normals(),h->positions(),i.half_plane_vertex_offset(),i.d_hat(),i.dt(),i.eps_velocity(),i.energies());}
template<bool F,class I,class P> void pa(I& i,P p,HalfPlane* h){if(p.size())plane_assemble<F><<<(p.size()+127)/128,128>>>(p,i.positions(),i.prev_positions(),i.thicknesses(),i.contact_element_ids(),i.contact_tabular(),h->normals(),h->positions(),i.half_plane_vertex_offset(),i.d_hat(),i.dt(),i.eps_velocity(),i.gradients(),i.hessians(),i.gradient_only());}
}
using namespace d52_simple;
extern "C" int candidate_math_test(){
 Vector3 pp[2]={Vector3(0,.0005,0),Vector3(0,0,0)};
 Vector3 pe[3]={Vector3(.03,.0005,0),Vector3(-.1,0,0),Vector3(.1,0,0)};
 Vector3 pt[4]={Vector3(.02,.0005,.02),Vector3(-.1,0,-.1),Vector3(.1,0,-.1),Vector3(0,0,.1)};
 Vector3 ee[4]={Vector3(-.1,0,0),Vector3(.1,0,0),Vector3(0,.0005,-.1),Vector3(0,.0005,.1)};
 if(!check_gradient<2,0>(pp))return 1;if(!check_gradient<3,0>(pe))return 2;if(!check_gradient<4,0>(pt))return 3;if(!check_gradient<4,1>(ee))return 4;
 pt[0]=Vector3(0,.0011,-.1002);if(!check_gradient<4,0>(pt,.0006))return 5;
 pe[0]=Vector3(-.1002,.0011,0);if(!check_gradient<3,0>(pe,.0006))return 6;
 Vector3 parallel[4]={Vector3(-.1,0,0),Vector3(.1,0,0),Vector3(-.05,.0011,.0002),Vector3(.15,.0011,.0002)};double w[4];weights<4,1>(parallel,w);Vector3 v=Vector3::Zero();for(int i=0;i<4;i++)v+=w[i]*parallel[i];if(fabs(v.norm()-sqrt(.0011*.0011+.0002*.0002))>1e-12)return 7;
 return 0;
}
extern "C" void candidate_sn_energy(SimplexNormalContact::EnergyInfo& i){energy<4,0,false>(i,i.PTs(),i.PT_energies());energy<4,1,false>(i,i.EEs(),i.EE_energies());energy<3,0,false>(i,i.PEs(),i.PE_energies());energy<2,0,false>(i,i.PPs(),i.PP_energies());}
extern "C" void candidate_sn_assemble(SimplexNormalContact::ContactInfo& i){assemble<4,0,false>(i,i.PTs(),i.PT_gradients(),i.PT_hessians());assemble<4,1,false>(i,i.EEs(),i.EE_gradients(),i.EE_hessians());assemble<3,0,false>(i,i.PEs(),i.PE_gradients(),i.PE_hessians());assemble<2,0,false>(i,i.PPs(),i.PP_gradients(),i.PP_hessians());}
extern "C" void candidate_sf_energy(SimplexFrictionalContact::EnergyInfo& i){energy<4,0,true>(i,i.friction_PTs(),i.friction_PT_energies());energy<4,1,true>(i,i.friction_EEs(),i.friction_EE_energies());energy<3,0,true>(i,i.friction_PEs(),i.friction_PE_energies());energy<2,0,true>(i,i.friction_PPs(),i.friction_PP_energies());}
extern "C" void candidate_sf_assemble(SimplexFrictionalContact::ContactInfo& i){assemble<4,0,true>(i,i.friction_PTs(),i.friction_PT_gradients(),i.friction_PT_hessians());assemble<4,1,true>(i,i.friction_EEs(),i.friction_EE_gradients(),i.friction_EE_hessians());assemble<3,0,true>(i,i.friction_PEs(),i.friction_PE_gradients(),i.friction_PE_hessians());assemble<2,0,true>(i,i.friction_PPs(),i.friction_PP_gradients(),i.friction_PP_hessians());}
extern "C" void candidate_pn_energy(VertexHalfPlaneNormalContact::EnergyInfo& i,HalfPlane* h){pe<false>(i,i.PHs(),h);}
extern "C" void candidate_pn_assemble(VertexHalfPlaneNormalContact::ContactInfo& i,HalfPlane* h){pa<false>(i,i.PHs(),h);}
extern "C" void candidate_pf_energy(VertexHalfPlaneFrictionalContact::EnergyInfo& i,HalfPlane* h){pe<true>(i,i.friction_PHs(),h);}
extern "C" void candidate_pf_assemble(VertexHalfPlaneFrictionalContact::ContactInfo& i,HalfPlane* h){pa<true>(i,i.friction_PHs(),h);}
