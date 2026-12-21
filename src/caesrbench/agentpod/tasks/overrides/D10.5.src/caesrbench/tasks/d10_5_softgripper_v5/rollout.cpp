// Pinned MuJoCo 3.3.2 stepping loop: isothermal ideal-gas supply, valves and
// chambers (reversible compressible orifice flow, SI) coupled to the rod model.
#include <mujoco/mujoco.h>
#include <algorithm>
#include <cmath>
#include <cstring>

static constexpr double ATM=101325.0, RT=287.05*293.15, GAMMA=1.4;
static constexpr double V0=6e-06, B=1.2e-06, VS=4e-05;
static double flow(double a,double b,double area){
 if(a==b || area==0)return 0.0;
 double up=std::max(a,b),down=std::min(a,b);
 double r=std::max(down/up,std::pow(2/(GAMMA+1),GAMMA/(GAMMA-1)));
 double f=area*up*std::sqrt(2*GAMMA/(RT*(GAMMA-1))*std::max(0.0,std::pow(r,2/GAMMA)-std::pow(r,(GAMMA+1)/GAMMA)));
 return a>b?f:-f;
}
// state: mass[F], supply_mass, valves[2F], external_mass, pressure_work
extern "C" int rollout(const mjModel* m,mjData* d,int F,int N,const int* qi,const int* di,const int* si,
 double* state,const double* controls,int steps,int stride,double* out){
 if(F<1 || F>3 || N<3 || stride<1 || steps%stride)return -1;
 double* mass=state;double& supply=state[F];double* valves=state+F+1;
 double& ext=state[3*F+1];double& work=state[3*F+2];
 double dt=m->opt.timestep,pen=0.0;int row=0;
 double vol[3],pg[3],inlet[3],outlet[3];
 // Fixed numerical refresh schedule, independent of API batching/output stride.
 if(d->time==0)mj_forward(m,d);
 for(int k=0;k<=steps;k++){
  for(int f=0;f<F;f++){
   double sum=0;for(int j=0;j<N;j++)sum+=d->qpos[qi[f*N+j]];
   vol[f]=V0+B*sum;
   if(vol[f]<=0.1*V0 || mass[f]<=0 || !std::isfinite(vol[f]))return -2;
  }
  if(k%stride==0){
   mj_kinematics(m,d);
   double* r=out+row++*(m->nq+m->nv+3*F+7+3*F*N);
   *r++=d->time;
   std::memcpy(r,d->qpos,m->nq*sizeof(double));r+=m->nq;
   std::memcpy(r,d->qvel,m->nv*sizeof(double));r+=m->nv;
   std::memcpy(r,mass,F*sizeof(double));r+=F;*r++=supply;
   std::memcpy(r,valves,2*F*sizeof(double));r+=2*F;
   *r++=ext;*r++=work;*r++=pen;*r++=d->ncon;
   int warnings=0;for(int j=0;j<mjNWARNING;j++)warnings+=d->warning[j].number;
   *r++=warnings;
   for(int j=0;j<F*N;j++){std::memcpy(r,d->site_xpos+3*si[j],3*sizeof(double));r+=3;}
   pen=0;
  }
  if(k==steps)break;
  const double* u=controls+k*(2*F+3);
  d->ctrl[0]=u[2*F+1];d->ctrl[1]=u[2*F+2];
  double ps=supply*RT/VS,total_in=0,total_out=0;
  for(int f=0;f<F;f++){
   double a=1-std::exp(-dt/0.045);
   valves[2*f]+=(u[1+f]-valves[2*f])*a;
   valves[2*f+1]+=(u[1+F+f]-valves[2*f+1])*a;
   double pc=mass[f]*RT/vol[f];
   inlet[f]=flow(ps,pc,1.8e-08*valves[2*f]);
   outlet[f]=flow(pc,ATM,2.5e-08*valves[2*f+1]);
   total_in+=inlet[f];total_out+=outlet[f];
  }
  // Positive-displacement supply approximation with finite shutoff pressure.
  double qp=ATM/RT*5e-05*u[0]*std::max(0.0,1-(ps-ATM)/50000.0);
  supply+=(qp-total_in)*dt;ext+=(qp-total_out)*dt;
  if(supply<=0)return -3;
  std::fill(d->qfrc_applied,d->qfrc_applied+m->nv,0.0);
  for(int f=0;f<F;f++){
   mass[f]+=(inlet[f]-outlet[f])*dt;
   pg[f]=mass[f]*RT/vol[f]-ATM;
   for(int j=0;j<N;j++)d->qfrc_applied[di[f*N+j]]=pg[f]*B;
  }
  mj_step(m,d);
  for(int f=0;f<F;f++){
   double sum=0;for(int j=0;j<N;j++){
    double q=d->qpos[qi[f*N+j]];if(!std::isfinite(q) || std::abs(q)>1.5)return -4;sum+=q;
   }
   work+=pg[f]*(V0+B*sum-vol[f]);
  }
  for(int j=0;j<d->ncon;j++)pen=std::max(pen,-d->contact[j].dist);
  if(std::llround(d->time/dt)%400==0)mj_forward(m,d);
 }
 return 0;
}
