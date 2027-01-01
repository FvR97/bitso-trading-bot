import copy
import json
import tempfile
import unittest
from pathlib import Path
from collect_history import scan, consume, collect, initial, write_outputs, iso, HOUR
from backtest import read_csv

def trade(tid, seconds, price, amount="0.10", book="btc_mxn"):
    return dict(tid=tid, created_at=iso(seconds), price=str(price), amount=amount, book=book)

class TestCollector(unittest.TestCase):
    def test_ohlcv_across_pages(self):
        s, bars = scan(3*HOUR, HOUR), {}
        consume(s,bars,[trade(8,3*HOUR+5,150),trade(7,2*HOUR+50,110),trade(6,2*HOUR+20,120)])
        self.assertFalse(bars)
        consume(s,bars,[trade(6,2*HOUR+20,120),trade(5,2*HOUR+10,100),trade(4,HOUR+40,90)])
        self.assertEqual(bars[str(2*HOUR)],["100","120","100","110","0.30"])
        consume(s,bars,[trade(3,HOUR+20,80),trade(2,HOUR-1,70)])
        self.assertTrue(s["done"])
        self.assertEqual(bars[str(HOUR)],["80","90","80","90","0.20"])
    def test_tied_ids_sorted_without_double_count(self):
        s,bars=scan(3*HOUR,HOUR),{}
        consume(s,bars,[trade(9,3*HOUR,100),trade(7,2*HOUR+10,90),trade(8,2*HOUR+10,110),trade(6,HOUR+2,80)])
        self.assertEqual(bars[str(2*HOUR)],["90","110","90","110","0.20"])
    def test_full_page_boundary_is_retrieved_next(self):
        s,bars=scan(3*HOUR,HOUR),{}
        rows=[trade(200,3*HOUR,100)]+[trade(i,2*HOUR+100+i,100) for i in range(199,102,-1)]
        rows += [trade(101,2*HOUR+1,90),trade(102,2*HOUR+1,110)]
        self.assertEqual(len(rows),100)
        consume(s,bars,rows)
        self.assertEqual(s["marker"],103)
        consume(s,bars,[trade(101,2*HOUR+1,90),trade(102,2*HOUR+1,110),trade(100,HOUR+2,80)])
        self.assertEqual(bars[str(2*HOUR)],["90","110","90","100","9.90"])
    def test_duplicate_id_rejected(self):
        s,bars=scan(3*HOUR,HOUR),{}
        with self.assertRaises(ValueError):
            consume(s,bars,[trade(9,3*HOUR,100),trade(9,3*HOUR,100)])
    def test_gap_not_filled(self):
        s,bars=scan(4*HOUR,HOUR),{}
        consume(s,bars,[trade(5,4*HOUR,100),trade(4,3*HOUR+1,100),trade(3,HOUR+1,100),trade(2,HOUR-1,100)])
        self.assertTrue(s["done"]); self.assertNotIn(str(2*HOUR),bars)
    def test_rejected_order_keeps_checkpoint(self):
        s,bars=scan(3*HOUR,HOUR),{}
        consume(s,bars,[trade(8,3*HOUR+1,100),trade(7,2*HOUR+3,100)])
        before=copy.deepcopy(s)
        with self.assertRaises(ValueError): consume(s,bars,[trade(6,2*HOUR+4,100)])
        self.assertEqual(s,before)
    def test_wrong_market_no_mutation(self):
        s,bars=scan(3*HOUR,HOUR),{}
        with self.assertRaises(ValueError): consume(s,bars,[trade(8,3*HOUR,100),trade(7,2*HOUR,99,book="btc_usd")])
        self.assertIsNone(s["marker"])
    def test_empty_page_never_finalizes_partial(self):
        s,bars=scan(3*HOUR,HOUR),{}
        consume(s,bars,[trade(8,3*HOUR,100),trade(7,2*HOUR,100)])
        consume(s,bars,[])
        self.assertTrue(s["exhausted"]); self.assertFalse(s["done"]); self.assertFalse(bars)
    def test_stale_source(self):
        s,bars=scan(3*HOUR,HOUR),{}
        with self.assertRaises(ValueError): consume(s,bars,[trade(8,3*HOUR-1,100)])
    def test_tail_and_resume(self):
        x=initial(3*HOUR); x["history"]["done"]=True
        pages=iter([[trade(9,4*HOUR,100),trade(8,3*HOUR+5,101)], [trade(7,3*HOUR+1,99),trade(6,3*HOUR-1,100)]])
        self.assertEqual(collect(x,4*HOUR,1,lambda m:next(pages)),(1,None))
        x=json.loads(json.dumps(x))
        self.assertEqual(collect(x,4*HOUR,1,lambda m:next(pages)),(1,None))
        self.assertEqual(x["tail_to"],4*HOUR)
        self.assertIsNone(x["tail"])
    def test_csv_compatible_and_not_ready(self):
        x=initial(3*HOUR); x["bars"][str(2*HOUR)]=["100","110","90","105","1.5"]
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            self.assertFalse(write_outputs(x,root,3*HOUR,2,None))
            self.assertEqual(read_csv((root/"BTCMXN_1h.csv").read_bytes())[0].c,105)
            self.assertFalse(json.loads((root/"status.json").read_text())["ready_for_v2"])
    def test_network_failure_preserves_partial(self):
        x=initial(3*HOUR)
        def error(m): raise OSError("offline")
        n,e=collect(x,3*HOUR,1,error)
        self.assertEqual(n,1);self.assertIn("offline",e);self.assertIsNone(x["history"]["marker"])

if __name__=="__main__": unittest.main()
