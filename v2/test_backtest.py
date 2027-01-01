import unittest
from datetime import datetime,timezone
from backtest import Bar, read_csv, window, run, evaluate, INITIAL, signals, entry_mask, coverage

def series(n=300,price=100):
    return [Bar(i*3600,price,price*1.005,price*.995,price,10) for i in range(n)]

class TestV2(unittest.TestCase):
    def test_csv_order_and_validation(self):
        raw=b'https://example.org\nunix,symbol,open,high,low,close,Volume BTC\n3600,BTC/MXN,2,3,1,2,5\n0,BTC/MXN,2,3,1,2,6\n'
        self.assertEqual([b.t for b in read_csv(raw)],[0,3600])
        with self.assertRaises(ValueError): read_csv(raw.replace(b'BTC/MXN',b'BTC/USD'))
    def test_legacy_hour_format(self):
        raw=b'date,symbol,open,high,low,close,Volume BTC\n2020-11-20 07-AM,BTC/MXN,2,3,1,2,5\n2020-11-20 07-PM,BTC/MXN,2,3,1,2,5\n'
        self.assertEqual([b.t for b in read_csv(raw)],[int(datetime(2020,11,20,h,tzinfo=timezone.utc).timestamp()) for h in (7,19)])
    def test_no_signal(self):
        b=series()
        x=run(b,[False]*len(b),0,len(b))
        self.assertEqual(x['net_mxn'],0); self.assertEqual(x['trades'],0)
    def test_next_open(self):
        b=series()
        b[11]=Bar(11*3600,105,105,105,105,10)
        sig=[False]*len(b); sig[10]=True
        x=run(b,sig,0,len(b),friction=0)
        self.assertEqual(x['trade_log'][0]['entry'],105)
        self.assertLessEqual(x['trade_log'][0]['cost'],100)
    def test_two_touches_stop_first(self):
        b=series(); b[11]=Bar(11*3600,100,115,90,104,10)
        sig=[False]*len(b); sig[10]=True
        x=run(b,sig,0,len(b),friction=0)
        self.assertEqual(x['trade_log'][0]['reason'],'stop')
        self.assertLess(x['net_mxn'],0)
        self.assertGreater(x['fees_mxn'],0)
    def test_gap_stop(self):
        b=series(); b[12]=Bar(12*3600,80,81,79,80,10)
        sig=[False]*len(b); sig[10]=True
        x=run(b,sig,0,len(b),friction=0)
        self.assertEqual(x['trade_log'][0]['exit'],80)
    def test_gaps_rejected(self):
        b=series(200+120*24)
        end=datetime.fromtimestamp(len(b)*3600,timezone.utc)
        self.assertEqual(len(window(b,end,120)[0]),len(b))
        with self.assertRaises(ValueError): window(b[:-1],end,120)
    def test_no_candidate(self):
        b=series(1000)
        rows,choice,split=evaluate(b,200,.0078,.0015)
        self.assertIsNone(choice)
        self.assertEqual(len(rows),9)
        self.assertEqual(split,760)
    def test_cash_reserve(self):
        b=series(500); sig=[True]*len(b)
        for i in range(1,len(b)): b[i]=Bar(i*3600,100,102,90,100,10)
        x=run(b,sig,0,len(b),friction=0)
        self.assertGreaterEqual(x['net_mxn'],-100)
        self.assertTrue(all(t['cost']<=100 for t in x['trade_log']))
    def test_tolerates_only_small_internal_gaps(self):
        b=series(200+120*24)
        end=datetime.fromtimestamp(len(b)*3600,timezone.utc)
        g=b[:1000]+b[1001:]
        with self.assertRaises(ValueError): window(g,end,120)
        self.assertEqual(len(window(g,end,120,True)[0]),len(b)-1)
        with self.assertRaises(ValueError): window(b[:1000]+b[1025:],end,120,True)
        with self.assertRaises(ValueError): window(b[:-1],end,120,True)

    def test_signal_reset_and_entry_mask(self):
        b=series(1200)
        g=b[:500]+b[501:]
        m=entry_mask(g)
        self.assertTrue(m[331]); self.assertFalse(m[332])
        self.assertFalse(m[499]); self.assertFalse(m[500])
        self.assertFalse(m[700]); self.assertTrue(m[701])
        s=signals(g)
        self.assertTrue(all(not any(v[500:700]) for v in s.values()))
        self.assertEqual(coverage(g,200)["missing_hours_utc"],["1970-01-21T20:00:00+00:00"])

    def test_no_position_spans_missing_hour(self):
        b=series(1200)
        g=b[:500]+b[501:]
        sig=[True]*len(g)
        x=run(g,sig,0,len(g),friction=0)
        self.assertGreater(x["trades"],0)
        gap="1970-01-21T20:00:00+00:00"
        self.assertFalse(any(t["entry_utc"]<gap<t["exit_utc"] for t in x["trade_log"]))
        self.assertTrue(all(t["cost"]<=100 for t in x["trade_log"]))

if __name__=="__main__": unittest.main()
