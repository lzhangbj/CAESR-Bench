import unittest

from caesrbench.runtime.stage_timing import StageClock


class StageClockTests(unittest.TestCase):
    def setUp(self):
        self.now = 0

    def clock(self):
        return self.now

    def test_setup_and_cleanup_do_not_consume_active_budget(self):
        stage = StageClock(300, clock=self.clock)
        self.now = 900  # scheduling, installation and generic CUDA warmup
        stage.start()
        self.assertEqual(stage.remaining(), 300)
        self.now = 1000
        stage.finish()
        self.now = 1300
        stage.cleaned()
        self.assertEqual(stage.report(), {
            'active_budget_seconds': 300, 'setup_seconds': 900,
            'active_seconds': 100, 'budget_exhausted': False,
            'cleanup_seconds': 300, 'cleanup_recorded': True})

    def test_expiry_is_not_reset_and_overrun_is_reported(self):
        stage = StageClock(300, clock=self.clock)
        stage.start()
        self.now = 300
        self.assertEqual(stage.remaining(), 0)
        self.assertTrue(stage.report()['budget_exhausted'])
        with self.assertRaises(RuntimeError):
            stage.start()
        self.now = 310
        stage.finish()
        self.assertEqual(stage.report()['active_seconds'], 310)

    def test_build_and_judge_have_independent_clocks(self):
        build = StageClock(300, clock=self.clock)
        build.start()
        self.now = 300
        build.finish()
        judge = StageClock(1200, clock=self.clock)
        self.now = 2000
        judge.start()
        self.assertEqual(judge.remaining(), 1200)

    def test_invalid_budgets_and_transitions(self):
        for budget in (True, None, '5', 0, -1, float('nan'), float('inf'), 86401):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                StageClock(budget)
        stage = StageClock(5, clock=self.clock)
        for operation in (stage.remaining, stage.finish, stage.cleaned):
            with self.assertRaises(RuntimeError):
                operation()
        stage.start()
        stage.finish()
        self.assertEqual(stage.remaining(), 0)
        with self.assertRaises(RuntimeError):
            stage.finish()
        stage.cleaned()
        with self.assertRaises(RuntimeError):
            stage.cleaned()
