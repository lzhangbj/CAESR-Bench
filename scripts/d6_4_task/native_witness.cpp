// Maintainer-only bridge to original materials; never included in public support.
#include <UniaxialMaterial.h>
extern UniaxialMaterial *OPS_getUniaxialMaterial(int);
extern "C" {
void* clone_material(int tag) { return OPS_getUniaxialMaterial(tag)->getCopy(); }
void trial(void** ptr, int n, const double* strain, double* stress, double* tangent) {
 for(int i=0;i<n;i++){auto* m=(UniaxialMaterial*)ptr[i];m->setTrialStrain(strain[i],0);stress[i]=m->getStress();tangent[i]=m->getTangent();}
}
void commit(void** ptr,int n){for(int i=0;i<n;i++)((UniaxialMaterial*)ptr[i])->commitState();}
void revert(void** ptr,int n){for(int i=0;i<n;i++)((UniaxialMaterial*)ptr[i])->revertToLastCommit();}
void release(void** ptr,int n){for(int i=0;i<n;i++)delete (UniaxialMaterial*)ptr[i];}
}
