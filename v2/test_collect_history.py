import copy
import json
import tempfile
import unittest
from pathlib import Path
from collect_history import scan, consume, collect, initial, write_outputs, iso, HOUR, parse_ohlc, direct_state, collect_ohlc, NEEDED, OHLC_URL, PublicOHLC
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

class TestDirectOHLC(unittest.TestCase):
    def row(self,t):
        return dict(bucket_start_time=iso(t),first_rate="100",max_rate="110",min_rate="90",last_rate="105",volume="1.5")
    def test_sorted_native_bars(self):
        bars=parse_ohlc([self.row(2*HOUR),self.row(HOUR),self.row(3*HOUR)],HOUR,3*HOUR)
        self.assertEqual(set(bars),{str(HOUR),str(2*HOUR)})
    def test_missing_duplicate_invalid(self):
        for rows in ([self.row(HOUR)],[self.row(HOUR),self.row(HOUR)],[dict(self.row(HOUR),volume="0"),self.row(2*HOUR)]):
            with self.assertRaises(ValueError):
                parse_ohlc(rows,HOUR,3*HOUR)
    def test_backfill_and_resume(self):
        upper=1800000000//HOUR*HOUR
        s=direct_state(upper)
        def fetch(a,b): return parse_ohlc([self.row(t) for t in range(a,b,HOUR)],a,b)
        self.assertEqual(collect_ohlc(s,upper,fetch,1),(1,None))
        self.assertEqual(len(s["bars"]),500)
        self.assertEqual(collect_ohlc(s,upper,fetch,100)[1],None)
        self.assertEqual(len(s["bars"]),NEEDED)
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(write_outputs(s,Path(d),upper,19,None))
            self.assertEqual(json.loads((Path(d)/"status.json").read_text())["source"],OHLC_URL)
    def test_missing_hour_retry(self):
        source=PublicOHLC()
        calls=[]
        def request(a,b):
            calls.append((a,b))
            rows=[self.row(t) for t in range(a,b,HOUR) if len(calls)>1 or t!=2*HOUR]
            return parse_ohlc(rows,a,b,complete=False)
        source.request=request
        self.assertEqual(len(source(HOUR,4*HOUR)),3)
        self.assertEqual(calls[1],(HOUR,4*HOUR))
    def test_unrecoverable_hour(self):
        source=PublicOHLC()
        source.request=lambda a,b:parse_ohlc([self.row(t) for t in range(a,b,HOUR) if t!=2*HOUR],a,b,complete=False)
        source.alternative=lambda t,a: (_ for _ in ()).throw(ValueError("sin fuente"))
        self.assertEqual(len(source(HOUR,4*HOUR)),2)
        self.assertIn(str(2*HOUR),source.problem)
    def test_no_data_mutation_on_failed_page(self):
        upper=1800000000//HOUR*HOUR
        s=direct_state(upper)
        def fail(a,b): raise OSError("network")
        self.assertIn("network",collect_ohlc(s,upper,fail)[1])
        self.assertFalse(s["bars"])

if __name__=="__main__": unittest.main()
