import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from gpt_g1.desk_pair_task import SharedRecordingClient, PairSession


class PairTests(unittest.TestCase):
    def test_one_recorder_across_both_tasks(self):
        client=Mock()
        client.call.return_value={'state':'recording','started_unix_s':1.}
        shared=SharedRecordingClient(client,Path('/tmp/pair'))
        shared.arm()
        shared.call('arm_video_recording',{'directory':'/tmp/child1'})
        checkpoint=shared.call('stop_video_recording')
        self.assertTrue(checkpoint['shutdown_deferred'])
        shared.call('arm_video_recording',{'directory':'/tmp/child2'})
        shared.call('stop_video_recording')
        self.assertEqual(sum(c.args[0]=='stop_video_recording' for c in client.call.call_args_list),0)
        shared.close_recording();shared.close_recording()
        self.assertEqual(sum(c.args[0]=='arm_video_recording' for c in client.call.call_args_list),1)
        self.assertEqual(sum(c.args[0]=='stop_video_recording' for c in client.call.call_args_list),1)

    def test_failed_marker_never_advances_to_eraser(self):
        session=PairSession.__new__(PairSession)
        session.phase='marker';session.marker=Mock(phase='prerelease')
        session.marker.handle.side_effect=ValueError('actuator failure')
        session.handoff=Mock()
        with self.assertRaisesRegex(ValueError,'actuator failure'):
            session.release_and_handoff()
        session.handoff.assert_not_called()

    def test_reviewed_fallback_return_can_handoff_without_releasing_twice(self):
        session=PairSession.__new__(PairSession)
        session.phase='marker';session.marker=Mock(phase='final')
        session.marker.latest={'ended_unix':5.};session.event=Mock();session.handoff=Mock()
        with patch('gpt_g1.desk_pair_task.final_placement_gate',return_value={'assessment':'verified'}):
            session.release_and_handoff()
        session.marker.handle.assert_not_called()
        session.handoff.assert_called_once()

    def test_ambiguous_placement_waits_before_eraser(self):
        session=PairSession.__new__(PairSession)
        session.phase='marker';session.marker=Mock(phase='prerelease')
        session.marker.latest={'ended_unix':5.};session.event=Mock();session.handoff=Mock()
        with patch('gpt_g1.desk_pair_task.final_placement_gate',side_effect=ValueError('ambiguous')):
            with self.assertRaisesRegex(ValueError,'ambiguous'):session.release_and_handoff()
        self.assertEqual(session.phase,'marker_final_review')
        session.handoff.assert_not_called()

    def test_handoff_requires_completed_first_task(self):
        session=PairSession.__new__(PairSession)
        session.phase='marker';session.marker=Mock(phase='held')
        with self.assertRaisesRegex(ValueError,'before marker'):session.handoff({})

    def test_second_task_initialized_from_new_post_marker_observation(self):
        session=PairSession.__new__(PairSession)
        session.phase='marker_final_review';session.marker=Mock(phase='final')
        session.client=Mock();session.client.call.return_value={'state':{},'observation_id':'after_marker'}
        session.k=Mock();session.k.positions_from_state.return_value={}
        session.initial_positions={};session.shared=Mock();session.event=Mock();session.report=Mock()
        session.eraser=None
        events=[]
        session.marker.write_result.side_effect=lambda *a,**kw:events.append('marker_verified')
        def create(*a,**kw):
            events.append('new_eraser_scene')
            self.assertNotIn('initial_reference',kw)
            return Mock()
        with tempfile.TemporaryDirectory() as d, patch('gpt_g1.desk_pair_task.EraserSession',side_effect=create):
            session.directory=Path(d);session.handoff({'approved':True})
        self.assertEqual(events,['marker_verified','new_eraser_scene'])
        session.eraser.execute.assert_called_once()

    def test_before_motion_continuation_keeps_same_owner_through_observation_failure(self):
        session=PairSession.__new__(PairSession)
        session.phase='eraser';session.eraser=Mock(phase='initial',rows=[],first_motion=None)
        session.shared=Mock();session.report=Mock()
        session.eraser.execute.side_effect=[ValueError('ambiguous scene'),None]
        with self.assertRaisesRegex(ValueError,'ambiguous scene'):
            session.continue_eraser_before_motion()
        session.shared.close_recording.assert_not_called()
        self.assertEqual(session.phase,'eraser')
        session.continue_eraser_before_motion()
        self.assertEqual(session.phase,'final_review')
        session.shared.close_recording.assert_called_once()

    def test_eraser_continuation_cannot_replay_started_or_finished_motion(self):
        for phase,rows in [('approach',[]),('initial',[{'label':'approach'}]),('final',[])]:
            with self.subTest(phase=phase,rows=rows):
                session=PairSession.__new__(PairSession);session.phase='eraser'
                session.eraser=Mock(phase=phase,rows=rows)
                with self.assertRaisesRegex(ValueError,'before any eraser action'):
                    session.continue_eraser_before_motion()
                session.eraser.execute.assert_not_called()

    def test_prepared_second_task_rechecks_new_scene_without_new_owner(self):
        session=PairSession.__new__(PairSession)
        session.phase='marker_final_review';session.marker=Mock(phase='final')
        session.client=Mock();session.client.call.return_value={'state':{}}
        session.k=Mock();session.k.positions_from_state.return_value={}
        session.initial_positions={};session.shared=Mock();session.event=Mock();session.report=Mock()
        eraser=Mock();eraser.prepare_handoff.return_value={'current_scene_rechecked':True}
        session.eraser=eraser
        with tempfile.TemporaryDirectory() as d,patch('gpt_g1.desk_pair_task.EraserSession') as constructor:
            session.directory=Path(d);session.handoff({'approved':True})
        constructor.assert_not_called();eraser.prepare_handoff.assert_called_once()
        eraser.execute.assert_called_once()
        self.assertEqual(session.phase,'final_review')

    def test_changed_handoff_scene_does_not_start_eraser_or_close_recorder(self):
        session=PairSession.__new__(PairSession)
        session.phase='eraser_preparing'
        session.eraser=Mock(phase='initial',rows=[],first_motion=None)
        session.eraser.prepare_handoff.side_effect=ValueError('rack moved')
        session.shared=Mock()
        with self.assertRaisesRegex(ValueError,'rack moved'):
            session.continue_eraser_before_motion()
        session.eraser.execute.assert_not_called()
        session.shared.close_recording.assert_not_called()


if __name__=='__main__':unittest.main()
