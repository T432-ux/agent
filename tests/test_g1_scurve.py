import unittest
import numpy as np

from gpt_g1.agent_trajectory import interpolate, interpolate_scurve, _derivative, _evaluate


class SCurveTests(unittest.TestCase):
    def test_exact_piece_extrema_obey_original_limits(self):
        # Check polynomial extrema, not only a sampled approximation of peaks.
        for distance in (0.,1e-7,.001,.01,.075,.1,.3,1.,3.):
            path=interpolate_scurve([[0.,0.],[distance,-distance/2]])
            for duration,coefficients in path.pieces:
                for c in coefficients:
                    for order,limit in enumerate(path.derivative_limits,1):
                        d=_derivative(c,order)
                        candidates=[0.,duration]
                        derivative=_derivative(d,1)
                        if len(derivative)>1:
                            roots=np.polynomial.polynomial.polyroots(derivative)
                            candidates.extend(float(r.real) for r in roots if abs(r.imag)<1e-10 and 0<=r.real<=duration)
                        self.assertLessEqual(max(abs(_evaluate(d,t)) for t in candidates),limit+1e-10)
            np.testing.assert_allclose(path.sample(path.duration_s),[distance,-distance/2],atol=1e-10)
            for t in (0.,path.duration_s):
                for derivative in (1,2):np.testing.assert_allclose(path.sample(t,derivative),[0,0],atol=1e-9)

    def test_direction_changes_are_c2_and_stay_on_reviewed_straight_legs(self):
        path=interpolate_scurve([[0.,0.],[1.,.5],[-.2,-.1]])
        for end in path.piece_ends[:-1]:
            for derivative in (0,1,2):
                np.testing.assert_allclose(path.sample(end-1e-8,derivative),path.sample(end+1e-8,derivative),atol=1e-7)
        for t in np.linspace(0,path.duration_s,1001):
            q=path.sample(float(t));self.assertAlmostEqual(q[1],q[0]/2)
            self.assertTrue(-.2-1e-10<=q[0]<=1.+1e-10)

    def test_timing_improves_without_raising_limits(self):
        previous=interpolate([[0.],[1.8]],coordinate_unit='radian',velocity=.1,acceleration=.15,jerk=.6).tightened()
        current=interpolate_scurve([[0.],[1.8]])
        self.assertLess(current.duration_s,previous.duration_s*.75)
        self.assertEqual(current.derivative_limits,previous.derivative_limits)
        self.assertFalse(current.summary()['collision_checked'])


if __name__=='__main__':unittest.main()
