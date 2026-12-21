"""Diagnostic clocks only: never subtract overhead from the active budget."""
import time


class TimedAgent:
    def __init__(self, agent, report):
        self.agent, self.report = agent, report
        report['timing']={'model_and_harness_s':0.,'model_turns':0,
                         'note':'Model wait includes provider transport and harness processing; wall budget unchanged.'}

    def __getattr__(self, key):return getattr(self.agent,key)

    async def next_action(self,*args,**kwargs):
        begin=time.perf_counter()
        try:return await self.agent.next_action(*args,**kwargs)
        finally:
            self.report['timing']['model_and_harness_s']+=time.perf_counter()-begin
            self.report['timing']['model_turns']+=1


def instrument_world(world):
    counters={'physics_and_scoring_s':0.,'render_and_sensor_s':0.,'gateway_s':0.,'requests':0}
    for name,key in [('step','physics_and_scoring_s'),('observe','render_and_sensor_s')]:
        original=getattr(world,name,None)
        if original is None:
            counters[key]=None
            continue
        def measured(*args,_original=original,_key=key,**kwargs):
            begin=time.perf_counter()
            try:return _original(*args,**kwargs)
            finally:counters[_key]+=time.perf_counter()-begin
        setattr(world,name,measured)
    return counters
