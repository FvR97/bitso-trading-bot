import unittest
import tempfile
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import paper_bot as b

T=datetime(2026,12,30,0,tzinfo=timezone.utc)

def q(t,price=1000000):
    return dict(time=t.isoformat(),last=price,bid=price-100,ask=price+100,high=price+2000,low=price-2000,volume=10)

class TestPaper(unittest.TestCase):
    def test_warmup(self):
        s=b.initial(T)
        b.step(s,q(T))
        self.assertIsNone(s["position"])
        self.assertEqual(s["cash"],200)
    def test_buy_limit_and_reserve(self):
        s=b.initial(T)
        with patch.object(b,"signal",return_value=(True,"test")):
            b.step(s,q(T))
        self.assertGreaterEqual(s["cash"],100)
        self.assertLessEqual(s["position"]["cost"],100)
        self.assertGreater(s["position"]["fee"],0)
        self.assertEqual(len(s["trades"]),1)
        b.step(s,q(T))
        self.assertEqual(len(s["trades"]),1)
    def test_target(self):
        s=b.initial(T)
        with patch.object(b,"signal",return_value=(True,"test")):
            b.step(s,q(T))
        b.step(s,q(T+timedelta(days=2),1090000))
        self.assertIsNone(s["position"])
        self.assertGreater(s["cash"],200)
        self.assertAlmostEqual(s["trades"][-1]["realized_pnl"],s["cash"]-200)
    def test_stop_gap_and_pause(self):
        s=b.initial(T)
        with patch.object(b,"signal",return_value=(True,"test")):
            b.step(s,q(T))
            b.step(s,q(T+timedelta(hours=1),930000))
            b.step(s,q(T+timedelta(hours=2)))
        self.assertIsNone(s["position"])
        self.assertLess(s["cash"],196)
        self.assertEqual(len(s["trades"]),2)
    def test_expiry(self):
        s=b.initial(T)
        with patch.object(b,"signal",return_value=(True,"test")):
            b.step(s,q(T))
        b.step(s,q(T+timedelta(days=7)))
        self.assertTrue(s["finished"])
        self.assertIsNone(s["position"])
        b.step(s,q(T+timedelta(days=8)))
        self.assertEqual(len(s["trades"]),2)
    def test_breakout_and_gap(self):
        h=[q(T+timedelta(minutes=15*i),1000000+i*20) for i in range(96)]
        new=q(T+timedelta(hours=24),1004000)
        self.assertTrue(b.signal(h,new)[0])
        self.assertFalse(b.signal(h[:-4],new)[0])
        new["ask"]=new["bid"]*1.02
        self.assertFalse(b.signal(h,new)[0])
    def test_quote_validation(self):
        p={"success":True,"payload":{**q(T),"created_at":T.isoformat(),"book":"btc_mxn"}}
        self.assertEqual(b.quote(p,T)["last"],1000000)
        with self.assertRaises(ValueError):
            b.quote(p,T+timedelta(minutes=6))
        p["payload"]["last"]="nan"
        with self.assertRaises(ValueError):
            b.quote(p,T)
    def test_persistence(self):
        s=b.initial(T)
        b.step(s,q(T))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            b.save(path,s)
            self.assertTrue((path/"estado.json").is_file())
            self.assertTrue((path/"operaciones.csv").is_file())
            self.assertIn("200.00",(path/"resumen.md").read_text())
    def test_no_new_late(self):
        s=b.initial(T)
        with patch.object(b,"signal",return_value=(True,"test")):
            b.step(s,q(T+timedelta(days=5)))
        self.assertIsNone(s["position"])
if __name__=="__main__":
    unittest.main()
