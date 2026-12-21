// Same fixed-step forces as ContactWorld.thread_force in physics.py, executed without 500 Python crossings.
#include <mujoco/mujoco.h>
#include <cmath>
#include <algorithm>
#include <cstring>
static void cross(const double*a,const double*b,double*c){c[0]=a[1]*b[2]-a[2]*b[1];c[1]=a[2]*b[0]-a[0]*b[2];c[2]=a[0]*b[1]-a[1]*b[0];}
static void mul(const double*R,const double*x,double*y){for(int i=0;i<3;i++)y[i]=R[3*i]*x[0]+R[3*i+1]*x[1]+R[3*i+2]*x[2];}
static void tmul(const double*R,const double*x,double*y){for(int i=0;i<3;i++)y[i]=R[i]*x[0]+R[3+i]*x[1]+R[6+i]*x[2];}
extern "C" void advance(const mjModel*m,mjData*d,const double*K,const int*sq,const int*sv,const int*qa,const int*va,const double*targets,const double*limits,const double*kp,const double*kd,int bottle,int cap,double*state,int steps){
 const double pi=3.14159265358979323846, lead=.006/(2*pi);
 for(int step=0;step<steps;step++){
  mju_zero(d->qfrc_applied,m->nv);mju_zero(d->xfrc_applied,6*m->nbody);
  for(int i=0;i<64;i++){double f=0;for(int j=0;j<64;j++)f-=K[64*i+j]*d->qpos[sq[j]];d->qfrc_applied[sv[i]]=f-.20*d->qvel[sv[i]];}
  for(int i=0;i<m->nu;i++)d->ctrl[i]=std::clamp(kp[i]*(targets[i]-d->qpos[qa[i]])-kd[i]*d->qvel[va[i]]+d->qfrc_bias[va[i]],-limits[i],limits[i]);
  const double*R=d->xmat+9*bottle;const double*C=d->xmat+9*cap;const double*pb=d->xpos+3*bottle;const double*pc=d->xpos+3*cap;
  double delta[3],rel[3],Q[9];for(int i=0;i<3;i++)delta[i]=pc[i]-pb[i];tmul(R,delta,rel);
  for(int i=0;i<3;i++)for(int j=0;j<3;j++)Q[3*i+j]=R[i]*C[j]+R[3+i]*C[3+j]+R[6+i]*C[6+j];
  double yaw=std::atan2(Q[3],Q[0]);state[0]+=std::fmod(std::fmod(yaw-state[1]+pi,2*pi)+2*pi,2*pi)-pi;state[1]=yaw;
  double lift=rel[2]-.186,vb[6],vc[6];mj_objectVelocity(m,d,mjOBJ_BODY,bottle,vb,0);mj_objectVelocity(m,d,mjOBJ_BODY,cap,vc,0);
  double rb[3],rc[3],wb[3],wc[3],wdelta[3],vel[3],v[3],omega[3],om[3];
  for(int i=0;i<3;i++){rb[i]=pb[i]-d->xipos[3*bottle+i];rc[i]=pc[i]-d->xipos[3*cap+i];omega[i]=vc[i]-vb[i];}
  cross(vb,rb,wb);cross(vc,rc,wc);cross(vb,delta,wdelta);
  for(int i=0;i<3;i++)vel[i]=vc[3+i]+wc[i]-vb[3+i]-wb[i]-wdelta[i];tmul(R,vel,v);tmul(R,omega,om);
  double spin=om[2],force[3]={0,0,0},torque[3]={0,0,0},flank=0,friction=0,gap=lift-lead*state[0];
  bool engaged=lift>-.003&&lift<.0135&&std::hypot(rel[0],rel[1])<.008&&Q[8]>.96;
  if(engaged){
   double speed=v[2]-lead*spin;
   if(gap>.0001)flank=-std::max(0.,18000*(gap-.0001)+2*speed);
   else if(gap<-.0001)flank=std::max(0.,18000*(-gap-.0001)-2*speed);
   force[2]+=flank;torque[2]-=lead*flank;
   double sliding=.029*spin+lead/.029*v[2];friction=-.18*std::abs(flank)*std::tanh(sliding/.0003);
   torque[2]+=.029*friction;force[2]+=lead/.029*friction;
   for(int k=0;k<2;k++){double excess=std::max(std::abs(rel[k])-.0003,0.);if(excess>0)force[k]=-std::copysign(std::max(0.,12000*excess+std::copysign(1.,rel[k])*v[k]),rel[k]);}
   torque[0]+=5*Q[5]-.02*om[0];torque[1]-=5*Q[2]+.02*om[1];
   if(lift<-.0001)force[2]+=std::max(0.,25000*(-lift-.0001)-2*v[2]);
  }
  double fw[3],tw[3],lever[3],leverarm[3];mul(R,force,fw);mul(R,torque,tw);
  for(int body:{cap,bottle}){
   double sign=body==cap?1.:-1.;for(int i=0;i<3;i++)lever[i]=pc[i]-d->xipos[3*body+i];cross(lever,fw,leverarm);
   for(int i=0;i<3;i++){d->xfrc_applied[6*body+i]+=sign*fw[i];d->xfrc_applied[6*body+3+i]+=sign*(tw[i]+leverarm[i]);}
  }
  state[2]=lift;state[3]=flank;state[4]=friction;state[5]=gap;state[6]=engaged;
  for(int i=0;i<3;i++){state[7+i]=fw[i];state[10+i]=tw[i];}
  mj_step(m,d);
 }
}
