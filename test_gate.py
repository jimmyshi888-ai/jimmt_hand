import unittest
from src.finger_utils import SafetyGate, angle, classify
class Tests(unittest.TestCase):
    def test_gate(self):
        g=SafetyGate()
        self.assertEqual([g.update('Open_Palm') for _ in range(3)],['LOCKED','LOCKED','SWIPE'])
        self.assertEqual(g.update('Closed_Fist'),'LOCKED')
        self.assertEqual(g.update('Pointing_Up'),'LOCKED')
        self.assertEqual(g.update('No_Hand'),'LOCKED')
    def test_angle(self):
        self.assertAlmostEqual(angle((0,0,0),(1,0,0),(2,0,0)),180)
        self.assertAlmostEqual(angle((0,0,0),(1,0,0),(1,1,0)),90)
    def test_missing(self):
        self.assertEqual(classify(None),('No_Hand',[]))
if __name__=='__main__': unittest.main()
