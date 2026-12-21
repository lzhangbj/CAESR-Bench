"""Current dispatch must not revive the retired selected-track profile."""
import unittest
from caesrbench.tasks.registry import available_tasks, load_task


class D25DesignRetirementTests(unittest.TestCase):
    def test_registry_advertises_engineering_scene_design(self):
        records={r['task_id']:r for r in available_tasks()}
        self.assertEqual(records['D2.5']['profile'],'d2.5-direct-reconstruction-v2')
        self.assertEqual(records['D2.5']['status'],'engineering_implementation')
        self.assertFalse(records['D2.5']['benchmark_eligible'])
    def test_old_profile_cannot_dispatch_current_adapter(self):
        with self.assertRaisesRegex(ValueError,'unknown D2 profile'):
            load_task('D2.5',profile='d2.5-k-animation-v1-draft')
        self.assertEqual(load_task('D2.5').profile,'d2.5-direct-reconstruction-v2')
        with self.assertRaisesRegex(ValueError,'unknown D2 profile'):
            load_task('D2.5',profile='d2.5-traffic-scene-v2')
    def test_other_d2_dispatch_is_unchanged(self):
        for task_id in ('D2.1','D2.2','D2.3','D2.4'):
            self.assertEqual(load_task(task_id).task_id,task_id)


if __name__=='__main__':unittest.main()
