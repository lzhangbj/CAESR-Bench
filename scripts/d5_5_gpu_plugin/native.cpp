// PBD-only adapter. No SPH engine, fluid stepper, or built-in rigid contact law.
#include "PBDWrapper.h"
#include "interface.h"
#include "Utilities/Logger.h"
#include "Utilities/Timing.h"
INIT_LOGGING
INIT_TIMING
#include "Simulation/TimeManager.h"
#include "Simulation/Simulation.h"
#include <dlfcn.h>
#include <stdexcept>
#include <string>
#include <cmath>
static D55ContactFunction contact_fn=nullptr;
static void* contact_handle=nullptr;
static std::string last_error;
static unsigned long long calls[2]={0,0};
D55ContactResult d55_contact(const D55ContactQuery& q) {
 if(!contact_fn)throw std::runtime_error("Explicit contact plugin required");
 D55ContactResult r={};contact_fn(&q,&r);calls[q.phase]++;
 for(double x:r.cache)if(!std::isfinite(x))throw std::runtime_error("Nonfinite contact cache");
 for(double x:r.delta_velocity)if(!std::isfinite(x))throw std::runtime_error("Nonfinite contact velocity");
 for(double x:r.delta_omega)if(!std::isfinite(x))throw std::runtime_error("Nonfinite contact angular velocity");
 if(!std::isfinite(r.sum_impulses))throw std::runtime_error("Nonfinite contact impulse");
 return r;
}
extern "C" {
const char* d55_error(){return last_error.c_str();}
void* d55_create(const char* scene,const char* plugin) {
 try {
  if(!plugin||!*plugin)throw std::runtime_error("Explicit contact plugin path required");
  contact_handle=dlopen(plugin,RTLD_NOW|RTLD_LOCAL);if(!contact_handle)throw std::runtime_error(dlerror());
  contact_fn=(D55ContactFunction)dlsym(contact_handle,"d55_reference_contact");
  if(!contact_fn)throw std::runtime_error("Missing contact ABI symbol");
  auto* w=new PBDWrapper();w->readScene(scene,{});w->initModel(1./1600.);return w;
 }catch(const std::exception& e){last_error=e.what();return nullptr;}
}
int d55_count(void* handle){return ((PBDWrapper*)handle)->getSimulationModel().getRigidBodies().size();}
void d55_get(void* handle,double* out) {
 auto& rb=((PBDWrapper*)handle)->getSimulationModel().getRigidBodies();
 for(unsigned i=0;i<rb.size();i++) {
  auto* b=rb[i];auto* a=out+35*i;
  for(int k=0;k<3;k++){a[k]=b->getPosition()[k];a[3+k]=b->getVelocity()[k];a[6+k]=b->getAngularVelocity()[k];}
  for(int k=0;k<3;k++)for(int l=0;l<3;l++)a[9+3*k+l]=b->getRotationMatrix()(k,l);
  for(int k=0;k<4;k++)a[18+k]=b->getRotation().coeffs()[k];
  const Matrix3r R2=(b->getRotation()*b->getRotationMAT().inverse()).matrix();
  const Vector3r x=R2*b->getPositionInitial_MAT()+b->getPosition();
  const Matrix3r R=(b->getRotation()*b->getRotationMAT().inverse()*b->getRotationInitial()).matrix();
  for(int k=0;k<3;k++){a[22+k]=x[k];for(int l=0;l<3;l++)a[25+3*k+l]=R(k,l);}
  a[34]=b->getMass();
 }
}
int d55_set(void* handle,int i,const double* a) {
 auto& rb=((PBDWrapper*)handle)->getSimulationModel().getRigidBodies();if(i<0||i>=(int)rb.size())return 0;
 auto* b=rb[i];b->setPosition(Vector3r(a[0],a[1],a[2]));
 Quaternionr q(a[6],a[3],a[4],a[5]);b->setRotation(q);b->rotationUpdated();
 b->setVelocity(Vector3r(a[7],a[8],a[9]));b->setAngularVelocity(Vector3r(a[10],a[11],a[12]));
 b->getGeometry().updateMeshTransformation(b->getPosition(),b->getRotationMatrix());return 1;
}
int d55_step(void* handle,const double* force,double dt,double time) {
 try {
  auto* w=(PBDWrapper*)handle;auto& rb=w->getSimulationModel().getRigidBodies();
  for(unsigned i=5;i<rb.size();i++) {
   auto* b=rb[i];const double* a=force+6*i;
   b->getVelocity()+=(1./b->getMass())*Vector3r(a[0],a[1],a[2])*dt;
   b->getAngularVelocity()+=b->getInertiaTensorInverseW()*Vector3r(a[3],a[4],a[5])*dt;
  }
  PBD::TimeManager::getCurrent()->setTimeStepSize(dt);PBD::TimeManager::getCurrent()->setTime(time);
  w->timeStep();return 1;
 }catch(const std::exception& e){last_error=e.what();return 0;}
}
unsigned long long d55_contact_calls(int phase){return calls[phase];}
void d55_destroy(void* handle){delete (PBDWrapper*)handle;contact_fn=nullptr;if(contact_handle)dlclose(contact_handle);contact_handle=nullptr;}
}
